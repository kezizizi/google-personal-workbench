#!/usr/bin/env python3
"""v2.2.2 界面与交互小改动（#83）的后端行为测试：新会话已处理记录、单会话移除。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
import inbox  # noqa: E402
import onboarding  # noqa: E402
import store_fixtures  # noqa: E402
import wechat_rules  # noqa: E402
import wechat_scope_board  # noqa: E402
from workspace_temp import temp_directory  # noqa: E402


class UiPolishBackendTest(unittest.TestCase):
    def setUp(self):
        assert config.TEST_MODE, "测试必须在 WORKBENCH_MODE=test 下运行"
        assert config.DATA_DIR.resolve() != (Path.home() / ".personal-workbench").resolve(), "禁止在真实 Data Dir 运行测试"
        self.scratch = temp_directory()
        self.root = self.scratch.__enter__()
        self.addCleanup(self.scratch.__exit__, None, None, None)
        self.store_ctx = store_fixtures.isolated_store(self.root)
        self.store = self.store_ctx.__enter__()
        self.addCleanup(self.store_ctx.__exit__, None, None, None)
        self._orig_wechat_dir = config.WECHAT_DIR
        self._orig_inbox_wechat_dir = inbox.WECHAT_DIR
        self._orig_config_dir = config.CONFIG_DIR
        self._orig_onboarding_config_dir = onboarding.CONFIG
        config.WECHAT_DIR = self.root / "02_inbox" / "wechat"
        inbox.WECHAT_DIR = config.WECHAT_DIR
        config.CONFIG_DIR = self.root / "config"
        onboarding.CONFIG = config.CONFIG_DIR
        config.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        self.addCleanup(self._restore_dirs)

    def _restore_dirs(self):
        config.WECHAT_DIR = self._orig_wechat_dir
        inbox.WECHAT_DIR = self._orig_inbox_wechat_dir
        config.CONFIG_DIR = self._orig_config_dir
        onboarding.CONFIG = self._orig_onboarding_config_dir

    def test_handled_new_sessions_appear_in_inbox_handled(self):
        pending_file = config.WECHAT_DIR / config.WECHAT_ARCHIVE_ONLY_DIR / "pending_sessions.json"
        pending_file.parent.mkdir(parents=True, exist_ok=True)
        pending_file.write_text(json.dumps({
            "s-one": {"username": "s-one", "chat": "示例新群一", "is_group": True},
            "s-two": {"username": "s-two", "chat": "示例新私聊二", "is_group": False},
            "s-three": {"username": "s-three", "chat": "示例新群三", "is_group": True},
        }, ensure_ascii=False), encoding="utf-8")

        pending_before = inbox.build_queue(self.store, item_type="collection_scope", state="pending")
        self.assertEqual({item["id"] for item in pending_before["items"]}, {"s-one", "s-two", "s-three"})

        onboarding.save_wechat_filters({
            "scope_decision": [
                {"id": "s-one", "action": "collect"},
                {"id": "s-two", "action": "archive_only"},
            ]
        })

        pending_after = inbox.build_queue(self.store, item_type="collection_scope", state="pending")
        self.assertEqual([item["id"] for item in pending_after["items"]], ["s-three"])

        handled = inbox.build_queue(self.store, item_type="collection_scope", state="handled")
        by_id = {item["id"]: item for item in handled["items"]}
        self.assertEqual(set(by_id), {"s-one", "s-two"})
        self.assertEqual(by_id["s-one"]["state"], "handled")
        self.assertEqual(by_id["s-one"]["action"], "collect")
        self.assertEqual(by_id["s-two"]["action"], "archive_only")

    def test_single_session_removed_from_rule_becomes_pending_without_affecting_sibling(self):
        onboarding.save_wechat_filters({
            "rules": [{"match": "keyword", "value": "项目", "scope": "group", "action": "collect"}],
            "session_rules": {"g-1": "pending"},
        })
        filters = onboarding.wechat_filter_config()
        sessions = [
            {"username": "g-1", "chat": "项目群A", "is_group": True},
            {"username": "g-2", "chat": "项目群B", "is_group": True},
        ]
        summary = wechat_rules.summarize(sessions, rules=filters["rules"], session_rules=filters["session_rules"])
        by_id = {row["id"]: row for row in summary["rows"]}
        self.assertEqual(by_id["g-1"]["source"], "pending")
        self.assertEqual(by_id["g-1"]["action"], "archive_only")
        self.assertEqual(by_id["g-2"]["source"], "rule")
        self.assertEqual(by_id["g-2"]["action"], "collect")

    def test_scope_board_apply_supports_pending_removal(self):
        onboarding.save_wechat_filters({
            "rules": [{"match": "keyword", "value": "项目", "scope": "group", "action": "collect"}],
        })
        scan = wechat_scope_board._Scan([
            {"id": "g-1", "name": "项目群A", "kind": "group", "last_active": "2031-05-08", "message_count": 3},
            {"id": "g-2", "name": "项目群B", "kind": "group", "last_active": "2031-05-08", "message_count": 5},
        ])
        scan.board = [
            {**scan.rows[0], "column": "collect", "reason": "规则命中", "suggested": "collect",
             "current": {"action": "collect", "reason": "规则命中", "source": "rule"}},
            {**scan.rows[1], "column": "collect", "reason": "规则命中", "suggested": "collect",
             "current": {"action": "collect", "reason": "规则命中", "source": "rule"}},
        ]
        wechat_scope_board._current = scan
        self.addCleanup(wechat_scope_board.reset_for_tests)

        result = wechat_scope_board.apply(scan.id, {"g-1": "pending", "g-2": "collect"}, [])
        self.assertTrue(result["ok"])
        self.assertEqual(result["changed"], 1)
        filters = onboarding.wechat_filter_config()
        self.assertEqual(filters["session_rules"].get("g-1"), "pending")


if __name__ == "__main__":
    unittest.main()
