#!/usr/bin/env python3
"""
谷歌个人工作台（v2）本地后端入口：启动/关闭、请求分发、Trusted Local 安全校验与静态文件服务。
- 纯 Python 3 标准库（零 pip / npm 前端构建依赖）
- 私用默认监听 http://127.0.0.1:19065
- 路由见下方 GET_ROUTES / POST_ROUTES 等显式路由表；业务逻辑在各领域模块，HTTP 处理方法在 *_routes 模块
"""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
import json
import sqlite3
import mimetypes
import secrets
import socket
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, NamedTuple, Optional

# Keep direct launches from creating Python cache files in the source checkout.
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.modules["server"] = sys.modules[__name__]

WORKBENCH_DIR = Path(__file__).resolve().parent
if str(WORKBENCH_DIR) not in sys.path:
    sys.path.insert(0, str(WORKBENCH_DIR))

from config import (  # noqa: E402
    BASE_DIR,
    INSTALL_DIR,
    DATA_DIR,
    DEFAULT_PORT,
    LOGGER,
    PORT,
    PORT_SOURCE,
    STATE_LOCK,
    STATIC_DIR,
    TEST_MODE,
    TEST_PORT_RANGE_END,
    TEST_PORT_RANGE_START,
    WORKBENCH_MODE,
    cleanup_stale_tmp_files,
    ensure_proxy_env,
    setup_logging,
)
from storage import (  # noqa: E402
    StateWriteError,
    atomic_write_json,
    atomic_write_text,
    format_structured_notes,
    load_json,
    parse_structured_notes,
    render_projects_markdown,
)
from onboarding import start_wechat_schedule  # noqa: E402
from local_schedules import (  # noqa: E402
    _state_write_error_payload,
    detach_legacy_schedule,
    load_local_schedules,
    write_schedule_and_projects,
)
from overview import build_overview, overview_adapters  # noqa: E402
from daily_brief import start_brief_schedule  # noqa: E402
from wechat_pipeline import run_wechat_follow_up  # noqa: E402
from dispatch_routes import _DISPATCH_RUNTIME_LOCK, _dispatch_error, DispatchRoutes  # noqa: E402
from assistant_connections import sandboxed as connections_sandboxed  # noqa: E402
from connection_routes import ConnectionRoutes  # noqa: E402
from diagnostics_routes import DiagnosticsRoutes  # noqa: E402
import workbench_runtime  # noqa: E402
from schedule_routes import ScheduleRoutes  # noqa: E402
from wechat_routes import WechatRoutes  # noqa: E402
from inbox_routes import InboxRoutes  # noqa: E402
from assistant_routes import AssistantRoutes  # noqa: E402
from card_dispatch_routes import CardDispatchRoutes  # noqa: E402
from attachment_routes import AttachmentRoutes  # noqa: E402
from settings_routes import SettingsRoutes  # noqa: E402
from tool_routes import ToolRoutes  # noqa: E402
from run_routes import RUNNER_LOCK, RunRoutes, builtin_runner  # noqa: E402
from store import default_store  # noqa: E402
from store_db import StoreDataError  # noqa: E402
from store_routes import COLLECTIONS as STORE_COLLECTIONS, StoreRoutes  # noqa: E402

sys.path.insert(0, str(INSTALL_DIR))
sys.path.insert(0, str(BASE_DIR))

# 模块级公开接口（与拆分前一致的薄重导出）。
__all__ = [
    "atomic_write_json",
    "atomic_write_text",
    "build_overview",
    "format_structured_notes",
    "load_json",
    "main",
    "parse_structured_notes",
    "render_projects_markdown",
    "WorkbenchHandler",
]

CSRF_TOKEN = secrets.token_urlsafe(32)
MAX_JSON_BODY_BYTES = 12 * 1024 * 1024
MAX_SETTINGS_BODY_BYTES = 64 * 1024
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
}


# Served at / when the React build is missing; there is no other interface to fall back to.
FRONTEND_BUILD_MISSING_PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>工作台前端尚未构建</title>
<style>
body { margin: 0; padding: 48px 16px; background: #f7f7f5; color: #2e2e2e;
       font: 15px/1.7 system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }
main { max-width: 560px; margin: 0 auto; }
h1 { font-size: 20px; margin: 0 0 12px; }
pre { background: #fff; border: 1px solid #e3e3e0; border-radius: 8px; padding: 12px 16px; overflow-x: auto; }
</style>
</head>
<body>
<main>
<h1>React 前端尚未构建</h1>
<p>服务已经启动，但没有找到前端构建产物 <code>workbench/static/dist/index.html</code>。</p>
<p>请在仓库根目录执行以下命令（需要 Node.js），完成后刷新本页：</p>
<pre>npm ci
npm run build</pre>
<p>使用发行包安装的用户无需构建；如果看到本页，请重新下载发行包。</p>
</main>
</body>
</html>
"""


# ---------------------------------------------------------------- 路由表
# 处理函数签名统一为 (handler, parsed, body)；GET 的 body 恒为 None。
Handler = Callable[[Any, urllib.parse.ParseResult, Optional[Dict[str, Any]]], None]


class PostRoute(NamedTuple):
    handler: Handler
    # early：在安装路由与测试实例白名单之前分发（账号、端点）。
    # installation：安装与设置路由，请求体上限为 MAX_SETTINGS_BODY_BYTES，且不受测试实例白名单约束。
    stage: str = ""
    # 隔离测试实例是否放行：True / False，或按请求体判断的函数。
    test_allowed: Any = False
    # 状态写入路由：StateWriteError、读写失败与输入错误统一映射为 503/500/400。
    state_write: bool = False
    # 认证方式：空 = 网页防伪令牌（CSRF）；"grant" = 派单授权令牌（Authorization: Bearer），用于助手的工具调用。
    auth: str = ""


def _installation(h, parsed, body):
    SettingsRoutes.handle_installation_request(h, parsed.path, body)


# 长连接（SSE / WebSocket），由 do_GET 包在 track_dispatch_stream 里分发。
STREAM_ROUTES: Dict[str, Handler] = {
    "/api/events/stream": lambda h, parsed, body: DispatchRoutes.handle_dispatch_sse(h),
}
STREAM_PREFIX_ROUTES = (
    ("/ws/", lambda h, parsed, body: DispatchRoutes.handle_dispatch_websocket(h, parsed)),
)

GET_ROUTES: Dict[str, Handler] = {
    "/api/diagnostics": lambda h, parsed, body: DiagnosticsRoutes.handle_diagnostics(h, parsed),
    "/api/assistant-connections": lambda h, parsed, body: ConnectionRoutes.handle_assistant_connections(h),
    "/api/runs": lambda h, parsed, body: RunRoutes.handle_runs(h, parsed),
    "/api/runs/events": lambda h, parsed, body: RunRoutes.handle_runs(h, parsed),
    "/api/assistant-accounts": lambda h, parsed, body: DispatchRoutes.handle_assistant_accounts(h),
    "/api/endpoint-profiles": lambda h, parsed, body: DispatchRoutes.handle_endpoint_profiles(h),
    "/api/setup": lambda h, parsed, body: SettingsRoutes.handle_setup_status(h),
    "/api/settings": lambda h, parsed, body: SettingsRoutes.handle_setup_status(h),
    "/api/overview": lambda h, parsed, body: WorkbenchHandler.handle_overview(h),
    "/api/health": lambda h, parsed, body: SettingsRoutes.handle_health(h),
    "/api/identity-profile": lambda h, parsed, body: SettingsRoutes.handle_identity_profile_get(h),
    "/api/migration/legacy": lambda h, parsed, body: SettingsRoutes.handle_migration_preview(h),
    "/api/wechat/collect/status": lambda h, parsed, body: WechatRoutes.handle_wechat_collect_status(h, parsed),
    "/api/llm/chat/history": lambda h, parsed, body: AssistantRoutes.handle_chat_history(h),
    "/api/memory": lambda h, parsed, body: AssistantRoutes.handle_memory_get(h),
    "/api/wechat/recent-logs": lambda h, parsed, body: WechatRoutes.handle_wechat_recent_logs(h),
    "/api/wechat/archive": lambda h, parsed, body: WechatRoutes.handle_wechat_archive(h),
    "/api/inbox": lambda h, parsed, body: InboxRoutes.handle_inbox(h, parsed),
    "/api/dispatch-preferences": lambda h, parsed, body: InboxRoutes.handle_dispatch_preferences_get(h),
    "/api/wechat/sessions": lambda h, parsed, body: WechatRoutes.handle_wechat_sessions(h),
    "/api/attachments/candidates": lambda h, parsed, body: AttachmentRoutes.handle_wechat_attachment_candidates(h, parsed),
    "/api/calendar/lunar": lambda h, parsed, body: StoreRoutes.handle_calendar_lunar(h, parsed),
    "/api/dispatch/history": lambda h, parsed, body: CardDispatchRoutes.handle_dispatch_history(h, parsed),
    "/api/dispatch/adapters": lambda h, parsed, body: CardDispatchRoutes.handle_dispatch_adapters(h),
    "/api/dispatch/orca/options": lambda h, parsed, body: CardDispatchRoutes.handle_orca_options(h),
    "/api/dispatch/status": lambda h, parsed, body: CardDispatchRoutes.handle_dispatch_status(h, parsed),
}


def _store_read(collection):
    return lambda h, parsed, body: StoreRoutes.handle_store_read(h, parsed, collection)


def _store_write(collection):
    return PostRoute(lambda h, parsed, body: StoreRoutes.handle_store_write(h, collection, body),
                     test_allowed=True, state_write=True)


# 统一数据模块（Store）的领域读写；写入带期望 revision，冲突返回 409。
GET_ROUTES.update({f"/api/store/{name}": _store_read(name) for name in STORE_COLLECTIONS})
GET_ROUTES["/api/store/activity"] = _store_read(None)
GET_ROUTES.update({
    "/api/store/export": lambda h, parsed, body: StoreRoutes.handle_store_export(h),
    "/api/store/export-card": lambda h, parsed, body: StoreRoutes.handle_store_export_card(h, parsed),
    "/api/store/backups": lambda h, parsed, body: StoreRoutes.handle_store_backups(h),
})
GET_PREFIX_ROUTES = (
    ("/api/wechat/jobs/", lambda h, parsed, body: WechatRoutes.handle_wechat_job(h, parsed)),
)

POST_ROUTES: Dict[str, PostRoute] = {
    "/api/runs": PostRoute(lambda h, parsed, body: RunRoutes.handle_runs(h, parsed, body), test_allowed=True),
    # 写助手自己的配置文件；隔离测试实例只在指定了假配置根目录时才放行（见 assistant_connections._roots）。
    "/api/assistant-connections": PostRoute(
        lambda h, parsed, body: ConnectionRoutes.handle_assistant_connection_action(h, body),
        test_allowed=lambda body: connections_sandboxed()),
    "/api/assistant-accounts": PostRoute(lambda h, parsed, body: DispatchRoutes.handle_assistant_accounts(h, body), stage="early"),
    "/api/endpoint-profiles": PostRoute(lambda h, parsed, body: DispatchRoutes.handle_endpoint_profiles(h, body), stage="early"),
    "/api/update": PostRoute(_installation, stage="installation"),
    "/api/tools/call": PostRoute(lambda h, parsed, body: ToolRoutes.handle_tool_call(h, body),
                                 test_allowed=True, state_write=True, auth="grant"),
    "/api/migration/legacy": PostRoute(lambda h, parsed, body: SettingsRoutes.handle_migration(h, body), test_allowed=True),
    "/api/attachments/upload": PostRoute(lambda h, parsed, body: AttachmentRoutes.handle_attachment_upload(h, body),
                                         test_allowed=True, state_write=True),
    "/api/attachments/link-local": PostRoute(lambda h, parsed, body: AttachmentRoutes.handle_attachment_link_local(h, body),
                                             test_allowed=True, state_write=True),
    "/api/projects/upsert": PostRoute(lambda h, parsed, body: ScheduleRoutes.handle_project_upsert(h, body),
                                      test_allowed=True, state_write=True),
    "/api/local-schedules/upsert": PostRoute(lambda h, parsed, body: ScheduleRoutes.handle_local_schedule_upsert(h, body),
                                             test_allowed=True, state_write=True),
    "/api/schedules/create": PostRoute(lambda h, parsed, body: ScheduleRoutes.handle_schedule_create(h, body),
                                       test_allowed=True, state_write=True),
    "/api/categories/upsert": PostRoute(lambda h, parsed, body: ScheduleRoutes.handle_category_upsert(h, body),
                                        test_allowed=True, state_write=True),
    "/api/tasks/complete": PostRoute(lambda h, parsed, body: ScheduleRoutes.handle_task_complete(h, body),
                                     test_allowed=True, state_write=True),
    "/api/inbox/candidates": PostRoute(lambda h, parsed, body: InboxRoutes.handle_inbox_candidates(h, body),
                                       test_allowed=True, state_write=True),
    "/api/inbox/verifications": PostRoute(lambda h, parsed, body: InboxRoutes.handle_inbox_verifications(h, body),
                                          test_allowed=True, state_write=True),
    "/api/inbox/proposals": PostRoute(lambda h, parsed, body: InboxRoutes.handle_inbox_proposals(h, body),
                                      test_allowed=True, state_write=True),
    "/api/inbox/preferences": PostRoute(lambda h, parsed, body: InboxRoutes.handle_inbox_preferences(h, body),
                                        test_allowed=True, state_write=True),
    "/api/inbox/suggestions": PostRoute(lambda h, parsed, body: InboxRoutes.handle_inbox_suggestions(h, body),
                                        test_allowed=True, state_write=True),
    "/api/learning-suggestions": PostRoute(lambda h, parsed, body: InboxRoutes.handle_learning_suggestions(h, body),
                                           test_allowed=True, state_write=True),
    "/api/dispatch-preferences": PostRoute(lambda h, parsed, body: InboxRoutes.handle_dispatch_preferences(h, body),
                                           test_allowed=True, state_write=True),
    # 本地预览允许直接生成提示词（不发外部消息）。
    "/api/llm/generate-prompt": PostRoute(lambda h, parsed, body: CardDispatchRoutes.handle_generate_prompt(h, body),
                                          test_allowed=True),
    # 隔离测试实例不调用真实模型（call_llm_with_meta 直接降级），放行会话接口以便核对多轮上下文请求体。
    "/api/llm/chat": PostRoute(lambda h, parsed, body: AssistantRoutes.handle_llm_chat(h, body), test_allowed=True),
    "/api/llm/chat/clear": PostRoute(lambda h, parsed, body: AssistantRoutes.handle_chat_clear(h, body), test_allowed=True),
    "/api/memory": PostRoute(lambda h, parsed, body: AssistantRoutes.handle_memory_save(h, body), test_allowed=True),
    "/api/identity-profile": PostRoute(lambda h, parsed, body: SettingsRoutes.handle_identity_profile_save(h, body),
                                        state_write=True, test_allowed=True),
    "/api/llm/parse-text-proposals": PostRoute(lambda h, parsed, body: WechatRoutes.handle_parse_text_proposals(h, body),
                                               test_allowed=True),
    "/api/dispatch/send": PostRoute(lambda h, parsed, body: CardDispatchRoutes.handle_dispatch_send(h, body)),
    "/api/dispatch/orca/end": PostRoute(
        lambda h, parsed, body: CardDispatchRoutes.handle_orca_dispatch_end(h, body), test_allowed=True, state_write=True),
    "/api/dispatch/orca/answer": PostRoute(
        lambda h, parsed, body: CardDispatchRoutes.handle_orca_dispatch_answer(h, body), test_allowed=True, state_write=True),
    "/api/brief/refresh": PostRoute(lambda h, parsed, body: AssistantRoutes.handle_brief_refresh(h, body), test_allowed=True),
    "/api/system/pick-folder": PostRoute(lambda h, parsed, body: SettingsRoutes.handle_system_pick_folder(h)),
    "/api/system/pick-files": PostRoute(lambda h, parsed, body: SettingsRoutes.handle_system_pick_files(h)),
    "/api/system/open-path": PostRoute(lambda h, parsed, body: SettingsRoutes.handle_system_open_path(h, body)),
    "/api/collect/wechat": PostRoute(lambda h, parsed, body: WechatRoutes.handle_collect_wechat(h, body)),
    "/api/wechat/collect": PostRoute(lambda h, parsed, body: WechatRoutes.handle_collect_wechat(h, body)),
    "/api/wechat/collect/start": PostRoute(lambda h, parsed, body: WechatRoutes.handle_wechat_collect_start(h, body)),
    "/api/wechat/collect/undo-watermark": PostRoute(lambda h, parsed, body: WechatRoutes.handle_wechat_undo_watermark(h, body)),
    "/api/wechat/analyze-proposals": PostRoute(
        lambda h, parsed, body: WechatRoutes.handle_wechat_analyze_proposals(h, body, background=False)),
    "/api/wechat/backfill": PostRoute(
        lambda h, parsed, body: WechatRoutes.handle_wechat_backfill(h, body), test_allowed=True),
    "/api/wechat/scope": PostRoute(
        lambda h, parsed, body: WechatRoutes.handle_wechat_scope(h, body), test_allowed=True, state_write=True),
    "/api/wechat/analyze/cancel": PostRoute(
        lambda h, parsed, body: WechatRoutes.handle_wechat_analyze_cancel(h, body), test_allowed=True),
    "/api/wechat/analyze/start": PostRoute(
        lambda h, parsed, body: WechatRoutes.handle_wechat_analyze_proposals(h, body, background=True), test_allowed=True),
}
POST_ROUTES.update({f"/api/store/{name}": _store_write(name) for name in STORE_COLLECTIONS})
POST_ROUTES.update({
    "/api/store/backups": PostRoute(lambda h, parsed, body: StoreRoutes.handle_store_backup_create(h, body),
                                    test_allowed=True, state_write=True),
    "/api/store/restore": PostRoute(lambda h, parsed, body: StoreRoutes.handle_store_restore(h, body),
                                    test_allowed=True, state_write=True),
})
POST_PREFIX_ROUTES = (
    ("/api/setup/", PostRoute(_installation, stage="installation")),
)


def find_route(exact, prefixes, path):
    """Exact path first, then the first registered prefix that the path starts with."""
    if path in exact:
        return exact[path]
    return next((route for prefix, route in prefixes if path.startswith(prefix)), None)


def route_test_allowed(route: Optional[PostRoute], body: Dict[str, Any]) -> bool:
    if route is None:
        return False
    allowed = route.test_allowed
    return bool(allowed(body)) if callable(allowed) else bool(allowed)


class WorkbenchHandler(DispatchRoutes, ScheduleRoutes, WechatRoutes, AssistantRoutes, DiagnosticsRoutes,
                       CardDispatchRoutes, AttachmentRoutes, SettingsRoutes, StoreRoutes, InboxRoutes, ToolRoutes, RunRoutes,
                       ConnectionRoutes,
                       BaseHTTPRequestHandler):
    def handle_overview(self) -> None:
        try:
            self.send_json(200, build_overview())
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            LOGGER.debug("Client disconnected during /api/overview")
        except Exception:
            LOGGER.exception("build_overview failed")
            self.send_json(500, {"error": "暂时无法读取工作台数据"})

    def log_message(self, format: str, *args: Any) -> None:
        return

    def end_headers(self) -> None:
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        super().end_headers()

    def discard_unread_body(self) -> None:
        """Drain a rejected POST's body so closing the socket doesn't RST the client before it reads the reply."""
        if self.command != "POST" or getattr(self, "_body_consumed", False):
            return
        self._body_consumed = True
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not lengths[0].strip().isdigit():
            return
        remaining = int(lengths[0])
        if remaining > MAX_JSON_BODY_BYTES:
            return
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            pass

    def send_json(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.discard_unread_body()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            LOGGER.debug("Client disconnected during send_json")

    def read_body_json(self, max_bytes: int = MAX_JSON_BODY_BYTES) -> Dict[str, Any]:
        self._body_consumed = True
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or len(lengths) != 1:
            raise ValueError("Expected one Content-Length and no Transfer-Encoding")
        length = int(lengths[0])
        if length > max_bytes:
            raise OverflowError("Request body too large")
        if length <= 0:
            raise ValueError("Expected a JSON body")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError("Incomplete request body")
        body = json.loads(raw.decode("utf-8"))
        if not isinstance(body, dict):
            raise ValueError("Expected a JSON object")
        return body

    def trusted_local(self) -> bool:
        hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        request_hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        fetch_sites = self.headers.get_all("Sec-Fetch-Site", [])
        if any(site.strip().lower() == "cross-site" for site in fetch_sites):
            return False
        return (self.is_loopback_client() and len(request_hosts) == 1 and request_hosts[0] in hosts
                and (not origins or origins == ["http://" + request_hosts[0]]))

    def is_loopback_client(self) -> bool:
        return self.client_address[0] in {"127.0.0.1", "::1", "::ffff:127.0.0.1"}

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if not self.trusted_local():
            self.send_json(403, {"error": "请通过本机工作台地址访问"})
            return
        stream = find_route(STREAM_ROUTES, STREAM_PREFIX_ROUTES, parsed.path)
        if stream is not None:
            track = getattr(self.server, "track_dispatch_stream", None)
            with (track(self.connection) if track is not None else nullcontext(True)) as accepting:
                if not accepting:
                    self.send_json(503, {"error": "Dispatch is shutting down"})
                else:
                    try:
                        stream(self, parsed, None)
                    except RuntimeError as exc:
                        self.send_json(*_dispatch_error(exc))
            return
        route = find_route(GET_ROUTES, GET_PREFIX_ROUTES, parsed.path)
        if route is not None:
            route(self, parsed, None)
            return
        self.serve_static(parsed)

    def serve_static(self, parsed) -> None:
        # Only the React build is served: / maps to dist/index.html and assets live under /dist/.
        dist = (STATIC_DIR / "dist").resolve()
        react_index = dist / "index.html"
        rel = parsed.path.lstrip("/") or "index.html"
        if rel == "index.html":
            rel = "dist/index.html"
        target = (STATIC_DIR / rel).resolve()
        is_index = target == react_index
        if is_index and not target.is_file():
            ctype, content = "text/html", FRONTEND_BUILD_MISSING_PAGE.encode("utf-8")
        elif target.is_relative_to(dist) and target.is_file():
            ctype = "text/javascript" if target.suffix == ".js" else mimetypes.guess_type(str(target))[0]
            content = target.read_bytes()
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not found")
            return

        if is_index:
            # The build hint carries the token too, so API clients can bootstrap from GET / without a build.
            csrf_meta = f'<meta name="workbench-csrf" content="{CSRF_TOKEN}">'.encode("ascii")
            content = content.replace(b"</head>", csrf_meta + b"\n</head>", 1)
        try:
            self.send_response(200)
            self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            if is_index:
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            LOGGER.debug("Client disconnected during static send: %s", self.path)

    def do_POST(self) -> None:  # noqa: N802
        if not self.trusted_local():
            self.send_json(403, {"error": "Use the installation's loopback address."})
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json(415, {"error": "Expected application/json."})
            return
        parsed = urllib.parse.urlparse(self.path)
        route = find_route(POST_ROUTES, POST_PREFIX_ROUTES, parsed.path)
        if route is not None and route.auth == "grant":
            # 助手的工具调用不带网页防伪令牌，改凭派单授权令牌；令牌在处理函数里校验。
            if not self.headers.get("Authorization", "").lower().startswith("bearer "):
                self.send_json(401, {"ok": False, "code": "invalid_grant", "error": "缺少派单授权令牌"})
                return
        else:
            token = self.headers.get("X-CSRF-Token", "")
            if not secrets.compare_digest(token.encode("latin-1"), CSRF_TOKEN.encode("ascii")):
                self.send_json(403, {"error": "Invalid CSRF token."})
                return
        installation_route = route is not None and route.stage == "installation"
        try:
            body = self.read_body_json(MAX_SETTINGS_BODY_BYTES if installation_route else MAX_JSON_BODY_BYTES)
        except OverflowError:
            self.send_json(413, {"error": "Request body too large."})
            return
        except (ValueError, RecursionError):
            self.send_json(400, {"error": "无法读取请求"})
            return
        if route is not None and route.stage == "early":
            route.handler(self, parsed, body)
            return
        if installation_route:
            route.handler(self, parsed, body)
            return
        if TEST_MODE and not route_test_allowed(route, body):
            self.send_json(403, {"error": "该操作在隔离测试实例中不可用。"})
            return
        if route is None:
            self.send_json(404, {"error": "Unknown API endpoint"})
            return
        if not route.state_write:
            route.handler(self, parsed, body)
            return
        try:
            route.handler(self, parsed, body)
        except StateWriteError as exc:
            LOGGER.exception("State write blocked: %s", parsed.path)
            self.send_json(503, _state_write_error_payload(exc))
        except (OSError, json.JSONDecodeError):
            LOGGER.exception("State operation failed: %s", parsed.path)
            self.send_json(500, {"error": "暂时无法保存工作台数据"})
        except (TypeError, ValueError, AttributeError):
            self.send_json(400, {"error": "请检查输入资料与日期时间"})


class WorkbenchServer(ThreadingHTTPServer):
    def __init__(self, *args, **kwargs):
        self.dispatch_closing = threading.Event()
        self._dispatch_shutdown_lock = threading.Lock()
        self._dispatch_stream_lock = threading.Lock()
        self._dispatch_streams = set()
        super().__init__(*args, **kwargs)

    def server_bind(self) -> None:
        if sys.platform == "win32":
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    @contextmanager
    def track_dispatch_stream(self, connection):
        with self._dispatch_stream_lock:
            accepting = not self.dispatch_closing.is_set()
            if accepting:
                self._dispatch_streams.add(connection)
        try:
            yield accepting
        finally:
            with self._dispatch_stream_lock:
                self._dispatch_streams.discard(connection)

    def _shutdown_dispatch(self):
        with self._dispatch_shutdown_lock:
            if self.dispatch_closing.is_set():
                return
            with self._dispatch_stream_lock:
                self.dispatch_closing.set()
                streams = tuple(self._dispatch_streams)
            for connection in streams:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            with _DISPATCH_RUNTIME_LOCK:
                runtime = getattr(self, "dispatch_runtime", None)
            if runtime is not None:
                runtime.shutdown()
            with RUNNER_LOCK:
                runner = getattr(self, "builtin_runner", None)
            if runner is not None:
                runner.shutdown()
            from model_sources import shutdown as shutdown_model_sources
            shutdown_model_sources()

    def shutdown(self):
        super().shutdown()
        self._shutdown_dispatch()

    def server_close(self):
        try:
            self._shutdown_dispatch()
        finally:
            super().server_close()


def main() -> None:
    if "--mcp" in sys.argv:
        import workbench_mcp

        raise SystemExit(workbench_mcp.main())
    if "--tool" in sys.argv:
        import workbench_tool

        raise SystemExit(workbench_tool.main(sys.argv[sys.argv.index("--tool") + 1:]))
    host = "127.0.0.1"
    try:
        store = default_store()  # 首次启动在这里迁移旧数据；失败则拒绝启动，旧文件原样保留
    except (StoreDataError, sqlite3.Error, OSError) as exc:
        setup_logging()
        LOGGER.error("Refusing to start: data migration or database check failed: %s", exc)
        raise SystemExit("工作台无法启动：数据迁移或数据库检查失败。\n"
                         f"原因：{exc}\n"
                         "原有数据文件未被修改。请先处理上述问题后再启动。") from exc
    try:
        server = WorkbenchServer((host, PORT), WorkbenchHandler)
    except OSError as exc:
        reason = "port already in use" if exc.errno in {48, 98, 10048} else (exc.strerror or str(exc))
        hint = (
            f"Drop WORKBENCH_PORT to auto-pick a free test port (scans "
            f"{TEST_PORT_RANGE_START}-{TEST_PORT_RANGE_END}), or name another port."
            if TEST_MODE
            else f"Port {DEFAULT_PORT} belongs to the production instance; run parallel work in a test worktree."
        )
        raise SystemExit(f"Cannot bind {host}:{PORT}: {reason}. {hint}") from exc
    # A Runtime is created at startup. `with A, B` exits B first: the server closes (dispatch
    # sessions drain), then the Runtime stops and joins every background thread.
    with workbench_runtime.using(workbench_runtime.Runtime()), server:
        setup_logging()
        cleanup_stale_tmp_files()
        try:
            with STATE_LOCK:
                doc = store.read_projects_doc()
                items = [dict(item) for item in load_local_schedules()]
                migrated = False
                for card in doc.get("projects", []):
                    if detach_legacy_schedule(card, items):
                        migrated = True
                if migrated:
                    write_schedule_and_projects(items, doc)
        except (OSError, StoreDataError):
            LOGGER.exception("Could not migrate legacy local schedules")
        store.start_daily_backups()
        try:
            builtin_runner(server)  # 启动时就把上次遗留的“运行中”标为已中断，并结束残留的助手进程
        except Exception:  # noqa: BLE001 - 内置执行器不可用不应阻止工作台启动
            LOGGER.exception("Built-in Runner could not start")
        proxy_used = None if TEST_MODE else ensure_proxy_env()
        msg = (
            f"Personal Workbench running at http://{host}:{PORT}/ "
            f"({WORKBENCH_MODE}, port={PORT_SOURCE}, proxy={proxy_used or 'direct'})"
        )
        LOGGER.info(msg)
        overview_adapters()
        print(msg, flush=True)
        start_wechat_schedule(run_wechat_follow_up)
        start_brief_schedule()
        server.serve_forever()


if __name__ == "__main__":
    main()
