"""
个人工作台全局配置、路径常量、锁、日志与外部 CLI 解析。
严格不读取 02_inbox/wechat/zhaoqing/ 目录。
"""

from __future__ import annotations

import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


WORKBENCH_DIR = Path(__file__).resolve().parent
BASE_DIR = WORKBENCH_DIR.parent
STATIC_DIR = WORKBENCH_DIR / "static"
DEFAULT_PORT = 18765
TEST_PORT_RANGE_START = DEFAULT_PORT + 1
TEST_PORT_RANGE_END = DEFAULT_PORT + 200
WORKBENCH_MODE = os.environ.get("WORKBENCH_MODE", "production")
TEST_MODE = WORKBENCH_MODE == "test"


def _is_port_free(port: int, host: str = "127.0.0.1") -> bool:
    """Return True when nothing on this machine holds the port.

    Mirrors the server socket: on Windows SO_EXCLUSIVEADDRUSE is set, so a busy
    port cannot be bound silently and a stale probe never looks free.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if sys.platform == "win32":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return True


def _resolve_port() -> Tuple[int, str]:
    """Pick the listening port before any path constant depends on it.

    - WORKBENCH_PORT set: honoured as-is (production or test).
    - unset + production: DEFAULT_PORT, the single canonical port.
    - unset + test: first free port above DEFAULT_PORT, so parallel test
      instances never collide and never touch production.
    """
    requested = os.environ.get("WORKBENCH_PORT", "").strip()
    if requested:
        return int(requested), "env"
    if not TEST_MODE:
        return DEFAULT_PORT, "default"
    for candidate in range(TEST_PORT_RANGE_START, TEST_PORT_RANGE_END + 1):
        if _is_port_free(candidate):
            return candidate, "auto"
    raise SystemExit(
        f"No free test port in {TEST_PORT_RANGE_START}-{TEST_PORT_RANGE_END}. "
        "Stop an idle test instance or set WORKBENCH_PORT explicitly."
    )


PORT, PORT_SOURCE = _resolve_port()
DATA_DIR = BASE_DIR / ".workbench-test" / str(PORT) if TEST_MODE else BASE_DIR

PROJECTS_JSON = DATA_DIR / "01_state" / "ACTIVE_PROJECTS.json"
PROJECTS_MD = DATA_DIR / "01_state" / "ACTIVE_PROJECTS.md"
LOG_FILE = DATA_DIR / "01_state" / "workbench.log"
REMOTE_CACHE_JSON = DATA_DIR / "01_state" / ".remote_cache.json"
USER_PROFILE_MD = DATA_DIR / "00_profile" / "USER_PROFILE.md"
AGENT_ROUTING_MD = DATA_DIR / "00_profile" / "AGENT_ROUTING.md"
BRIEFS_DIR = DATA_DIR / "03_daily_briefs"
WECHAT_DIR = DATA_DIR / "02_inbox" / "wechat"
MANUAL_UPLOADS_DIR = DATA_DIR / "02_inbox" / "manual_uploads"
HANDOFF_DIR = DATA_DIR / "04_handoff"
DISPATCH_LOGS_DIR = DATA_DIR / "05_dispatch_logs"

SCRIPTS_DIR = BASE_DIR / "scripts"
GTASKS_CLI = SCRIPTS_DIR / "gtasks_cli.py"
WECHAT_COLLECTOR = SCRIPTS_DIR / "wechat_collector.py"
PYTHON_EXE = "C:/Users/gzk16/.workbuddy/binaries/python/envs/wechat/Scripts/python.exe"
SKILLS_DIR = Path.home() / ".gemini" / "config" / "skills"
# Orca 直发模型/思考强度目录：纯 JSON，页面「刷新模型目录」即时热加载，新增模型无需改代码。
ORCA_MODELS_JSON = WORKBENCH_DIR / "orca_models.json"

DRIVE_IDS = {
    "workbench_root": "1mHySCWQQks7zSQCG1NIcP9g0t3Pi11wl",
    "ACTIVE_PROJECTS.md": "1MF3TUkJz8cjCPFdfWEY8QRBPCr6birpz",
    "ACTIVE_PROJECTS.json": "1Zo9TCkGTQIR7Bzr4Ei5KpMGmhCjhgv-y",
    "handoff_folder": "1-myY95HYz-TOkHk2l3g3oiJWR65aV3yi",
}

CALENDARS = [
    {"name": "党支部工作", "id": "bcd1d28d6cd08e6b4de24b6f4e6b435be8d032647e27123d73214de0d7806782@group.calendar.google.com", "color": "#DC2626"},
    {"name": "科研工作", "id": "e713e968b2eb27bc37f9e3d36f69805b7428868e527b8ba5643b8353e9c108b7@group.calendar.google.com", "color": "#16A34A"},
    {"name": "学习备忘", "id": "6b57cc0a48065089b48aa4c567b5c80d8ab8df30d5ee6b446da86e66f48ae05a@group.calendar.google.com", "color": "#92400E"},
    {"name": "兼职辅导员工作", "id": "a88ab2b9b773233805e8890ca7f707cfc0f02c466f589d47ba8e42b57f79bb97@group.calendar.google.com", "color": "#2563EB"},
    {"name": "新生辅导员工作", "id": "6e128d65c9d8576bc2c390c05c3900a105a94acb3f972b7c2d422b3f1265e4c1@group.calendar.google.com", "color": "#9333EA"},
    {"name": "实习工作", "id": "e708489ed4851bce33035fc8b58a2db2abcfe1cad4b546cf9a9966346a408cb2@group.calendar.google.com", "color": "#C026D3"},
    {"name": "个人安排", "id": "e96cdb160ec1ade7f5db8f635c2c89710e4589c387aefd49a82231b43f6cff82@group.calendar.google.com", "color": "#65A30D"},
    {"name": "主日历", "id": "gaozikai0506@gmail.com", "color": "#0284C7"},
]

LIST_COLORS = {
    "党支部工作": "#DC2626",
    "科研工作": "#16A34A",
    "学习备忘": "#92400E",
    "兼职辅导员工作": "#2563EB",
    "新生辅导员工作": "#9333EA",
    "实习工作": "#C026D3",
    "个人安排": "#65A30D",
    "我的任务": "#475569",
}

DEFAULT_CATEGORIES = [
    {"id": "party_affairs", "name": "党务", "color": "#DC2626"},
    {"id": "academic", "name": "学业/科研", "color": "#16A34A"},
    {"id": "student_work", "name": "兼辅/团学", "color": "#2563EB"},
    {"id": "career", "name": "求职实习", "color": "#C026D3"},
    {"id": "workbench", "name": "工作台", "color": "#1F5EFF"},
    {"id": "life", "name": "个人生活", "color": "#65A30D"},
]

SOURCE_CATEGORY_MAP = {
    "党支部工作": "party_affairs",
    "科研工作": "academic",
    "学习备忘": "academic",
    "兼职辅导员工作": "student_work",
    "新生辅导员工作": "student_work",
    "实习工作": "career",
    "个人安排": "life",
}

PACHAT_GROUPS = [
    {"id": "27M_2z8U016qVOlf", "name": "谷歌个人工作台搭建"},
    {"id": "VYZenFXItu4D5Hzj", "name": "日常事务处理群"},
]

ALLOWED_AGENTS = ["Antigravity", "Codex", "ChatGPT", "Muse", "WorkBuddy", "DeepSeek"]
LOCAL_AGENTS = {"Antigravity", "Codex", "WorkBuddy", "DeepSeek"}
WEB_AGENTS = {"ChatGPT", "Muse"}
ORCA_SUPPORTED_AGENTS = ["Codex", "Antigravity", "DeepSeek"]
ORCA_AGENT_ID_MAP = {
    "Codex": "codex",
    "Antigravity": "antigravity",
    "DeepSeek": "dsh",
}

AGENT_CAPABILITY_BRIEF = {
    "Antigravity": "本机工程与集成中枢：可读写本机文件、执行脚本/Skill、`todocx`/`pptx` 自动化、汇总验收并调用 `workbench-ops` 写回 Drive 与日历。",
    "Codex": "本机代码工程与终端自动化执行（通过 Orca 本地直发驱动）：可直接读写工作区原路径文件、支持 Git 仓库与原生普通目录双模式，并在 Orca 桌面/手机端实时查看进度与审批。",
    "WorkBuddy": "本机只读取证与规则化文档/表格执行：可直接读取本机绝对路径文件、调用党务/学工/公益既有 Skill，做长文/台账核对与表格产出。",
    "DeepSeek": "本机 Pachat 值守中转与轻量文本/脚本辅助：可直接读取本机绝对路径文件，做快速整理或中转。",
    "ChatGPT": "网页端终审与深度研究（无法读取本机文件与 Pachat 附件）：负责文稿润色、防 AI 味与防御性表述终审、逐页演讲稿打磨、制定验收标准；若需编辑原文件由 Boss 在网页端手动上传。",
    "Muse": "云端跨源信息汇总与个人生活侧跟进（无法读取本机文件与 Pachat 附件）：负责清单核对、待拍板事项梳理与生活侧推进。",
}

# 通道专属 Skill 路由：Orca 本地直发不出现 Pachat 相关内容，改推 Orca 编排 Skills；
# Pachat 群聊通道反向排除只对 Orca 有意义的 Skill。键与派单通道（channel）取值一致。
CHANNEL_BLOCKED_SKILLS: Dict[str, set] = {
    "orca": {"pachat"},
    "pachat": {"orchestration", "orca-cli", "orca-computer-use"},
    "direct_chat": set(),
    "web": set(),
}
CHANNEL_PREFERRED_SKILLS: Dict[str, List[str]] = {
    "orca": ["orchestration", "orca-cli", "orca-computer-use"],
    "pachat": ["pachat", "workbench-ops"],
    "direct_chat": [],
    "web": [],
}


def channel_blocked_skills(channel: str) -> set:
    return set(CHANNEL_BLOCKED_SKILLS.get((channel or "").strip(), set()))


def channel_preferred_skill_names(channel: str) -> List[str]:
    return list(CHANNEL_PREFERRED_SKILLS.get((channel or "").strip(), []))

STATE_LOCK = threading.Lock()
CACHE_LOCK = threading.Lock()
DRIVE_SYNC_LOCK = threading.Lock()
SOURCE_SYNC_LOCK = threading.Lock()
GOOGLE_CACHE: Dict[str, Any] = {
    "fetched_at": 0.0,
    "calendar_events": [],
    "tasks_data": {"counts": {}, "items": []},
    "warnings": [],
}
DRIVE_SYNC_STATUS: Dict[str, Any] = {
    "state": "idle",
    "last_sync_at": None,
    "last_message": "就绪",
}
SOURCE_SYNC_STATUS: Dict[str, Any] = {
    "pending": 0,
    "state": "idle",
    "last_sync_at": None,
    "last_message": "就绪",
    "last_error": None,
}
REMOTE_REFRESH_STATE: Dict[str, Any] = {
    "refreshing": False,
    "revision": 0,
    "last_refresh_at": 0.0,
    "last_error": None,
}
PACHAT_CACHE: Dict[str, Any] = {
    "fetched_at": 0.0,
    "groups": list(PACHAT_GROUPS),
    "warning": None,
}
ORCA_CACHE: Dict[str, Any] = {
    "fetched_at": 0.0,
    "status": None,
}
SYNC_ERRORS: Dict[str, str] = {}

LOGGER = logging.getLogger("workbench")


def setup_logging() -> None:
    if LOGGER.handlers:
        return
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOGGER.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    LOGGER.addHandler(fh)


def cleanup_stale_tmp_files() -> None:
    state_dir = PROJECTS_JSON.parent
    if not state_dir.exists():
        return
    for tmp in state_dir.glob(".*.tmp"):
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def resolve_bin(name: str, extra_paths: List[Path]) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    for p in extra_paths:
        if p.exists():
            return str(p)
    return None


def get_gdrive_bin() -> Optional[str]:
    direct_exes = sorted(
        (Path.home() / ".gemini" / "antigravity" / "plugin_data" / "gdrive" / "bin").glob("gdrive-*.exe"),
        reverse=True,
    )
    if direct_exes:
        return str(direct_exes[0])
    return resolve_bin(
        "gdrive",
        [
            Path.home() / ".gemini" / "antigravity" / "bin" / "gdrive.cmd",
            Path.home() / ".gemini" / "antigravity" / "bin" / "gdrive.exe",
        ],
    )


def get_gcalendar_bin() -> Optional[str]:
    direct_exes = sorted(
        (Path.home() / ".gemini" / "antigravity" / "plugin_data" / "gcalendar" / "bin").glob("gcalendar-*.exe"),
        reverse=True,
    )
    if direct_exes:
        return str(direct_exes[0])
    return resolve_bin(
        "gcalendar",
        [
            Path.home() / ".gemini" / "antigravity" / "bin" / "gcalendar.cmd",
            Path.home() / ".gemini" / "antigravity" / "bin" / "gcalendar.exe",
        ],
    )


def get_gemini_bin() -> Optional[str]:
    appdata = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    return resolve_bin(
        "gemini",
        [
            appdata / "npm" / "gemini.cmd",
            appdata / "npm" / "gemini",
        ],
    )


def get_node22_bin() -> Optional[str]:
    n22 = Path("C:/Users/gzk16/.workbuddy/binaries/node/versions/22.22.2-6/node.exe")
    if n22.exists():
        return str(n22)
    return shutil.which("node")


def get_orca_bin() -> Optional[str]:
    """优先解析 Orca CLI 原生 .exe，避免 .cmd 经 cmd.exe 截断多行参数。"""
    local_appdata = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    candidates = [
        local_appdata / "Programs" / "orca" / "resources" / "bin" / "orca.exe",
        local_appdata / "orca" / "resources" / "bin" / "orca.exe",
        Path.home() / ".orca" / "bin" / "orca.exe",
        Path("C:/Program Files/Orca/resources/bin/orca.exe"),
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    found = shutil.which("orca.exe") or shutil.which("orca")
    if found and found.lower().endswith(".cmd"):
        sibling = Path(found).with_suffix(".exe")
        if sibling.exists():
            return str(sibling)
    return found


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
        _PROXY_LAST_CHECK = time.time()
        return _apply_proxy_locked()


def refresh_proxy_env_if_needed(force: bool = False) -> Optional[str]:
    global _PROXY_LAST_CHECK
    if TEST_MODE:
        return None
    with _PROXY_LOCK:
        if _USER_SET_PROXY:
            return _current_external_proxy() or None
        now = time.time()
        if not force and (now - _PROXY_LAST_CHECK) < 15.0:
            return (os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or "").strip() or None
        _PROXY_LAST_CHECK = now
        return _apply_proxy_locked()


def run_cmd(cmd: List[str], timeout: int = 45, stdin_text: Optional[str] = None) -> Tuple[int, str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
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
