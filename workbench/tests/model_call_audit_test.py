#!/usr/bin/env python3
"""工单 #84：所有内置助手思考入口的流式读取、空闲窗口、失败原因与简报去微信摘录兜底测试。"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import analysis_stream  # noqa: E402
import assistant_chat  # noqa: E402
import config  # noqa: E402
import daily_brief  # noqa: E402
import dispatch_brief  # noqa: E402
import dispatch_preferences  # noqa: E402
import learning_suggestions  # noqa: E402
import llm_service  # noqa: E402
import onboarding  # noqa: E402
from store import Actor  # noqa: E402
import store_fixtures  # noqa: E402
from wechat_whole_run_stream_test import FakeModel, delta  # noqa: E402


def _brief_markdown():
    return "\n\n".join(
        f"## {title}\n\n{'- 完成示例事项' if idx == 1 else '暂无'}"
        for idx, title in enumerate(daily_brief.BRIEF_SECTION_TITLES)
    )


class ModelCallAuditTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(config.TEST_MODE)
        self.assertNotEqual(config.DATA_DIR.resolve(), (Path.home() / ".personal-workbench").resolve())
        store_fixtures.reset()
        self.models = []

    def tearDown(self):
        for model in self.models:
            model.close()

    def _start_model(self, steps=(), **kwargs):
        model = FakeModel(steps, **kwargs)
        self.models.append(model)
        return model

    def _openai_env(self, model):
        return (
            patch.object(llm_service, "TEST_MODE", False),
            patch.object(onboarding, "TEST_MODE", False),
            patch.object(onboarding, "settings", return_value={
                "owner_name": "测试用户",
                "builtin_provider": "OpenAI 兼容",
                "builtin_model": "fixture-reasoner",
                "custom_api": f"http://127.0.0.1:{model.endpoint.split(':')[2].split('/')[0]}/v1",
                "conversation_model_source": "api",
                "background_model_source": "follow",
            }),
            patch.object(onboarding, "credential_names", return_value=[]),
            patch.object(onboarding, "credential", return_value=""),
        )

    def test_daily_brief_succeeds_when_model_thinks_past_idle_window_while_streaming(self):
        steps = [("data", delta(reasoning="思考中")) for _ in range(6)]
        # 每次思考间隔 0.12s，总思考约 0.72s，超过 idle=0.35s；流式下应保持存活并成功。
        interleaved = []
        for step in steps:
            interleaved.append(step)
            interleaved.append(("sleep", 0.12))
        interleaved.extend([("data", delta(_brief_markdown(), finish="stop")), ("data", "[DONE]")])
        model = self._start_model(interleaved)
        now = dt.datetime(2031, 4, 5, 10, 0, tzinfo=config.named_time_zone("Asia/Shanghai"))
        p1, p2, p3, p4, p5 = self._openai_env(model)
        with p1, p2, p3, p4, p5, patch.object(analysis_stream, "DEFAULT_IDLE_SECONDS", 0.35):
            content, meta = daily_brief._build_brief_with_meta(now)
        self.assertEqual(meta["mode"], "llm", meta)
        self.assertEqual(meta["error"], "")
        self.assertIn("完成示例事项", content)

    def test_daily_brief_reports_specific_adr0032_failure_causes(self):
        cases = [
            ("http", dict(status=401), "401"),
            ("provider", dict(steps=[("data", {"error": {"message": "quota exceeded"}})]), "quota exceeded"),
            ("truncated", dict(steps=[("data", delta("部分内容", finish="length"))]), "截断"),
            ("empty", dict(steps=[("data", delta(finish="stop")), ("data", "[DONE]")]), "没有返回任何内容"),
            ("idle", dict(steps=[("data", delta("x")), ("sleep", 1.5)]), "长时间没有任何输出"),
        ]
        now = dt.datetime(2031, 4, 5, 10, 0, tzinfo=config.named_time_zone("Asia/Shanghai"))
        for name, kwargs, expected_substr in cases:
            with self.subTest(case=name):
                model = self._start_model(**kwargs)
                p1, p2, p3, p4, p5 = self._openai_env(model)
                with p1, p2, p3, p4, p5, patch.object(analysis_stream, "DEFAULT_IDLE_SECONDS", 0.25):
                    _content, meta = daily_brief._build_brief_with_meta(now)
                self.assertEqual(meta["mode"], "local_fallback")
                self.assertIn(expected_substr, meta["error"])
                self.assertNotIn("连接主力模型超时", meta["error"])

    def test_daily_brief_never_includes_raw_wechat_messages_and_shows_no_suggestion(self):
        sentinel_me = "me: SENTINEL_SELF_MSG_电话打不通"
        sentinel_other = "张三: SENTINEL_OTHER_MSG_请确认会议"
        config.WECHAT_DIR.mkdir(parents=True, exist_ok=True)
        raw_path = config.WECHAT_DIR / "2031-04-05_0900_wechat_raw.md"
        raw_path.write_text(
            "## 重点消息原文\n"
            f"- [2031-04-05 08:50] {sentinel_me}\n"
            f"- [2031-04-05 08:55] {sentinel_other}\n",
            encoding="utf-8",
        )
        self.addCleanup(lambda: raw_path.unlink(missing_ok=True))

        now = dt.datetime(2031, 4, 5, 10, 0, tzinfo=config.named_time_zone("Asia/Shanghai"))
        with patch.object(daily_brief, "call_llm_with_meta", return_value=(False, "模型服务返回了错误（HTTP 503）", "")):
            fallback_content, meta = daily_brief._build_brief_with_meta(now)
        self.assertEqual(meta["mode"], "local_fallback")
        self.assertNotIn("SENTINEL_SELF_MSG", fallback_content)
        self.assertNotIn("SENTINEL_OTHER_MSG", fallback_content)
        self.assertNotIn("微信摘录", fallback_content)
        self.assertIn("## ② 今日行动建议\n\n暂无建议", fallback_content)

        captured_prompts = []

        def fake_llm(prompt, *args, **kwargs):
            captured_prompts.append(prompt)
            return True, _brief_markdown(), "fixture-model"

        with patch.object(daily_brief, "call_llm_with_meta", side_effect=fake_llm):
            llm_content, meta = daily_brief._build_brief_with_meta(now)
        self.assertEqual(meta["mode"], "llm")
        self.assertIn("完成示例事项", llm_content)
        self.assertTrue(captured_prompts)
        self.assertNotIn("SENTINEL_SELF_MSG", captured_prompts[0])
        self.assertNotIn("SENTINEL_OTHER_MSG", captured_prompts[0])

    def test_dispatch_brief_succeeds_while_streaming_reasoning_and_reports_cause_on_failure(self):
        steps = []
        for _ in range(5):
            steps.extend([("data", delta(reasoning="分析范围")), ("sleep", 0.12)])
        payload = json.dumps({"task_wording": "整理回归测试结果", "selected_skills": []})
        steps.extend([("data", delta(payload, finish="stop")), ("data", "[DONE]")])
        model = self._start_model(steps)

        card = {"id": "C-1", "name": "测试卡片", "goal": "完成回归", "completion_criteria": "全部通过"}
        scope = {"node_ids": ["N1"], "nodes": [
            {"id": "N1", "owner": "agent", "status": "todo", "text": "整理回归测试结果", "agents": ["Codex"]}
        ], "edges": [], "relations_text": "", "selected": True}
        brief = dispatch_brief.build_brief(card, scope, ["Codex"], "Codex", "整理回归测试结果", [], [], "local_cli",
                                           False, [], [], [], {"Codex"})
        p1, p2, p3, p4, p5 = self._openai_env(model)
        with p1, p2, p3, p4, p5, patch.object(analysis_stream, "DEFAULT_IDLE_SECONDS", 0.35):
            used, validation, notice = dispatch_brief.refine_brief(brief, llm_service.call_llm_with_meta, [], [])
        self.assertTrue(used, notice)
        self.assertEqual(validation.get("task_wording"), "accepted")

        bad_model = self._start_model([("data", delta("{\"task_wording\":", finish="length"))])
        bp1, bp2, bp3, bp4, bp5 = self._openai_env(bad_model)
        with bp1, bp2, bp3, bp4, bp5:
            used, _validation, notice = dispatch_brief.refine_brief(brief, llm_service.call_llm_with_meta, [], [])
        self.assertEqual(used, "")
        self.assertIn("截断", notice)

    def test_assistant_chat_succeeds_while_streaming_reasoning_and_reports_cause(self):
        steps = []
        for _ in range(5):
            steps.extend([("data", delta(reasoning="思考工具调用")), ("sleep", 0.12)])
        steps.extend([("data", delta("这是助手的流式回答。", finish="stop")), ("data", "[DONE]")])
        model = self._start_model(steps)
        p1, p2, p3, p4, p5 = self._openai_env(model)
        with p1, p2, p3, p4, p5, patch.object(analysis_stream, "DEFAULT_IDLE_SECONDS", 0.35):
            ok, reply, _label, mode, reason, _props = assistant_chat._run_chat_turn([], "你好")
        self.assertTrue(ok, (reply, mode, reason))
        self.assertEqual(reply, "这是助手的流式回答。")

        bad_model = self._start_model([("data", delta("截断前", finish="length"))])
        bp1, bp2, bp3, bp4, bp5 = self._openai_env(bad_model)
        with bp1, bp2, bp3, bp4, bp5:
            _ok, _reply, _label, _mode, reason, _props = assistant_chat._run_chat_turn([], "你好")
        self.assertIn("截断", reason)

    def test_learning_suggestions_and_dispatch_preferences_stream_and_report_cause(self):
        store = store_fixtures.default_store()
        for idx in range(5):
            row, _ = store.create_candidate({"summary": f"事项 {idx}", "kind": "task", "evidence": f"证据 {idx}"},
                                            Actor(source="test"))
            store.ignore_candidate(row["id"], row["revision"], Actor(source="test"), "无关")
        bad_model = self._start_model([("data", delta(finish="content_filter"))])
        bp1, bp2, bp3, bp4, bp5 = self._openai_env(bad_model)
        with bp1, bp2, bp3, bp4, bp5:
            res = learning_suggestions.run_review(store, llm_service.call_llm_with_meta)
        self.assertFalse(res["ok"])
        self.assertIn("内容过滤", res["error"])

        steps = []
        for _ in range(5):
            steps.extend([("data", delta(reasoning="回顾分析")), ("sleep", 0.12)])
        steps.extend([("data", delta('{"suggestions":[]}', finish="stop")), ("data", "[DONE]")])
        model = self._start_model(steps)
        p1, p2, p3, p4, p5 = self._openai_env(model)
        with p1, p2, p3, p4, p5, patch.object(analysis_stream, "DEFAULT_IDLE_SECONDS", 0.35):
            res = learning_suggestions.run_review(store, llm_service.call_llm_with_meta)
        self.assertTrue(res["ok"], res)

        rows = [{
            "id": f"DSP-{idx}", "channel": "orca", "category": "工作", "agents": ["Codex"],
            "recommended_agents": ["Codex"], "outcome": {"state": "done", "last_summary": "完成"},
            "timestamp": "2031-04-05T10:00:00",
        } for idx in range(10)]
        bad_model2 = self._start_model([("data", delta(finish="content_filter"))])
        bp1, bp2, bp3, bp4, bp5 = self._openai_env(bad_model2)
        with bp1, bp2, bp3, bp4, bp5:
            res2 = dispatch_preferences.run_review(store, llm_service.call_llm_with_meta, rows)
        self.assertFalse(res2["ok"])
        self.assertIn("内容过滤", res2["error"])

        model2 = self._start_model(steps)
        p1, p2, p3, p4, p5 = self._openai_env(model2)
        with p1, p2, p3, p4, p5, patch.object(analysis_stream, "DEFAULT_IDLE_SECONDS", 0.35):
            res2 = dispatch_preferences.run_review(store, llm_service.call_llm_with_meta, rows)
        self.assertTrue(res2["ok"], res2)


if __name__ == "__main__":
    unittest.main()
