"""
状态存储、结构化备注解析/渲染、Markdown 导出、附件与本地 Skills 读取。
"""

from __future__ import annotations

import contextlib
import datetime as dt
import errno
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, TextIO
import workbench_runtime

_NORMALIZE_RE = re.compile(r"[\s\u3000,，.。、;；:：!！?？\-—_/\\()（）\[\]【】\"'“”‘’]+")


def normalize_name(text: Any) -> str:
    """标题归一：去掉空白、常见标点与大小写差异，用于同名任务判定。"""
    return _NORMALIZE_RE.sub("", str(text or "")).lower()

from action_graph import (
    format_graph_summary,
    merge_card_action_graph,
    project_graph_to_legacy_fields,
    read_card_graph,
)

from collect_deadline import bounded_lock, checkpoint, remaining
from config import (
    DEFAULT_CATEGORIES,
    MANUAL_UPLOADS_DIR,
    SKILLS_DIR,
    SOURCE_CATEGORY_MAP,
    WECHAT_DIR,
    owner_name,
)

# 状态文件读写共用的锁：读取只持有一小段（打开到解析完），写入等它放伞再替换，
# 同一进程里不会再出现「自己的读取句柄把替换顶掉」。
# 必须是可重入的叶子锁：写入常在外层别的锁里被调用，这里不再去拿任何别的锁，避免锁序成环。
_STATE_LOCK = threading.RLock()

# Windows 上目标文件常被外部进程短暂占用（杀毒、同步盘、编辑器），
# 原来的 6 次 × 最多 300ms 太短，实测一晚丢 4 次写入。退避拉长到约 4.4s。
_REPLACE_BACKOFF_SECONDS = (0.02, 0.05, 0.1, 0.2, 0.4, 0.8, 1.2, 1.6)
_TEMP_SUFFIX = ".tmp"
_RECOVERY_SUFFIX = ".recovery.json"

_WIN_GENERIC_READ = 0x80000000
_WIN_SHARE_ALL = 0x00000007  # FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE
_WIN_OPEN_EXISTING = 3
_WIN_FILE_ATTRIBUTE_NORMAL = 0x80
_WIN_ERRNO = {2: errno.ENOENT, 3: errno.ENOENT, 5: errno.EACCES, 32: errno.EACCES, 33: errno.EACCES}
_KERNEL32: Any = None


class StateWriteError(OSError):
    """状态文件最终未能原子落盘：目标被外部进程长期占用。

    recovery_path 指向同一份内容另存的副本，调用方据此提示用户，避免静默丢写。
    """

    def __init__(self, path: Path, attempts: int, last_error: Any, recovery_path: Optional[Path] = None) -> None:
        self.path = Path(path)
        self.attempts = attempts
        self.last_error = str(last_error)
        self.recovery_path = Path(recovery_path) if recovery_path else None
        detail = f"{attempts} 次重试后仍被占用（{self.last_error}）"
        if self.recovery_path:
            detail += f"；本次内容已另存为 {self.recovery_path.name}"
        super().__init__(f"状态文件写入失败：{path} {detail}")


def _unlink_quietly(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _kernel32() -> Any:
    global _KERNEL32
    if _KERNEL32 is None:
        import ctypes
        import ctypes.wintypes as wt

        lib = ctypes.WinDLL("kernel32", use_last_error=True)
        lib.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
        lib.CreateFileW.restype = ctypes.c_void_p
        lib.ReplaceFileW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, wt.LPVOID, wt.LPVOID]
        lib.ReplaceFileW.restype = wt.BOOL
        lib.CloseHandle.argtypes = [wt.HANDLE]
        lib.CloseHandle.restype = wt.BOOL
        _KERNEL32 = lib
    return _KERNEL32


def _open_shared_reader(path: Path, mode: str = "r") -> Any:
    """打开状态文件供读取，并允许别的句柄同时删除/替换它。

    Python 默认的 open 不共享删除权限，只要句柄还开着，写入方的整体替换就必定被拒。
    """
    if os.name != "nt":
        return path.open(mode, **({} if "b" in mode else {"encoding": "utf-8"}))
    import ctypes
    import msvcrt

    handle = _kernel32().CreateFileW(
        str(path), _WIN_GENERIC_READ, _WIN_SHARE_ALL, None, _WIN_OPEN_EXISTING, _WIN_FILE_ATTRIBUTE_NORMAL, None
    )
    if handle in (None, ctypes.c_void_p(-1).value):
        code = ctypes.get_last_error()
        raise OSError(_WIN_ERRNO.get(code, errno.EIO), f"无法打开状态文件（Windows 错误码 {code}）", str(path))
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        _kernel32().CloseHandle(handle)
        raise
    return os.fdopen(fd, mode, **({} if "b" in mode else {"encoding": "utf-8"}))


@contextlib.contextmanager
def open_state_file(path: Path) -> Iterator[TextIO]:
    """按工作台的读取方式打开状态文件：与写入串行化，且不挡住别人的替换。

    锁只圈住「打开到读完」，一次读取最多让写入的一次替换尝试等一个读盘的时间。
    """
    with bounded_lock(_STATE_LOCK):
        handle = _open_shared_reader(Path(path))
        try:
            yield handle
        finally:
            handle.close()


def read_state_text(path: Path) -> str:
    with open_state_file(Path(path)) as handle:
        return handle.read()


def read_state_bytes(path: Path) -> bytes:
    with bounded_lock(_STATE_LOCK):
        with _open_shared_reader(Path(path), "rb") as handle:
            return handle.read()


def _write_json_file(path: Path, data: Dict[str, Any]) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _replace_file_winapi(tmp_path: Path, path: Path) -> bool:
    """目标被「允许删除共享」的读取句柄占着时，os.replace 一定被拒，只能改用 ReplaceFileW。

    实测（Windows）：读端以 FILE_SHARE_DELETE 打开时，os.replace 与
    MoveFileEx(REPLACE_EXISTING|WRITE_THROUGH) 都返回拒绝访问，只有 ReplaceFileW 成功；
    读端没共享删除时 ReplaceFileW 也失败（共享冲突），那种情况只能靠重试等它放手。
    ReplaceFileW 会保留原文件的属性与权限，并在成功后删掉临时的替换文件。
    """
    if os.name != "nt" or not path.exists():
        return False
    try:
        return bool(_kernel32().ReplaceFileW(str(path), str(tmp_path), None, 0, None, None))
    except OSError:
        return False


def _replace_once(tmp_path: Path, path: Path) -> None:
    try:
        os.replace(tmp_path, path)
    except PermissionError:
        if not _replace_file_winapi(tmp_path, path):
            raise


def _replace_with_retry(tmp_path: Path, path: Path) -> None:
    # 锁只圈住一次替换尝试，读取方最多等一个系统调用的时间，不必陪整段退避
    last_error: Any = None
    for delay in _REPLACE_BACKOFF_SECONDS:
        with bounded_lock(_STATE_LOCK):
            try:
                _replace_once(tmp_path, path)
                return
            except PermissionError as exc:
                last_error = exc
        time.sleep(remaining(delay))
    checkpoint()
    raise StateWriteError(path, len(_REPLACE_BACKOFF_SECONDS), last_error)


def load_json(path: Path) -> Dict[str, Any]:
    last_error: Any = None
    for attempt in range(3):
        try:
            with open_state_file(path) as f:
                return json.load(f)
        except PermissionError as exc:
            last_error = exc
            if attempt == 2:
                raise
            time.sleep(0.05 * (attempt + 1))
    raise StateWriteError(path, 3, last_error or "读取被占用")


def atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    checkpoint()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    recovery_path = path.with_name(path.name + _RECOVERY_SUFFIX)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}{_TEMP_SUFFIX}")
    try:
        _write_json_file(tmp_path, data)
        _replace_with_retry(tmp_path, path)
    except StateWriteError as exc:
        _unlink_quietly(tmp_path)
        try:
            _write_json_file(recovery_path, data)
        except OSError:
            recovery_path = None  # type: ignore[assignment]
        raise StateWriteError(path, exc.attempts, exc.last_error, recovery_path) from None
    except BaseException:
        _unlink_quietly(tmp_path)
        raise


def atomic_write_text(path: Path, text: str) -> None:
    """派生清单（Markdown 导出）的原子写入：同样整体替换，读端不会读到半截。"""
    checkpoint()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}{_TEMP_SUFFIX}")
    try:
        with tmp_path.open("w", encoding="utf-8") as f:
            f.write(text)
        _replace_with_retry(tmp_path, path)
    except BaseException:
        _unlink_quietly(tmp_path)
        raise


def get_categories(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    cats = doc.get("categories")
    if isinstance(cats, list) and cats:
        return cats
    return [dict(c) for c in DEFAULT_CATEGORIES]


def configured_source_category(source_name, mapping, *, container_id="", kind=""):
    keys = [f"{kind}:{container_id}", container_id, source_name.strip()]
    return next((mapping[key] for key in keys if key and key in mapping), None)


def map_source_to_category(source_name: str, categories: List[Dict[str, Any]], *,
                           container_id: str = "", kind: str = "", fallback: bool = True,
                           mapping: Optional[Dict[str, str]] = None) -> str:
    from onboarding import settings

    source_name = source_name or ""
    mapped = configured_source_category(source_name, settings()["google_source_category_map"] if mapping is None else mapping,
                                        container_id=container_id, kind=kind)
    valid_ids = {c.get("id") for c in categories}
    for category in (mapped, SOURCE_CATEGORY_MAP.get(source_name.strip())):
        if category in valid_ids:
            return category
    for c in categories:
        if c.get("name") and (c["name"] == source_name.strip() or (fallback and c["name"] in source_name)):
            return c["id"]
    if not fallback:
        return ""
    if "workbench" in valid_ids:
        return "workbench"
    return categories[0]["id"] if categories else "workbench"


def parse_structured_notes(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        return {"background": "", "goal": "", "progress": [], "blockers": [], "local_file_path": ""}

    tag_re = re.compile(r"^\[(?P<tag>背景|目标|进展|卡点)\]\s*(?P<rest>.*)$")
    path_re = re.compile(r"^本地文件路径[:：]\s*(?P<rest>.*)$")
    if not any(tag_re.match(ln.strip()) or path_re.match(ln.strip()) for ln in raw.splitlines()):
        return {"background": raw, "goal": "", "progress": [], "blockers": [], "local_file_path": ""}

    sections: Dict[str, List[str]] = {"背景": [], "目标": [], "进展": [], "卡点": []}
    local_file_path = ""
    current_tag: Optional[str] = None
    has_section = False
    for line in raw.splitlines():
        stripped = line.strip()
        pm = path_re.match(stripped)
        if pm:
            has_section = True
            local_file_path = pm.group("rest").strip()
            current_tag = None
            continue
        m = tag_re.match(stripped)
        if m:
            has_section = True
            current_tag = m.group("tag")
            rest = m.group("rest").strip()
            if rest:
                sections[current_tag].append(rest)
        elif re.match(r"^\[[^\]\r\n]+\]", stripped):
            # Unknown sections stay in Google's original text.
            has_section = True
            current_tag = None
        elif current_tag and stripped:
            sections[current_tag].append(stripped)
        elif not has_section and stripped:
            sections["背景"].append(stripped)

    def _clean_items(lines: List[str]) -> List[str]:
        out: List[str] = []
        for ln in lines:
            cleaned = re.sub(r"^[-·•*]\s*", "", ln).strip()
            if cleaned and cleaned not in {"暂无", "无", "暂无明显卡点", "待启动"}:
                out.append(cleaned)
        return out

    def _clean_text(lines: List[str]) -> str:
        text = " ".join(lines).strip()
        return "" if text in {"无补充背景", "推进完成该事项"} else text

    return {
        "background": _clean_text(sections["背景"]),
        "goal": _clean_text(sections["目标"]),
        "progress": _clean_items(sections["进展"]),
        "blockers": _clean_items(sections["卡点"]),
        "local_file_path": local_file_path,
    }


def format_structured_notes(
    background: str,
    goal: str,
    completed: List[str],
    blockers: List[str],
    local_file_path: str = "",
    always_include_local_path: bool = False,
) -> str:
    """Render structured notes without inventing placeholder values.

    Empty fields are omitted entirely so a later ``parse_structured_notes``
    cannot turn a placeholder such as 「无补充背景」 or 「- 待启动」 back into
    real card data.
    """
    lines: List[str] = []
    bg = (background or "").strip()
    gl = (goal or "").strip()
    if bg:
        lines.append(f"[背景] {bg}")
    if gl:
        lines.append(f"[目标] {gl}")
    prog_lines = [f"- {str(item).strip()}" for item in (completed or []) if str(item).strip()]
    if prog_lines:
        lines.extend(["[进展]", *prog_lines])
    blk_text = "；".join(str(b).strip() for b in (blockers or []) if str(b).strip())
    if blk_text:
        lines.append(f"[卡点] {blk_text}")
    lp = (local_file_path or "").strip()
    if lp or always_include_local_path:
        lines.append(f"本地文件路径：{lp}")
    return "\n".join(lines)


def render_projects_markdown(data: Dict[str, Any]) -> str:
    status_cn = {
        "proposed": "待纳管候选",
        "in_progress": "进行中",
        "needs_decision": "待拍板",
        "needs_verification": "待核验",
        "blocked": "卡住",
        "pending": "待启动",
        "done": "已完成",
        "archived": "已归档",
        "deprecated": "已停用",
    }
    categories = get_categories(data)
    cat_name_map = {c["id"]: c["name"] for c in categories}
    cat_name_map.update({
        "academic_project": "学业/科研",
        "infra": "工作台",
    })

    lines: List[str] = [
        "# 近期正在推进事务与进度总览（ACTIVE_PROJECTS）",
        "",
        f"> **快照时间**：{data.get('updated_at', '')}",
        "> 此快照由卡片状态自动生成。",
        f"> **版本**：v{data.get('version', '2.0')}",
        "",
    ]

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    archived_rows: List[Dict[str, Any]] = []
    for p in data.get("projects", []):
        if p.get("status") in {"archived", "deprecated"}:
            archived_rows.append(p)
        else:
            cname = cat_name_map.get(p.get("category", ""), "其他")
            grouped.setdefault(cname, []).append(p)

    ordered_groups = [c["name"] for c in categories if c["name"] in grouped]
    for k in grouped:
        if k not in ordered_groups:
            ordered_groups.append(k)

    def _append_card(p: Dict[str, Any]) -> None:
        st = status_cn.get(p.get("status", ""), p.get("status", ""))
        cname = cat_name_map.get(p.get("category", ""), p.get("category", ""))
        ls = p.get("linked_source") or {}
        lines.append(f"### [{p.get('id')}] {p.get('name')}")
        lines.append(f"- **状态**：{st} ｜ **分类**：{cname}")
        if ls:
            kind_cn = "Google 日历" if ls.get("kind") == "event" else "Google Tasks"
            due_str = ls.get("due_at") or "无固定时间"
            loc_str = f" ｜ 地点：{ls['location']}" if ls.get("location") else ""
            lines.append(f"- **绑定日程**：{kind_cn}（{ls.get('source_name', '')}）· {due_str}{loc_str}")
        if p.get("deadline_at"):
            lines.append(f"- **截止日期**：{p['deadline_at']}")
        if p.get("workspace_dir") or p.get("local_file_path"):
            lines.append(f"- **工作区 / 本地路径**：`{p.get('workspace_dir') or p.get('local_file_path')}`")
        if p.get("background"):
            lines.append(f"- **背景**：{p['background']}")
        if p.get("goal"):
            lines.append(f"- **目标**：{p['goal']}")
        comp = p.get("completed") or []
        lines.append(f"- **已完成进展**：{'；'.join(comp) if comp else '暂无'}")
        graph = read_card_graph(p)
        _, projected_blockers = project_graph_to_legacy_fields(graph)
        graph_summary = format_graph_summary(graph)
        active_steps = [step for step in graph_summary["steps_text"] if "|已完成]" not in step]
        if active_steps:
            next_display = "；".join(active_steps)
        else:
            done_count = sum(1 for node in graph.get("nodes", []) if node.get("status") == "done")
            next_display = f"暂无（已完成 {done_count} 步）" if done_count else "暂无"
        lines.append(f"- **下一步动作**：{next_display}")
        if graph_summary["relations_text"]:
            lines.append(f"- **步骤关系**：{'；'.join(graph_summary['relations_text'])}")
        lines.append(f"- **卡点**：{'；'.join(projected_blockers) if projected_blockers else '暂无'}")
        atts = p.get("attachments") or []
        if atts:
            lines.append(f"- **关联附件**：{', '.join(atts)}")
        if p.get("provenance"):
            lines.append(f"- **来源**：{p['provenance']}")
        lines.append("")

    for sec in ordered_groups:
        rows = grouped.get(sec) or []
        if not rows:
            continue
        lines.append(f"## {sec}")
        lines.append("")
        for p in rows:
            _append_card(p)

    if archived_rows:
        lines.append("## 已归档")
        lines.append("")
        for p in archived_rows:
            _append_card(p)

    return "\n".join(lines)


DELETED_PROJECT_TTL_DAYS = 90


def _tombstone_timestamp(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return 0.0
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    return 0.0


def prune_deleted_projects(tombstones: Any, *, now: Optional[dt.datetime] = None) -> Dict[str, str]:
    """Keep deletion tombstones for 90 days so Drive sync cannot resurrect cards."""
    cutoff = (now or workbench_runtime.clock().now(dt.timezone.utc)).timestamp() - DELETED_PROJECT_TTL_DAYS * 86400
    out: Dict[str, str] = {}
    if not isinstance(tombstones, dict):
        return out
    for pid, stamp in tombstones.items():
        if not isinstance(pid, str) or not pid:
            continue
        if _tombstone_timestamp(stamp) >= cutoff:
            out[pid] = str(stamp)
    return out


def record_project_deletion(doc: Dict[str, Any], project_id: str,
                            *, now: Optional[dt.datetime] = None) -> Dict[str, str]:
    """Record a locally removed/unlinked card as a tombstone in the projects doc."""
    current = now or workbench_runtime.clock().now(dt.timezone.utc)
    tombstones = prune_deleted_projects(doc.get("deleted_projects"), now=current)
    if isinstance(project_id, str) and project_id:
        tombstones[project_id] = current.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    doc["deleted_projects"] = tombstones
    return tombstones


def merge_projects_docs(
    local_doc: Dict[str, Any],
    remote_doc: Dict[str, Any],
    remote_ts: float,
    local_ts: float,
) -> Dict[str, Any]:
    remote_cats = [dict(c) for c in (remote_doc.get("categories") or []) if isinstance(c, dict) and c.get("id")]
    local_cats = [dict(c) for c in (local_doc.get("categories") or []) if isinstance(c, dict) and c.get("id")]
    cat_ids = {c["id"] for c in remote_cats}
    for lc in local_cats:
        if lc["id"] not in cat_ids:
            remote_cats.append(lc)
            cat_ids.add(lc["id"])
    if not remote_cats:
        remote_cats = [dict(c) for c in DEFAULT_CATEGORIES]

    local_by_id = {
        p["id"]: p for p in (local_doc.get("projects") or []) if isinstance(p, dict) and p.get("id")
    }
    tombstones = prune_deleted_projects(remote_doc.get("deleted_projects"))
    for pid, stamp in prune_deleted_projects(local_doc.get("deleted_projects")).items():
        if _tombstone_timestamp(stamp) > _tombstone_timestamp(tombstones.get(pid)):
            tombstones[pid] = stamp
    merged_projects: List[Dict[str, Any]] = []
    seen_ids = set()

    for rp in remote_doc.get("projects") or []:
        if not isinstance(rp, dict) or not rp.get("id"):
            continue
        pid = rp["id"]
        if rp.get("local_card_only") or (local_by_id.get(pid) or {}).get("local_card_only"):
            continue
        if pid in tombstones:
            # Deleted/unlinked locally (or on another device): never resurrect.
            continue
        seen_ids.add(pid)
        merged = dict(rp)
        lp = local_by_id.get(pid)
        if lp:
            merge_card_action_graph(merged, lp, rp, local_ts, remote_ts)
            r_comp = list(merged.get("completed") or [])
            for item in lp.get("completed") or []:
                if item not in r_comp:
                    r_comp.append(item)
            merged["completed"] = r_comp

            l_ls = lp.get("linked_source")
            r_ls = merged.get("linked_source")
            if isinstance(l_ls, dict) and isinstance(r_ls, dict):
                l_sync = float(l_ls.get("last_synced_at") or 0.0)
                r_sync = float(r_ls.get("last_synced_at") or 0.0)
                if l_sync >= r_sync:
                    r_ls["last_remote_notes"] = l_ls.get("last_remote_notes", r_ls.get("last_remote_notes", ""))
                    r_ls["last_synced_at"] = l_sync
                if l_ls.get("remote_completed") or r_ls.get("remote_completed"):
                    r_ls["remote_completed"] = True
                if l_ls.get("pending_fields") and all(l_ls.get(field) == r_ls.get(field)
                                                       for field in ("kind", "container_id", "item_id")):
                    for key in ("pending_fields", "write_conflicts", "write_error", "reopen_remote_pending"):
                        if key in l_ls:
                            r_ls[key] = l_ls[key]
            if lp.get("workspace_dir") and not merged.get("workspace_dir"):
                merged["workspace_dir"] = lp["workspace_dir"]
            if lp.get("local_file_path") and not merged.get("local_file_path"):
                merged["local_file_path"] = lp["local_file_path"]
            if lp.get("attachments") and not merged.get("attachments"):
                merged["attachments"] = lp["attachments"]
        merged_projects.append(merged)

    for lp in local_doc.get("projects") or []:
        if (isinstance(lp, dict) and lp.get("id") and lp["id"] not in seen_ids
                and (lp.get("local_card_only") or
                     (local_ts > (remote_ts - 60.0) and lp["id"] not in tombstones))):
            merged_projects.insert(0, lp)

    out = dict(remote_doc)
    out["categories"] = remote_cats
    out["projects"] = merged_projects
    out["deleted_projects"] = tombstones
    return out


def reconcile_drive_card_fields(local, remote, baseline):
    """Return a shareable card plus unresolved edits, relative to the last Drive copy."""
    missing = object()
    merged = dict(local)
    conflicts = {}
    for field in (local.keys() | remote.keys() | baseline.keys()) - {"id"}:
        here, there, old = (row.get(field, missing) for row in (local, remote, baseline))
        if here == there or there == old:
            continue
        if here == old:
            if there is missing:
                merged.pop(field, None)
            else:
                merged[field] = there
            continue
        conflicts[field] = {
            "workbench": None if here is missing else here,
            "google": None if there is missing else there,
            "workbench_missing": here is missing,
            "google_missing": there is missing,
        }
    return merged, conflicts


def safe_wechat_file(path: Path, directory: Path) -> bool:
    from config import is_protected_subtree
    from config import resolve_wechat_child

    if path.parent != directory or is_protected_subtree(Path(path.name)):
        return False
    try:
        resolved = resolve_wechat_child(directory, path.name)
        relative = resolved.relative_to(directory.resolve())
        return len(relative.parts) == 1 and not is_protected_subtree(relative) and resolved.is_file()
    except (OSError, RuntimeError, ValueError):
        return False


def normal_wechat_archive_bytes(path: Path) -> bytes:
    legacy_header = "- **已单独分流（不进日报主归档）**：".encode()
    return b"".join(line for line in path.read_bytes().splitlines(keepends=True)
                    if not line.startswith(legacy_header))


def recent_wechat_files(directory: Path, pattern: str) -> List[Path]:
    return sorted((path for path in directory.glob(pattern) if safe_wechat_file(path, directory)),
                  key=lambda path: path.stat().st_mtime, reverse=True)


def read_latest_matching(directory: Path, pattern: str) -> Optional[Dict[str, str]]:
    if not directory.exists():
        return None
    files = (recent_wechat_files(directory, pattern) if directory == WECHAT_DIR else
             sorted(directory.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True))
    if not files:
        return None
    f = files[0]
    return {"filename": f.name, "path": str(f), "content": f.read_text(encoding="utf-8", errors="replace")}


def parse_attachments_preview(att_file: Optional[Dict[str, str]]) -> List[Dict[str, str]]:
    if not att_file:
        return []
    text = att_file["content"]
    blocks: List[Dict[str, str]] = []
    pattern = re.compile(
        r"###\s+(.+?)（来源：([^·]+)·([^·]+)·([^）]+)）\s*\n+"
        r"(?P<meta>(?:-\s+\*\*[^*]+\*\*：[^\n]*\n+)*)"
        r"```text\n([\s\S]*?)\n```"
    )
    for m in pattern.finditer(text):
        meta_block = m.group("meta") or ""
        lp_m = re.search(r"-\s+\*\*本机路径\*\*：`([^`]+)`", meta_block)
        dr_m = re.search(r"-\s+\*\*Drive\*\*：([^\n]+)", meta_block)
        blocks.append({
            "filename": m.group(1).strip(),
            "chat": m.group(2).strip(),
            "sender": m.group(3).strip(),
            "time": m.group(4).strip(),
            "local_path": lp_m.group(1).strip() if lp_m else "",
            "drive_status": dr_m.group(1).strip() if dr_m else "",
            "preview": m.group(5).strip()[:1500],
        })
    return blocks


def resolve_wechat_local_path(filename: str, time_str: str) -> str:
    configured_root = (os.environ.get("WECHAT_FILE_ROOT") or "").strip()
    if not configured_root:
        from onboarding import settings

        configured_root = str(settings().get("wechat_file_root") or "").strip()
    if not configured_root:
        return ""
    msg_file_root = Path(configured_root).expanduser()
    if not msg_file_root.exists() or not filename:
        return ""
    ym = time_str[:7] if len(time_str) >= 7 and re.match(r"^\d{4}-\d{2}$", time_str[:7]) else ""
    if ym:
        cand = msg_file_root / ym / filename
        if cand.exists() and cand.is_file():
            return str(cand)
    for sub in sorted(msg_file_root.iterdir(), reverse=True):
        if sub.is_dir():
            cand = sub / filename
            if cand.exists() and cand.is_file():
                return str(cand)
    return ""


def compute_att_id(filename: str, chat: str, time_str: str, local_path: str = "") -> str:
    seed = (local_path or "").strip().lower() or f"{filename}|{chat}|{time_str}"
    return hashlib.sha1(seed.encode("utf-8", errors="replace"), usedforsecurity=False).hexdigest()[:12]


def load_manual_uploads() -> List[Dict[str, str]]:
    idx_path = MANUAL_UPLOADS_DIR / "_index.json"
    if not idx_path.exists():
        return []
    try:
        data = load_json(idx_path)
        items = data.get("items") if isinstance(data, dict) else []
        out: List[Dict[str, str]] = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            lp = str(it.get("local_path") or "").strip()
            if lp and Path(lp).exists():
                fname = str(it.get("filename") or Path(lp).name)
                chat = str(it.get("chat") or ("本机原路径" if it.get("source") == "local_link" else "手动上传"))
                tstr = str(it.get("time") or "")
                aid = str(it.get("att_id") or compute_att_id(fname, chat, tstr, lp))
                out.append({
                    "att_id": aid,
                    "filename": fname,
                    "chat": chat,
                    "sender": str(it.get("sender") or owner_name()),
                    "time": tstr,
                    "local_path": lp,
                    "source": str(it.get("source") or "manual_upload"),
                    "drive_status": "本机原路径（零拷贝）" if it.get("source") == "local_link" else "本地手动上传",
                    "preview": "",
                })
        return out
    except Exception:
        return []


def load_all_attachments(max_files: int = 10, *, resolve_paths: bool = True) -> List[Dict[str, str]]:
    merged: List[Dict[str, str]] = []
    seen = set()

    for item in load_manual_uploads():
        key = item.get("att_id") or (item["filename"], item["chat"], item["time"])
        if key not in seen:
            seen.add(key)
            merged.append(item)

    if WECHAT_DIR.exists():
        files = recent_wechat_files(WECHAT_DIR, "*_attachments.md")[:max_files]
        for f in files:
            content = f.read_text(encoding="utf-8", errors="replace")
            for item in parse_attachments_preview({"filename": f.name, "path": str(f), "content": content}):
                if resolve_paths and not item.get("local_path"):
                    item["local_path"] = resolve_wechat_local_path(item["filename"], item["time"])
                aid = compute_att_id(item["filename"], item["chat"], item["time"], item.get("local_path", ""))
                item["att_id"] = aid
                item["source"] = "wechat"
                key = aid if item.get("local_path") else (item["filename"], item["chat"], item["time"])
                if key in seen:
                    continue
                seen.add(key)
                merged.append(item)
    merged.sort(key=lambda x: x.get("time", ""), reverse=True)
    return merged


def resolve_selected_attachments(
    all_atts: List[Dict[str, str]],
    selected_refs: set,
) -> List[Dict[str, str]]:
    matched: List[Dict[str, str]] = []
    seen = set()
    for a in all_atts:
        aid = a.get("att_id", "")
        lp = a.get("local_path", "")
        fn = a.get("filename", "")
        if (aid and aid in selected_refs) or (lp and lp in selected_refs) or (fn and fn in selected_refs):
            uniq = aid or lp or fn
            if uniq not in seen:
                seen.add(uniq)
                matched.append(a)
    return matched[:10]


_SKILLS_CACHE_LOCK = threading.Lock()
_SKILLS_CACHE: Dict[str, Any] = {"loaded_at": 0.0, "items": []}


def load_local_skills(force: bool = False) -> List[Dict[str, str]]:
    now = workbench_runtime.clock().time()
    with _SKILLS_CACHE_LOCK:
        cached = _SKILLS_CACHE.get("items") or []
        if not force and cached and (now - float(_SKILLS_CACHE.get("loaded_at") or 0.0)) < 30.0:
            return [dict(s) for s in cached]

    skills: List[Dict[str, str]] = []
    if not SKILLS_DIR.exists():
        return skills
    for skill_md in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        try:
            raw = skill_md.read_text(encoding="utf-8", errors="replace")[:4000]
            fm_m = re.match(r"^---\s*\n([\s\S]*?)\n---", raw)
            fm = fm_m.group(1) if fm_m else raw[:1200]
            name_m = re.search(r"^name:\s*(.+)$", fm, re.MULTILINE)
            name = name_m.group(1).strip().strip("'\"") if name_m else skill_md.parent.name
            desc = ""
            lines = fm.splitlines()
            for idx, ln in enumerate(lines):
                if re.match(r"^description:\s*", ln):
                    first = re.sub(r"^description:\s*", "", ln).strip()
                    if first in {"|", ">", "|-", ">-"}:
                        buf = []
                        for sub in lines[idx + 1 :]:
                            if sub.startswith((" ", "\t")):
                                buf.append(sub.strip())
                            elif sub.strip() == "":
                                continue
                            else:
                                break
                        desc = " ".join(buf)
                    else:
                        desc = first.strip("'\"")
                    break
            skills.append({
                "name": name,
                "description": desc[:260],
                "path": str(skill_md),
            })
        except Exception:
            continue
    with _SKILLS_CACHE_LOCK:
        _SKILLS_CACHE["loaded_at"] = workbench_runtime.clock().time()
        _SKILLS_CACHE["items"] = [dict(s) for s in skills]
    return skills
