#!/usr/bin/env python3
"""ADR-0043 验收：新会话确认为「采集并分析」后，补分析已保存的消息。夹具全部合成。"""
from __future__ import annotations

import atexit
import datetime as dt
import json
import os
import random
import shutil
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

# 直接运行本文件时也不能碰真实数据：没有 run_all 提供的隔离环境，就自己切到测试模式和一个随机端口的临时数据目录。
if os.environ.get("WORKBENCH_MODE") != "test":
    os.environ["WORKBENCH_MODE"] = "test"
    os.environ["WORKBENCH_PORT"] = str(random.randrange(20000, 49000))
    _own_data_dir = True
else:
    _own_data_dir = False

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
import llm_service  # noqa: E402
import onboarding  # noqa: E402
import store_fixtures  # noqa: E402
import wechat_archive  # noqa: E402
import wechat_backfill  # noqa: E402
import wechat_jobs  # noqa: E402
import workbench_runtime  # noqa: E402
import inbox  # noqa: E402
from wechat_whole_run_stream_test import FakeModel, delta  # noqa: E402
from wechat_whole_run_test import answer, proposal, reply_steps, target_for  # noqa: E402

if _own_data_dir:
    atexit.register(lambda: shutil.rmtree(config.DATA_DIR, ignore_errors=True))
SENTINEL = "哨兵文本甲乙丙"


def stamp(days_ago=0, minute=0):
    moment = workbench_runtime.clock().now().replace(tzinfo=None) - dt.timedelta(days=days_ago)
    return moment.strftime("%Y-%m-%d %H:") + f"{minute:02d}"


def line(text, days_ago=0, minute=0):
    return f"[{stamp(days_ago, minute)}] 张三: {text}"


class BackfillTest(unittest.TestCase):
    def setUp(self):
        # 硬保护：不是测试模式、或数据目录落在真实数据目录里，一律拒绝（下面会清空库、删目录、删配置）。
        store_fixtures.require_isolated()
        for path in (config.WECHAT_DIR, onboarding.wechat_config_path()):
            if config.DATA_DIR.resolve() not in Path(path).resolve().parents:
                raise RuntimeError(f"拒绝执行：{path} 不在隔离的测试数据目录里。")
        store_fixtures.reset()
        self.directory = config.WECHAT_DIR / config.WECHAT_ARCHIVE_ONLY_DIR
        shutil.rmtree(self.directory, ignore_errors=True)
        self.directory.mkdir(parents=True)
        onboarding.wechat_config_path().parent.mkdir(parents=True, exist_ok=True)
        onboarding.wechat_config_path().unlink(missing_ok=True)
        wechat_backfill._job_id = None
        self.models = []
        self.sessions = {}
        self.addCleanup(lambda: shutil.rmtree(self.directory, ignore_errors=True))
        self.addCleanup(lambda: onboarding.wechat_config_path().unlink(missing_ok=True))

    def tearDown(self):
        for model in self.models:
            model.close()

    def model(self, steps=(), **kwargs):
        model = FakeModel(steps, **kwargs)
        self.models.append(model)
        patcher = patch.object(llm_service, "_analysis_target", return_value=target_for(model))
        patcher.start()
        self.addCleanup(patcher.stop)
        return model

    def seed(self, sid, name, lines, index=1, is_group=True):
        """采集器为未覆盖会话写下的受保护归档与待确认索引。"""
        self.sessions[sid] = {"username": sid, "chat": name, "is_group": is_group}
        (self.directory / "pending_sessions.json").write_text(json.dumps(self.sessions, ensure_ascii=False), encoding="utf-8")
        (self.directory / f"20300101_isolated_{index}.json").write_text(json.dumps({
            "window": {"end": stamp() + ":00"},
            "result": {"chat": sid, "ok": True, "count": len(lines), "messages": lines}}, ensure_ascii=False),
            encoding="utf-8")

    def decide(self, *pairs):
        onboarding.save_wechat_filters({"scope_decision": [{"id": sid, "action": action} for sid, action in pairs]})

    def wait(self):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            job = wechat_jobs.status(wechat_backfill._job_id) if wechat_backfill._job_id else None
            if job and job["state"] == "finished":
                return job
            if not wechat_backfill._job_id:
                return None
            time.sleep(0.02)
        self.fail("补分析没有结束")

    def prompts(self, model):
        return json.dumps(model.requests, ensure_ascii=False)

    def test_nothing_is_sent_before_the_conversation_is_confirmed(self):
        model = self.model(reply_steps(answer()))
        self.seed("100@chatroom", "示例新群", [line(SENTINEL)])
        self.decide(("100@chatroom", "archive_only"))
        onboarding.save_wechat_filters({"rules": [{"match": "kind", "scope": "private", "action": "collect", "value": ""}]})
        self.assertIsNone(self.wait())
        self.assertEqual(model.requests, [])
        # 简报摘录与普通归档读取也不碰受保护目录
        self.assertNotIn(SENTINEL, wechat_archive._latest_wechat_excerpt())
        self.assertEqual(wechat_backfill.waiting()["messages"], 0)

    def test_confirming_as_collect_analyses_the_saved_messages_once(self):
        evidence = line(SENTINEL + "周六开会")
        model = self.model(reply_steps(answer(proposal("周六开会", f"- {evidence}"))))
        self.seed("100@chatroom", "示例新群", [evidence, line("例行通知", minute=1)])
        self.decide(("100@chatroom", "collect"))
        job = self.wait()
        self.assertEqual(job["result"]["candidates"], 1, job["result"])
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(self.prompts(model).count(SENTINEL), 1)
        rows = list(store_fixtures.candidates().values())
        self.assertEqual([row["source"] for row in rows], [wechat_backfill.SOURCE_LABEL])
        self.assertEqual(wechat_backfill.waiting()["messages"], 0)
        # 改回仅归档再改回采集：同一批不会再分析
        self.decide(("100@chatroom", "archive_only"))
        self.decide(("100@chatroom", "collect"))
        self.wait()
        self.assertEqual(len(model.requests), 1)
        self.assertTrue(list(self.directory.glob("*_isolated_1.json")), "已存消息保留")

    def test_archive_only_and_exclude_never_analyse(self):
        model = self.model(reply_steps(answer()))
        self.seed("100@chatroom", "示例甲群", [line(SENTINEL)], index=1)
        self.seed("200@chatroom", "示例乙群", [line(SENTINEL)], index=2)
        self.decide(("100@chatroom", "archive_only"), ("200@chatroom", "exclude"))
        self.assertIsNone(self.wait())
        self.assertEqual(model.requests, [])

    def test_batch_confirmation_is_a_single_request(self):
        model = self.model(reply_steps(answer()))
        for number in range(1, 4):
            self.seed(f"{number}00@chatroom", f"示例群{number}", [line(f"{SENTINEL}{number}")], index=number)
        self.decide(*[(f"{number}00@chatroom", "collect") for number in range(1, 4)])
        job = self.wait()
        self.assertTrue(job["result"]["ok"], job["result"])
        self.assertEqual(len(model.requests), 1)
        text = self.prompts(model)
        for number in range(1, 4):
            self.assertIn(f"{SENTINEL}{number}", text)
        self.assertEqual(job["result"]["sessions"], 3)

    def test_a_rule_change_also_triggers_it_and_reverting_stops_it(self):
        model = self.model(reply_steps(answer()))
        self.seed("100@chatroom", "示例课程群", [line(SENTINEL)])
        # 先确认再立刻改回：后台任务运行前就被撤销的不分析
        with patch.object(wechat_backfill, "start"):
            self.decide(("100@chatroom", "collect"))
        self.assertEqual(wechat_backfill.waiting()["messages"], 1)
        self.decide(("100@chatroom", "archive_only"))
        self.assertEqual(wechat_backfill.waiting()["messages"], 0)
        outcome = wechat_backfill.run()
        self.assertEqual(outcome["messages"], 0)
        self.assertEqual(model.requests, [])
        # 关键词规则把它变成采集并分析
        onboarding.save_wechat_filters({"session_rules": {}})
        onboarding.save_wechat_filters({"add_scope_rules": [
            {"match": "keyword", "value": "课程", "scope": "group", "action": "collect"}]})
        self.wait()
        self.assertEqual(len(model.requests), 1)

    def test_messages_older_than_thirty_days_are_skipped_and_counted(self):
        model = self.model(reply_steps(answer()))
        self.seed("100@chatroom", "示例新群", [line("很久以前" + SENTINEL, days_ago=45), line("昨天的消息", days_ago=1)])
        self.decide(("100@chatroom", "collect"))
        job = self.wait()
        self.assertEqual(job["result"]["messages"], 1)
        self.assertEqual(job["result"]["skipped_old"], 1)
        self.assertNotIn("很久以前", self.prompts(model))

    def test_failure_keeps_everything_and_retry_succeeds(self):
        evidence = line("周六开会")
        bad = self.model(status=500, body="boom")
        self.seed("100@chatroom", "示例新群", [evidence])
        self.decide(("100@chatroom", "collect"))
        job = self.wait()
        self.assertFalse(job["result"]["ok"])
        status = wechat_backfill.inbox_status()
        self.assertFalse(status["last"]["ok"])
        self.assertTrue(status["last"]["error"])
        self.assertEqual(status["messages"], 1, "失败后消息仍在等待")
        self.assertEqual(store_fixtures.candidates(), {})
        good = self.model(reply_steps(answer(proposal("周六开会", f"- {evidence}"))))
        code, _ = wechat_backfill.start()
        self.assertEqual(code, 202)
        job = self.wait()
        self.assertEqual(job["result"]["candidates"], 1, job["result"])
        self.assertEqual(len(good.requests), 1)
        self.assertEqual(wechat_backfill.inbox_status()["messages"], 0)

    def test_inbox_reports_waiting_messages(self):
        self.model(reply_steps(answer()))
        self.seed("100@chatroom", "示例新群", [line("甲"), line("乙", minute=1)])
        with patch.object(wechat_backfill, "start"):
            self.decide(("100@chatroom", "collect"))
        queue = inbox.build_queue(store_fixtures.default_store())
        self.assertEqual(queue["backfill"]["messages"], 2)
        self.assertEqual(queue["items"] and [i for i in queue["items"] if i["type"] == "collection_scope"], [])

    def test_a_corrupt_state_file_never_means_nothing_was_analysed(self):
        model = self.model(reply_steps(answer()))
        self.seed("100@chatroom", "示例新群", [line(SENTINEL)])
        (self.directory / "backfill_state.json").write_text("{not json", encoding="utf-8")
        self.decide(("100@chatroom", "collect"))
        self.assertIsNone(self.wait())
        self.assertEqual(model.requests, [])
        outcome = wechat_backfill.run()
        self.assertFalse(outcome["ok"])
        self.assertEqual(model.requests, [])
        queue = inbox.build_queue(store_fixtures.default_store())  # 收件箱照常打开，并说明原因
        self.assertFalse(queue["backfill"]["last"]["ok"])

    def test_a_damaged_session_index_does_not_break_the_inbox(self):
        self.seed("100@chatroom", "示例新群", [line("甲")])
        (self.directory / "pending_sessions.json").write_text("[1, 2", encoding="utf-8")
        self.assertEqual(inbox.build_queue(store_fixtures.default_store())["items"] is not None, True)
        (self.directory / "pending_sessions.json").write_text("[]", encoding="utf-8")
        self.assertEqual(wechat_backfill.waiting()["messages"], 0)


if __name__ == "__main__":
    unittest.main()
