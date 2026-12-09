"""安装与设置、Google 授权回调、健康检查、迁移、MCP 绑定与系统对话框的 HTTP 处理。"""

from __future__ import annotations

import os
import urllib.parse
from typing import Any, Dict
from zoneinfo import ZoneInfoNotFoundError

from config import (
    APP_DIR,
    DATA_DIR,
    INSTALL_DIR,
    LOGGER,
    PORT,
    PORT_SOURCE,
    RUNTIME_PROFILE,
    STATE_LOCK,
    TEST_MODE,
    WORKBENCH_MODE,
    reload_runtime_configs,
)
from workbench_mcp import mcp_client_config
from mcp_bindings import (
    SERVER_NAME,
    agent_prompt,
    binding_status,
    server_payload,
    set_binding,
    unsupported_agents,
)
from system_picker import open_in_explorer, pick_files_dialog, pick_folder_dialog
from config_migration import migrate_legacy
from onboarding import (
    detect_agents,
    install_skill,
    install_wechat_collector,
    probe_wechat_runtime,
    save_step,
    status as onboarding_status,
)
from google_oauth import begin as begin_google, finish as finish_google
from google_import import last_google_import, run_saved_google_import
from remote_refresh import drive_status_row, google_status_row
from store import default_store


class SettingsRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_setup_status(self) -> None:
        self.send_json(200, {**onboarding_status(), "google_import": last_google_import(DATA_DIR)})

    def handle_google_import(self) -> None:
        self.send_json(200, run_saved_google_import(default_store(), DATA_DIR))

    def handle_google_callback(self, parsed) -> None:
        connected = finish_google(urllib.parse.parse_qs(parsed.query))
        self.send_response(303)
        self.send_header("Location", "/?google=" + ("connected" if connected else "failed"))
        self.end_headers()

    def handle_health(self) -> None:
        self.send_json(200, {"ok": True, "mode": WORKBENCH_MODE, "profile": RUNTIME_PROFILE,
                             "port": PORT, "port_source": PORT_SOURCE,
                             "google": google_status_row(),
                             "drive": drive_status_row()})

    def handle_migration_preview(self) -> None:
        self.send_json(200, migrate_legacy(DATA_DIR, APP_DIR, dry_run=True))

    def handle_migration(self, body) -> None:
        if body.get("dry_run") is not False:
            self.send_json(200, migrate_legacy(DATA_DIR, APP_DIR, dry_run=True))
        else:
            with STATE_LOCK:
                report = migrate_legacy(DATA_DIR, APP_DIR, dry_run=False)
                reload_runtime_configs()
            self.send_json(200, report)

    def handle_mcp_config(self) -> None:
        self.send_json(200, {"ok": True, **mcp_client_config()})

    def handle_mcp_bindings(self) -> None:
        try:
            server = {"name": SERVER_NAME, **server_payload()}
            bindings = binding_status()
            unsupported = unsupported_agents()
            prompt = agent_prompt()
        except (OSError, ValueError) as exc:
            self.send_json(400, {"error": str(exc)})
            return
        self.send_json(200, {"ok": True, "server": server, "bindings": bindings,
                             "unsupported": unsupported, "prompt": prompt})

    def handle_mcp_binding_update(self, body) -> None:
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            self.send_json(400, {"error": "enabled 必须是 true 或 false。"})
            return
        try:
            binding = set_binding(str(body.get("agent") or ""), enabled)
        except (OSError, ValueError) as exc:
            self.send_json(400, {"error": str(exc)})
            return
        self.send_json(200, {"ok": True, "binding": binding})

    def handle_installation_request(self, path: str, body: Dict[str, Any]) -> None:
        try:
            action = path.rsplit("/", 1)[-1]
            if action == "update":
                if TEST_MODE:
                    self.send_json(200, {"available": False})
                    return
                import updater
                try:
                    result = updater.check(INSTALL_DIR, stage=body.get("stage") is True,
                                           daily=body.get("daily") is True)
                except (OSError, ValueError) as exc:
                    if body.get("daily") is not True:
                        raise
                    # 每日静默检查属于尽力而为，源不可达时降级为无更新，不报错。
                    result = {"available": False, "source_error": str(exc)[:200]}
            elif action in {"google", "google-oauth"}:
                # 授权动作本身不改写 google.enabled；取消或失败时 /api/health
                # 必须继续保持关闭，只有 finish() 成功后才落盘 enabled=True。
                result = begin_google(body)
            elif action == "install-wechat-collector":
                if TEST_MODE:
                    self.send_json(403, {"error": "隔离测试实例禁用工具安装"})
                    return
                result = install_wechat_collector(dry_run=os.environ.get("WORKBENCH_INSTALL_DRY_RUN") == "1")
            elif action == "probe-wechat":
                result = probe_wechat_runtime()
            elif action == "detect-agents":
                result = detect_agents()
            elif action == "install-skill":
                if TEST_MODE:
                    self.send_json(403, {"error": "隔离测试实例禁用技能安装"})
                    return
                result = install_skill(str(body.get("target_root") or ""), overwrite=body.get("overwrite") is True)
            else:
                result = save_step(action, body)
            self.send_json(200, {"ok": True, **result})
        except (ValueError, TypeError, AttributeError, OSError, KeyError, ZoneInfoNotFoundError) as exc:
            LOGGER.warning("Installation request failed (%s): %s: %s", path, type(exc).__name__, exc)
            if isinstance(exc, ZoneInfoNotFoundError):
                message = "未知时区，请从下拉列表选择有效时区。"
            elif isinstance(exc, ValueError) and str(exc).strip():
                message = str(exc)
            else:
                message = "操作失败。请核对配置、服务授权或网络连接。"
            self.send_json(400, {"error": message})
        except Exception:
            LOGGER.exception("Installation request failed: %s", path)
            self.send_json(500, {"error": "操作失败，请查看工作台日志。"})

    def handle_system_pick_folder(self) -> None:
        if not self.is_loopback_client():
            self.send_json(403, {"error": "Loopback only"})
            return
        self.send_json(200, pick_folder_dialog())

    def handle_system_pick_files(self) -> None:
        if not self.is_loopback_client():
            self.send_json(403, {"error": "Loopback only"})
            return
        self.send_json(200, pick_files_dialog())

    def handle_system_open_path(self, body: Dict[str, Any]) -> None:
        if not self.is_loopback_client():
            self.send_json(403, {"error": "Loopback only"})
            return
        raw_path = (body.get("path") or "").strip()
        if not raw_path:
            self.send_json(400, {"error": "path is required"})
            return
        res = open_in_explorer(raw_path)
        self.send_json(res.pop("status", 200), res)
