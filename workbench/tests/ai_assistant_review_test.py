"""Phase 1 regressions using isolated data and synthetic provider responses."""

import io
import json
import os
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

ROOT = Path(__file__).resolve().parents[2]
os.environ.update(WORKBENCH_MODE="test", WORKBENCH_PORT="19126")
sys.path[:0] = [str(ROOT / "workbench"), str(ROOT)]

import llm_service as llm
import onboarding
import server
import assistant_chat  # noqa: E402
import local_schedules  # noqa: E402
import overview  # noqa: E402
from split_patch import patch_server, patch_server_multiple  # noqa: E402
import store_fixtures  # noqa: E402


class ProviderTests(unittest.TestCase):
    def test_gemini_403_returns_error_and_cools_down(self):
        error = HTTPError("https://example.test", 403, "Forbidden", {}, io.BytesIO(b"Free tier is not available"))
        with patch.dict(llm._GEMINI_COOLDOWN), patch("urllib.request.urlopen", side_effect=error) as opener:
            def call():
                return llm._call_gemini_rest_with_model("fixture", "synthetic-key", opener=opener)

            self.assertIn("HTTP 403", call()[1])
            self.assertFalse(call()[0])
            opener.assert_called_once()

    def test_private_local_provider_routes_without_key_and_records_status(self):
        for provider, endpoint in (("Ollama", ""), ("LM Studio", ""), ("OpenAI 兼容", "http://localhost:9000/v1")):
            with (
                self.subTest(provider=provider),
                patch.object(llm, "TEST_MODE", False),
                patch.dict(os.environ, {"OPENAI_MODEL": "", "WORKBENCH_LLM_PROVIDER": ""}),
                patch.object(llm, "get_gemini_api_key", return_value=""),
                patch.object(llm, "get_coding_plan_api_key", return_value=""),
                patch.object(onboarding, "settings", return_value={
                    "builtin_provider": provider, "builtin_model": "fixture-model", "custom_api": endpoint}),
                patch.object(onboarding, "credential_names", return_value=[]),
                patch.object(onboarding, "generate_for_provider", return_value=(True, "回答", "fixture-model")) as generate,
            ):
                self.assertEqual(llm.call_llm_with_meta("问题"), (True, "回答", "fixture-model"))
                generate.assert_called_once()
                self.assertEqual(llm.effective_model_label(), f"{provider} · fixture-model")
                status = llm.get_last_llm_status()
                self.assertEqual((status["provider"], status["model"], status["ok"]), (provider, "fixture-model", True))
                self.assertGreaterEqual(status["duration_ms"], 0)
                self.assertTrue(status["at"])

    def test_local_credentials_probe_and_save_without_key(self):
        for provider, endpoint in (("Ollama", ""), ("LM Studio", ""), ("OpenAI 兼容", "http://127.0.0.1:9000/v1")):
            with (
                self.subTest(provider=provider),
                patch.object(onboarding, "TEST_MODE", False),
                patch.object(onboarding, "credential", return_value=""),
                patch.object(onboarding, "save_credential") as save_key,
                patch.object(onboarding, "update_settings") as save_config,
                patch("urllib.request.build_opener") as opener,
            ):
                response = opener.return_value.open.return_value.__enter__.return_value
                response.status = 200
                result = onboarding.save_step("credential", {
                    "provider": provider, "builtin_model": "fixture-model", "custom_api": endpoint})
                self.assertTrue(result["saved"])
                self.assertEqual(save_config.call_args.kwargs["builtin_provider"], provider)
                self.assertIsNone(opener.return_value.open.call_args.args[0].get_header("Authorization"))
                save_key.assert_not_called()

    def test_native_tool_round_trip_for_each_protocol(self):
        tools = [{"type": "function", "function": {"name": "list_cards", "parameters": {"type": "object"}}}]
        messages = [{"role": "system", "content": "规则"}, {"role": "user", "content": "列出卡片"}]
        cases = {
            "OpenAI 兼容": ({"choices": [{"message": {"tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "list_cards", "arguments": "{}"}}]}}]},
                {"choices": [{"message": {"content": "卡片一"}}]}),
            "Claude": ({"content": [{"type": "tool_use", "id": "call_1", "name": "list_cards", "input": {}}]},
                {"content": [{"type": "text", "text": "卡片一"}]}),
            "Gemini": ({"candidates": [{"content": {"role": "model", "parts": [
                {"functionCall": {"name": "list_cards", "args": {}}, "thoughtSignature": "fixture"}]}}]},
                {"candidates": [{"content": {"parts": [{"text": "卡片一"}]}}]}),
        }
        for provider, (first, second) in cases.items():
            with (
                self.subTest(provider=provider),
                patch.object(llm, "TEST_MODE", False),
                patch.object(onboarding, "TEST_MODE", False),
                patch.object(onboarding, "settings", return_value={
                    "builtin_provider": provider, "builtin_model": "fixture-model"}),
                patch.object(onboarding, "credential_names", return_value=[provider]),
                patch.object(onboarding, "credential", return_value="fixture-key"),
                patch("urllib.request.build_opener") as opener,
            ):
                send = opener.return_value.open
                send.return_value.__enter__.side_effect = [
                    io.BytesIO(json.dumps(payload).encode()) for payload in (first, second)]
                ok, reply, _ = llm.call_llm_with_meta(messages=messages, tools=tools)
                self.assertTrue(ok, reply)
                call = reply.tool_calls[0]
                self.assertEqual(call["function"]["name"], "list_cards")
                ok, answer, _ = llm.call_llm_with_meta(messages=[
                    *messages, reply.message,
                    {"role": "tool", "tool_call_id": call["id"], "content": "{\"cards\": []}"},
                ], tools=tools)
                self.assertTrue(ok, answer)
                self.assertEqual(answer, "卡片一")
                payload = json.loads(send.call_args.args[0].data)
                if provider == "Gemini":
                    self.assertEqual(payload["contents"][1]["parts"][0]["thoughtSignature"], "fixture")
                    self.assertEqual(payload["contents"][2]["parts"][0]["functionResponse"]["name"], "list_cards")
                elif provider == "Claude":
                    self.assertEqual(payload["system"], "规则")
                    self.assertEqual(payload["messages"][-1]["content"][0]["tool_use_id"], "call_1")
                else:
                    self.assertEqual(payload["messages"][-1]["tool_call_id"], "call_1")

    def test_explicit_tools_rejection_is_marked_separately_from_auth_error(self):
        for code, body, supported in (
            (400, b"This model does not support tools", False),
            (401, b"Invalid token", True),
        ):
            error = HTTPError("https://example.test", code, "fixture", {}, io.BytesIO(body))
            with self.subTest(code=code), patch("urllib.request.build_opener") as opener:
                opener.return_value.open.side_effect = error
                ok, reply, _ = llm.call_openai_compatible(
                    "", "https://example.test/v1", "fixture", "", 1,
                    messages=[{"role": "user", "content": "fixture"}], tools=[{"type": "function"}])
                self.assertFalse(ok)
                self.assertEqual(getattr(reply, "tools_supported", True), supported)
                if code == 401:
                    self.assertIn("认证", reply)


    def test_gemini_invalid_key_and_single_attempt(self):
        for code, body, authentication in (
            (400, b'{"error":{"reason":"API_KEY_INVALID"}}', True),
            (503, b'{"error":{"message":"fixture overload"}}', False),
        ):
            with self.subTest(code=code):
                opener = Mock(side_effect=HTTPError("https://example.test", code, "fixture", {}, io.BytesIO(body)))
                ok, reply, _ = llm._call_gemini_rest_with_model(
                    "fixture", "fixture-noncredential", opener=opener, single_attempt=True)
                self.assertFalse(ok)
                self.assertEqual(reply.error_kind == "auth", authentication)
                self.assertIn(f"HTTP {code}", reply)
                opener.assert_called_once()


class ProposalTests(unittest.TestCase):
    def test_public_keeps_all_candidates_and_normalizes_schedule_values(self):
        rows = [{"summary": f"事项{i}", "due_at": "2031-04-06T10:00:00+08:00"} for i in range(12)]
        rows.extend([
            {"summary": "会议", "kind": "event", "container_name": "个人安排", "start_at": "2031-04-06 10:30+08:00",
             "end_at": "2031-04-06 09:00+08:00"},
            {"summary": "无效日期", "due_at": "2031-02-30"},
        ])
        ok, proposals, error = llm._parse_proposal_payload(json.dumps({"proposals": rows}))
        self.assertTrue(ok, error)
        self.assertEqual(len(proposals), 14)
        self.assertEqual(proposals[0]["due_at"], "2031-04-06T10:00:00+08:00")
        event = proposals[-2]
        self.assertEqual(event["start_at"], "2031-04-06T10:30:00+08:00")
        # Candidates retain the source time for review. Adoption validates the interval.
        self.assertEqual(event["end_at"], "2031-04-06T09:00:00+08:00")
        self.assertEqual(proposals[-1]["due_at"], "")

    def test_analysis_sees_goal_and_background_for_append(self):
        with (
            patch.object(llm.Store, "list_cards", return_value=[
                {"id": "fixture", "name": "提交材料", "status": "active", "goal": "核对名单", "background": "学院通知"}]),
            patch.object(llm.Store, "list_categories", return_value=[]),
            patch.object(llm, "call_analysis_model", return_value=('{"proposals":[]}', "fixture")) as call,
        ):
            self.assertTrue(llm.analyze_text_to_proposals("提交周报", "手动粘贴文本")["ok"])
        self.assertIn("核对名单", call.call_args.args[0])
        self.assertIn("学院通知", call.call_args.args[0])

class AssistantTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.data = Path(stack.enter_context(temp_directory()))
        for name, path in {
            "DATA_DIR": self.data, "BRIEFS_DIR": self.data / "briefs",
            "WECHAT_DIR": self.data / "wechat",
            "CHAT_HISTORY_JSON": self.data / "01_state" / "chat_history.json",
            "MEMORY_MD": self.data / "00_profile" / "MEMORY.md",
        }.items():
            stack.enter_context(patch_server(name, path))
        stack.enter_context(store_fixtures.isolated_store(self.data / "store"))
        settings = self.data / "settings.json"
        stack.enter_context(patch.object(onboarding, "SETTINGS", settings))
        self.handler = Mock(spec=server.WorkbenchHandler)

    def test_chat_tool_round_trip_persists_visible_turns_and_uses_history(self):
        store_fixtures.seed(projects={"projects": [{"id": "fixture", "name": "示例事项"}]})
        tool = {"id": "c1", "type": "function", "function": {"name": "list_cards", "arguments": "{}"}}
        native = llm.ModelReply("", message={"role": "assistant", "content": None, "tool_calls": [tool]})
        with patch_server("call_llm_with_meta", side_effect=[
            (True, native, "fixture"), (True, "查到了", "fixture"), (True, "上一件事", "fixture"),
        ]) as call:
            server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "有哪些卡片？"})
            tool_result = call.call_args_list[1].kwargs["messages"][-1]
            self.assertEqual(tool_result["role"], "tool")
            self.assertIn("示例事项", tool_result["content"])
            server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "上一件是什么？"})
        history = server.load_json(self.data / "01_state/chat_history.json")["messages"]
        self.assertEqual([row["role"] for row in history], ["user", "assistant", "user", "assistant"])
        self.assertEqual(call.call_args.kwargs["messages"][-2]["content"], "查到了")
        server.WorkbenchHandler.handle_chat_clear(self.handler, {})
        self.assertEqual(server.load_json(self.data / "01_state/chat_history.json")["messages"], [])

    def test_chat_falls_back_with_brief_and_safe_latest_wechat_then_reports_errors(self):
        overview.BRIEFS_DIR.mkdir()
        (overview.BRIEFS_DIR / "2030-01-01_human.md").write_text("合成简报", encoding="utf-8")
        overview.WECHAT_DIR.mkdir()
        (overview.WECHAT_DIR / "fixture_wechat_raw.md").write_text("合成微信摘要", encoding="utf-8")
        with patch_server("call_llm_with_meta", side_effect=[
            (False, llm.tool_rejection(), ""), (True, "回答", "fixture"), (False, "模型请求超时", ""),
            (False, "模型请求超时", ""),
        ]) as call:
            server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "今天如何？"})
            reply = self.handler.send_json.call_args.args[1]
            self.assertEqual(reply["mode"], "context_fallback")
            context = call.call_args.kwargs["messages"][0]["content"]
            self.assertIn("合成简报", context)
            self.assertIn("合成微信摘要", context)
            self.assertFalse(call.call_args.kwargs.get("tools"))
            server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "再查一下"})
            self.assertIn("超时", self.handler.send_json.call_args.args[1]["error"])

    def test_memory_endpoint_and_tool_share_profile_file_and_preserve_legacy_profile(self):
        legacy = self.data / "00_profile" / "USER_PROFILE.md"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("# 未确认档案样本", encoding="utf-8")
        server.WorkbenchHandler.handle_memory_save(self.handler, {"content": "# 我的记忆"})
        self.assertTrue(self.handler.send_json.call_args.args[1]["ok"])
        tool = {"id": "c1", "type": "function", "function": {
            "name": "save_memory", "arguments": '{"content":"周五整理周报"}'}}
        native = llm.ModelReply("", message={"role": "assistant", "content": None, "tool_calls": [tool]})
        with patch_server("call_llm_with_meta", side_effect=[
            (True, native, "fixture"), (True, "已保存", "fixture"),
        ]) as call:
            server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "请记住：周五整理周报"})
        # save_memory 改为提议写入全局派单偏好：记忆文件保持原样不被改写。
        self.assertNotIn("周五整理周报", (self.data / "00_profile/MEMORY.md").read_text(encoding="utf-8"))
        self._apply_all()
        doc = (self.data / "00_profile/MEMORY.md").read_text(encoding="utf-8")
        self.assertIn("我的记忆", doc)
        self.assertNotIn("周五整理周报", doc)
        self.assertEqual([row["content"] for row in store_fixtures.default_store().list_dispatch_preferences(states=("active",))],
                         ["周五整理周报"])
        server.WorkbenchHandler.handle_memory_get(self.handler)
        mem_res = self.handler.send_json.call_args.args[1]
        self.assertIn("我的记忆", mem_res["content"])
        self.assertFalse(mem_res["dismissed"])
        onboarding.save_step("dismiss-legacy-memory", {})
        server.WorkbenchHandler.handle_memory_get(self.handler)
        self.assertTrue(self.handler.send_json.call_args.args[1]["dismissed"])
        self.assertEqual(legacy.read_text(encoding="utf-8"), "# 未确认档案样本")
        self.assertNotIn("未确认档案样本", call.call_args.kwargs["messages"][0]["content"])

    def test_wechat_tool_rejects_protected_absolute_and_traversal_paths_before_read(self):
        original_open = Path.open

        def guarded_open(path, *args, **kwargs):
            """Allow normal IO, but fail loudly if a protected wechat path is opened."""
            if "wechat_raw" in str(path):
                raise AssertionError("invalid path was opened")
            return original_open(path, *args, **kwargs)

        for filename in ("restricted/private_wechat_raw.md", "../outside_wechat_raw.md",
                         str(self.data / "outside_wechat_raw.md")):
            with self.subTest(filename=filename):
                tool = {"id": "c1", "type": "function", "function": {
                    "name": "read_wechat_log", "arguments": json.dumps({"filename": filename})}}
                native = llm.ModelReply("", message={"role": "assistant", "content": None, "tool_calls": [tool]})
                with (
                    patch_server("call_llm_with_meta", side_effect=[
                        (True, native, "fixture"), (True, "没有该记录", "fixture"),
                    ]) as call,
                    patch.object(Path, "open", autospec=True, side_effect=guarded_open) as opened,
                ):
                    server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "读记录"})
                    self.assertIn("error", json.loads(call.call_args.kwargs["messages"][-1]["content"]))
                    # Only the atomic persistence path can open a file in this turn.
                    self.assertFalse(any("wechat_raw" in str(entry) for entry in opened.call_args_list))


    def _apply_all(self):
        import inbox
        store = store_fixtures.default_store()
        rows = store.list_proposals(state="pending")
        results = inbox.apply_proposals(store, "apply", [{"id": row["id"], "expected_revision": row["revision"]} for row in rows])
        return rows, results

    def _chat_tools(self, calls, question="请更新示例事项", answer=(True, "已处理", "fixture")):
        tools = [{"id": f"fixture-{i}", "function": {"name": name, "arguments": json.dumps(args)}}
                 for i, (name, args) in enumerate(calls)]
        native = llm.ModelReply("", message={"role": "assistant", "tool_calls": tools})
        with patch_server("call_llm_with_meta", side_effect=[
            (True, native, "fixture"), answer, (True, "降级回答", "fixture"),
        ]) as call:
            server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": question})
        messages = call.call_args_list[1].kwargs["messages"]
        return [json.loads(message["content"]) for message in messages if message["role"] == "tool"], call

    def test_controlled_write_tools_and_completed_alias(self):
        store_fixtures.seed(projects={"projects": [{
            "id": "fixture", "name": "示例卡片", "status": "in_progress",
            "completed": ["原有进展"], "next_actions": ["原有步骤"], "blockers": ["原有卡点"],
        }]})
        with patch_server("_brief_context", return_value=([], [], {"items": []}, [], [], "")), \
                patch.object(onboarding, "collect_wechat") as collect:
            results, _ = self._chat_tools([
                ("get_card_detail", {"card_id": "fixture"}),
                ("update_card", {"card_id": "fixture", "background": "示例背景", "goal": "示例目标",
                                 "add_progress": "新增进展"}),
                ("update_card", {"card_id": "fixture", "action_graph": {"nodes": [], "allow_empty_graph": True},
                                 "confirm": True}),
                ("update_card", {"card_id": "fixture", "action": "delete", "confirm": True}),
                ("update_card", {"card_id": "fixture", "status": "archived", "confirm": True}),
                ("upsert_schedule", {"id": "fixture-task", "action": "create", "name": "示例待办", "kind": "task"}),
                ("upsert_schedule", {"id": "fixture-task", "action": " delete "}),
                ("collect_wechat", {}),
            ])
            detail, updated, clear, deletion, archive, created, remove, collect_request = results
            self.assertEqual(detail["completed"], ["原有进展"])
            self.assertEqual(detail["progress"], detail["completed"])
            # 写操作只产生提议：应用之前卡片与日程都没有变。
            for response in (updated, created, collect_request):
                self.assertTrue(response["proposed"])
            for response in (clear, deletion, archive, remove):
                self.assertTrue(response["requires_confirmation"])
            self.assertTrue(all("新增进展" not in item for item in store_fixtures.projects()["projects"][0]["completed"]))
            self.assertEqual(server.load_local_schedules(), [])
            collect.assert_not_called()
            rows, results = self._apply_all()
            self.assertEqual([row["tool"] for row in rows], ["update_card", "upsert_schedule", "collect_wechat"])
            self.assertEqual([item["ok"] for item in results], [True, True, False])  # 微信采集未启用：应用失败并保持待答复
            self.assertEqual(results[2]["proposal"]["state"], "pending")
            collect.assert_not_called()
            card = store_fixtures.projects()["projects"][0]
            self.assertEqual(card["status"], "in_progress")
            from action_graph import card_step_fields
            self.assertNotIn("next_actions", card)
            self.assertEqual(card_step_fields(card)["next_actions"], ["原有步骤"])
            self.assertTrue(any("新增进展" in item for item in card["completed"]))
            self.assertEqual(server.load_local_schedules()[0]["id"], "fixture-task")
            activity = store_fixtures.default_store().list_activity(card_id="fixture")
            self.assertTrue(any(row.get("entity") == "proposal" and row.get("action") == "applied" for row in activity))
            results, _ = self._chat_tools([
                ("upsert_schedule", {"id": "fixture-task", "action": "complete"}),
                ("upsert_schedule", {"id": "fixture-task", "action": "delete", "confirm": True}),
                ("update_card", {"card_id": "fixture", "action_graph": {"nodes": []}, "allow_empty_graph": True}),
            ], question="请完成并删除示例待办")
            self.assertTrue(results[0]["proposed"])
            self.assertTrue(results[1]["requires_confirmation"])
            self.assertTrue(results[2]["requires_confirmation"])
            self.assertNotEqual(server.load_local_schedules()[0].get("status"), "done")
            self._apply_all()
            self.assertEqual(server.load_local_schedules()[0]["status"], "done")
            results, _ = self._chat_tools([
                ("upsert_schedule", {"id": "fixture-task", "action": "update", "status": "archived",
                                     "confirm": True}),
                ("update_card", {"card_id": "fixture", "action_graph": {"nodes": [], "allow_empty_graph": True},
                                 "confirm": True}),
            ])
            self.assertTrue(all(result["requires_confirmation"] for result in results))
            self.assertEqual(server.load_local_schedules()[0]["status"], "done")
            results, _ = self._chat_tools([
                ("update_card", {"card_id": "fixture", "status": "archived", "actor": "user", "confirm": True}),
            ])
            self.assertEqual(results, [])
            self.assertEqual(self.handler.send_json.call_args.args[1]["mode"], "context_fallback")
            self.assertEqual(store_fixtures.projects()["projects"][0]["status"], "in_progress")
            with patch_server("generate_daily_brief", return_value={"ok": True}) as refresh:
                results, _ = self._chat_tools([("refresh_brief", {})])
                self.assertTrue(results[0]["proposed"])
                refresh.assert_not_called()
                self._apply_all()
                refresh.assert_called_once_with("manual")

    def test_invalid_tool_turns_fall_back_before_any_write(self):
        for invalid in ({"function": {"name": "list_cards", "arguments": "{}"}},
                        {"id": "bad", "function": {"name": "list_cards", "arguments": "{broken"}},
                        {"id": "bad", "function": {"name": "missing_tool", "arguments": "{}"}}):
            with self.subTest(invalid=invalid):
                valid = {"id": "c1", "function": {"name": "save_memory", "arguments": '{"content":"每周复盘"}'}}
                native = llm.ModelReply("", message={"role": "assistant", "tool_calls": [valid, invalid]})
                with patch_server("call_llm_with_meta", side_effect=[
                    (True, native, "fixture"), (True, "降级回答", "fixture"),
                ]) as call:
                    server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "请记住：每周复盘"})
                response = self.handler.send_json.call_args.args[1]
                self.assertEqual(response["mode"], "context_fallback")
                self.assertTrue(response["fallback_reason"])
                self.assertEqual(call.call_count, 2)
                self.assertFalse(call.call_args.kwargs.get("tools"))
                self.assertFalse(assistant_chat.MEMORY_MD.exists())

    def test_non_auth_errors_preserve_first_reason_even_when_retry_fails(self):
        for reason in ("模型请求超时", "HTTP 429", "HTTP 503"):
            with self.subTest(reason=reason), patch_server("call_llm_with_meta", side_effect=[
                (False, reason, ""), (False, "降级请求失败", ""),
            ]) as call:
                server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "查询示例数据"})
                response = self.handler.send_json.call_args.args[1]
                self.assertEqual(response["mode"], "context_fallback")
                self.assertEqual(response["fallback_reason"], reason)
                self.assertEqual(response["error"], "降级请求失败")
                self.assertEqual(call.call_count, 2)
        for reason in ("HTTP 401", "HTTP 403", "尚未配置 API 密钥"):
            with self.subTest(reason=reason), patch_server("call_llm_with_meta",
                                                           return_value=(False, reason, "")) as call:
                server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "查询示例数据"})
                self.assertEqual(self.handler.send_json.call_args.args[1]["mode"], "unavailable")
                call.assert_called_once()

    def test_tool_timeout_exception_and_unreadable_snapshot_still_fall_back(self):
        with patch_server("call_llm_with_meta", side_effect=[
            TimeoutError(), (True, "降级回答", "fixture"),
        ]) as call, patch_server("_latest_wechat_excerpt", side_effect=OSError("fixture read error")):
            server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "查询示例数据"})
        response = self.handler.send_json.call_args.args[1]
        self.assertEqual(response["mode"], "context_fallback")
        self.assertIn("超时", response["fallback_reason"])
        self.assertEqual(response["reply"], "降级回答")
        self.assertFalse(call.call_args.kwargs.get("tools"))

    def test_tool_round_exhaustion_falls_back_with_write_outcome(self):
        write = {"id": "saved", "function": {"name": "save_memory", "arguments": '{"content":"每周复盘"}'}}
        reads = [{"id": f"read-{i}", "function": {"name": "list_cards", "arguments": "{}"}} for i in range(4)]
        replies = [(True, llm.ModelReply("", message={"role": "assistant", "tool_calls": [tool]}), "fixture")
                   for tool in [write, *reads]]
        with patch_server("call_llm_with_meta", side_effect=[
            *replies, (True, "降级回答", "fixture"),
        ]) as call, patch_server("atomic_write_text", wraps=server.atomic_write_text) as save:
            server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "请记住：每周复盘"})
        response = self.handler.send_json.call_args.args[1]
        self.assertEqual(response["mode"], "context_fallback")
        self.assertIn("上限", response["fallback_reason"])
        self.assertEqual(save.call_count, 0)  # 提议未应用，记忆文件没有被写
        self.assertEqual(len(store_fixtures.default_store().list_proposals(state="pending")), 1)
        self.assertFalse(call.call_args.kwargs.get("tools"))
        self.assertIn("save_memory", call.call_args.kwargs["messages"][0]["content"])

    def test_memory_is_proposed_then_written_only_after_apply(self):
        assistant_chat.MEMORY_MD.parent.mkdir(parents=True, exist_ok=True)
        assistant_chat.MEMORY_MD.write_text("旧记忆不应进入对话", encoding="utf-8")
        for question in ("今天适合每周复盘吗？", "请不要记住：每周复盘"):
            with self.subTest(question=question):
                (result,), call = self._chat_tools([("save_memory", {"content": "每周复盘"})], question=question)
                self.assertTrue(result["proposed"])
                self.assertNotIn("旧记忆不应进入对话", call.call_args_list[0].kwargs["messages"][0]["content"])
                self.assertNotIn("用户记忆：", call.call_args_list[0].kwargs["messages"][0]["content"])
        self._chat_tools([("save_memory", {"content": "叫我小高", "target": "identity_profile"})], question="记住称呼")
        proposals = store_fixtures.default_store().list_proposals(state="pending")
        self.assertEqual({row["summary"] for row in proposals}, {"提议写入全局派单偏好：每周复盘", "提议写入身份档案：叫我小高"})
        self.assertEqual(store_fixtures.default_store().list_dispatch_preferences(), [])
        self._apply_all()
        prefs_rows = store_fixtures.default_store().list_dispatch_preferences(states=("active",))
        self.assertEqual(len(prefs_rows), 1)
        self.assertEqual(prefs_rows[0]["scope"], {"kind": "global", "value": ""})
        self.assertEqual(prefs_rows[0]["content"], "每周复盘")
        self.assertIn("叫我小高", assistant_chat.identity_profile.read()["text"])
        self.assertEqual(assistant_chat.MEMORY_MD.read_text(encoding="utf-8"), "旧记忆不应进入对话")

    def test_manual_brief_refresh_replaces_today_keeps_source_and_is_debounced(self):
        store_fixtures.seed(projects={"projects": []})
        onboarding.update_settings(brief_mode="off")
        overview.BRIEFS_DIR.mkdir()
        filename = local_schedules.workbench_now().date().isoformat() + "_human.md"
        today = overview.BRIEFS_DIR / filename
        today.write_text("旧简报", encoding="utf-8")
        empty_context = ([], [], {"items": []}, [], [], "")
        with (
            patch_server("_brief_context", return_value=empty_context),
            patch_server("call_llm_with_meta", return_value=(False, "模型限流", "")) as call,
        ):
            server.WorkbenchHandler.handle_brief_refresh(self.handler, {})
            response = self.handler.send_json.call_args.args[1]
            self.assertTrue(response["ok"])
            self.assertEqual(response["brief_generation"]["mode"], "local_fallback")
            self.assertEqual(response["brief_generation"]["error"], "模型限流")
            server.WorkbenchHandler.handle_brief_refresh(self.handler, {})
            self.assertEqual(self.handler.send_json.call_args.args[1]["skipped"], "recent_attempt")
            call.assert_called_once()
        self.assertIn("## ", today.read_text(encoding="utf-8"))
        self.assertEqual(overview.build_overview()["brief_generation"], response["brief_generation"])


if __name__ == "__main__":
    unittest.main()
