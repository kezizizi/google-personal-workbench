"""Process environment, logging and local command execution."""
from __future__ import annotations

import hashlib
import logging
import os
import socket
import subprocess
import tempfile
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import List, Optional, Set, Tuple
import workbench_runtime

LOGGER = logging.getLogger("workbench")


def test_data_root(app_dir: Path) -> Path:
    """Give each checkout or portable install an isolated root outside its source tree."""
    install_key = hashlib.sha256(os.path.normcase(str(app_dir.resolve())).encode("utf-8")).hexdigest()[:16]
    return Path(tempfile.gettempdir()).resolve() / "personal-workbench-tests" / install_key


def setup_logging() -> None:
    from config import LOG_FILE

    if LOGGER.handlers:
        return
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOGGER.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    LOGGER.addHandler(fh)


def cleanup_stale_tmp_files(recovery_max_age_days: float = 7.0) -> int:
    """清理 atomic_write_json 残留的临时文件与过期恢复副本，返回删除数量。

    *.tmp 是写入中途的临时件，启动时一律清掉；
    *.recovery.json 是最终落盘失败时另存的内容，保留给人工核对，超过保留期才删。
    """
    from config import PROJECTS_JSON

    state_dir = PROJECTS_JSON.parent
    if not state_dir.exists():
        return 0
    removed = 0
    for tmp in state_dir.glob(".*.tmp"):
        try:
            tmp.unlink(missing_ok=True)
            removed += 1
        except OSError:
            pass
    cutoff = time.time() - recovery_max_age_days * 24 * 3600.0  # os-time: compared with file mtimes
    for recovery in state_dir.glob("*.recovery.json"):
        try:
            if recovery.is_file() and recovery.stat().st_mtime < cutoff:
                recovery.unlink()
                removed += 1
        except OSError:
            pass
    return removed


_PROXY_ENV_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
_PROXY_LOCK = threading.Lock()
_AUTO_PROXY_KEYS: Set[str] = set()
_PROXY_LAST_CHECK: float = 0.0
_USER_SET_PROXY: bool = False
_PROXY_INITIALIZED: bool = False


def _ensure_no_proxy() -> None:
    existing_no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    needed = ["localhost", "127.0.0.1", "::1"]
    parts = [p.strip() for p in existing_no_proxy.split(",") if p.strip()]
    for item in needed:
        if item not in parts:
            parts.append(item)
    merged_no_proxy = ",".join(parts)
    os.environ["NO_PROXY"] = merged_no_proxy
    os.environ["no_proxy"] = merged_no_proxy


def _detect_system_proxy() -> Optional[str]:
    proxy_url = ""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            ) as key:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
                if int(enabled) == 1 and isinstance(server, str) and server.strip():
                    proxy_url = server.strip()
        except Exception:
            pass

    if not proxy_url:
        try:
            with socket.create_connection(("127.0.0.1", 7897), timeout=0.15):
                proxy_url = "http://127.0.0.1:7897"
        except OSError:
            pass

    if proxy_url and "://" not in proxy_url:
        proxy_url = f"http://{proxy_url}"
    return proxy_url or None


def _current_external_proxy() -> str:
    for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "ALL_PROXY", "all_proxy"):
        if k not in _AUTO_PROXY_KEYS:
            val = (os.environ.get(k) or "").strip()
            if val:
                return val
    return ""


def _apply_proxy_locked() -> Optional[str]:
    global _USER_SET_PROXY, _PROXY_INITIALIZED
    _ensure_no_proxy()
    if not _PROXY_INITIALIZED:
        _USER_SET_PROXY = bool(_current_external_proxy())
        _PROXY_INITIALIZED = True

    if _USER_SET_PROXY:
        ext_proxy = _current_external_proxy()
        if ext_proxy:
            if "://" not in ext_proxy:
                ext_proxy = f"http://{ext_proxy}"
            for k in _PROXY_ENV_KEYS:
                if not os.environ.get(k):
                    os.environ[k] = ext_proxy
                    _AUTO_PROXY_KEYS.add(k)
            return ext_proxy
        return None

    proxy_url = _detect_system_proxy()
    if proxy_url:
        for k in _PROXY_ENV_KEYS:
            if not os.environ.get(k) or k in _AUTO_PROXY_KEYS:
                os.environ[k] = proxy_url
                _AUTO_PROXY_KEYS.add(k)
        return proxy_url

    if _AUTO_PROXY_KEYS:
        for k in list(_AUTO_PROXY_KEYS):
            os.environ.pop(k, None)
        _AUTO_PROXY_KEYS.clear()
    return None


def ensure_proxy_env() -> Optional[str]:
    global _PROXY_LAST_CHECK
    with _PROXY_LOCK:
        _PROXY_LAST_CHECK = workbench_runtime.clock().time()
        return _apply_proxy_locked()


def refresh_proxy_env_if_needed(force: bool = False) -> Optional[str]:
    from config import TEST_MODE

    global _PROXY_LAST_CHECK
    if TEST_MODE:
        return None
    with _PROXY_LOCK:
        if _USER_SET_PROXY:
            return _current_external_proxy() or None
        now = workbench_runtime.clock().time()
        if not force and (now - _PROXY_LAST_CHECK) < 15.0:
            return (os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or "").strip() or None
        _PROXY_LAST_CHECK = now
        return _apply_proxy_locked()


def run_cmd(cmd: List[str], timeout: int = 45, stdin_text: Optional[str] = None) -> Tuple[int, str, str]:
    from config import GTASKS_CLI, PYTHON_EXE, WECHAT_COLLECTOR, uses_google_oauth

    is_tasks = cmd[:2] == [PYTHON_EXE, str(GTASKS_CLI)]
    if cmd[0] in {"workbench-drive", "workbench-calendar"} or (is_tasks and uses_google_oauth()):
        from google_oauth import run_adapter
        return run_adapter(cmd)
    if is_tasks:
        return 1, "", "Google Tasks 未连接"
    if cmd[:2] == [PYTHON_EXE, str(WECHAT_COLLECTOR)]:
        from onboarding import collect_wechat
        hours = float(cmd[cmd.index("--hours") + 1]) if "--hours" in cmd else None
        result = collect_wechat(hours=hours, since_last="--since-last" in cmd,
                                no_advance="--no-advance" in cmd)
        return result.code, result.output, result.error
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    from collect_deadline import deadline
    if deadline.get() is not None:
        from process_tree import run_process_tree
        try:
            result = run_process_tree(cmd, timeout=timeout, env=env, stdin_text=stdin_text)
            return result.returncode, result.stdout, result.stderr
        except subprocess.TimeoutExpired:
            return 124, "", f"command timed out after {timeout}s"
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE if stdin_text is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    try:
        out, err = proc.communicate(input=stdin_text, timeout=timeout)
        return proc.returncode, out or "", err or ""
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                text=True,
            )
        else:
            proc.kill()
        try:
            out, _ = proc.communicate(timeout=5)
        except Exception:
            out = ""
        return 124, out or "", f"command timed out after {timeout}s"
