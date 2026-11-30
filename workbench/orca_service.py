"""
Orca 本地执行底座状态探测与直发派单（支持 Git 仓库与普通本地目录双模式）。
严格遵循本机文件零拷贝原则：普通目录使用 --kind folder 注册，不执行 git init 或拷贝。
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import (
    BASE_DIR,
    CACHE_LOCK,
    LOGGER,
    ORCA_AGENT_ID_MAP,
    ORCA_CACHE,
    ORCA_MODELS_JSON,
    ORCA_SUPPORTED_AGENTS,
    PROJECTS_JSON,
    TEST_MODE,
    get_orca_bin,
    run_cmd,
)
from dispatch_history import read_dispatch_history, record_dispatch_history
from storage import load_json


def _parse_orca_json(raw: str) -> Dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        return {}
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        return {}
    try:
        parsed = json.loads(text[start : end + 1])
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


DEFAULT_EFFORTS = ["minimal", "low", "medium", "high", "xhigh", "max"]
_MODELS_FILE_CACHE: Dict[str, Any] = {"mtime": 0.0, "doc": {}}
_MODELS_DISCOVERY: Dict[str, Dict[str, Any]] = {}


def _read_models_file() -> Dict[str, Any]:
    """按 mtime 热加载 orca_models.json，改文件即生效，无需重启。"""
    try:
        mtime = ORCA_MODELS_JSON.stat().st_mtime
    except OSError:
        return {}
    if _MODELS_FILE_CACHE["mtime"] != mtime:
        try:
            doc = json.loads(ORCA_MODELS_JSON.read_text(encoding="utf-8"))
            if not isinstance(doc, dict):
                doc = {}
        except Exception as exc:
            LOGGER.warning("orca_models.json 解析失败，沿用上一版目录: %s", exc)
            return _MODELS_FILE_CACHE.get("doc") or {}
        _MODELS_FILE_CACHE["mtime"] = mtime
        _MODELS_FILE_CACHE["doc"] = doc
    return _MODELS_FILE_CACHE.get("doc") or {}


def _normalize_models(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, str):
            mid, label, efforts = item.strip(), item.strip(), []
        elif isinstance(item, dict):
            mid = str(item.get("id") or "").strip()
            label = str(item.get("label") or mid).strip()
            eff = item.get("efforts")
            efforts = [str(x).strip() for x in eff if str(x).strip()] if isinstance(eff, list) else []
        else:
            continue
        if not mid or mid in seen:
            continue
        seen.add(mid)
        out.append({"id": mid, "label": label or mid, "efforts": efforts})
    return out


def _pick_effort_values(raw: Any) -> List[str]:
    """把 supported_reasoning_levels 这类结构统一成 [low, medium, ...]。"""
    out: List[str] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            val = item.get("effort") or item.get("id") or item.get("name")
        else:
            val = item
        text = str(val or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _discover_from_file(agent_id: str, spec: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """从 Agent 自己的模型缓存文件读取清单（如 Codex 的 ~/.codex/models_cache.json）。"""
    raw_path = spec.get("path")
    candidates = raw_path if isinstance(raw_path, list) else [raw_path]
    last_err = f"{agent_id} 模型文件未配置"
    doc = None
    for item in candidates:
        text = str(item or "").strip()
        if not text:
            continue
        path = Path(os.path.expandvars(text)).expanduser()
        if not path.exists():
            last_err = f"{agent_id} 模型文件不存在：{path}"
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            break
        except Exception as exc:
            last_err = f"{agent_id} 模型文件解析失败：{exc}"
    if doc is None:
        return [], last_err
    items: Any = doc
    if isinstance(doc, dict):
        list_key = str(spec.get("list_key") or "models")
        items = doc.get(list_key) or doc.get("models") or doc.get("result")
    id_key = str(spec.get("id_key") or "slug")
    label_key = str(spec.get("label_key") or "display_name")
    efforts_key = str(spec.get("efforts_key") or "supported_reasoning_levels")
    found: List[Dict[str, Any]] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        mid = str(item.get(id_key) or item.get("id") or item.get("slug") or "").strip()
        if not mid:
            continue
        found.append({
            "id": mid,
            "label": str(item.get(label_key) or item.get("label") or mid).strip(),
            "efforts": _pick_effort_values(item.get(efforts_key)),
        })
    return _normalize_models(found), None


def _discover_agent_models(agent_id: str, spec: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """按 spec.type 自动发现模型：file_json 读本地缓存，command 调用 Agent 命令。"""
    if not isinstance(spec, dict):
        return [], None
    kind = str(spec.get("type") or "command").lower()
    if kind == "file_json":
        return _discover_from_file(agent_id, spec)
    cmd = spec.get("command")
    if not isinstance(cmd, list) or not cmd:
        return [], None
    names = [str(x) for x in cmd]
    names[0] = shutil.which(names[0]) or names[0]
    fmt = str(spec.get("format") or "tsv").lower()
    timeout = int(spec.get("timeout") or 30)
    rc, out, err = run_cmd(names, timeout=timeout)
    if rc != 0 and not (out or "").strip():
        return [], f"{agent_id} 模型自动发现失败：{((err or f'exit {rc}')).strip()[:160]}"
    found: List[Dict[str, Any]] = []
    if fmt == "json":
        try:
            data = json.loads(out)
        except Exception:
            data = []
        if isinstance(data, dict):
            data = data.get("models") or data.get("result") or []
        found = _normalize_models(data)
    else:
        for line in (out or "").splitlines():
            row = line.strip()
            if not row or "\t" not in row:
                continue
            mid, _, label = row.partition("\t")
            found.append({"id": mid.strip(), "label": label.strip() or mid.strip(), "efforts": []})
    return _normalize_models(found), None


def get_orca_model_catalog(force: bool = False, allow_discovery: bool = True) -> Dict[str, Any]:
    """返回各 Orca Agent 的模型与思考强度目录；文件优先，自动发现兜底。"""
    doc = _read_models_file()
    raw_efforts = doc.get("efforts") if isinstance(doc.get("efforts"), list) else DEFAULT_EFFORTS
    global_efforts = [str(x).strip() for x in raw_efforts if str(x).strip()] or list(DEFAULT_EFFORTS)
    agents_cfg = doc.get("agents") if isinstance(doc.get("agents"), dict) else {}
    warnings: List[str] = []
    out_agents: Dict[str, Any] = {}
    now = time.time()

    for name in ORCA_SUPPORTED_AGENTS:
        key = ORCA_AGENT_ID_MAP.get(name, name.lower())
        cfg = agents_cfg.get(key) if isinstance(agents_cfg.get(key), dict) else {}
        file_models = _normalize_models(cfg.get("models"))
        discovered: List[Dict[str, Any]] = []
        spec = cfg.get("discover") if isinstance(cfg.get("discover"), dict) else None
        preview_discovery = os.environ.get("WORKBENCH_ALLOW_MODEL_DISCOVERY", "").strip() == "1"
        if allow_discovery and (preview_discovery or not TEST_MODE) and spec:
            ttl = max(60, int(spec.get("ttl_seconds") or 21600))
            cache = _MODELS_DISCOVERY.get(key)
            if force or not cache or (now - float(cache.get("at") or 0.0)) > ttl:
                models, err = _discover_agent_models(key, spec)
                cache = {"at": now, "models": models}
                _MODELS_DISCOVERY[key] = cache
                if err:
                    warnings.append(err)
            discovered = list((cache or {}).get("models") or [])
        merged = _normalize_models([*discovered, *file_models])
        configured_mode = str(cfg.get("effort_mode") or "").strip().lower()
        if configured_mode in {"model", "separate"}:
            effort_mode = configured_mode
        else:
            # 自动判断：模型自带强度（如 agy 的 gemini-4-argon-medium）就不该再给第二个下拉
            has_efforts = any(m.get("efforts") for m in merged)
            effort_mode = "separate" if (has_efforts or not merged) else "model"
        out_agents[key] = {
            "label": str(cfg.get("label") or name),
            "models": merged,
            "effort_mode": effort_mode,
            "default_model": str(cfg.get("default_model") or ""),
            "default_effort": str(cfg.get("default_effort") or ""),
        }

    return {
        "ok": True,
        "updated_at": str(doc.get("updated_at") or ""),
        "path": str(ORCA_MODELS_JSON),
        "efforts": global_efforts,
        "agents": out_agents,
        "warnings": warnings,
    }


def detect_workspace_mode(workspace_dir: str) -> str:
    """只读检测目录是否为 Git 仓库；绝不创建 .git 或修改目录。"""
    p = Path(workspace_dir).resolve()
    for cur in [p, *p.parents]:
        if (cur / ".git").exists():
            return "git"
    return "directory"


def _norm_path(path_str: str) -> str:
    return os.path.normcase(os.path.normpath(str(Path(path_str).resolve())))


_ORCA_VERSION_CACHE: Dict[str, str] = {}


def get_cached_orca_status() -> Dict[str, Any]:
    with CACHE_LOCK:
        cached = ORCA_CACHE.get("status")
        if isinstance(cached, dict) and cached:
            return dict(cached)
    orca_bin = get_orca_bin()
    if not orca_bin:
        return {
            "installed": False,
            "bin_path": "",
            "version": "",
            "runtime_running": False,
            "runtime_state": "not_installed",
            "supported_agents": list(ORCA_SUPPORTED_AGENTS),
            "installed_cli_agents": [],
            "warning": "未检测到 Orca CLI，请先安装 StablyAI.Orca。",
        }
    return {
        "installed": True,
        "bin_path": orca_bin,
        "version": _ORCA_VERSION_CACHE.get(orca_bin, ""),
        "runtime_running": False,
        "runtime_state": "unknown",
        "supported_agents": list(ORCA_SUPPORTED_AGENTS),
        "installed_cli_agents": [],
        "warning": None,
    }


def get_orca_status(force: bool = False) -> Dict[str, Any]:
    if TEST_MODE:
        return get_cached_orca_status()
    now = time.time()
    with CACHE_LOCK:
        cached = ORCA_CACHE.get("status")
        if not force and cached and (now - float(ORCA_CACHE.get("fetched_at") or 0.0)) < 180.0:
            return dict(cached)

    orca_bin = get_orca_bin()
    if not orca_bin:
        res = {
            "installed": False,
            "bin_path": "",
            "version": "",
            "runtime_running": False,
            "runtime_state": "not_installed",
            "supported_agents": list(ORCA_SUPPORTED_AGENTS),
            "installed_cli_agents": [],
            "warning": "未检测到 Orca CLI，请先安装 StablyAI.Orca。",
        }
        with CACHE_LOCK:
            ORCA_CACHE["fetched_at"] = time.time()
            ORCA_CACHE["status"] = res
        return dict(res)

    version = _ORCA_VERSION_CACHE.get(orca_bin, "")
    if not version:
        rc_v, out_v, _ = run_cmd([orca_bin, "--version"], timeout=8)
        version = out_v.strip().splitlines()[0] if rc_v == 0 and out_v.strip() else ""
        if version:
            _ORCA_VERSION_CACHE[orca_bin] = version

    rc_s, out_s, _ = run_cmd([orca_bin, "status", "--json"], timeout=8)
    st_json = _parse_orca_json(out_s)
    st_result = st_json.get("result") if isinstance(st_json.get("result"), dict) else {}
    runtime_info = st_result.get("runtime") if isinstance(st_result.get("runtime"), dict) else {}
    app_info = st_result.get("app") if isinstance(st_result.get("app"), dict) else {}
    runtime_running = bool(runtime_info.get("reachable")) or bool(app_info.get("running"))
    runtime_state = str(runtime_info.get("state") or ("ready" if runtime_running else "not_running"))

    installed_cli_agents: List[str] = []
    if runtime_running:
        rc_a, out_a, _ = run_cmd([orca_bin, "agent", "installed", "--json"], timeout=8)
        a_json = _parse_orca_json(out_a)
        if rc_a == 0 and a_json.get("ok"):
            for item in (a_json.get("result") or {}).get("agents") or []:
                if isinstance(item, dict) and item.get("id"):
                    installed_cli_agents.append(str(item["id"]))

    warning = None
    if rc_s != 0 or not runtime_running:
        warning = "Orca 已安装但桌面运行时暂未唤醒；点击「发送到 Orca」时将自动尝试启动 Orca。"

    res = {
        "installed": True,
        "bin_path": orca_bin,
        "version": version,
        "runtime_running": runtime_running,
        "runtime_state": runtime_state,
        "supported_agents": list(ORCA_SUPPORTED_AGENTS),
        "installed_cli_agents": installed_cli_agents,
        "warning": warning,
    }
    with CACHE_LOCK:
        ORCA_CACHE["fetched_at"] = time.time()
        ORCA_CACHE["status"] = res
    return dict(res)


def _ensure_orca_runtime(orca_bin: str) -> Optional[str]:
    """确认 Orca 运行时可达；未启动时自动调用 `orca open --json`（最多等待 35s）。"""
    for attempt in range(2):
        rc_s, out_s, _ = run_cmd([orca_bin, "status", "--json"], timeout=10)
        st = _parse_orca_json(out_s)
        res = st.get("result") if isinstance(st.get("result"), dict) else {}
        rt = res.get("runtime") if isinstance(res.get("runtime"), dict) else {}
        if rc_s == 0 and st.get("ok") and rt.get("reachable"):
            return None
        if attempt == 0:
            rc_o, out_o, err_o = run_cmd([orca_bin, "open", "--json"], timeout=35)
            open_obj = _parse_orca_json(out_o)
            if rc_o != 0 and not open_obj.get("ok"):
                LOGGER.info("orca open returned rc=%s: %s", rc_o, (err_o or out_o)[:200])
            # 额外轮询等待图谱就绪
            for _ in range(10):
                rc_p, out_p, _ = run_cmd([orca_bin, "status", "--json"], timeout=8)
                st_p = _parse_orca_json(out_p)
                rt_p = ((st_p.get("result") or {}).get("runtime") or {}) if isinstance(st_p.get("result"), dict) else {}
                if rc_p == 0 and st_p.get("ok") and rt_p.get("reachable"):
                    return None
                time.sleep(1.0)

    return "Orca 运行时暂未就绪，请先手动双击打开桌面端 Orca 一次完成初始化后再试。"


def _find_matching_worktree(orca_bin: str, norm_ws: str) -> Optional[Dict[str, Any]]:
    rc, out, _ = run_cmd([orca_bin, "worktree", "list", "--json"], timeout=15)
    parsed = _parse_orca_json(out)
    if rc != 0 or not parsed.get("ok"):
        return None
    for wt in (parsed.get("result") or {}).get("worktrees") or []:
        if not isinstance(wt, dict) or not wt.get("path"):
            continue
        try:
            if _norm_path(str(wt["path"])) == norm_ws:
                return wt
        except Exception:
            continue
    return None


def _ensure_workspace_registered(orca_bin: str, ws_dir: str, ws_mode: str) -> Tuple[Optional[str], Optional[str]]:
    """确保工作区已在 Orca 中注册，返回 (worktree_selector, error_msg)。"""
    norm_ws = _norm_path(ws_dir)
    existing = _find_matching_worktree(orca_bin, norm_ws)
    if existing and existing.get("id"):
        return f"id:{existing['id']}", None

    kind_flag = "git" if ws_mode == "git" else "folder"
    rc_add, out_add, err_add = run_cmd(
        [orca_bin, "repo", "add", "--path", ws_dir, "--kind", kind_flag, "--json"],
        timeout=20,
    )
    add_json = _parse_orca_json(out_add)
    if rc_add == 0 and add_json.get("ok"):
        wt_after = _find_matching_worktree(orca_bin, norm_ws)
        if wt_after and wt_after.get("id"):
            return f"id:{wt_after['id']}", None
        return f"path:{ws_dir}", None

    # 若失败但实际上已作为路径存在，再查一次
    wt_retry = _find_matching_worktree(orca_bin, norm_ws)
    if wt_retry and wt_retry.get("id"):
        return f"id:{wt_retry['id']}", None

    err_msg = (
        ((add_json.get("error") or {}).get("message") if isinstance(add_json.get("error"), dict) else None)
        or err_add
        or out_add
        or f"exit code {rc_add}"
    )
    return None, f"Orca 注册工作区失败：{str(err_msg).strip()[:200]}"


def resolve_orca_target_agent(lead_agent: str, requested_agents: List[str]) -> Tuple[str, Optional[str]]:
    """确定 Orca 直发目标：主导 Agent 优先；其次按已选受支持 Agent 顺序；最后回退到首个受支持 Agent。

    返回 (target_agent, error)。主导 Agent 明确指定但不受 Orca 托管时直接报错，避免静默改拉其他 Agent。
    """
    lead = (lead_agent or "").strip()
    requested = [str(a).strip() for a in (requested_agents or []) if str(a).strip()]
    matched = [a for a in requested if a in ORCA_SUPPORTED_AGENTS]
    supported_txt = "、".join(ORCA_SUPPORTED_AGENTS)
    if lead:
        if lead in ORCA_SUPPORTED_AGENTS:
            return lead, None
        return "", (
            f"主导 Agent「{lead}」暂不由 Orca 通道托管；Orca 通道当前支持：{supported_txt}。"
            "请在「主导 Agent」中改选受支持 Agent，或改用 本机聊天框通道。"
        )
    if matched:
        return matched[0], None
    if requested:
        return "", (
            f"当前选定 Agent（{'、'.join(requested)}）暂不由 Orca 通道托管；"
            f"Orca 通道当前支持：{supported_txt}。请选择受支持的 Agent，或切回 本机聊天框。"
        )
    return ORCA_SUPPORTED_AGENTS[0], None


def build_orca_launch_cmd(
    orca_bin: str,
    orca_agent_id: str,
    wt_selector: str,
    prompt: str,
    model: str = "",
    effort: str = "",
) -> List[str]:
    """拼装 orca agent launch 命令；仅在有模型时才追加 --effort（Orca 的约束）。"""
    cmd = [orca_bin, "agent", "launch", "--agent", orca_agent_id, "--worktree", wt_selector]
    if orca_agent_id == "antigravity":
        cmd += ["--surface", "chat"]
    model = (model or "").strip()
    effort = (effort or "").strip()
    if model:
        cmd += ["--model", model]
    if model and effort:
        cmd += ["--effort", effort]
    cmd += ["--prompt", prompt, "--focus", "--json"]
    return cmd


def _launch_dsh(
    orca_bin: str, selector: str, prompt: str, model: str, provider: str,
) -> Tuple[int, Dict[str, Any], str]:
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", prefix="workbench-dsh-", suffix=".json", delete=False,
    ) as request:
        json.dump({"model": model, "provider": provider, "prompt": prompt}, request)
    argv = [sys.executable, str(Path(__file__).with_name("dsh_dispatch.py")), request.name]
    cmd = [orca_bin, "terminal", "create", "--worktree", selector, "--title", "DeepSeek", "--focus", "--json"]
    if os.name == "nt":
        cmd += ["--shell", "powershell.exe"]
        command = "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in argv)
    else:
        command = shlex.join(argv)
    rc, out, err = run_cmd([*cmd, "--command", command], timeout=40)
    parsed = _parse_orca_json(out)
    terminal = (parsed.get("result") or {}).get("terminal") or {}
    if parsed.get("ok") and terminal.get("handle"):
        parsed["result"]["outcome"] = {"kind": "terminal", "handle": terminal["handle"]}
        parsed["result"]["prompt"] = {"delivery": "submit", "outcome": "queued-for-startup"}
    elif parsed.get("error"):
        Path(request.name).unlink(missing_ok=True)
    elif parsed.get("ok"):
        return 1, {}, "Orca did not return a terminal handle."
    return rc, parsed, err or out


def send_orca_dispatch(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    if TEST_MODE:
        return 403, {"error": "隔离测试实例禁用 Orca 派单"}
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        return 400, {"error": "prompt is required"}
    if len(prompt) > 25000:
        return 400, {"error": "提示词最多 25,000 字符，请精简后重新派单。"}

    orca_bin = get_orca_bin()
    if not orca_bin:
        return 500, {"error": "未找到 Orca CLI，请确认 StablyAI.Orca 已安装。"}

    pid = (body.get("project_id") or "").strip()
    proj_meta: Dict[str, Any] = {}
    if pid:
        try:
            doc = load_json(PROJECTS_JSON)
            proj_meta = next((p for p in doc.get("projects", []) if p.get("id") == pid), {}) or {}
        except Exception:
            proj_meta = {}

    raw_ws = (body.get("workspace_dir") or proj_meta.get("workspace_dir") or "").strip()
    if not raw_ws:
        raw_ws = str(BASE_DIR)

    ws_path = Path(raw_ws)
    if not ws_path.exists() or not ws_path.is_dir():
        return 400, {"error": f"工作区目录不存在或不可访问：{raw_ws}"}
    ws_dir = str(ws_path.resolve())
    ws_mode = detect_workspace_mode(ws_dir)

    requested_agents = [str(a).strip() for a in (body.get("agents") or []) if str(a).strip()]
    target_agent, target_err = resolve_orca_target_agent(body.get("lead_agent") or "", requested_agents)
    if target_err or not target_agent:
        return 400, {"error": target_err or "无法确定 Orca 直发目标 Agent"}
    orca_agent_id = ORCA_AGENT_ID_MAP[target_agent]

    model = str(body.get("model") or "").strip()
    effort = str(body.get("effort") or "").strip()
    if effort and not model:
        return 400, {"error": "请选择模型，或清空思考强度。"}
    if len(model) > 160 or len(effort) > 40:
        return 400, {"error": "模型或思考强度参数过长。"}

    provider = ""
    if orca_agent_id == "dsh":
        if effort:
            return 400, {"error": "DeepSeek Harness uses the reasoning settings from its profile."}
        if model:
            dsh_catalog = _read_models_file().get("agents", {}).get("dsh", {})
            provider = str((dsh_catalog.get("model_providers") or {}).get(model) or "")
            if not provider:
                return 400, {"error": f"No DeepSeek Harness provider configured for model {model}."}

    rt_err = _ensure_orca_runtime(orca_bin)
    if rt_err:
        return 503, {"error": rt_err}

    wt_selector, reg_err = _ensure_workspace_registered(orca_bin, ws_dir, ws_mode)
    if reg_err or not wt_selector:
        return 500, {"error": reg_err or "无法定位 Orca 工作区"}

    if orca_agent_id == "dsh":
        rc, parsed, err = _launch_dsh(orca_bin, wt_selector, prompt, model, provider)
        out = ""
    else:
        launch_cmd = build_orca_launch_cmd(orca_bin, orca_agent_id, wt_selector, prompt, model=model, effort=effort)
        if os.name == "nt":
            command_units = len(subprocess.list2cmdline(launch_cmd).encode("utf-16-le")) // 2
            if command_units >= 32767:
                return 400, {"error": "Orca 命令超过 Windows 命令行长度上限，请缩短提示词。"}
        rc, out, err = run_cmd(launch_cmd, timeout=40)
        parsed = _parse_orca_json(out)

    if rc == 0 and parsed.get("ok"):
        result = parsed.get("result") if isinstance(parsed.get("result"), dict) else {}
        outcome = result.get("outcome") if isinstance(result.get("outcome"), dict) else {}
        session_handle = str(
            outcome.get("handle")
            or result.get("agentTerminalHandle")
            or result.get("sessionId")
            or ""
        )
        outcome_kind = str(outcome.get("kind") or "session")
        rec = record_dispatch_history(
            {
                "project_id": pid,
                "project_name": body.get("project_name") or proj_meta.get("name", ""),
                "category": body.get("category") or proj_meta.get("category", ""),
                "channel": "orca",
                "group_id": session_handle,
                "orca_outcome_kind": outcome_kind,
                "orca_session_id": result.get("orcaSessionId") or outcome.get("orcaSessionId") or "",
                "orca_prompt_outcome": (result.get("prompt") or {}).get("outcome", ""),
                "group_name": f"Orca · {'Git' if ws_mode == 'git' else '普通目录'}",
                "agents": [target_agent],
                "lead_agent": target_agent,
                "orca_model": model,
                "orca_effort": effort,
                "workspace_dir": ws_dir,
                "selected_skills": body.get("selected_skills") or [],
                "attachments": body.get("attachments") or proj_meta.get("attachments", []),
                "selected_node_ids": body.get("selected_node_ids") or [],
                "selected_node_texts": body.get("selected_node_texts") or [],
                "generated_prompt": body.get("generated_prompt") or "",
                "final_prompt": prompt,
                "source": "orca_send",
            }
        )
        with CACHE_LOCK:
            ORCA_CACHE["fetched_at"] = 0.0
        return 200, {
            "ok": True,
            "dispatch_id": rec["id"],
            "agent": target_agent,
            "orca_agent_id": orca_agent_id,
            "model": model,
            "effort": effort if model else "",
            "workspace_mode": ws_mode,
            "workspace_dir": ws_dir,
            "session_handle": session_handle,
            "outcome_kind": outcome_kind,
            "prompt_delivery": result.get("prompt"),
            "launch_receipt": result.get("receipt"),
        }

    err_detail = (
        ((parsed.get("error") or {}).get("message") if isinstance(parsed.get("error"), dict) else None)
        or err
        or out
        or f"exit code {rc}"
    )
    return 500, {"error": f"Orca 拉起 {target_agent} 失败：{str(err_detail).strip()[:280]}"}


def read_orca_dispatch(project_id: str, dispatch_id: str) -> Tuple[int, Dict[str, Any]]:
    rec = next(
        (row for row in read_dispatch_history(project_id=project_id)
         if row.get("id") == dispatch_id and row.get("channel") == "orca"),
        None,
    )
    if not rec or not rec.get("group_id"):
        return 404, {"error": "找不到该卡片对应的 Orca 会话记录。"}
    orca_bin = get_orca_bin()
    if not orca_bin:
        return 503, {"error": "未找到 Orca CLI。"}

    handle = rec["group_id"]
    kind = rec.get("orca_outcome_kind") or ("terminal" if handle.startswith("term_") else "structured")
    rc, out, _ = run_cmd([orca_bin, "agent", "list", "--json"], timeout=12)
    listed = _parse_orca_json(out)
    session_id = (rec.get("orca_session_id") or handle.removeprefix("structured-agent-session-")).removeprefix("orca_session_id:")
    agent = next(
        (item for item in (listed.get("result") or {}).get("agents", [])
         if item.get("orcaSessionId") == session_id or item.get("paneKey") == handle),
        {},
    )
    data = {
        "ok": True, "kind": kind, "state": agent.get("state") or "unknown",
        "prompt_outcome": rec.get("orca_prompt_outcome", ""),
        "output": agent.get("lastAssistantMessage") or "",
        "warning": "读取 Orca 会话列表失败。" if rc or not listed.get("ok") else "",
    }
    if kind == "terminal":
        rc, out, _ = run_cmd(
            [orca_bin, "terminal", "read", "--terminal", handle, "--screen", "--limit", "35", "--json"],
            timeout=12,
        )
        parsed = _parse_orca_json(out)
        terminal = (parsed.get("result") or {}).get("terminal") or {}
        if rc or not parsed.get("ok"):
            data["warning"] = (parsed.get("error") or {}).get("message") or "读取终端失败。"
        else:
            data["terminal_status"] = terminal.get("status") or "unknown"
            tail = terminal.get("tail") or []
            data["output"] = "\n".join(tail) if isinstance(tail, list) else str(tail)
    return 200, data
