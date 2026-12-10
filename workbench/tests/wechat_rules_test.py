"""One rule model for WeChat sessions: three states, one decision order.

夹具用中性会话名（示例联系人A/B、示例群聊A…），真实会话名不进公开版仓库；
隐私门禁见 privacy_scan_test.py。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))

from wechat_rules import (  # noqa: E402
    builtin_filters, effective_rules, normalize_rules, resolve_action, summarize,
)


def group(username, name):
    return {"username": username, "chat": name, "is_group": True}


def private(username, name):
    return {"username": username, "chat": name, "is_group": False}


class RuleResolutionTests(unittest.TestCase):
    def test_uncovered_conversation_requires_review(self):
        decision = resolve_action(private("wxid_a", "示例联系人A"))
        self.assertEqual(decision["action"], "archive_only")
        self.assertEqual(decision["source"], "pending")

    def test_chat_kind_rule_covers_future_conversations(self):
        rules = normalize_rules([{"match": "kind", "scope": "group", "action": "collect"}])
        self.assertEqual(resolve_action(group("1@chatroom", "示例群聊"), rules=rules)["action"], "collect")
        self.assertEqual(resolve_action(private("wxid_a", "示例联系人A"), rules=rules)["source"], "pending")

    def test_builtin_filter_excludes_service_accounts_but_a_rule_can_pull_one_back(self):
        weixin = private("weixin", "微信团队")
        self.assertEqual(resolve_action(weixin)["action"], "exclude")
        self.assertIn("系统号", resolve_action(weixin)["reason"])

        rules = normalize_rules([{"match": "id", "value": "weixin", "scope": "private", "action": "collect"}])
        self.assertEqual(resolve_action(weixin, rules=rules)["action"], "collect")

    def test_precise_match_outranks_a_broad_keyword(self):
        rules = normalize_rules([
            {"match": "keyword", "value": "团购", "scope": "group", "action": "exclude"},
            {"match": "name", "value": "示例团购2", "scope": "group", "action": "collect"},
        ])
        self.assertEqual(resolve_action(group("111@chatroom", "示例团购2"), rules=rules)["action"], "collect")
        self.assertEqual(resolve_action(group("222@chatroom", "某示例团购优惠群"), rules=rules)["action"], "exclude")

    def test_later_rule_wins_when_precision_ties(self):
        rules = normalize_rules([
            {"match": "name", "value": "同行群", "scope": "group", "action": "exclude"},
            {"match": "name", "value": "同行群", "scope": "group", "action": "archive_only"},
        ])
        self.assertEqual(resolve_action(group("1@chatroom", "同行群"), rules=rules)["action"], "archive_only")

    def test_scope_keeps_group_rules_off_private_chats(self):
        rules = normalize_rules([{"match": "keyword", "value": "团购", "scope": "group", "action": "exclude"}])
        self.assertEqual(resolve_action(private("wxid_b", "示例团购客服"), rules=rules)["source"], "pending")

    def test_per_session_setting_beats_every_rule(self):
        rules = normalize_rules([{"match": "keyword", "value": "群", "scope": "group", "action": "exclude"}])
        session = group("333@chatroom", "某个群")
        self.assertEqual(resolve_action(session, rules=rules)["action"], "exclude")
        decision = resolve_action(session, rules=rules, session_rules={"333@chatroom": "collect"})
        self.assertEqual(decision["action"], "collect")
        self.assertEqual(decision["source"], "session")

    def test_summarize_counts_every_state(self):
        sessions = [group("1@chatroom", "甲群"), group("2@chatroom", "外卖福利群"),
                    private("wxid_c", "示例联系人B"), private("gh_1", "某公众号")]
        rules = normalize_rules([
            {"match": "kind", "scope": "group", "action": "collect"},
            {"match": "keyword", "value": "外卖|福利群", "scope": "group", "action": "exclude"},
            {"match": "name", "value": "示例联系人B", "scope": "private", "action": "archive_only"},
        ])
        result = summarize(sessions, rules=rules)
        self.assertEqual(result["counts"], {"collect": 1, "archive_only": 1, "exclude": 2})
        reasons = {row["name"]: row["reason"] for row in result["rows"]}
        self.assertEqual(reasons["外卖福利群"], "由规则「外卖|福利群」不采集（关键词）")
        self.assertEqual(reasons["示例联系人B"], "由规则「示例联系人B」仅归档")
        self.assertEqual(reasons["某公众号"], "系统号，已默认忽略")

    def test_id_rule_reason_shows_the_conversation_name(self):
        rules = normalize_rules([{"match": "id", "value": "20000000@chatroom",
                                  "scope": "group", "action": "exclude"}])
        decision = resolve_action(group("20000000@chatroom", "示例群聊B🔥（示例版）"), rules=rules)
        self.assertEqual(decision["reason"], "由规则「示例群聊B🔥（示例版）」不采集（按会话 ID）")


class LegacyTranslationTests(unittest.TestCase):
    LEGACY = {
        "dynamic_groups": {
            "enabled": True,
            "include_override_names": ["【示例】测试23级"],
            "include_override_usernames": [],
            "exclude_group_keywords": ["外卖|送餐群", "团购"],
            "exclude_group_names": ["示例群聊L22", "示例团购2", "【示例】测试23级"],
            "exclude_group_usernames": ["10000000@chatroom"],
        },
        "dynamic_context": {
            "enabled": True,
            "exclude_username_prefixes": ["gh_"],
            "exclude_usernames": ["weixin"],
            "exclude_names": ["我的通知提醒"],
        },
        "isolated_sessions": [{"chat": "示例联系人B", "subfolder": "example-chat"}],
    }

    def decisions(self):
        rules = effective_rules(self.LEGACY)
        filters = builtin_filters(self.LEGACY)
        sessions = [
            group("900@chatroom", "示例群聊A"),
            group("10000000@chatroom", "示例群聊L22"),
            group("901@chatroom", "示例团购2"),
            group("902@chatroom", "某示例团购优惠群"),
            group("903@chatroom", "【示例】测试23级"),
            private("wxid_m", "示例联系人A"),
            private("wxid_z", "示例联系人B"),
            private("gh_news", "央视新闻"),
            private("weixin", "微信团队"),
            private("@placeholder_foldgroup", "@placeholder_foldgroup"),
        ]
        return {session["chat"]: resolve_action(session, rules=rules, filters=filters)["action"]
                for session in sessions}

    def test_legacy_keys_translate_to_the_same_decisions(self):
        self.assertEqual(self.decisions(), {
            "示例群聊A": "archive_only",
            "示例群聊L22": "exclude",           # 群名黑名单
            "示例团购2": "exclude",             # 群名黑名单（同时也命中关键词）
            "某示例团购优惠群": "exclude",       # 关键词
            "【示例】测试23级": "collect",       # include_override 保住了它
            "示例联系人A": "archive_only",       # 未覆盖，待确认
            "示例联系人B": "archive_only",       # 仅归档
            "央视新闻": "exclude",              # 动态私聊排除名单
            "微信团队": "exclude",              # 动态私聊排除名单
            "@placeholder_foldgroup": "exclude",  # 折叠群入口
        })

    def test_an_explicit_rules_list_wins_over_the_legacy_keys(self):
        document = dict(self.LEGACY, rules=[{"match": "name", "value": "示例团购2",
                                             "scope": "group", "action": "collect"}])
        rules = effective_rules(document)
        self.assertEqual(resolve_action(group("901@chatroom", "示例团购2"), rules=rules)["action"], "collect")
        self.assertEqual(resolve_action(group("902@chatroom", "某示例团购优惠群"),
                                        rules=rules)["source"], "pending")


if __name__ == "__main__":
    unittest.main(verbosity=1)
