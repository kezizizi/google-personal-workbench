"""One rule model for WeChat sessions: three states, one decision order."""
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
    def test_default_is_collect(self):
        decision = resolve_action(private("wxid_a", "李逸青"))
        self.assertEqual(decision["action"], "collect")
        self.assertEqual(decision["reason"], "默认采集")

    def test_builtin_filter_excludes_service_accounts_but_a_rule_can_pull_one_back(self):
        weixin = private("weixin", "微信团队")
        self.assertEqual(resolve_action(weixin)["action"], "exclude")
        self.assertIn("系统号", resolve_action(weixin)["reason"])

        rules = normalize_rules([{"match": "id", "value": "weixin", "scope": "private", "action": "collect"}])
        self.assertEqual(resolve_action(weixin, rules=rules)["action"], "collect")

    def test_precise_match_outranks_a_broad_keyword(self):
        rules = normalize_rules([
            {"match": "keyword", "value": "家教", "scope": "group", "action": "exclude"},
            {"match": "name", "value": "清北家教2", "scope": "group", "action": "collect"},
        ])
        self.assertEqual(resolve_action(group("111@chatroom", "清北家教2"), rules=rules)["action"], "collect")
        self.assertEqual(resolve_action(group("222@chatroom", "泡饭清北高价家教群"), rules=rules)["action"], "exclude")

    def test_later_rule_wins_when_precision_ties(self):
        rules = normalize_rules([
            {"match": "name", "value": "同行群", "scope": "group", "action": "exclude"},
            {"match": "name", "value": "同行群", "scope": "group", "action": "archive_only"},
        ])
        self.assertEqual(resolve_action(group("1@chatroom", "同行群"), rules=rules)["action"], "archive_only")

    def test_scope_keeps_group_rules_off_private_chats(self):
        rules = normalize_rules([{"match": "keyword", "value": "家教", "scope": "group", "action": "exclude"}])
        self.assertEqual(resolve_action(private("wxid_b", "家教老师"), rules=rules)["action"], "collect")

    def test_per_session_setting_beats_every_rule(self):
        rules = normalize_rules([{"match": "keyword", "value": "群", "scope": "group", "action": "exclude"}])
        session = group("333@chatroom", "某个群")
        self.assertEqual(resolve_action(session, rules=rules)["action"], "exclude")
        decision = resolve_action(session, rules=rules, session_rules={"333@chatroom": "collect"})
        self.assertEqual(decision["action"], "collect")
        self.assertEqual(decision["source"], "session")

    def test_summarize_counts_every_state(self):
        sessions = [group("1@chatroom", "甲群"), group("2@chatroom", "外卖福利群"),
                    private("wxid_c", "照晴宝宝"), private("gh_1", "某公众号")]
        rules = normalize_rules([
            {"match": "keyword", "value": "外卖|福利群", "scope": "group", "action": "exclude"},
            {"match": "name", "value": "照晴宝宝", "scope": "private", "action": "archive_only"},
        ])
        result = summarize(sessions, rules=rules)
        self.assertEqual(result["counts"], {"collect": 1, "archive_only": 1, "exclude": 2})
        reasons = {row["name"]: row["reason"] for row in result["rows"]}
        self.assertEqual(reasons["外卖福利群"], "由规则「外卖|福利群」不采集（关键词）")
        self.assertEqual(reasons["照晴宝宝"], "由规则「照晴宝宝」仅归档")
        self.assertEqual(reasons["某公众号"], "系统号，已默认忽略")

    def test_id_rule_reason_shows_the_conversation_name(self):
        rules = normalize_rules([{"match": "id", "value": "43557661025@chatroom",
                                  "scope": "group", "action": "exclude"}])
        decision = resolve_action(group("43557661025@chatroom", "军师团🔥（干饭版）"), rules=rules)
        self.assertEqual(decision["reason"], "由规则「军师团🔥（干饭版）」不采集（按会话 ID）")


class LegacyTranslationTests(unittest.TestCase):
    LEGACY = {
        "dynamic_groups": {
            "enabled": True,
            "include_override_names": ["【北冰洋】元培23级"],
            "include_override_usernames": [],
            "exclude_group_keywords": ["外卖|送餐群", "家教"],
            "exclude_group_names": ["北京吃喝线报L22", "清北家教2", "【北冰洋】元培23级"],
            "exclude_group_usernames": ["43086446461@chatroom"],
        },
        "dynamic_context": {
            "enabled": True,
            "exclude_username_prefixes": ["gh_"],
            "exclude_usernames": ["weixin"],
            "exclude_names": ["我的通知提醒"],
        },
        "isolated_sessions": [{"chat": "照晴宝宝", "subfolder": "zhaoqing"}],
    }

    def decisions(self):
        rules = effective_rules(self.LEGACY)
        filters = builtin_filters(self.LEGACY)
        sessions = [
            group("900@chatroom", "支部书记们"),
            group("43086446461@chatroom", "北京吃喝线报L22"),
            group("901@chatroom", "清北家教2"),
            group("902@chatroom", "泡饭清北高价家教群"),
            group("903@chatroom", "【北冰洋】元培23级"),
            private("wxid_m", "李逸青"),
            private("wxid_z", "照晴宝宝"),
            private("gh_news", "央视新闻"),
            private("weixin", "微信团队"),
            private("@placeholder_foldgroup", "@placeholder_foldgroup"),
        ]
        return {session["chat"]: resolve_action(session, rules=rules, filters=filters)["action"]
                for session in sessions}

    def test_legacy_keys_translate_to_the_same_decisions(self):
        self.assertEqual(self.decisions(), {
            "支部书记们": "collect",
            "北京吃喝线报L22": "exclude",       # 群名黑名单
            "清北家教2": "exclude",             # 群名黑名单（同时也命中关键词）
            "泡饭清北高价家教群": "exclude",     # 关键词
            "【北冰洋】元培23级": "collect",     # include_override 保住了它
            "李逸青": "collect",                # 私聊默认收
            "照晴宝宝": "archive_only",         # 仅归档
            "央视新闻": "exclude",              # 动态私聊排除名单
            "微信团队": "exclude",              # 动态私聊排除名单
            "@placeholder_foldgroup": "exclude",  # 折叠群入口
        })

    def test_an_explicit_rules_list_wins_over_the_legacy_keys(self):
        document = dict(self.LEGACY, rules=[{"match": "name", "value": "清北家教2",
                                             "scope": "group", "action": "collect"}])
        rules = effective_rules(document)
        self.assertEqual(resolve_action(group("901@chatroom", "清北家教2"), rules=rules)["action"], "collect")
        self.assertEqual(resolve_action(group("902@chatroom", "泡饭清北高价家教群"),
                                        rules=rules)["action"], "collect")


if __name__ == "__main__":
    unittest.main(verbosity=1)
