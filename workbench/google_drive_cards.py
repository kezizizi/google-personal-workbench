"""Drive card reconciliation, attachments and debounced uploads."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import tempfile
import threading
from urllib.parse import quote
from pathlib import Path
from typing import (
    Any,
    Dict,
    List,
    Tuple,
)
import google_oauth
from action_graph import read_card_graph, store_card_graph
from config import (
    CACHE_LOCK,
    DRIVE_ENABLED,
    workbench_now,
    DRIVE_IDS,
    DRIVE_ROOT_NAME,
    DRIVE_SYNC_LOCK,
    DRIVE_SYNC_STATUS,
    uses_google_oauth,
    LOGGER,
    STATE_DIR,
    STATE_LOCK,
    SYNC_ERRORS,
    TEST_MODE,
    get_gdrive_bin,
    refresh_proxy_env_if_needed,
    run_cmd,
)
from storage import (
    atomic_write_json,
    load_json,
    load_all_attachments,
    prune_deleted_projects,
    reconcile_drive_card_fields,
    render_projects_markdown,
)
from google_sync_support import (
    PROJECTS_MD_REMOTE_NAME,
    PROJECTS_REMOTE_NAME,
    SCHEDULES_REMOTE_NAME,
    _bytes_sha256,
    _file_sha256,
    _is_retryable_output,
    _iso_timestamp,
    card_state_snapshot,
    workspace_store,
)
import workbench_runtime


_DRIVE_DEBOUNCE_LOCK = threading.Lock()


_DRIVE_SYNC_PENDING = False


_DRIVE_SYNC_GEN = 0


_LAST_UPLOADED_HASHES: Dict[tuple, str] = {}


_OAUTH_DRIVE_IDS: Dict[str, str] = {}


_OAUTH_DRIVE_CONTEXT = None


def drive_context(gdrive_bin):
    if gdrive_bin != "workbench-drive":
        return ("legacy", DRIVE_IDS.get("workbench_root")), DRIVE_IDS

    from google_oauth import AUTH_GENERATION
    from onboarding import settings

    global _OAUTH_DRIVE_CONTEXT
    root = settings()["google"]["drive"]
    context = ("oauth", root, AUTH_GENERATION)
    if _OAUTH_DRIVE_CONTEXT != context:
        _OAUTH_DRIVE_IDS.clear()
        _OAUTH_DRIVE_IDS["workbench_root"] = root
        _OAUTH_DRIVE_CONTEXT = context
    return context, _OAUTH_DRIVE_IDS


def _drive_json(gdrive_bin: str, *args: str) -> Any:
    rc, out, err = run_cmd([gdrive_bin, *args, "--json"], timeout=35)
    if rc:
        raise RuntimeError((err or out).strip()[:120] or "Drive CLI 请求失败")
    return json.loads(out)


def _drive_child(gdrive_bin: str, parent: str, name: str, folder: bool) -> str:
    rows = _drive_json(gdrive_bin, "readonly", "ls", parent)
    if isinstance(rows, dict):
        rows = rows["files"]
    matches = [
        row["id"] for row in rows
        if row.get("name") == name and not row.get("trashed")
        and (row.get("mimeType") == "application/vnd.google-apps.folder") == folder
    ]
    if len(matches) > 1:
        raise RuntimeError(f"Drive 存在多个同名项目 {name}，请在配置中指定 ID")
    return matches[0] if matches else ""


def _drive_folder(gdrive_bin: str, key: str, parent: str, name: str, create: bool) -> str:
    _, ids = drive_context(gdrive_bin)
    folder = ids.get(key) or _drive_child(gdrive_bin, parent, name, folder=True)
    if not folder and create:
        folder = _drive_json(gdrive_bin, "mutate", "mkdir", name, "--parent", parent)["id"]
    if folder:
        ids[key] = folder
    return folder


def _drive_subfolder(gdrive_bin: str, key: str, name: str, create: bool = True) -> str:
    _, ids = drive_context(gdrive_bin)
    if ids.get(key):
        return ids[key]
    root = _drive_folder(gdrive_bin, "workbench_root", "root", DRIVE_ROOT_NAME, create)
    return _drive_folder(gdrive_bin, key, root, name, create) if root else ""


def _drive_project_id(gdrive_bin: str, name: str) -> str:
    _, ids = drive_context(gdrive_bin)
    if ids.get(name):
        return ids[name]
    parent = _drive_subfolder(gdrive_bin, "state_folder", "01_state", create=False)
    if not parent:
        return ""
    file_id = _drive_child(gdrive_bin, parent, name, folder=False)
    if file_id:
        ids[name] = file_id
    return file_id


def _upload_project_file(gdrive_bin: str, local_path: Path) -> Tuple[int, str, str]:
    name = local_path.name
    file_id = _drive_project_id(gdrive_bin, name)
    if file_id:
        return _update_drive_file_with_retry(gdrive_bin, file_id, local_path)
    parent = _drive_subfolder(gdrive_bin, "state_folder", "01_state")
    _, ids = drive_context(gdrive_bin)
    ids[name] = _drive_json(gdrive_bin, "mutate", "upload", str(local_path), "--parent", parent)["id"]
    return 0, "", ""


def _upload_state_content(gdrive_bin: str, name: str, content: bytes) -> Tuple[int, str, str]:
    """把渲染好的内容写成同名临时文件再上传（Drive 上沿用原文件名）。"""
    with tempfile.TemporaryDirectory(dir=STATE_DIR) as directory:
        export = Path(directory) / name
        export.write_bytes(content)
        return _upload_project_file(gdrive_bin, export)


def _upload_shareable_state(gdrive_bin: str, name: str) -> Tuple[int, str, str]:
    with STATE_LOCK:
        doc = workspace_store().read_projects_doc()
        projects = doc.get("projects") or []
        doc["projects"] = [_shareable_card(card) for card in projects if not card.get("local_card_only")]
        content = (render_projects_markdown(doc) if name == PROJECTS_MD_REMOTE_NAME
                   else json.dumps(doc, ensure_ascii=False, indent=2))
    return _upload_state_content(gdrive_bin, name, content.encode("utf-8"))


def _shareable_card(card):
    local_fields = {"workspace_dir", "local_file_path", "local_schedule", "attachments", "drive_conflicts", "drive_resolutions",
                    "import_progress", "last_wechat_auto", "wechat_auto"}
    exported = {key: value for key, value in card.items() if key not in local_fields}
    if "next_actions" in exported or "blockers" in exported:
        store_card_graph(exported, read_card_graph(exported))
    cloud_files = [row for row in (card.get("drive_attachments") or []) if isinstance(row, dict) and row.get("file_id")]
    if cloud_files:
        by_ref = {row["local_ref"]: row for row in cloud_files if row.get("local_ref")}
        local_files = [by_ref[ref] for path in card.get("attachments") or [] if (ref := _attachment_ref(path)) in by_ref]
        known = {row["file_id"] for row in by_ref.values()}
        bindings = [row for row in card.get("attachment_bindings", []) if row.get("file_id") not in known]
        exported["attachment_bindings"] = [*bindings, *[
            {"file_id": row["file_id"], "name": row["name"]} for row in local_files
        ]]
        exported["drive_attachments"] = [{key: value for key, value in row.items() if key != "local_ref"} for row in cloud_files]
    source = exported.get("linked_source")
    if isinstance(source, dict):
        exported["linked_source"] = {key: value for key, value in source.items()
                                    if key not in {"last_remote_notes", "pending_fields", "write_error",
                                                   "write_conflicts", "reopen_remote_pending", "last_synced_at",
                                                   "remote_completed", "source_deleted", "calendar_event_deleted",
                                                   "calendar_event_deleted_at"}}
    return exported


def _attachment_ref(path):
    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()


def apply_drive_attachment_bindings(card, bindings):
    refs = {row["file_id"]: row["local_ref"] for row in card.get("drive_attachments", [])
            if row.get("file_id") and row.get("local_ref")}
    paths = {_attachment_ref(path): path for path in card.get("attachments", [])}
    ordered = [paths[ref] for row in bindings if (ref := refs.get(row.get("file_id"))) in paths]
    owned_refs = set(refs.values())
    card["attachments"] = [*ordered, *(path for ref, path in paths.items() if ref not in owned_refs)]
    card["attachment_bindings"] = bindings


def reconcile_drive_cards(*, upload):
    """Merge before writing, and require a conditional write of the known Drive revision."""
    gdrive_bin = get_gdrive_bin()
    if TEST_MODE or not gdrive_bin or not uses_google_oauth():
        return {"state": "failed", "error": "卡片同步需要 Google Drive OAuth"}
    with DRIVE_SYNC_LOCK:
        file_id = _drive_project_id(gdrive_bin, PROJECTS_REMOTE_NAME)
        if not file_id:
            return {"state": "skipped", "error": "请先在手动同步中推送一次卡片状态"}
        path = "/files/" + quote(file_id, safe="")
        baseline_name = "drive-cards-" + hashlib.sha256(file_id.encode()).hexdigest()[:16] + ".json"
        baseline_path = STATE_DIR / baseline_name
        body, etag = google_oauth.call("drive", "GET", path, {"alt": "media"}, with_etag=True)
        remote = json.loads(body)
        if not isinstance(remote, dict) or not isinstance(remote.get("projects"), list):
            raise ValueError("Drive 卡片文件格式无效")
        old = load_json(baseline_path) if baseline_path.exists() else {}
        with STATE_LOCK:
            doc = workspace_store().read_projects_doc()
            merged, count = _merge_drive_card_snapshot(doc, remote, old)
            if merged != doc:
                workspace_store().write_project_state(merged)
            if count:
                return {"state": "conflict", "error": f"{count} 个卡片字段需要确认"}
            shared = {key: merged.get(key, default) for key, default in
                      (("version", "2.0"), ("categories", []), ("deleted_projects", {}))}
            shared["projects"] = [_shareable_card(card) for card in merged["projects"] if not card.get("local_card_only")]
        if upload and shared != _drive_shareable_snapshot(remote):
            if not etag:
                return {"state": "failed", "error": "Drive 未返回文件版本，为保留远端修改已暂停推送"}
            with tempfile.TemporaryDirectory(dir=STATE_DIR) as directory:
                media = Path(directory) / PROJECTS_REMOTE_NAME
                media.write_text(json.dumps(shared, ensure_ascii=False, indent=2), encoding="utf-8")
                reply = google_oauth.call("drive", "PATCH", path, {"uploadType": "multipart"}, {},
                                          media=media, if_match=etag)
                if reply.get("id") != file_id:
                    return {"state": "failed", "error": "Drive 未确认卡片状态写入"}
            remote = shared
        atomic_write_json(baseline_path, _drive_shareable_snapshot(remote))
        return {"state": "synced"}


def _drive_shareable_snapshot(doc):
    return {"version": doc.get("version", "2.0"), "categories": doc.get("categories") or [],
            "deleted_projects": doc.get("deleted_projects") or {},
            "projects": [_shareable_card(card) for card in doc.get("projects", [])
                         if isinstance(card, dict) and card.get("id") and not card.get("local_card_only")]}


def _merge_drive_card_snapshot(local, remote, baseline):
    local_cards = {card["id"]: card for card in local.get("projects", [])}
    remote_cards = {card["id"]: card for card in _drive_shareable_snapshot(remote)["projects"]}
    bases = {card["id"]: _shareable_card(card) for card in baseline.get("projects", [])}
    remote_deleted = prune_deleted_projects(remote.get("deleted_projects"))
    local_deleted = prune_deleted_projects(local.get("deleted_projects"))
    deleted = dict(remote_deleted)
    for card_id, stamp in local_deleted.items():
        if _iso_timestamp(stamp) > _iso_timestamp(deleted.get(card_id)):
            deleted[card_id] = stamp
    projects = []
    count = 0
    for card_id in dict.fromkeys([*local_cards, *remote_cards]):
        card = local_cards.get(card_id)
        other = remote_cards.get(card_id)
        if card and card.get("local_card_only"):
            projects.append(card)
        elif card_id in deleted:
            copy_on_peer = card if card_id in remote_deleted else other
            edited = copy_on_peer and (
                _shareable_card(copy_on_peer) != bases.get(card_id)
                or (card_id in remote_deleted and any(copy_on_peer.get(key) for key in
                    ("workspace_dir", "local_file_path", "attachments")))
            )
            side = "google" if card_id in remote_deleted else "workbench"
            chosen = (local.get("drive_deletion_choices") or {}).get(card_id)
            if chosen == {"stamp": deleted[card_id], "keep": True} and copy_on_peer:
                deleted.pop(card_id)
                fields = dict(copy_on_peer)
                fields.pop("drive_conflicts", None)
                projects.append(fields)
            elif edited and chosen != {"stamp": deleted[card_id], "keep": False} and not (
                card_id in remote_deleted and card_id in local_deleted
            ):
                fields = dict(copy_on_peer)
                fields["drive_conflicts"] = {"deletion": {
                    "stamp": deleted[card_id], "deleted_by": side,
                    "google": "已删除" if side == "google" else "保留修改",
                    "workbench": "已删除" if side == "workbench" else "保留修改",
                }}
                if side == "google":
                    deleted.pop(card_id)
                projects.append(fields)
                count += 1
        elif card_id not in deleted:
            if card and other:
                visible = _shareable_card(card)
                fields, conflicts = reconcile_drive_card_fields(visible, other, bases.get(card_id, {}))
                resolutions = card.get("drive_resolutions") or {}
                conflicts = {key: value for key, value in conflicts.items() if resolutions.get(key) != value}
                fields.update({key: value for key, value in card.items()
                               if key not in visible and key not in {"drive_conflicts", "next_actions", "blockers"}})
                link = fields.get("linked_source")
                local_link = card.get("linked_source")
                if (isinstance(link, dict) and isinstance(local_link, dict)
                        and all(link.get(key) == local_link.get(key) for key in ("kind", "container_id", "item_id", "local"))):
                    private_link = {key: value for key, value in local_link.items() if key not in visible["linked_source"]}
                    fields["linked_source"] = {**link, **private_link}
                refs = {row["file_id"]: row["local_ref"] for row in card.get("drive_attachments", [])
                        if row.get("file_id") and row.get("local_ref")}
                for row in fields.get("drive_attachments", []):
                    if row.get("file_id") in refs:
                        row["local_ref"] = refs[row["file_id"]]
                if fields.get("attachment_bindings") != visible.get("attachment_bindings") and refs:
                    apply_drive_attachment_bindings(fields, fields.get("attachment_bindings", []))
                if conflicts:
                    fields["drive_conflicts"] = conflicts
                count += len(conflicts)
                projects.append(fields)
            else:
                projects.append(card or other)
    categories = {row["id"]: row for row in remote.get("categories", []) if isinstance(row, dict) and row.get("id")}
    categories.update({row["id"]: row for row in local.get("categories", []) if isinstance(row, dict) and row.get("id")})
    return dict(local, projects=projects, categories=list(categories.values()), deleted_projects=deleted), count


def drive_card_sync_enabled():
    from onboarding import settings

    return DRIVE_ENABLED and settings().get("drive_card_sync") is True


def run_drive_card_sync(*, upload=True):
    try:
        if upload and drive_card_sync_enabled():
            with STATE_LOCK:
                cards = workspace_store().read_projects_doc().get("projects", [])
            for card in cards:
                sync_card_attachments_to_drive_async(card)
        result = reconcile_drive_cards(upload=upload)
    except (OSError, RuntimeError, ValueError, KeyError):
        LOGGER.exception("Drive card state reconciliation failed")
        result = {"state": "failed", "error": "Drive 未确认同步，请稍后重试"}
    DRIVE_SYNC_STATUS.update(state={"synced": "synced", "skipped": "idle"}.get(result["state"], "error"),
                             last_message=result.get("error") or "卡片状态已与 Drive 核对")
    return result


def _update_drive_file_with_retry(gdrive_bin: str, file_id: str, local_path: Path, retries: int = 2) -> Tuple[int, str, str]:
    last_rc, last_out, last_err = 1, "", ""
    for attempt in range(retries + 1):
        rc, out, err = run_cmd([gdrive_bin, "mutate", "update", file_id, str(local_path)], timeout=60)
        if rc == 0:
            return rc, out, err
        last_rc, last_out, last_err = rc, out, err
        if attempt < retries and _is_retryable_output(out, err):
            refresh_proxy_env_if_needed(force=True)
            workbench_runtime.clock().sleep(3 * (attempt + 1))
            continue
        break
    return last_rc, last_out, last_err


def sync_card_attachments(gdrive_bin: str) -> None:
    from onboarding import settings

    preferences = settings()
    if not preferences["drive_upload_attachments"]:
        return
    limit = preferences["drive_attachment_max_mb"] * 1024 * 1024
    projects = workspace_store().read_projects_doc().get("projects", [])
    refs = {ref for project in projects if not project.get("local_card_only")
            for ref in (project.get("attachments") or []) if isinstance(ref, str)}
    if not refs:
        return

    candidates = {}
    for item in load_all_attachments():
        for key in ("att_id", "local_path", "filename"):
            value = item.get(key)
            if value in refs:
                candidates.setdefault(value, set()).add(item.get("local_path") or "")
    paths = {next(iter(matches)) for matches in candidates.values() if len(matches) == 1} - {""}
    folder = ""
    for path in sorted(map(Path, paths)):
        if not path.is_file() or path.stat().st_size > limit:
            continue
        digest = _file_sha256(path)
        if not digest:
            continue
        # Keep retries idempotent across process restarts.
        name = f"{digest[:24]}-{path.name}"[:180]
        if not folder:
            folder = _drive_subfolder(gdrive_bin, "attachments_folder", "Attachments")
        if _drive_child(gdrive_bin, folder, name, folder=False):
            continue
        with tempfile.TemporaryDirectory(dir=STATE_DIR) as temp:
            copy = Path(temp) / name
            with path.open("rb") as source, copy.open("wb") as target:
                remaining = int(limit) + 1
                while remaining and (chunk := source.read(min(1024 * 1024, remaining))):
                    target.write(chunk)
                    remaining -= len(chunk)
            if copy.stat().st_size <= limit and _file_sha256(copy) == digest:
                _drive_json(gdrive_bin, "mutate", "upload", str(copy), "--parent", folder)


def _project_attachment_paths(project: Dict[str, Any]) -> List[Path]:
    refs = {str(ref).strip() for ref in (project.get("attachments") or []) if str(ref).strip()}
    paths: Dict[str, Path] = {}
    if refs:
        for item in load_all_attachments():
            if not any(item.get(key) in refs for key in ("att_id", "local_path", "filename")):
                continue
            local_path = str(item.get("local_path") or "").strip()
            if local_path:
                paths[local_path] = Path(local_path)
        for ref in refs:
            candidate = Path(ref)
            if candidate.is_absolute() and candidate.is_file():
                paths[str(candidate)] = candidate
    return [paths[key] for key in sorted(paths)]


def _upload_card_attachments(gdrive_bin: str, project: Dict[str, Any], limit: float) -> List[Dict[str, str]]:
    """Upload a card's eligible local attachments to 06_attachments/<card_id>/.

    Returns the metadata rows for the files actually uploaded this round. The
    matched basename/sha256 rules keep retries idempotent.
    """
    if project.get("local_card_only"):
        return []
    paths = _project_attachment_paths(project)
    if not paths:
        return []
    card_id = str(project["id"])
    known = {
        str(item.get("sha256") or ""): item
        for item in (project.get("drive_attachments") or [])
        if isinstance(item, dict)
    }
    eligible: List[Tuple[Path, str]] = []
    digests_by_name: Dict[str, set] = {}
    for path in paths:
        try:
            if not path.is_file() or (limit and path.stat().st_size > limit):
                continue
        except OSError:
            continue
        digest = _file_sha256(path)
        if not digest:
            continue
        eligible.append((path, digest))
        digests_by_name.setdefault(path.name, set()).add(digest)
    # Two different local files sharing a basename must not overwrite each
    # other on Drive: give each a digest suffix.
    colliding = {name for name, digests in digests_by_name.items() if len(digests) > 1}
    uploaded: List[Dict[str, str]] = []
    for path, digest in eligible:
        if digest in known:
            existing = known[digest]
            ref = _attachment_ref(str(path))
            if not existing.get("local_ref"):
                existing = {**existing, "local_ref": ref}
                uploaded.append(existing)
                known[digest] = existing
            continue
        remote_name = path.name if path.name not in colliding else (
            f"{path.name[: -len(path.suffix)] if path.suffix else path.name}"
            f"_{digest[:8]}{path.suffix}"
        )
        args = ["mutate", "upload-attachment", card_id, str(path)]
        if remote_name != path.name:
            args.extend(["--name", remote_name])
        result = _drive_json(gdrive_bin, *args)
        if not isinstance(result, dict) or not result.get("id"):
            continue
        uploaded.append({
            "file_id": str(result.get("id") or ""),
            "name": str(result.get("name") or remote_name),
            "webViewLink": str(result.get("webViewLink") or ""),
            "sha256": digest,
            "local_ref": _attachment_ref(str(path)),
        })
        known[digest] = uploaded[-1]
    return uploaded


def _record_drive_attachments(card_id: str, uploaded: List[Dict[str, str]]) -> None:
    if not uploaded:
        return
    with STATE_LOCK:
        doc = workspace_store().read_projects_doc()
        target = next((p for p in (doc.get("projects") or []) if p.get("id") == card_id), None)
        if target is None:
            return
        merged = {
            str(item.get("sha256") or ""): dict(item)
            for item in (target.get("drive_attachments") or [])
            if isinstance(item, dict)
        }
        for item in uploaded:
            merged[item["sha256"]] = item
        target["drive_attachments"] = list(merged.values())
        doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
        workspace_store().write_project_state(doc)


def sync_card_attachments_to_drive_async(project: Dict[str, Any]) -> bool:
    """Upload a card's local attachments to 06_attachments/<card_id>/ on Drive."""
    if TEST_MODE or not DRIVE_ENABLED or not isinstance(project, dict) or not project.get("id") or project.get("local_card_only"):
        return False
    from onboarding import settings

    preferences = settings()
    if not preferences.get("drive_upload_attachments"):
        return False
    gdrive_bin = get_gdrive_bin()
    if not gdrive_bin:
        return False
    limit = float(preferences.get("drive_attachment_max_mb") or 0) * 1024 * 1024
    paths = _project_attachment_paths(project)
    if not paths:
        return False
    card_id = str(project["id"])

    def _worker() -> None:
        try:
            with DRIVE_SYNC_LOCK:
                uploaded = _upload_card_attachments(gdrive_bin, project, limit)
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            LOGGER.warning("卡片附件上传 Drive 失败: %s", str(exc)[:120])
            return
        if not uploaded:
            return
        try:
            _record_drive_attachments(card_id, uploaded)
        except (OSError, ValueError, KeyError) as exc:
            LOGGER.warning("卡片附件元数据写入失败: %s", str(exc)[:120])
            return
        sync_projects_to_drive_async()

    workbench_runtime.spawn("drive-card-sync", _worker)
    return True


def sync_projects_to_drive_async(debounce_sec: float = 2.5) -> None:
    global _DRIVE_SYNC_PENDING, _DRIVE_SYNC_GEN
    if not DRIVE_ENABLED or not get_gdrive_bin() or uses_google_oauth():
        return
    DRIVE_SYNC_STATUS.update({"state": "syncing", "last_message": "等待防抖同步至 Google Drive..."})
    with _DRIVE_DEBOUNCE_LOCK:
        _DRIVE_SYNC_GEN += 1
        if _DRIVE_SYNC_PENDING:
            return
        _DRIVE_SYNC_PENDING = True

    def _worker() -> None:
        global _DRIVE_SYNC_PENDING
        try:
            while True:
                workbench_runtime.clock().sleep(debounce_sec)
                with _DRIVE_DEBOUNCE_LOCK:
                    cur_gen = _DRIVE_SYNC_GEN
                with DRIVE_SYNC_LOCK:
                    gdrive_bin = get_gdrive_bin()
                    if not gdrive_bin:
                        DRIVE_SYNC_STATUS.update({
                            "state": "error",
                            "last_message": "未找到 gdrive CLI",
                        })
                        return

                    context, _ = drive_context(gdrive_bin)
                    json_key, md_key = (context, PROJECTS_REMOTE_NAME), (context, PROJECTS_MD_REMOTE_NAME)
                    local_key = (context, SCHEDULES_REMOTE_NAME)
                    snapshot = card_state_snapshot()
                    json_hash = _bytes_sha256(snapshot[PROJECTS_REMOTE_NAME])
                    md_hash = _bytes_sha256(snapshot[PROJECTS_MD_REMOTE_NAME])
                    local_hash = _bytes_sha256(snapshot[SCHEDULES_REMOTE_NAME]) if SCHEDULES_REMOTE_NAME in snapshot else ""
                    need_json = bool(json_hash and _LAST_UPLOADED_HASHES.get(json_key) != json_hash)
                    need_md = bool(md_hash and _LAST_UPLOADED_HASHES.get(md_key) != md_hash)
                    need_local = bool(local_hash and _LAST_UPLOADED_HASHES.get(local_key) != local_hash)

                    if not need_json and not need_md and not need_local:
                        DRIVE_SYNC_STATUS.update({
                            "state": "synced",
                            "last_sync_at": workbench_runtime.clock().now().strftime("%H:%M:%S"),
                            "last_message": "已原位同步至 Drive",
                        })
                        with CACHE_LOCK:
                            SYNC_ERRORS.pop("drive", None)
                    else:
                        DRIVE_SYNC_STATUS.update({"state": "syncing", "last_message": "正在同步到 Google Drive..."})
                        rc1, out1, err1 = (0, "", "")
                        rc2, out2, err2 = (0, "", "")
                        rc3, out3, err3 = (0, "", "")
                        if need_json:
                            rc1, out1, err1 = _upload_shareable_state(
                                gdrive_bin, PROJECTS_REMOTE_NAME
                            )
                            if rc1 == 0:
                                _LAST_UPLOADED_HASHES[json_key] = json_hash
                        if need_md:
                            rc2, out2, err2 = _upload_shareable_state(
                                gdrive_bin, PROJECTS_MD_REMOTE_NAME
                            )
                            if rc2 == 0:
                                _LAST_UPLOADED_HASHES[md_key] = md_hash
                        if need_local:
                            rc3, out3, err3 = _upload_state_content(
                                gdrive_bin, SCHEDULES_REMOTE_NAME, snapshot[SCHEDULES_REMOTE_NAME]
                            )
                            if rc3 == 0:
                                _LAST_UPLOADED_HASHES[local_key] = local_hash

                        if rc1 == 0 and rc2 == 0 and rc3 == 0:
                            DRIVE_SYNC_STATUS.update({
                                "state": "synced",
                                "last_sync_at": workbench_runtime.clock().now().strftime("%H:%M:%S"),
                                "last_message": "已原位同步至 Drive",
                            })
                            with CACHE_LOCK:
                                SYNC_ERRORS.pop("drive", None)
                        else:
                            err_parts = []
                            if rc1 != 0:
                                err_parts.append(f"JSON: {(err1 or out1).strip()[:90]}")
                            if rc2 != 0:
                                err_parts.append(f"MD: {(err2 or out2).strip()[:90]}")
                            if rc3 != 0:
                                err_parts.append(f"LOCAL: {(err3 or out3).strip()[:90]}")
                            msg = f"Drive 同步失败: {' | '.join(err_parts)}"
                            DRIVE_SYNC_STATUS.update({
                                "state": "error",
                                "last_message": msg,
                            })
                            LOGGER.error(msg)
                            with CACHE_LOCK:
                                SYNC_ERRORS["drive"] = msg
                    sync_card_attachments(gdrive_bin)
                with _DRIVE_DEBOUNCE_LOCK:
                    if _DRIVE_SYNC_GEN == cur_gen:
                        _DRIVE_SYNC_PENDING = False
                        break
        except Exception as exc:
            msg = f"Drive 同步失败: {str(exc)[:120]}"
            DRIVE_SYNC_STATUS.update({"state": "error", "last_message": msg})
            LOGGER.warning(msg)
            with CACHE_LOCK:
                SYNC_ERRORS["drive"] = msg
            with _DRIVE_DEBOUNCE_LOCK:
                _DRIVE_SYNC_PENDING = False

    workbench_runtime.spawn("drive-card-sync", _worker)
