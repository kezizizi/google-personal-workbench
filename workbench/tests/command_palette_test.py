"""命令面板与提议卡（#59）：假模型只产生提议、应用后才写入、上下文解析、未答复提议进收件箱。

模型一律是 patch 出来的假回复，不连接任何真实模型或网络；数据在临时目录里。
"""

import json
import os
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

ROOT = Path(__file__).resolve().parents[2]
os.environ.update(WORKBENCH_MODE="test", WORKBENCH_PORT="19127")
sys.path[:0] = [str(ROOT / "workbench"), str(ROOT)]

import assistant_chat  # noqa: E402
import inbox  # noqa: E402
import llm_service as llm  # noqa: E402
import server  # noqa: E402
import store_fixtures  # noqa: E402
from split_patch import patch_server  # noqa: E402


class CommandPaletteTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.data = Path(stack.enter_context(temp_directory()))
        for name, path in {
            "DATA_DIR": self.data, "BRIEFS_DIR": self.data / "briefs", "WECHAT_DIR": self.data / "wechat",
            "USER_PROFILE_MD": self.data / "00_profile" / "USER_PROFILE.md",
            "CHAT_HISTORY_JSON": self.data / "01_state" / "chat_history.json",
            "MEMORY_MD": self.data / "00_profile" / "MEMORY.md",
        }.items():
            stack.enter_context(patch_server(name, path))
        stack.enter_context(store_fixtures.isolated_store(self.data / "store"))
        self.handler = Mock(spec=server.WorkbenchHandler)
        store_fixtures.seed(projects={"projects": [
            {"id": "paper", "name": "论文初稿", "status": "in_progress", "completed": ["原有进展"]},
            {"id": "other", "name": "报销", "status": "in_progress", "completed": []}]})
        self.store = store_fixtures.default_store()

    def chat(self, calls, message="帮我改一下", context=None, final="好的"):
        tools = [{"id": f"call-{index}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                 for index, (name, args) in enumerate(calls)]
        native = llm.ModelReply("", message={"role": "assistant", "content": None, "tool_calls": tools})
        with patch_server("call_llm_with_meta", side_effect=[(True, native, "fixture"), (True, final, "fixture")]) as call:
            server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": message, **({"context": context} if context else {})})
        return self.handler.send_json.call_args.args[1], call

    def progress(self, card_id):
        return next(card for card in store_fixtures.projects()["projects"] if card["id"] == card_id)["completed"]

    def test_identity_profile_migration_proposal_and_analysis(self):
        legacy = self.data / "00_profile" / "USER_PROFILE.md"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("未确认的旧画像", encoding="utf-8")
        get_profile = getattr(server.GET_ROUTES.get("/api/identity-profile"), "__call__", None)
        self.assertIsNotNone(get_profile, "设置页需要读取档案和迁移草稿")
        get_profile(self.handler, None, None)
        initial = self.handler.send_json.call_args.args[1]
        self.assertEqual(initial["legacy_draft"], "未确认的旧画像")
        self.assertEqual(initial["profile"]["names"], [])
        profile = {"names": ["实验员甲"], "roles": ["协调员"], "organizations": ["示例实验室"],
                   "conversations": [{"conversation": "示例讨论组", "role": "只确认实验时间"}]}
        reply, _ = self.chat([("save_identity_profile", {"profile": profile})], message="请起草我的身份档案")
        proposal, = reply["proposals"]
        get_profile(self.handler, None, None)
        self.assertEqual(self.handler.send_json.call_args.args[1], initial)
        item = {"id": proposal["id"], "expected_revision": proposal["revision"]}
        self.assertTrue(inbox.apply_proposals(self.store, "apply", [item])[0]["ok"])
        get_profile(self.handler, None, None)
        saved = self.handler.send_json.call_args.args[1]
        self.assertEqual(saved["profile"], profile)
        self.assertEqual(legacy.read_text(encoding="utf-8"), "未确认的旧画像")
        prompt = llm._proposal_prompt(llm._proposal_context("微信归档"), "微信归档", "示例消息")
        for value in ("实验员甲", "协调员", "示例实验室", "示例讨论组", "只确认实验时间"):
            self.assertIn(value, prompt)
        self.assertNotIn("未确认的旧画像", prompt)

    def test_settings_save_makes_an_older_identity_proposal_stale(self):
        get_profile = server.GET_ROUTES["/api/identity-profile"]
        save_profile = server.POST_ROUTES["/api/identity-profile"].handler
        get_profile(self.handler, None, None)
        initial = self.handler.send_json.call_args.args[1]
        base = initial["profile"]
        reply, _ = self.chat([("save_identity_profile", {"profile": {**base, "names": ["草稿称呼"]}})])
        proposal, = reply["proposals"]
        save_profile(self.handler, None, {"profile": {**base, "names": [" 确认称呼 ", "确认称呼"]},
                                         "expected_revision": initial["revision"]})
        status, saved = self.handler.send_json.call_args.args
        self.assertEqual(status, 200)
        self.assertEqual(saved["profile"]["names"], ["确认称呼"])
        item = {"id": proposal["id"], "expected_revision": proposal["revision"]}
        result, = inbox.apply_proposals(self.store, "apply", [item])
        self.assertFalse(result["ok"])
        self.assertIn("档案已更新", result["error"])
        save_profile(self.handler, None, {"profile": base, "expected_revision": initial["revision"]})
        self.assertEqual(self.handler.send_json.call_args.args[0], 409)
        get_profile(self.handler, None, None)
        self.assertEqual(self.handler.send_json.call_args.args[1], saved)

    def test_write_tools_only_propose_until_applied(self):
        reply, call = self.chat([("update_card", {"card_id": "paper", "add_progress": "写完第二章", "reason": "用户说写完了"})])
        self.assertEqual(len(reply["proposals"]), 1)
        proposal = reply["proposals"][0]
        self.assertEqual((proposal["state"], proposal["where"], proposal["tool"]), ("pending", "palette", "update_card"))
        self.assertEqual(proposal["reason"], "用户说写完了")
        self.assertIn("论文初稿", proposal["summary"])
        self.assertEqual(self.progress("paper"), ["原有进展"])  # 提议不写数据
        tool_message = json.loads(call.call_args_list[1].kwargs["messages"][-1]["content"])
        self.assertTrue(tool_message["proposed"])
        result = inbox.apply_proposals(self.store, "apply", [{"id": proposal["id"], "expected_revision": proposal["revision"]}])[0]
        self.assertTrue(result["ok"], result)
        self.assertTrue(any("写完第二章" in item for item in self.progress("paper")))
        self.assertEqual(self.store.get_proposal(proposal["id"])["state"], "applied")
        activity = self.store.list_activity(card_id="paper")
        self.assertTrue(any(row["entity"] == "proposal" and row["action"] == "applied" for row in activity))

    def test_apply_is_claimed_once_and_edited_arguments_are_used_and_validated(self):
        reply, _ = self.chat([("update_card", {"card_id": "paper", "add_progress": "初稿"})])
        proposal = reply["proposals"][0]
        bad = inbox.apply_proposals(self.store, "apply", [{"id": proposal["id"], "expected_revision": proposal["revision"],
                                                           "arguments": {"card_id": "paper", "bogus": 1}}])[0]
        self.assertFalse(bad["ok"])  # 不合法的修改在占用提议之前就被拒绝
        self.assertEqual(self.store.get_proposal(proposal["id"])["state"], "pending")
        item = {"id": proposal["id"], "expected_revision": proposal["revision"],
                "arguments": {"card_id": "paper", "add_progress": "改过的初稿进展"}}
        self.assertTrue(inbox.apply_proposals(self.store, "apply", [item])[0]["ok"])
        again = inbox.apply_proposals(self.store, "apply", [item])[0]
        self.assertFalse(again["ok"])  # 已应用，不会再执行一次
        joined = "".join(self.progress("paper"))
        self.assertIn("改过的初稿进展", joined)
        self.assertEqual(joined.count("进展"), joined.count("改过的初稿进展") + joined.count("原有进展"))

    def test_this_card_resolves_from_context_and_unknown_cards_are_not_guessed(self):
        context = {"view": "board", "card_id": "paper"}
        reply, _ = self.chat([("update_card", {"card_id": "current", "add_progress": "补了实验"}),
                              ("update_card", {"add_progress": "省略编号也指当前卡"})], context=context)
        self.assertEqual([row["card_id"] for row in reply["proposals"]], ["paper", "paper"])
        self.assertTrue(all(row["card_name"] == "论文初稿" for row in reply["proposals"]))
        # 上下文里的卡片编号不存在：丢弃，助手得到“没有打开的卡片”，不乱猜成别的卡。
        reply, call = self.chat([("update_card", {"card_id": "current", "add_progress": "x"})],
                                context={"view": "board", "card_id": "missing"})
        self.assertEqual(reply["proposals"], [])
        tool_message = json.loads(call.call_args_list[1].kwargs["messages"][-1]["content"])
        self.assertFalse(tool_message["ok"])
        self.assertEqual(len(self.store.list_proposals()), 2)
        reply, _ = self.chat([("update_card", {"add_progress": "没有上下文"})])
        self.assertEqual(reply["proposals"], [])
        # 提示词里带着当前卡片、日历区间与收件箱选中项。
        ctx = assistant_chat.clean_context({"view": "calendar", "card_id": "other", "calendar_range": {"start": "2031-05-05", "end": "2031-05-11"},
                                            "inbox_selection": ["abc", 3], "junk": "x"})
        self.assertEqual(ctx, {"view": "calendar", "card_id": "other", "card_name": "报销",
                               "calendar_range": {"start": "2031-05-05", "end": "2031-05-11"}, "inbox_selection": ["abc"]})
        prompt = assistant_chat._context_prompt(ctx)
        self.assertIn("报销", prompt)
        self.assertIn("2031-05-05", prompt)

    def test_unanswered_proposals_move_to_the_inbox_when_the_palette_closes(self):
        reply, _ = self.chat([("update_card", {"card_id": "paper", "add_progress": "a"}),
                              ("save_memory", {"content": "喜欢早上开会"})])
        first, second = reply["proposals"]
        self.assertEqual(inbox.pending_count(self.store), 0)  # 还在面板里，不算收件箱
        self.assertEqual(inbox.build_queue(self.store, item_type="proposal")["items"], [])
        inbox.apply_proposals(self.store, "dismiss", [{"id": first["id"], "expected_revision": first["revision"]}])
        moved = inbox.apply_proposals(self.store, "defer", None)[0]["moved"]
        self.assertEqual(moved, 1)  # 只有没答复的那条
        queue = inbox.build_queue(self.store, item_type="proposal")
        self.assertEqual([item["id"] for item in queue["items"]], [second["id"]])
        self.assertEqual(inbox.pending_count(self.store), 1)
        self.assertEqual(self.progress("paper"), ["原有进展"])
        self.assertFalse(assistant_chat.MEMORY_MD.exists())
        item = queue["items"][0]["proposal"]
        self.assertTrue(inbox.apply_proposals(self.store, "apply", [{"id": item["id"], "expected_revision": item["revision"]}])[0]["ok"])
        self.assertIn("喜欢早上开会", assistant_chat.MEMORY_MD.read_text(encoding="utf-8"))
        self.assertEqual(inbox.pending_count(self.store), 0)
        handled = inbox.build_queue(self.store, item_type="proposal", state="handled")["items"]
        self.assertEqual({row["state"] for row in handled}, {"applied", "dismissed"})

    def test_failed_apply_stays_pending_with_reason(self):
        reply, _ = self.chat([("upsert_schedule", {"action": "update", "id": "nope", "name": "不存在的日程"})])
        proposal = reply["proposals"][0]
        result = inbox.apply_proposals(self.store, "apply", [{"id": proposal["id"], "expected_revision": proposal["revision"]}])[0]
        self.assertFalse(result["ok"])
        stored = self.store.get_proposal(proposal["id"])
        self.assertEqual(stored["state"], "pending")
        self.assertTrue(stored["error"])

    def test_dispatch_grant_tools_are_not_turned_into_proposals(self):
        import workbench_tools
        names = {tool.name for tool in workbench_tools.tools_for([workbench_tools.SCOPE_WRITE]) if tool.writes}
        self.assertTrue({"append_progress", "update_steps"} <= names)
        self.assertFalse(names & assistant_chat._ASSISTANT_WRITE_TOOLS)


if __name__ == "__main__":
    unittest.main()
