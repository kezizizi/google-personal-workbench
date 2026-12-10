#!/usr/bin/env python3
"""ADR-0032 验收：微信分析整批一次读取、开思考、失败即停并报原因。

假模型是本机回环上的 SSE 服务（见 wechat_whole_run_stream_test.FakeModel），夹具全部合成。
"""
from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import analysis_stream as stream  # noqa: E402
import collect_deadline  # noqa: E402
import config  # noqa: E402
import llm_service  # noqa: E402
import server  # noqa: E402
import store_fixtures  # noqa: E402
import wechat_archive  # noqa: E402
import wechat_jobs  # noqa: E402
import wechat_pipeline  # noqa: E402
from wechat_routes import WechatRoutes  # noqa: E402
from wechat_whole_run_stream_test import FakeModel, delta  # noqa: E402

NL = chr(10)
HEADER = [
    "# 微信原始聊天增量归档（不脱敏）", "",
    "- **实际窗口**：`2030-01-06 08:00:00` ~ `2030-01-06 21:00:00`（跨度 13 小时）", "",
]


def message(n, text="例行通知"):
    return f"- [2030-01-06 08:{n % 60:02d}] 张三: 第{n}条 {text}"


def archive(chats):
    """chats: [(会话名, [消息行...])]"""
    lines = list(HEADER) + ["## L1消息原文", ""]
    for name, rows in chats:
        lines += [f"### {name}（{len(rows)} 条）", "", *rows, ""]
    return NL.join(lines)


def answer(*proposals):
    return json.dumps({"proposals": list(proposals)}, ensure_ascii=False)


def proposal(summary, evidence, **extra):
    row = {"mode": "create", "kind": "task", "summary": summary, "goal": "按时办理", "evidence": evidence,
           "due_at": "2030-01-08", "category": "", "supporting_evidence": []}
    row.update(extra)
    return row


def reply_steps(text):
    return [("data", delta(reasoning="先想一想")), ("data", delta(text)), ("data", delta(finish="stop")),
            ("data", "[DONE]")]


def target_for(model):
    return {"protocol": "openai", "model": "fixture-model", "label": "fixture-model",
            "endpoint": model.endpoint, "headers": {"Content-Type": "application/json"},
            "payload": lambda prompt: {"model": "fixture-model", "stream": True,
                                       "messages": [{"role": "user", "content": prompt}]}}


class WholeRunTest(unittest.TestCase):
    def setUp(self):
        store_fixtures.reset()
        self.models = []
        self.path = None

    def tearDown(self):
        for model in self.models:
            model.close()
        if self.path:
            self.path.unlink(missing_ok=True)
            wechat_archive.wechat_proposals_path(self.path).unlink(missing_ok=True)

    def model(self, steps=(), **kwargs):
        model = FakeModel(steps, **kwargs)
        self.models.append(model)
        patcher = patch.object(llm_service, "_analysis_target", return_value=target_for(model))
        patcher.start()
        self.addCleanup(patcher.stop)
        return model

    def write_archive(self, chats, name="fixture_whole_wechat_raw.md"):
        self.path = config.WECHAT_DIR / name
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(archive(chats), encoding="utf-8")
        return self.path

    def small_chats(self):
        return [("班群", [message(1, "周六上午开转正大会"), message(2)]), ("课题组", [message(3), message(4)])]

    # --- 请求形态 ----------------------------------------------------------
    def test_small_archive_is_one_request_with_reasoning_left_on_and_no_time_limit(self):
        evidence = message(1, "周六上午开转正大会")
        model = self.model(reply_steps(answer(proposal("转正大会", evidence))))
        text = archive(self.small_chats())
        outer = collect_deadline.deadline.set(time.monotonic() + 600)
        seen = []
        real = llm_service.analysis_stream.stream_text

        def spy(*args, **kwargs):
            seen.append((dict(kwargs), collect_deadline.deadline.get()))
            return real(*args, **kwargs)

        try:
            with patch.object(llm_service.analysis_stream, "stream_text", side_effect=spy):
                result = llm_service.analyze_text_to_proposals(text, "微信增量采集记录")
            self.assertGreater(collect_deadline.remaining(10 ** 6), 500, "分析不能吃掉整条采集链的额度")
        finally:
            collect_deadline.deadline.reset(outer)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(len(model.requests), 1)
        body = model.requests[0]
        for forbidden in ("reasoning_effort", "thinking"):
            self.assertNotIn(forbidden, body)
        self.assertEqual(sorted(seen[0][0]), ["cancel", "idle_seconds", "on_event"], "只有空闲窗口，没有总时限")
        self.assertIsNone(seen[0][1], "请求期间不带采集链的时限")
        for line in ("### 班群", "### 课题组"):
            self.assertIn(line, body["messages"][0]["content"])
        self.assertEqual(result["batches"], {"total": 1, "succeeded": 1})
        self.assertEqual(result["proposals"][0]["evidence"], evidence)

    def test_claude_request_raises_the_output_limit_and_sends_no_thinking_field(self):
        with patch("onboarding.settings", return_value={"builtin_provider": "Claude", "builtin_model": "m",
                                                        "custom_api": ""}), \
                patch("onboarding.credential", return_value="k"), patch.object(llm_service, "TEST_MODE", False):
            target = llm_service._analysis_target()
        body = target["payload"]("x")
        self.assertGreater(body["max_tokens"], 4096)
        self.assertTrue(body["stream"])
        self.assertNotIn("thinking", body)

    def test_openai_request_has_no_reasoning_fields(self):
        with patch("onboarding.settings", return_value={"builtin_provider": "DeepSeek", "builtin_model": "m",
                                                        "custom_api": ""}), \
                patch("onboarding.credential", return_value="k"), patch.object(llm_service, "TEST_MODE", False):
            body = llm_service._analysis_target()["payload"]("x")
        self.assertTrue(body["stream"])
        self.assertNotIn("reasoning_effort", body)
        self.assertNotIn("thinking", body)

    # --- 分批 --------------------------------------------------------------
    def test_batches_break_between_conversations_and_carry_the_header(self):
        chats = [(f"会话{i}", [message(i * 10 + j, "内容" * 20) for j in range(1, 4)]) for i in range(1, 7)]
        text = archive(chats)
        batches = llm_service.split_run_batches(text, 700)
        self.assertGreater(len(batches), 1)
        for batch in batches:
            self.assertIn("微信原始聊天增量归档", batch)
            sections = batch.split("### ")[1:]
            self.assertTrue(sections)
            for section in sections:
                self.assertEqual(sum(1 for line in section.splitlines() if line.startswith("- [")), 3,
                                 "完整会话不能被拆开")
        joined = NL.join(batches)
        for i in range(1, 7):
            for j in range(1, 4):
                self.assertEqual(joined.count(f"第{i * 10 + j}条"), 1)

    def test_oversized_conversation_splits_at_messages_keeping_heading_and_previous_message(self):
        rows = [message(n, "很长的内容" * 8) for n in range(1, 31)]
        text = archive([("大群", rows), ("小群", [message(99)])])
        batches = llm_service.split_run_batches(text, 600)
        big = [batch for batch in batches if "### 大群" in batch]
        self.assertGreater(len(big), 1)
        previous_last = None
        for part in big:
            self.assertIn("### 大群（30 条）", part)
            lines = [line for line in part.splitlines() if line.startswith("- [") and "第99条" not in line]
            if previous_last is not None:
                self.assertEqual(lines[0], previous_last, "后一部分带上前一条消息")
            previous_last = lines[-1]
            self.assertTrue(all(line in rows for line in lines), "只在消息边界切开，不切断单条消息")
        covered = {line for part in big for line in part.splitlines() if line.startswith("- [") and "第99条" not in line}
        self.assertEqual(covered, set(rows))
        self.assertTrue(any("### 小群" in batch for batch in batches))

    def test_later_batch_prompt_carries_candidates_found_earlier_and_matters_merge(self):
        pad = "补充说明" * 40
        chats = [("甲群", [message(1, "周六开转正大会" + pad)]), ("乙群", [message(2, "转正大会改到下午" + pad)])]
        text = archive(chats)
        model = self.model(
            reply_steps(answer(proposal("转正大会", message(1, "周六开转正大会" + pad)))))
        model.steps = None
        responses = [
            reply_steps(answer(proposal("转正大会", message(1, "周六开转正大会" + pad)))),
            reply_steps(answer(proposal("转正大会", message(2, "转正大会改到下午" + pad)))),
        ]
        prompts = []

        def call(prompt, **_kwargs):
            prompts.append(prompt)
            fake = FakeModel(responses[len(prompts) - 1])
            self.models.append(fake)
            return llm_service.analysis_stream.stream_text(
                "openai", fake.endpoint, {}, {"stream": True}, idle_seconds=5), "fixture"

        with patch.object(llm_service, "call_analysis_model", side_effect=call):
            result = llm_service.analyze_text_to_proposals(text, "微信增量采集记录", budget_chars=450)
        self.assertEqual(len(prompts), 2)
        self.assertNotIn("前面的批次已经找到", prompts[0])
        self.assertIn("前面的批次已经找到", prompts[1])
        self.assertIn("转正大会", prompts[1])
        self.assertEqual([row["summary"] for row in result["proposals"]], ["转正大会"])
        merged = result["proposals"][0]
        self.assertEqual(set([merged["evidence"], *merged["supporting_evidence"]]),
                         {message(1, "周六开转正大会" + pad), message(2, "转正大会改到下午" + pad)})
        self.assertEqual(result["batches"], {"total": 2, "succeeded": 2})

    # --- 失败：各自带原因，不登记、不写缓存、不动旧候选 --------------------
    def analyze_via_handler(self, path):
        handler = Mock(spec=server.WorkbenchHandler)
        server.WorkbenchHandler.handle_wechat_analyze_proposals(handler, {"md_path": str(path)})
        return handler.send_json.call_args.args

    def assert_stops_with(self, cause, text_part):
        path = self.write_archive(self.small_chats())
        old = {"ok": True, "status": "success", "proposals": [{"summary": "旧候选", "evidence": "x"}]}
        proposals_path = wechat_archive.wechat_proposals_path(path)
        before = store_fixtures.candidates()
        with patch.object(wechat_pipeline, "register_import_candidates") as register, \
                patch("wechat_routes.register_import_candidates") as register2:
            code, body = self.analyze_via_handler(path)
        self.assertEqual(code, 200)
        self.assertFalse(body["ok"])
        self.assertEqual(body["status"], "failed")
        self.assertEqual(body["failure_cause"], cause)
        self.assertIn(text_part, body["error"])
        self.assertEqual(body["proposals"], [])
        register.assert_not_called()
        register2.assert_not_called()
        self.assertFalse(proposals_path.exists(), "失败的一轮不写缓存")
        self.assertEqual(store_fixtures.candidates(), before)
        del old

    def test_http_error_stops_with_its_cause(self):
        self.model(status=500)
        self.assert_stops_with(stream.HTTP, "500")

    def test_provider_error_message_stops_with_its_cause(self):
        self.model([("data", {"error": {"message": "账户欠费"}})])
        self.assert_stops_with(stream.PROVIDER, "账户欠费")

    def test_truncated_answer_stops_with_its_cause(self):
        self.model([("data", delta('{"proposals": ')), ("data", delta(finish="length"))])
        self.assert_stops_with(stream.TRUNCATED, "截断")

    def test_empty_answer_stops_with_its_cause(self):
        self.model([("data", delta(finish="stop")), ("data", "[DONE]")])
        self.assert_stops_with(stream.EMPTY, "没有返回")

    def test_non_json_answer_stops_with_its_cause(self):
        self.model(reply_steps("好的，我来帮你看看"))
        self.assert_stops_with(stream.NOT_JSON, "JSON")

    def test_silence_stops_with_its_cause(self):
        self.model([("data", delta("{")), ("sleep", 5)])
        with patch.object(llm_service, "ANALYSIS_IDLE_SECONDS", 0.4):
            self.assert_stops_with(stream.IDLE, "没有")

    def test_old_candidates_survive_a_failed_rerun(self):
        path = self.write_archive(self.small_chats())
        evidence = message(1, "周六上午开转正大会")
        self.model(reply_steps(answer(proposal("转正大会", evidence))))
        code, body = self.analyze_via_handler(path)
        self.assertTrue(body["ok"])
        wechat_archive.wechat_proposals_path(path).unlink()
        kept = store_fixtures.candidates()
        self.assertEqual(len(kept), 1)
        self.models[-1].status = 500
        code, body = self.analyze_via_handler(path)
        self.assertFalse(body["ok"])
        self.assertEqual(store_fixtures.candidates(), kept)

    def test_model_that_keeps_thinking_past_the_idle_window_is_not_stopped(self):
        evidence = message(1, "周六上午开转正大会")
        steps = [("data", delta(reasoning="想")), ("sleep", 0.1)] * 10
        steps += reply_steps(answer(proposal("转正大会", evidence)))[1:]
        self.model(steps)
        with patch.object(llm_service, "ANALYSIS_IDLE_SECONDS", 0.35):
            result = llm_service.analyze_text_to_proposals(archive(self.small_chats()), "微信增量采集记录")
        self.assertTrue(result["ok"], result.get("error"))

    # --- 证据 / 缓存 --------------------------------------------------------
    def test_all_candidates_losing_their_evidence_is_a_failure_not_no_proposals(self):
        path = self.write_archive(self.small_chats())
        self.model(reply_steps(answer(proposal("编造的事", "- [2030-01-06 08:00] 谁: 这句话归档里没有"))))
        result = wechat_pipeline.analyze_wechat_log(path)
        self.assertFalse(result["ok"])
        self.assertEqual(result["failure_cause"], stream.EVIDENCE)
        self.assertIn("对不上", result["error"])
        code, body = self.analyze_via_handler(path)
        self.assertFalse(body["ok"])
        self.assertFalse(wechat_archive.wechat_proposals_path(path).exists())

    def test_genuinely_empty_answer_is_cached_and_reused(self):
        path = self.write_archive(self.small_chats())
        model = self.model(reply_steps(answer()))
        code, body = self.analyze_via_handler(path)
        self.assertTrue(body["ok"])
        self.assertEqual(body["proposals"], [])
        self.assertTrue(wechat_archive.wechat_proposals_path(path).exists())
        self.analyze_via_handler(path)
        self.assertEqual(len(model.requests), 1, "合法的空结果直接复用缓存")

    def test_successful_result_with_candidates_is_cached(self):
        path = self.write_archive(self.small_chats())
        self.model(reply_steps(answer(proposal("转正大会", message(1, "周六上午开转正大会")))))
        code, body = self.analyze_via_handler(path)
        self.assertTrue(body["ok"])
        stored = json.loads(wechat_archive.wechat_proposals_path(path).read_text(encoding="utf-8"))
        self.assertEqual(stored["batches"], {"total": 1, "succeeded": 1})

    # --- 取消与阶段 ---------------------------------------------------------
    def test_user_can_cancel_a_running_analysis(self):
        path = self.write_archive(self.small_chats())
        self.model([("data", delta(reasoning="想")), ("sleep", 20)])
        handler = Mock(spec=server.WorkbenchHandler)
        server.WorkbenchHandler.handle_wechat_analyze_proposals(handler, {"md_path": str(path)}, background=True)
        started = handler.send_json.call_args.args[1]
        job_id = started["job_id"]
        deadline = time.monotonic() + 5
        while wechat_jobs.status(job_id).get("stage") not in {"thinking", "writing"} and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(wechat_jobs.status(job_id)["stage"], "thinking")
        cancel = Mock(spec=server.WorkbenchHandler)
        WechatRoutes.handle_wechat_analyze_cancel(cancel, {"job_id": job_id})
        self.assertEqual(cancel.send_json.call_args.args[0], 202)
        deadline = time.monotonic() + 5
        while wechat_jobs.status(job_id)["state"] != "finished" and time.monotonic() < deadline:
            time.sleep(0.05)
        job = wechat_jobs.status(job_id)
        self.assertEqual(job["state"], "finished")
        self.assertEqual(job["result"]["failure_cause"], stream.CANCELLED)
        self.assertEqual(job["result"]["status"], "cancelled")
        self.assertFalse(wechat_archive.wechat_proposals_path(path).exists())
        missing = Mock(spec=server.WorkbenchHandler)
        WechatRoutes.handle_wechat_analyze_cancel(missing, {"job_id": "nope"})
        self.assertEqual(missing.send_json.call_args.args[0], 404)

    def test_subscription_source_failure_maps_to_a_cause_and_cancel_lets_go(self):
        with patch("model_sources.selected", return_value="codex"),                 patch("model_sources.subscription_reply", return_value=(False, "无法启动订阅助手", "Codex")):
            with self.assertRaises(stream.AnalysisFailure) as caught:
                llm_service.call_analysis_model("x")
        self.assertEqual(caught.exception.cause, stream.PROVIDER)
        release = threading.Event()
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        started = time.monotonic()
        with patch("model_sources.selected", return_value="codex"),                 patch("model_sources.subscription_reply", side_effect=lambda *a, **k: release.wait(10) and (True, "{}", "Codex")):
            with self.assertRaises(stream.AnalysisFailure) as caught:
                llm_service.call_analysis_model("x", cancel=cancel)
        release.set()
        self.assertEqual(caught.exception.cause, stream.CANCELLED)
        self.assertLess(time.monotonic() - started, 3)

    def test_confirmed_identity_profile_reaches_the_whole_run_request(self):
        marker = json.dumps({"names": ["测试称呼甲"], "roles": ["夹具角色"]}, ensure_ascii=False)
        model = self.model(reply_steps(answer()))
        with patch("identity_profile.prompt_text", return_value=marker):
            result = llm_service.analyze_text_to_proposals(archive(self.small_chats()), "微信增量采集记录")
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(len(model.requests), 1)
        self.assertIn(marker, model.requests[0]["messages"][0]["content"])

    def test_conversations_outside_the_collection_scope_never_reach_the_request(self):
        import onboarding
        cfg = config.DATA_DIR / "config" / "wechat-whole-run-scope.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"isolated_sessions": [{"chat": "被排除的群", "subfolder": "fixture-only"}]},
                                  ensure_ascii=False), encoding="utf-8")
        self.addCleanup(cfg.unlink, missing_ok=True)
        path = self.write_archive([("被排除的群", [message(1, "不该外发的内容")]),
                                   ("普通群", [message(2, "周六开转正大会")])])
        model = self.model(reply_steps(answer()))
        with patch.object(onboarding, "wechat_config_path", return_value=cfg):
            result = wechat_pipeline.analyze_wechat_log(path)
        self.assertTrue(result["ok"], result.get("error"))
        prompt = model.requests[0]["messages"][0]["content"]
        self.assertIn("普通群", prompt)
        self.assertNotIn("被排除的群", prompt)
        self.assertNotIn("不该外发的内容", prompt)

    def test_context_budget_follows_the_model_window_and_leaves_room_for_the_answer(self):
        self.assertGreater(llm_service.analysis_budget_chars("gemini-2.5-pro"),
                           llm_service.analysis_budget_chars("deepseek-chat"))
        self.assertLess(llm_service.analysis_budget_chars("deepseek-chat"), llm_service.model_context_tokens("deepseek-chat"))
        self.assertLess(llm_service.analysis_budget_chars("unknown-model"),
                        llm_service.model_context_tokens("deepseek-chat"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
