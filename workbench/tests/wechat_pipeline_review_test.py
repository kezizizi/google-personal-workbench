#!/usr/bin/env python3
"""Phase 2 微信采集链路评审用例：进程内入口、探活、过滤配置与定时容错。

覆盖：
1. onboarding.collect_wechat 统一使用 WECHAT_DIR / wechat_config_path()，
   并按档案决定 no_upload 与 no_bind。
2. server.handle_collect_wechat 在 run_cmd 未被替换时走进程内入口；
   被测试替换时仍保留原来的子进程分支。
3. probe_wechat_runtime 区分未安装 / 已安装未就绪 / 真正就绪。
4. save_step("messages", ...) 把过滤项写入 wechat.json，把
   scheduled_auto_bind 写入 settings.json。
5. run_scheduled_wechat 在部分会话失败（code=1 但 total_messages>0）时
   仍推进档位并触发 follow_up，同时记录 wechat_last_schedule。
6. wechat-cli 子进程不再继承 PYTHONHOME / PYTHONPATH / UV_INTERNAL__PYTHONHOME
   等 Workbench 解释器变量，避免外部 venv 出现 SRE module mismatch。
7. probe_wechat_runtime 遇到多行 Traceback 时提取末行真实异常，而不是只截到
   <frozen runpy> 头部。

全部使用合成数据，落在隔离测试目录，不读取 02_inbox/wechat/restricted/。
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import onboarding  # noqa: E402
import server  # noqa: E402
import scripts.wechat_collector as collector  # noqa: E402


class WechatPipelineReviewTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(config.TEST_MODE, "Set WORKBENCH_MODE=test before running these tests.")
        self.data = config.DATA_DIR / "wechat-pipeline-review"
        self.data.mkdir(parents=True, exist_ok=True)
        self.cli = self.data / "wechat-cli.exe"
        self.cli.write_text("fixture", encoding="utf-8")
        onboarding.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        onboarding.SETTINGS.write_text("{}", encoding="utf-8")
        # 只清理隔离测试目录内的过滤配置，绝不触碰仓库 scripts/wechat_config.json。
        for path in {onboarding.CONFIG / "wechat.json",
                     onboarding.CONFIG / "wechat_config.json"}:
            path.unlink(missing_ok=True)
        onboarding.wechat_config_path().write_text(
            json.dumps({"enabled": True, "cli_path": sys.executable}), encoding="utf-8")

    # --- 1. 统一进程内采集入口 ------------------------------------------------
    def test_collect_wechat_uses_wechat_dir_profile_config_and_bind_defaults(self):
        captured = {}

        def fake_run(namespace):
            captured["namespace"] = namespace
            collector.print(json.dumps({"ok": True, "total_messages": 3}, ensure_ascii=False))
            return 0

        onboarding.update_settings(wechat=True, scheduled_auto_bind=True)
        with patch.object(onboarding, "discover_wechat", return_value=str(self.cli)), \
                patch.object(collector, "_run_collection", side_effect=fake_run):
            result = onboarding.collect_wechat(
                hours=6, since_last=False, no_advance=True, allow_in_test=True)

        self.assertEqual(result.code, 0)
        self.assertEqual(result.error, "")
        self.assertEqual(result.total_messages, 3)
        namespace = captured["namespace"]
        self.assertEqual(collector.INBOX_DIR, config.WECHAT_DIR)
        self.assertEqual(collector.WATERMARK_PATH, config.WECHAT_DIR / "_watermark.json")
        self.assertEqual(collector.ATTACHMENTS_LEDGER_PATH,
                         config.WECHAT_DIR / "_attachments_ledger.json")
        self.assertTrue((config.WECHAT_DIR / ".collector.lock").is_file())
        self.assertEqual(Path(namespace.config), onboarding.wechat_config_path())
        self.assertEqual(namespace.hours, 6)
        self.assertFalse(namespace.since_last)
        self.assertTrue(namespace.no_advance)
        # 未显式传 no_bind 时，默认跟随 scheduled_auto_bind（这里为 True -> no_bind=False）。
        self.assertFalse(namespace.no_bind)
        expected_no_upload = not config.DRIVE_ENABLED
        self.assertEqual(namespace.no_upload, expected_no_upload)

        # 显式布尔值覆盖设置默认值。
        with patch.object(collector, "_run_collection", side_effect=fake_run):
            onboarding.collect_wechat(no_bind=True, allow_in_test=True)
        self.assertTrue(captured["namespace"].no_bind)

        # 默认关闭自动绑定时，no_bind 应为 True。
        onboarding.update_settings(scheduled_auto_bind=False)
        with patch.object(collector, "_run_collection", side_effect=fake_run):
            onboarding.collect_wechat(allow_in_test=True)
        self.assertTrue(captured["namespace"].no_bind)

    def test_collect_wechat_returns_clear_chinese_error_on_exception(self):
        onboarding.update_settings(wechat=True)
        with patch.object(onboarding, "discover_wechat", return_value=str(self.cli)), \
                patch.object(collector, "_run_collection", side_effect=RuntimeError("boom")):
            result = onboarding.collect_wechat(allow_in_test=True)
        self.assertEqual(result.code, 1)
        self.assertTrue(result.error.startswith("采集失败："), result.error)
        self.assertIn("boom", result.error)

    def test_collect_wechat_imports_scripts_without_repo_root_on_sys_path(self):
        """私用档 `python workbench/server.py` 启动时仓库根不在 sys.path。

        collect_wechat 必须自己幂等补上 BASE_DIR，才能导入 scripts.wechat_collector；
        这里移除仓库根并清掉 scripts 模块缓存，模拟真实启动路径。
        """
        cfg_path = onboarding.wechat_config_path()
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps({
            "enabled": True, "cli_path": sys.executable,
            "dynamic_context": {"enabled": False}, "attachments": {"enabled": False},
        }), encoding="utf-8")
        saved_path = list(sys.path)
        saved_modules = {name: module for name, module in sys.modules.items()
                         if name == "scripts" or name.startswith("scripts.wechat_collector")}
        try:
            for name in saved_modules:
                sys.modules.pop(name, None)
            sys.path[:] = [entry for entry in sys.path
                           if Path(entry or ".").resolve() != ROOT]
            self.assertNotIn(str(ROOT), sys.path)
            result = onboarding.collect_wechat(
                no_advance=True, allow_in_test=True)
            root_injected = str(config.BASE_DIR) in sys.path
        finally:
            sys.path[:] = saved_path
            for name in [n for n in sys.modules
                         if n == "scripts" or n.startswith("scripts.wechat_collector")]:
                sys.modules.pop(name, None)
            sys.modules.update(saved_modules)

        self.assertTrue(root_injected)
        # A valid fixture reaches the real collector without launching the tool.
        self.assertEqual(result.code, 0, result.error)
        self.assertEqual(result.total_messages, 0)
        self.assertEqual(result.error, "")
        self.assertNotIn("No module named", result.output + result.error)
        self.assertNotIn("scripts", result.output + result.error)

    def test_collect_wechat_disables_upload_when_drive_is_off(self):
        captured = {}

        def fake_run(namespace):
            captured["namespace"] = namespace
            collector.print("{}")
            return 0

        onboarding.update_settings(wechat=True)
        with patch.object(collector, "_run_collection", side_effect=fake_run), \
                patch.object(onboarding, "GOOGLE_ENABLED", True), \
                patch.object(onboarding, "DRIVE_ENABLED", False):
            onboarding.collect_wechat(allow_in_test=True)
        self.assertTrue(captured["namespace"].no_upload)

    def test_collect_wechat_allows_upload_only_when_drive_is_on(self):
        captured = {}

        def fake_run(namespace):
            captured["namespace"] = namespace
            collector.print("{}")
            return 0

        onboarding.update_settings(wechat=True)
        with patch.object(collector, "_run_collection", side_effect=fake_run), \
                patch.object(onboarding, "GOOGLE_ENABLED", True), \
                patch.object(onboarding, "DRIVE_ENABLED", True):
            onboarding.collect_wechat(allow_in_test=True)
        self.assertFalse(captured["namespace"].no_upload)

    # --- 2. server.handle_collect_wechat 统一入口 ------------------------------
    def test_handle_collect_wechat_uses_in_process_collector(self):
        captured = {}

        def fake_run(namespace):
            captured["namespace"] = namespace
            collector.print(json.dumps({
                "ok": True, "total_messages": 4, "md_path": str(config.WECHAT_DIR / "x_wechat_raw.md"),
            }, ensure_ascii=False))
            return 0

        handler = Mock(spec=server.WorkbenchHandler)
        onboarding.update_settings(wechat=True, scheduled_auto_bind=True)
        with patch.object(collector, "_run_collection", side_effect=fake_run), \
                patch.object(server, "run_wechat_follow_up", return_value={}) as follow_up:
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 2})

        follow_up.assert_called_once()
        namespace = captured["namespace"]
        self.assertEqual(namespace.hours, 48)
        self.assertTrue(namespace.no_advance)
        self.assertFalse(namespace.since_last)
        self.assertTrue(namespace.no_bind)
        self.assertEqual(Path(namespace.config), onboarding.wechat_config_path())
        status, body = handler.send_json.call_args.args
        self.assertEqual(status, 200)
        self.assertEqual(body["total_messages"], 4)

    def test_handle_collect_wechat_keeps_subprocess_branch_when_run_cmd_is_patched(self):
        handler = Mock(spec=server.WorkbenchHandler)
        collected = {"ok": True, "total_messages": 2}
        with patch.object(server, "run_cmd", return_value=(0, json.dumps(collected), "")) as run_cmd, \
                patch.object(onboarding, "collect_wechat") as in_process, \
                patch.object(server, "run_wechat_follow_up", return_value={}):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 3})
        run_cmd.assert_called_once()
        in_process.assert_not_called()
        status, body = handler.send_json.call_args.args
        self.assertEqual(status, 200)
        self.assertEqual(body["total_messages"], 2)

    # --- 3. 探活三态 ----------------------------------------------------------
    def test_installation_request_routes_probe_wechat(self):
        handler = Mock(spec=server.WorkbenchHandler)
        ready = {"available": True, "ready": True, "tool": str(self.cli), "reason": "已连接"}
        with patch.object(server, "probe_wechat_runtime", return_value=ready) as probe:
            server.WorkbenchHandler.handle_installation_request(
                handler, "/api/settings/probe-wechat", {})
        probe.assert_called_once()
        status, body = handler.send_json.call_args.args
        self.assertEqual(status, 200)
        self.assertTrue(body["ready"])

    def test_probe_wechat_runtime_reports_three_states(self):
        with patch.object(onboarding, "discover_wechat", return_value=None):
            missing = onboarding.probe_wechat_runtime()
        self.assertFalse(missing["available"])
        self.assertFalse(missing["ready"])
        self.assertIn("未找到", missing["reason"])

        not_ready = Mock(returncode=1, stdout="", stderr="微信未登录")
        with patch.object(onboarding, "run_process_tree", return_value=not_ready):
            offline = onboarding.probe_wechat_runtime(cli_path=str(self.cli))
        self.assertTrue(offline["available"])
        self.assertFalse(offline["ready"])
        self.assertIn("微信", offline["reason"])

        ready = Mock(returncode=0, stdout="[]", stderr="")
        with patch.object(onboarding, "run_process_tree", return_value=ready):
            online = onboarding.probe_wechat_runtime(cli_path=str(self.cli))
        self.assertTrue(online["available"])
        self.assertTrue(online["ready"])
        self.assertEqual(online["tool"], str(self.cli))

    # --- 3b. wechat-cli 子进程环境隔离 ---------------------------------------
    def test_probe_wechat_runtime_strips_python_venv_variables(self):
        dirty = {
            "PYTHONHOME": "C:/uv/python/3.12",
            "PYTHONPATH": "C:/uv/python/3.12/Lib",
            "PYTHONEXECUTABLE": "C:/uv/python/3.12/python.exe",
            "UV_INTERNAL__PYTHONHOME": "C:/uv/python/3.12",
            "VIRTUAL_ENV": "C:/workbench/.venv",
            "CONDA_PREFIX": "C:/conda",
            "CONDA_DEFAULT_ENV": "base",
            "__PYVENV_LAUNCHER__": "C:/workbench/.venv/python.exe",
            "WECHAT_DIR": "D:/fixture/wechat",
        }
        proc = Mock(returncode=0, stdout="[]", stderr="")
        with patch.dict(onboarding.os.environ, dirty, clear=False), \
                patch.object(onboarding, "run_process_tree", return_value=proc) as run:
            result = onboarding.probe_wechat_runtime(cli_path=str(self.cli))
        self.assertTrue(result["ready"])
        env = run.call_args.kwargs["env"]
        for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE",
                     "UV_INTERNAL__PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX",
                     "CONDA_DEFAULT_ENV", "__PYVENV_LAUNCHER__"):
            self.assertNotIn(name, env)
        self.assertEqual(env["WECHAT_DIR"], "D:/fixture/wechat")
        self.assertIn("PATH", env)
        self.assertEqual(env["PYTHONIOENCODING"], "utf-8")
        self.assertEqual(env["PYTHONUTF8"], "1")

    def test_collect_wechat_strips_python_venv_variables(self):
        cfg_path = onboarding.wechat_config_path()
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps({
            "wechat_cli": str(self.cli),
            "sessions": [],
            "dynamic_groups": {"enabled": True},
            "dynamic_context": {"enabled": True},
        }), encoding="utf-8")
        dirty = {
            "PYTHONHOME": "C:/uv/python/3.12",
            "PYTHONPATH": "C:/uv/python/3.12/Lib",
            "PYTHONEXECUTABLE": "C:/uv/python/3.12/python.exe",
            "UV_INTERNAL__PYTHONHOME": "C:/uv/python/3.12",
            "VIRTUAL_ENV": "C:/workbench/.venv",
            "CONDA_PREFIX": "C:/conda",
            "CONDA_DEFAULT_ENV": "base",
            "__PYVENV_LAUNCHER__": "C:/workbench/.venv/python.exe",
            "WECHAT_DIR": "D:/fixture/wechat",
        }
        proc = Mock(returncode=0, stdout="[]", stderr="")
        onboarding.update_settings(wechat=True)
        with patch.dict(onboarding.os.environ, dirty, clear=False), \
                patch.object(collector, "run_process_tree", return_value=proc) as run:
            onboarding.collect_wechat(allow_in_test=True, no_advance=True)

        self.assertTrue(run.called)
        for call in run.call_args_list:
            env = call.kwargs["env"]
            for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE",
                         "UV_INTERNAL__PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX",
                         "CONDA_DEFAULT_ENV", "__PYVENV_LAUNCHER__"):
                self.assertNotIn(name, env)
            self.assertEqual(env["WECHAT_DIR"], "D:/fixture/wechat")
            self.assertIn("PATH", env)

    def test_probe_wechat_runtime_keeps_real_exception_from_multiline_traceback(self):
        traceback = "\n".join([
            "Traceback (most recent call last):",
            '  File "<frozen runpy>", line 198, in _run_module_as_main',
            '  File "<frozen runpy>", line 88, in _run_code',
            '  File "C:\\tools\\wechat-cli.exe\\__main__.py", line 12, in <module>',
            "    from sre_constants import _NamedIntConstant",
            "AssertionError: SRE module mismatch",
        ])
        proc = Mock(returncode=1, stdout="", stderr=traceback)
        with patch.object(onboarding, "run_process_tree", return_value=proc):
            result = onboarding.probe_wechat_runtime(cli_path=str(self.cli))
        self.assertFalse(result["ready"])
        self.assertIn("AssertionError: SRE module mismatch", result["reason"])
        self.assertNotIn("<frozen runpy>", result["reason"])

    # --- 4. save_step("messages", ...) 持久化过滤配置 -------------------------
    def test_save_messages_persists_filters_and_scheduled_auto_bind(self):
        with patch.object(onboarding, "discover_wechat", return_value=str(self.cli)):
            result = onboarding.save_step("messages", {
                "wechat": True, "automation": True, "frequency": "manual",
                "dynamic_groups": False, "dynamic_context": False,
                "exclude_group_keywords": "广告，通知, 广告",
                "sessions": "项目群, 家人群",
                "scheduled_auto_bind": True,
            })
        self.assertTrue(result["wechat"])
        self.assertFalse(result["fallback"])

        filters = onboarding.wechat_filter_config()
        self.assertFalse(filters["dynamic_groups"])
        self.assertFalse(filters["dynamic_context"])
        self.assertEqual(filters["exclude_group_keywords"], ["广告", "通知"])
        self.assertEqual(filters["sessions"], ["项目群", "家人群"])
        self.assertTrue(filters["scheduled_auto_bind"])

        saved = onboarding.load_json(onboarding.wechat_config_path())
        self.assertEqual(saved["cli_path"], str(self.cli))
        self.assertFalse(saved["dynamic_groups"]["enabled"])

        preferences = onboarding.settings()
        self.assertTrue(preferences["scheduled_auto_bind"])
        self.assertTrue(preferences["wechat"])

    def test_save_fixed_schedule_uses_minute_precise_fields_over_legacy_aliases(self):
        with patch.object(onboarding, "discover_wechat", return_value=str(self.cli)):
            result = onboarding.save_step("messages", {
                "wechat": True, "schedule_mode": "fixed_times", "fixed_times": ["09:15", "20:35"],
                "frequency": "custom", "custom_mode": "fixed",
            })
        self.assertEqual(result["fixed_times"], ["09:15", "20:35"])
        self.assertEqual(onboarding.wechat_schedule_config()["fixed_times"], ["09:15", "20:35"])

    # --- 5. run_scheduled_wechat 部分失败容错 ---------------------------------
    def run_scheduled_fixture(self, now, follow_up, code, payload=None):
        def collect(_args):
            if code == 124:
                from collect_deadline import CollectionTimeout
                raise CollectionTimeout()
            collector.print(json.dumps(payload))
            return code

        with (patch.object(onboarding, "TEST_MODE", False),
              patch.object(collector, "_run_collection", side_effect=collect)):
            return onboarding.run_scheduled_wechat(now, follow_up)

    def test_scheduled_partial_failure_advances_slot_and_follows_up(self):
        onboarding.update_settings(wechat=True, frequency="two_hours",
                                   wechat_automation=True, wechat_schedule_slot="",
                                   brief_mode="daily")
        now = dt.datetime(2031, 5, 1, 10, 0, 0)
        follow_up = Mock()
        partial = {"ok": False, "total_messages": 7, "errors_count": 2, "md_path": "fixture.md"}
        code = self.run_scheduled_fixture(now, follow_up, 1, partial)

        self.assertEqual(code, 1)
        follow_up.assert_called_once_with(partial)
        preferences = onboarding.settings()
        self.assertEqual(preferences["wechat_schedule_slot"], "2031-05-01 10")
        record = preferences["wechat_last_schedule"]
        self.assertEqual(record["at"], "2031-05-01 10:00:00")
        self.assertEqual(record["code"], 1)
        self.assertEqual(record["total_messages"], 7)
        self.assertEqual(record["errors_count"], 2)
        self.assertTrue(record["error"])

    def test_scheduled_total_failure_records_state_without_follow_up(self):
        onboarding.update_settings(wechat=True, frequency="two_hours",
                                   wechat_automation=True, wechat_schedule_slot="",
                                   brief_mode="daily")
        now = dt.datetime(2031, 5, 1, 12, 0, 0)
        follow_up = Mock()
        failed = {"ok": False, "total_messages": 0, "errors_count": 1, "error": "网络错误"}
        code = self.run_scheduled_fixture(now, follow_up, 1, failed)

        self.assertEqual(code, 1)
        follow_up.assert_not_called()
        preferences = onboarding.settings()
        self.assertEqual(preferences["wechat_schedule_slot"], "2031-05-01 12")
        record = preferences["wechat_last_schedule"]
        self.assertEqual(record["total_messages"], 0)
        self.assertEqual(record["error"], "网络错误")
        self.assertIsNone(self.run_scheduled_fixture(now + dt.timedelta(seconds=20), follow_up, 1, failed))

    def test_scheduled_timeout_advances_slot_without_follow_up(self):
        onboarding.update_settings(wechat=True, frequency="two_hours",
                                   wechat_automation=True, wechat_schedule_slot="",
                                   brief_mode="daily")
        now = dt.datetime(2031, 5, 1, 16, 0, 0)
        follow_up = Mock()
        code = self.run_scheduled_fixture(now, follow_up, 124)

        self.assertEqual(code, 124)
        follow_up.assert_not_called()
        preferences = onboarding.settings()
        self.assertEqual(preferences["wechat_schedule_slot"], "2031-05-01 16")
        self.assertEqual(preferences["wechat_last_schedule"]["code"], 124)
        self.assertIn("30 分钟", preferences["wechat_last_schedule"]["error"])

    def test_scheduled_success_advances_slot_and_follows_up(self):
        onboarding.update_settings(wechat=True, frequency="two_hours",
                                   wechat_automation=True, wechat_schedule_slot="",
                                   brief_mode="daily")
        now = dt.datetime(2031, 5, 1, 14, 0, 0)
        follow_up = Mock()
        collected = {"ok": True, "total_messages": 2, "errors_count": 0}
        code = self.run_scheduled_fixture(now, follow_up, 0, collected)

        self.assertEqual(code, 0)
        follow_up.assert_called_once_with(collected)
        preferences = onboarding.settings()
        self.assertEqual(preferences["wechat_schedule_slot"], "2031-05-01 14")
        self.assertEqual(preferences["wechat_last_schedule"]["code"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
