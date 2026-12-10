"""助手能力（#60）：一句话记录、整理收件箱、解释、检索。模型一律是 patch 出来的假回复，数据在临时目录里。"""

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
os.environ.update(WORKBENCH_MODE="test", WORKBENCH_PORT="19128")
sys.path[:0] = [str(ROOT / "workbench"), str(ROOT)]

import assistant_chat  # noqa: E402
import inbox  # noqa: E402
import llm_service as llm  # noqa: E402
import onboarding  # noqa: E402
import server  # noqa: E402
import store_fixtures  # noqa: E402
from split_patch import patch_server  # noqa: E402
from workbench_tools import SCOPE_ASSISTANT, ToolContext, ToolError, call as call_tool  # noqa: E402

ARCHIVE = """# 微信原始聊天增量归档（不脱敏）

- **消息总数**：4 条

## 会话扫描统计
| 层级 | 会话名 | 新消息数 | 状态 |
| :--- | :--- | ---: | :--- |
| 重点 | 论文讨论组 | 2 | 正常 |
| 重点 | 私密归档群 | 1 | 正常 |
| 重点 | 内部财务群 | 1 | 正常 |

## 重点消息原文

### 论文讨论组（2 条）

- [10:00] 导师：周五之前交第二章初稿
- [10:05] 我：好的

### 私密归档群（1 条）

- [11:00] 某人：初稿的事别告诉别人

### 内部财务群（1 条）

- [12:00] 财务：初稿报销单已审
"""


class AssistantSkillsTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.data = Path(stack.enter_context(temp_directory()))
        self.wechat = self.data / "wechat"
        self.wechat.mkdir()
        for name, path in {
            "DATA_DIR": self.data, "BRIEFS_DIR": self.data / "briefs", "WECHAT_DIR": self.wechat,
            "CHAT_HISTORY_JSON": self.data / "01_state" / "chat_history.json",
            "MEMORY_MD": self.data / "00_profile" / "MEMORY.md",
        }.items():
            stack.enter_context(patch_server(name, path))
        stack.enter_context(store_fixtures.isolated_store(self.data / "store"))
        rules = self.data / "wechat-rules.json"
        rules.write_text(json.dumps({"rules": [
            {"match": "name", "value": "私密归档群", "scope": "any", "action": "archive_only"},
            {"match": "keyword", "value": "财务", "scope": "any", "action": "exclude"}]}, ensure_ascii=False), encoding="utf-8")
        stack.enter_context(patch.object(onboarding, "wechat_config_path", return_value=rules))
        (self.wechat / "2026-12-08_1000_wechat_raw.md").write_text(ARCHIVE, encoding="utf-8")
        self.handler = Mock(spec=server.WorkbenchHandler)
        store_fixtures.seed(
            projects={"categories": [{"id": "work", "name": "工作"}], "projects": [
                {"id": "paper", "name": "论文初稿", "status": "in_progress", "completed": ["原有进展"], "goal": "写完第二章"},
                {"id": "other", "name": "报销", "status": "in_progress", "completed": []}]})
        self.store = store_fixtures.default_store()

    def chat(self, calls, final="好的", message="帮我"):
        tools = [{"id": f"call-{index}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                 for index, (name, args) in enumerate(calls)]
        native = llm.ModelReply("", message={"role": "assistant", "content": None, "tool_calls": tools})
        with patch_server("call_llm_with_meta", side_effect=[(True, native, "fixture"), (True, final, "fixture")]) as call:
            server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": message})
        return self.handler.send_json.call_args.args[1], call

    def tool(self, name, args, **extra):
        return call_tool(name, args, ToolContext(scopes=frozenset({SCOPE_ASSISTANT}), extra=extra))

    def apply(self, proposal):
        return inbox.apply_proposals(self.store, "apply", [{"id": proposal["id"], "expected_revision": proposal["revision"]}])[0]

    # ---- 一句话记录

    def test_scope_rule_group_is_only_written_after_confirmation(self):
        initial = onboarding.wechat_filter_config()["rules"]
        change = {"rules": [{"match": "kind", "scope": "group", "action": "archive_only"},
                            {"match": "keyword", "scope": "group", "value": "示例项目", "action": "collect"}],
                  "reason": "只分析示例项目群"}
        reply, _ = self.chat([("propose_collection_scope", change)], message="设置微信采集范围")
        proposal, = reply["proposals"]
        self.assertEqual(onboarding.wechat_filter_config()["rules"], initial)
        self.assertTrue(self.apply(proposal)["ok"])
        saved = onboarding.wechat_filter_config()["rules"]
        self.assertEqual(saved[:len(initial)], initial)
        self.assertEqual([(row["match"], row["action"]) for row in saved[len(initial):]],
                         [("kind", "archive_only"), ("keyword", "collect")])

    def test_one_sentence_entry_is_a_correct_proposal_with_recurrence_and_card_link(self):
        reply, _ = self.chat([("create_entry", {
            "title": "组会", "start_at": "2026-12-16T15:00", "end_at": "2026-12-16T16:00",
            "recurrence": {"frequency": "weekly", "weekdays": [2]}, "card_id": "论文初稿", "reason": "用户说每周三组会"})])
        proposal = reply["proposals"][0]
        self.assertEqual(proposal["tool"], "create_entry")
        self.assertEqual(proposal["arguments"]["card_id"], "paper")  # 名称解析成编号
        self.assertIn("每周周三", proposal["summary"])
        self.assertIn("论文初稿", proposal["summary"])
        self.assertEqual(self.store.list_calendar_entries(), [])  # 提议不写数据
        result = self.apply(proposal)
        self.assertTrue(result["ok"], result)
        (entry,) = self.store.list_calendar_entries()
        self.assertEqual((entry["title"], entry["card_id"], entry["start_at"][:16]), ("组会", "paper", "2026-12-16T15:00"))
        self.assertEqual(entry["recurrence"]["weekdays"], [2])
        occurrences = self.store.list_calendar_occurrences("2026-12-14", "2026-12-28")
        self.assertEqual(len([row for row in occurrences if row.get("title") == "组会"]), 2)

    def test_task_with_monthly_recurrence_and_current_card(self):
        self.handler.reset_mock()
        proposal = self.tool("create_entry", {"title": "交房租", "kind": "todo", "start_at": "2026-12-25",
                                              "recurrence": {"frequency": "monthly", "month_day": 25}, "card_id": "current"},
                             context={"card_id": "other"})["proposal_id"]
        row = self.store.get_proposal(proposal)
        self.assertEqual((row["card_id"], row["arguments"]["card_id"]), ("other", "other"))
        self.assertTrue(self.apply(row)["ok"])
        (entry,) = self.store.list_calendar_entries()
        self.assertEqual((entry["kind"], entry["due_at"][:10], entry["recurrence"]["month_day"]), ("todo", "2026-12-25", 25))

    def test_bad_entry_requests_never_become_proposals(self):
        with self.assertRaises(ToolError) as caught:
            self.tool("create_entry", {"title": "x", "start_at": "2026-12-16T15:00", "card_id": "不存在的卡"})
        self.assertEqual(caught.exception.code, "card_not_found")
        with self.assertRaises(ToolError):
            self.tool("create_entry", {"title": "x", "start_at": "2026-12-16T15:00", "recurrence": {"frequency": "weekly"}})
        with self.assertRaises(ToolError):
            self.tool("create_entry", {"title": "x", "card_id": "current"}, context={})
        self.assertEqual(self.store.list_proposals(), [])

    def test_create_card_is_a_proposal(self):
        proposal = self.tool("create_card", {"name": "买机票", "goal": "年前订好", "category": "工作"})
        row = self.store.get_proposal(proposal["proposal_id"])
        self.assertEqual(row["arguments"]["category"], "work")
        self.assertNotIn("买机票", [card["name"] for card in self.store.list_cards()])
        self.assertTrue(self.apply(row)["ok"])
        self.assertIn("买机票", [card["name"] for card in self.store.list_cards()])

    # ---- 整理收件箱

    def seed_inbox(self):
        actor = store_fixtures.Actor() if hasattr(store_fixtures, "Actor") else None
        from store import Actor

        actor = actor or Actor()
        for summary in ("周五交论文第二章初稿", "周五交论文第二章初稿!", "完全无关的事情"):
            self.store.create_candidate({"summary": summary, "kind": "task"}, actor)

    def test_triage_groups_duplicates_and_batch_ignore_is_a_proposal(self):
        self.seed_inbox()
        groups = self.tool("triage_inbox", {})["groups"]
        duplicates = next(group for group in groups if group["kind"] == "duplicates")
        self.assertEqual(len(duplicates["items"]), 1)
        self.assertEqual(duplicates["suggested_action"]["action"], "ignore")
        reply, _ = self.chat([("inbox_batch", {"type": "candidate", "action": "ignore",
                                               "items": [{"id": row["id"]} for row in duplicates["items"]]})])
        proposal = reply["proposals"][0]
        self.assertEqual(proposal["tool"], "inbox_batch")
        self.assertEqual(proposal["arguments"]["items"][0]["expected_revision"], 1)
        pending = [row for row in self.store.list_candidates() if row["state"] == "pending"]
        self.assertEqual(len(pending), 3)  # 仍未执行
        self.assertTrue(self.apply(proposal)["ok"])
        pending = [row for row in self.store.list_candidates() if row["state"] == "pending"]
        self.assertEqual(len(pending), 2)

    def test_batch_confirm_refuses_candidates_without_a_confident_landing(self):
        self.seed_inbox()
        vague, _ = self.store.create_candidate({"summary": "说不清的一件事"}, store_fixtures_actor())
        with self.assertRaises(ToolError) as caught:
            self.tool("inbox_batch", {"type": "candidate", "action": "confirm", "items": [{"id": vague["id"]}]})
        self.assertEqual(caught.exception.code, "needs_decision")
        groups = self.tool("triage_inbox", {})["groups"]
        self.assertIsNone(next(group for group in groups if group["kind"] == "needs_decision")["suggested_action"])
        with self.assertRaises(ToolError):  # 候选卡没有“退回”
            self.tool("inbox_batch", {"type": "candidate", "action": "return", "items": [{"id": vague["id"]}]})
        self.assertEqual(self.store.list_proposals(), [])

    # ---- 解释

    def test_explain_returns_evidence_and_reply_always_carries_it(self):
        self.store.update_card("paper", {"goal": "写完前三章"}, self.store.get_card("paper")["revision"],
                               store_fixtures_actor())
        reply, call = self.chat([("explain_why", {"card_id": "paper"})], final="因为你改了目标。")
        self.assertIn("依据", reply["reply"])
        self.assertIn("activity:", reply["reply"])
        tool_message = json.loads(call.call_args_list[1].kwargs["messages"][-1]["content"])
        self.assertTrue(tool_message["evidence"])
        self.assertTrue(any(row["kind"] == "activity" and "goal" in row["text"] for row in tool_message["evidence"]))

    def test_explain_does_not_duplicate_evidence_the_model_already_cited(self):
        self.store.update_card("paper", {"goal": "写完前三章"}, self.store.get_card("paper")["revision"], store_fixtures_actor())
        reply, _ = self.chat([("explain_why", {"card_id": "paper"})], final="改了目标。\n依据：activity")
        self.assertEqual(reply["reply"].count("依据"), 1)

    def test_explain_why_a_conversation_was_not_analysed_cites_the_rule(self):
        result = self.tool("explain_why", {"topic": "私密归档群"})
        kinds = [row["kind"] for row in result["evidence"]]
        self.assertEqual(kinds, ["wechat_scope"])
        self.assertIn("仅归档", result["evidence"][0]["text"])
        self.assertEqual(self.tool("explain_why", {"topic": "没人知道的会话"})["evidence"], [])

    def test_read_wechat_scope_returns_counts_rules_and_hides_ids_and_per_id_names(self):
        from workbench_tools import SCOPE_CONTROL, SCOPE_LEAD, SCOPE_MANUAL, SCOPE_READ, SCOPE_WRITE, get as get_tool, tools_for

        def names(scopes):
            return {tool.name for tool in tools_for(scopes)}

        self.assertIn("read_wechat_scope", names({SCOPE_ASSISTANT}))
        self.assertNotIn("read_wechat_scope", names({SCOPE_READ, SCOPE_WRITE, SCOPE_CONTROL, SCOPE_LEAD}))
        self.assertNotIn("read_wechat_scope", names({SCOPE_MANUAL}))
        self.assertFalse(get_tool("read_wechat_scope", {SCOPE_ASSISTANT}).writes)

        rules_path = self.data / "wechat-rules.json"
        rules_path.write_text(json.dumps({
            "rules": [
                {"match": "keyword", "value": "财务", "scope": "any", "action": "exclude"},
                {"match": "name", "value": "私密归档群", "scope": "group", "action": "archive_only"},
                {"match": "kind", "value": "", "scope": "private", "action": "collect"},
                {"match": "id", "value": "10000001@chatroom", "scope": "group", "action": "collect"},
                {"match": "id", "value": "10000002@chatroom", "scope": "group", "action": "exclude"},
            ],
            "session_rules": {"wxid_a": "archive_only"},
        }, ensure_ascii=False), encoding="utf-8")
        archive_only = self.wechat / "_archive_only"
        archive_only.mkdir(exist_ok=True)
        (archive_only / "pending_sessions.json").write_text(json.dumps({
            "wxid_b": {"username": "wxid_b", "chat": "待确认哨兵群", "is_group": True},
            "10000001@chatroom": {"username": "10000001@chatroom", "chat": "按ID采集哨兵群", "is_group": True},
        }, ensure_ascii=False), encoding="utf-8")
        (self.wechat / "_watermark.json").write_text(json.dumps({
            "last_end_time": "2026-12-09 18:30:00",
        }, ensure_ascii=False), encoding="utf-8")

        with patch("wechat_collect_runtime.status", return_value={
            "ok": True,
            "active_runs": [],
            "last_run": {
                "run_id": "run_1",
                "state": "done",
                "started_at": "2026-12-09T18:30:00",
                "finished_at": "2026-12-09T18:31:00",
                "outcomes": {"collected": 5, "archived": 2},
                "error": None,
            },
            "recent_runs": [],
        }):
            result = self.tool("read_wechat_scope", {})

        self.assertTrue(result["configured"])
        self.assertEqual(result["counts"], {"collect": 2, "archive_only": 2, "exclude": 2, "total": 6})
        self.assertEqual(result["per_id"], {"collect": 1, "archive_only": 1, "exclude": 1, "total": 3})
        self.assertEqual([r["value"] for r in result["rules"]["keyword"]], ["财务"])
        self.assertEqual([r["value"] for r in result["rules"]["name"]], ["私密归档群"])
        self.assertEqual(len(result["rules"]["kind"]), 1)
        self.assertEqual(result["rules"]["kind"][0]["scope"], "private")
        self.assertEqual(result["rules"]["kind"][0]["action"], "collect")
        self.assertEqual(result["pending_new_sessions"], 1)
        self.assertEqual(result["last_collection"]["state"], "done")
        self.assertIn("2026-12-09", result["last_collection"]["at"])

        dump = json.dumps(result, ensure_ascii=False)
        self.assertIn("新会话默认先仅归档", dump)
        for sentinel in ("10000001@chatroom", "10000002@chatroom", "wxid_a",
                         "wxid_b", "待确认哨兵群", "按ID采集哨兵群"):
            self.assertNotIn(sentinel, dump)

    def test_read_wechat_scope_when_unconfigured_returns_not_configured(self):
        (self.data / "wechat-rules.json").write_text("{}", encoding="utf-8")
        with patch("wechat_collect_runtime.status", return_value={"ok": True, "active_runs": [], "last_run": None, "recent_runs": []}):
            result = self.tool("read_wechat_scope", {})
        self.assertFalse(result["configured"])
        self.assertEqual(result["counts"]["total"], 0)
        self.assertIn("尚未配置", json.dumps(result, ensure_ascii=False))

    def test_explain_why_scope_topic_returns_non_empty_evidence(self):
        for topic in ("采集范围", "微信采集规则 采集范围"):
            result = self.tool("explain_why", {"topic": topic})
            self.assertTrue(result["evidence"], f"expected non-empty evidence for {topic}")
            self.assertEqual(result["evidence"][0]["kind"], "wechat_scope")

    def test_assistant_system_prompt_prioritizes_read_wechat_scope(self):
        _, call = self.chat([], final="已读取。")
        system = call.call_args_list[0].kwargs["messages"][0]["content"]
        self.assertIn("read_wechat_scope", system)
        self.assertIn("尚未配置", system)

    # ---- 检索

    def test_search_never_returns_archive_only_or_excluded_sessions(self):
        result = self.tool("search_workbench", {"query": "初稿", "sources": ["wechat"]})
        chats = {hit["chat"] for hit in result["hits"]}
        self.assertEqual(chats, {"论文讨论组"})
        dump = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("别告诉别人", dump)
        self.assertNotIn("报销单", dump)
        self.assertNotIn("私密归档群", dump)
        self.assertEqual(result["wechat_scope"]["skipped_sessions"], 2)

    def test_legacy_whole_file_read_is_scoped_too(self):
        result = self.tool("read_wechat_log", {"filename": "2026-12-08_1000_wechat_raw.md"})
        self.assertIn("周五之前交第二章初稿", result["content"])
        for secret in ("别告诉别人", "报销单", "私密归档群", "内部财务群"):
            self.assertNotIn(secret, result["content"])

    def test_search_never_reads_the_archive_only_directory(self):
        hidden = self.wechat / "_archive_only"
        hidden.mkdir()
        (hidden / "2026-12-08_1000_wechat_raw.md").write_text(ARCHIVE.replace("论文讨论组", "别的群"), encoding="utf-8")
        result = self.tool("search_workbench", {"query": "周五之前", "sources": ["wechat"]})
        self.assertEqual({hit["chat"] for hit in result["hits"]}, {"论文讨论组"})
        self.assertEqual(len(result["hits"]), 1)

    def test_search_filters_by_chat_and_spans_cards_schedule_and_dispatches(self):
        self.store.create_calendar_entry({"title": "初稿讨论会", "start_at": "2026-12-20T10:00"}, store_fixtures_actor())
        with patch("assistant_skills.read_dispatch_history", return_value=[
                {"id": "DSP-1", "project_name": "论文初稿", "timestamp": "2026-12-01T10:00:00", "final_prompt": "请完善初稿",
                 "outcome": {"state": "done", "last_summary": "初稿完成"}}]):
            result = self.tool("search_workbench", {"query": "初稿"})
        by_source = {hit["source"] for hit in result["hits"]}
        self.assertEqual(by_source, {"card", "schedule", "dispatch", "wechat"})
        for hit in result["hits"]:
            self.assertTrue(hit["ref"])
        narrowed = self.tool("search_workbench", {"query": "初稿", "sources": ["wechat"], "chat": "不存在"})
        self.assertEqual(narrowed["hits"], [])

    def test_new_tools_are_in_the_shared_registry_and_writes_only_propose(self):
        from workbench_tools import chat_tool_list, tools_for

        names = {tool.name for tool in tools_for({SCOPE_ASSISTANT})}
        self.assertTrue({"create_entry", "create_card", "triage_inbox", "inbox_batch", "explain_why", "search_workbench"} <= names)
        self.assertEqual({item["function"]["name"] for item in chat_tool_list({SCOPE_ASSISTANT})} & assistant_chat.assistant_skills.WRITE_TOOLS,
                         assistant_chat.assistant_skills.WRITE_TOOLS)


def store_fixtures_actor():
    from store import Actor

    return Actor()


if __name__ == "__main__":
    unittest.main()
