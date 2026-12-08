#!/usr/bin/env python3
"""v0.2.8 回归：手动采集接上与定时任务同一条链条 + 微信记录分片分析。

覆盖：
1. 界面「立即采集」成功后会跑完整链条：归档 → 自动更新/新建卡片 → 日报，
   并把自动落地结果（新增几张、更新几张、是否失败）放进接口返回
2. 自动整理开关关着时，手动采集保持原行为（只有归档与日报，不建卡）
3. 采集失败（非 0 退出）时不触发后续链条
4. 大包按消息边界分片：每片不超过设定的条数/字符数，消息不丢不重
5. 分片结果合并：各片候选都进最终结果，同一条候选跨片重复只留一条
6. 单片失败按指数退避重试，重试成功则整轮算全部成功
7. 单片重试仍失败时整轮记「部分成功」：好片照常落地，坏片原因分清超时与其他错误
8. 所有分片都失败时整轮记「失败」，不建卡但回执如实留痕
9. 跨片重复的候选在自动落地这一层也不会重复建卡

全部使用合成夹具，落在隔离测试目录内，不触碰真实卡片 / 日历 / 微信资料，
也不读取 02_inbox/wechat/restricted/。
"""

from __future__ import annotations

import datetime as dt
import io
import json
import sys
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))

import collect_deadline  # noqa: E402
import config  # noqa: E402
import llm_protocol  # noqa: E402
import llm_service  # noqa: E402
import onboarding  # noqa: E402
import server  # noqa: E402
import import_sources  # noqa: E402
import local_schedules  # noqa: E402
import wechat_archive  # noqa: E402
import wechat_auto_apply  # noqa: E402
import wechat_landing  # noqa: E402
import wechat_pipeline  # noqa: E402
from split_patch import patch_server  # noqa: E402
import wechat_collect_runtime as collect_runtime  # noqa: E402

RUN_STAMP = "2030-01-06_0900"
RUN_ID = RUN_STAMP
LOG_NAME = f"{RUN_STAMP}_wechat_raw.md"
NOW = dt.datetime(2030, 1, 6, 9, 0, tzinfo=config.named_time_zone("Asia/Shanghai"))


class _FakeResponse:
    """Minimal stand-in for the opener's response object."""

    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def read(self):
        return self._body


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def create_proposal(summary="提交学年材料", goal="把学年材料交到学工办", index=0, **overrides):
    proposal = {
        "mode": "create",
        "kind": "task",
        "summary": summary,
        "container_name": "我的任务",
        "due_at": "2030-01-08",
        "start_at": "",
        "end_at": "",
        "location": "",
        "background": "微信群里通知",
        "goal": goal,
        "progress": [],
        "blockers": [],
        "local_file_path": "",
        "source_key": f"{LOG_NAME}:{index}",
    }
    proposal.update(overrides)
    return proposal


def build_log(chats=(("班群", 22), ("课题组群", 22)), message_chars=60):
    """造一份与采集器同形的增量归档：抬头 + 扫描统计 + 每会话一段消息原文。"""
    total = sum(count for _, count in chats)
    lines = [
        "# 微信原始聊天增量归档（不脱敏）",
        "",
        "- **实际窗口**：`2030-01-06 08:00:00` ~ `2030-01-06 09:00:00`（跨度 1 小时）",
        f"- **消息总数**：{total} 条",
        "- **检索异常数**：0",
        "",
        "## 会话扫描统计",
        "| 层级 | 会话名 | 新消息数 | 状态 |",
        "| :--- | :--- | ---: | :--- |",
    ]
    for tier, (chat, count) in zip(("L1", "L2"), chats):
        lines.append(f"| {tier} | {chat} | {count} | 正常 |")
    lines.append("")
    marker = 0
    for tier, (chat, count) in zip(("L1", "L2"), chats):
        lines.append(f"## {tier}消息原文")
        lines.append("")
        lines.append(f"### {chat}（{count} 条）")
        lines.append("")
        for _ in range(count):
            marker += 1
            filler = "请在本周内处理并回复" * 4
            lines.append(f"- 2030-01-06 08:10:00 张三：第{marker}条通知，{filler}"[:message_chars + 40])
        lines.append("")
    return "\n".join(lines), marker


def message_markers(text: str):
    """取出文本里每条消息的编号，用来核对分片有没有丢消息或重复。"""
    markers = []
    for line in text.splitlines():
        if line.startswith("- ") and "第" in line and "条通知" in line:
            markers.append(line.split("第", 1)[1].split("条通知", 1)[0])
    return markers


class WechatChunkedAnalysisTests(unittest.TestCase):
    def setUp(self):
        assert config.TEST_MODE and config.RUNTIME_PROFILE == "public"
        assert onboarding.SETTINGS.is_relative_to(config.DATA_DIR)
        self.log = config.WECHAT_DIR / LOG_NAME
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text("合成夹具：群里通知周六前把学年材料交到学工办。", encoding="utf-8")
        self._reset_state()
        for name in ("sync_projects_to_drive_async", "sync_source_back_async"):
            patcher = patch_server(name)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        self._reset_state()

    def _reset_state(self):
        write_json(config.PROJECTS_JSON, {"projects": []})
        local_schedules.LOCAL_SCHEDULES_JSON.unlink(missing_ok=True)
        import_sources.import_candidate_path().unlink(missing_ok=True)
        wechat_auto_apply.ledger_path().unlink(missing_ok=True)
        if config.WECHAT_DIR.exists():
            for pattern in ("*_auto_apply.json", f"{RUN_STAMP}_wechat_raw*"):
                for path in config.WECHAT_DIR.glob(pattern):
                    path.unlink(missing_ok=True)

    def _cards(self):
        return server.load_json(config.PROJECTS_JSON).get("projects", [])

    def _execute(self, analyzed):
        return wechat_auto_apply.execute(analyzed, self.log, wechat_landing._auto_apply_items, now=NOW)

    # --- 1~3. 手动采集接链 ------------------------------------------------
    def test_manual_collect_runs_the_full_chain(self):
        handler = Mock(spec=server.WorkbenchHandler)
        collected = {"ok": True, "total_messages": 68, "md_path": str(self.log)}
        analyzed = {"ok": True, "status": "success", "proposals": [create_proposal(category="workbench", evidence="合成消息")],
                    "chunks": {"total": 1, "succeeded": 1, "failed": 0}, "chunk_failures": []}
        with (patch_server("run_cmd", return_value=(0, json.dumps(collected), "")),
              patch_server("analyze_wechat_log", return_value=analyzed) as analyzed_call,
              patch_server("onboarding_settings", return_value={"wechat_automation": True}),
              patch_server("maybe_generate_brief_from_collection") as brief):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 3})

        analyzed_call.assert_called_once_with(Path(self.log))
        brief.assert_called_once()
        status, body = handler.send_json.call_args.args
        self.assertEqual(status, 200)
        self.assertEqual(body["total_messages"], 68)
        applied = body["wechat_auto_apply"]
        self.assertTrue(applied["automation"])
        self.assertEqual(applied["status"], "success")
        self.assertEqual(applied["new_count"], 1)
        self.assertEqual(applied["updated_count"], 0)
        self.assertEqual(applied["created"], ["提交学年材料"])
        self.assertEqual(applied["failures"], [])
        self.assertEqual(self._cards(), [])
        self.assertEqual([item["name"] for item in server.load_local_schedules()], ["提交学年材料"])
        receipt = server.load_json(wechat_auto_apply.receipt_path(self.log))
        self.assertEqual(receipt["new_count"], 1)
        self.assertEqual(receipt["status"], "success")

    def test_manual_collect_analyzes_and_registers_candidates_when_automation_off(self):
        handler = Mock(spec=server.WorkbenchHandler)
        collected = {"ok": True, "total_messages": 68, "md_path": str(self.log)}
        with (patch_server("run_cmd", return_value=(0, json.dumps(collected), "")),
              patch_server("analyze_wechat_log", return_value={
                  "ok": True, "status": "success", "proposals": [create_proposal(evidence="合成消息")],
              }) as analyzed_call,
              patch_server("onboarding_settings", return_value={"wechat_automation": False}),
              patch_server("maybe_generate_brief_from_collection") as brief):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 3})

        analyzed_call.assert_called_once()
        brief.assert_called_once()
        status, body = handler.send_json.call_args.args
        self.assertEqual(status, 200)
        self.assertEqual(body["wechat_auto_apply"]["new_count"], 0)
        self.assertEqual(body["wechat_auto_apply"]["skipped_count"], 1)
        self.assertEqual(self._cards(), [])

    def test_failed_collect_does_not_run_the_chain(self):
        handler = Mock(spec=server.WorkbenchHandler)
        with (patch_server("run_cmd", return_value=(1, json.dumps({"ok": False}), "")),
              patch_server("run_wechat_follow_up") as follow_up):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 3})
        follow_up.assert_not_called()
        self.assertEqual(handler.send_json.call_args.args[0], 500)

    def test_collect_response_reports_partial_analysis_without_landing(self):
        handler = Mock(spec=server.WorkbenchHandler)
        collected = {"ok": True, "total_messages": 68, "md_path": str(self.log)}
        analyzed = {"ok": True, "status": "partial", "proposals": [create_proposal(category="workbench", evidence="合成消息")],
                    "chunks": {"total": 2, "succeeded": 1, "failed": 1},
                    "chunk_failures": [{"chunk": 2, "reason": "连接主力模型超时，请检查网络后重试。",
                                        "kind": "timeout"}]}
        with (patch_server("run_cmd", return_value=(0, json.dumps(collected), "")),
              patch_server("analyze_wechat_log", return_value=analyzed),
              patch_server("onboarding_settings", return_value={"wechat_automation": True}),
              patch_server("maybe_generate_brief_from_collection")):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 3})

        applied = handler.send_json.call_args.args[1]["wechat_auto_apply"]
        self.assertEqual(applied["status"], "partial")
        self.assertEqual(applied["new_count"], 0)
        self.assertEqual(applied["skipped_count"], 1)
        self.assertEqual(applied["chunks"], {"total": 2, "succeeded": 1, "failed": 1})
        self.assertEqual(applied["failures"][0]["kind"], "timeout")

    # --- 4. 分片规则 -------------------------------------------------------
    def test_split_respects_limits_and_keeps_every_message(self):
        text, total = build_log()
        chunks = llm_service.split_log_chunks(text)
        self.assertGreater(len(chunks), 1)
        markers = []
        for chunk in chunks:
            self.assertLessEqual(len(message_markers(chunk)), llm_service.ANALYSIS_CHUNK_MAX_MESSAGES)
            self.assertLessEqual(len(chunk), llm_service.ANALYSIS_CHUNK_MAX_CHARS + 600)
            self.assertIn("微信原始聊天增量归档", chunk)  # 每片都带上窗口抬头
            markers.extend(message_markers(chunk))
        self.assertEqual(sorted(set(markers), key=int), [str(i) for i in range(1, total + 1)])
        self.assertGreater(len(markers), total)

    def test_short_text_stays_one_chunk(self):
        self.assertEqual(llm_service.split_log_chunks("只有一条消息"), ["只有一条消息"])

    # --- 5. 分片合并与跨片去重 --------------------------------------------
    def test_chunk_proposals_are_merged_and_deduplicated(self):
        text, _ = build_log()
        calls = []

        def fake_llm(prompt, timeout=75, **_options):
            calls.append(prompt)
            index = len(calls)
            return True, json.dumps({"proposals": [
                create_proposal(summary=f"第{index}件新事项", goal=f"处理第{index}件", index=index - 1),
                create_proposal(summary="跨度片都出现的同一件事", goal="只该建一张卡", index=index - 1),
            ]}, ensure_ascii=False), "fixture"

        with patch.object(llm_service, "call_llm_with_meta", side_effect=fake_llm):
            result = llm_service.analyze_text_to_proposals(text, "微信增量采集记录")

        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["chunks"]["total"], len(calls))
        self.assertGreater(len(calls), 1)
        summaries = [row["summary"] for row in result["proposals"]]
        self.assertEqual(summaries.count("跨度片都出现的同一件事"), 1)
        self.assertEqual(len(summaries), len(calls) + 1)
        self.assertEqual(result["chunk_failures"], [])

    def test_duplicate_candidate_across_chunks_creates_one_card(self):
        text, _ = build_log()
        evidence = next(line for line in text.splitlines() if message_markers(line) == ["20"])
        same = {"proposals": [create_proposal(index=0, evidence=evidence)]}

        def fake_llm(prompt, timeout=75, **_options):
            return True, json.dumps(same, ensure_ascii=False), "fixture"

        # 走 server 的分析入口，source_key 才和真实链路一致。
        big_log = config.WECHAT_DIR / "fixture_chunked_wechat_raw.md"
        big_log.write_text(text, encoding="utf-8")
        try:
            with patch.object(llm_service, "call_llm_with_meta", side_effect=fake_llm):
                analyzed = wechat_pipeline.analyze_wechat_log(big_log)
            self.assertEqual(len(analyzed["proposals"]), 1)
            receipt = wechat_auto_apply.execute(analyzed, big_log, wechat_landing._auto_apply_items, now=NOW)
            self.assertEqual(receipt["new_count"], 1)
            self.assertEqual(len(self._cards()), 1)
        finally:
            for pattern in ("fixture_chunked_wechat_raw*", "fixture_chunked_wechat_raw_auto_apply.json"):
                for path in config.WECHAT_DIR.glob(pattern):
                    path.unlink(missing_ok=True)

    def test_plan_level_dedupes_same_candidate_from_different_chunks(self):
        first = create_proposal(index=0, source_key=f"{LOG_NAME}:0")
        second = create_proposal(index=7, source_key=f"{LOG_NAME}:7")
        receipt = self._execute({"ok": True, "status": "success", "proposals": [first, second]})
        self.assertEqual(receipt["new_count"], 1)
        self.assertEqual(len(self._cards()), 1)
        self.assertIn("跨片重复", " ".join(row["reason"] for row in receipt["skipped"]))

    # --- 6. 单片重试 -------------------------------------------------------
    def test_failed_chunk_is_retried_with_backoff(self):
        text, _ = build_log()
        attempts = []

        def flaky(prompt, timeout=75, **_options):
            attempts.append(prompt)
            if len(attempts) == 1:
                return False, "连接主力模型超时，请检查网络后重试。", ""
            return True, json.dumps({"proposals": [create_proposal()]}, ensure_ascii=False), "fixture"

        with (patch.object(llm_service, "call_llm_with_meta", side_effect=flaky),
              patch("time.sleep") as sleeper):
            result = llm_service.analyze_text_to_proposals(text, "微信增量采集记录")

        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["chunk_failures"], [])
        slept = [call.args[0] for call in sleeper.call_args_list]
        self.assertEqual(slept, [llm_service.ANALYSIS_RETRY_BASE_SECONDS])

    def test_retry_stops_at_the_attempt_cap(self):
        text, _ = build_log()
        attempts = []

        def always_timeout(prompt, timeout=75, **_options):
            attempts.append(prompt)
            return False, "连接主力模型超时，请检查网络后重试。", ""

        chunks = min(len(llm_service.split_log_chunks(text)), llm_service.ANALYSIS_TIMEOUT_STREAK)
        with (patch.object(llm_service, "call_llm_with_meta", side_effect=always_timeout),
              patch("time.sleep") as sleeper):
            result = llm_service.analyze_text_to_proposals(text, "微信增量采集记录")

        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(attempts), chunks * llm_service.ANALYSIS_CHUNK_MAX_ATTEMPTS)
        self.assertEqual(len(sleeper.call_args_list), chunks * (llm_service.ANALYSIS_CHUNK_MAX_ATTEMPTS - 1))
        self.assertEqual(result["failure_kind"], "timeout")

    def test_non_retryable_error_is_not_retried(self):
        text, _ = build_log()
        attempts = []

        def bad_config(prompt, timeout=75, **_options):
            attempts.append(prompt)
            return False, "模型认证失败，请在设置中检查主力模型密钥。", ""

        chunks = len(llm_service.split_log_chunks(text))
        with (patch.object(llm_service, "call_llm_with_meta", side_effect=bad_config),
              patch("time.sleep") as sleeper):
            result = llm_service.analyze_text_to_proposals(text, "微信增量采集记录")

        self.assertFalse(result["ok"])
        self.assertEqual(len(attempts), chunks)
        sleeper.assert_not_called()
        self.assertEqual(result["failure_kind"], "other")

    # --- 7. 部分成功 -------------------------------------------------------
    def test_partial_success_lands_good_chunks_and_marks_bad_one(self):
        text, _ = build_log()
        chunks = len(llm_service.split_log_chunks(text))
        self.assertGreaterEqual(chunks, 2)
        seen = []

        def half_broken(prompt, timeout=75, **_options):
            seen.append(prompt)
            # 第一片正常，其余片第一次成功；把第二片的前三次打成超时。
            if len(seen) in {2, 3, 4}:
                return False, "连接主力模型超时，请检查网络后重试。", ""
            return True, json.dumps({"proposals": [create_proposal(summary=f"事项{len(seen)}",
                                                                   goal="处理通知",
                                                                   index=len(seen))]},
                                    ensure_ascii=False), "fixture"

        with (patch.object(llm_service, "call_llm_with_meta", side_effect=half_broken),
              patch("time.sleep")):
            result = llm_service.analyze_text_to_proposals(text, "微信增量采集记录")

        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["chunks"]["failed"], 1)
        self.assertEqual(result["chunk_failures"][0]["chunk"], 2)
        self.assertEqual(result["chunk_failures"][0]["kind"], "timeout")
        self.assertEqual(len(result["proposals"]), chunks - 1)

        receipt = self._execute(result)
        self.assertEqual(receipt["status"], "partial")
        self.assertEqual(receipt["model_ok"], True)
        self.assertEqual(receipt["new_count"], chunks - 1)
        self.assertEqual(receipt["failures"][0]["kind"], "timeout")
        self.assertIn("超时", receipt["failures"][0]["reason"])
        self.assertEqual(receipt["chunks"], {"total": chunks, "succeeded": chunks - 1, "failed": 1})
        self.assertEqual(len(self._cards()), chunks - 1)

    def test_other_error_kind_is_recorded_separately(self):
        analyzed = {"ok": True, "status": "partial", "proposals": [],
                    "chunks": {"total": 2, "succeeded": 1, "failed": 1},
                    "chunk_failures": [{"chunk": 2,
                                        "reason": "模型服务限流或额度不足，请稍后重试或检查账户额度。",
                                        "kind": "other"}]}
        receipt = self._execute(analyzed)
        self.assertEqual(receipt["status"], "partial")
        self.assertEqual(receipt["failures"][0]["kind"], "other")

    # --- 8. 全部失败 -------------------------------------------------------
    def test_all_chunks_failed_creates_nothing_but_records_status(self):
        analyzed = {"ok": False, "status": "failed", "proposals": [],
                    "chunks": {"total": 3, "succeeded": 0, "failed": 3},
                    "chunk_failures": [{"chunk": 1, "reason": "连接主力模型超时，请检查网络后重试。",
                                        "kind": "timeout"},
                                       {"chunk": 2, "reason": "连接主力模型超时，请检查网络后重试。",
                                        "kind": "timeout"},
                                       {"chunk": 3, "reason": "连接主力模型超时，请检查网络后重试。",
                                        "kind": "timeout"}],
                    "error": "连接主力模型超时，请检查网络后重试。", "failure_kind": "timeout"}
        receipt = self._execute(analyzed)
        self.assertFalse(receipt["model_ok"])
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["new_count"], 0)
        self.assertEqual(self._cards(), [])
        self.assertEqual(receipt["chunks"], {"total": 3, "succeeded": 0, "failed": 3})
        self.assertTrue(all(row["kind"] == "timeout" for row in receipt["failures"]))

    def test_record_failure_classifies_reason(self):
        timed_out = wechat_auto_apply.record_failure(self.log, "本轮分析或落地未能完成：TimeoutError")
        self.assertEqual(timed_out["status"], "failed")
        self.assertEqual(timed_out["failures"][0]["kind"], "timeout")
        other = wechat_auto_apply.record_failure(self.log, "本轮分析或落地未能完成：ValueError")
        self.assertEqual(other["failures"][0]["kind"], "other")

    # --- 10. 时间预算按分片数给，而不是所有归档共用一个上限 ----------------
    def test_analysis_budget_grows_with_chunk_count(self):
        one = llm_service.analysis_budget_seconds(1)
        many = llm_service.analysis_budget_seconds(23)
        self.assertEqual(one, llm_service.ANALYSIS_BASE_SECONDS + llm_service.ANALYSIS_SECONDS_PER_CHUNK)
        self.assertEqual(many, llm_service.ANALYSIS_BASE_SECONDS
                         + 23 * llm_service.ANALYSIS_SECONDS_PER_CHUNK)
        # 23 片的归档在旧口径下拿到的仍是 900 秒，那正是它撞线的直接原因。
        self.assertGreater(many, 900)

    def test_budget_limit_only_narrows_the_admitted_allowance(self):
        token = collect_deadline.deadline.set(time.monotonic() + 3600)
        try:
            collect_deadline.limit(120)
            self.assertLessEqual(collect_deadline.remaining(10 ** 6), 121)
            collect_deadline.limit(10 ** 6)
            self.assertLessEqual(collect_deadline.remaining(10 ** 6), 121,
                                 "阶段只能收紧预算，不能给自己续时间")
        finally:
            collect_deadline.deadline.reset(token)

    def test_limit_outside_an_admitted_run_changes_nothing(self):
        collect_deadline.limit(1)
        self.assertEqual(collect_deadline.remaining(75), 75)

    def test_analysis_reports_how_much_of_the_archive_it_read(self):
        text, _ = build_log()
        text += "\n".join(f"- 2030-01-06 08:1{i} 张三：第{i}条通知" for i in range(20))
        text = text + "填充" * llm_service.ANALYSIS_INPUT_CHAR_CAP
        chunks = llm_service.split_log_chunks(text)
        self.assertGreaterEqual(len(chunks), 2)

        def fake_llm(prompt, timeout=75, **_options):
            return True, json.dumps({"proposals": [create_proposal()]}, ensure_ascii=False), "fixture"

        with patch.object(llm_service, "call_llm_with_meta", side_effect=fake_llm):
            result = llm_service.analyze_text_to_proposals(text, "微信增量采集记录")

        self.assertTrue(result["truncated"])
        self.assertEqual(result["archive_chars"], len(text.strip()))
        self.assertEqual(result["analyzed_chars"], llm_service.ANALYSIS_INPUT_CHAR_CAP)
        self.assertLess(result["analyzed_chars"], result["archive_chars"])

    # --- 11. 预算耗尽 / 模型持续超时：保留已完成的分片 ---------------------
    def test_budget_exhaustion_keeps_finished_chunks(self):
        text, _ = build_log()
        chunks = len(llm_service.split_log_chunks(text))
        self.assertGreaterEqual(chunks, 3)
        calls = []

        def fake_llm(prompt, timeout=75, **_options):
            calls.append(prompt)
            if len(calls) == 2:
                raise collect_deadline.CollectionTimeout(collect_deadline.TIMEOUT_DETAIL)
            return True, json.dumps({"proposals": [create_proposal(summary=f"事项{len(calls)}")]},
                                    ensure_ascii=False), "fixture"

        with patch.object(llm_service, "call_llm_with_meta", side_effect=fake_llm):
            result = llm_service.analyze_text_to_proposals(text, "微信增量采集记录")

        # 关键：时间到点时不再把整轮结果一起丢掉。
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["incomplete_reason"], "budget")
        self.assertEqual(len(result["proposals"]), 1)
        self.assertEqual(result["chunks"], {"total": chunks, "succeeded": 1, "failed": chunks - 1})
        self.assertEqual(result["unprocessed_chunks"], chunks - 2)
        self.assertEqual(result["chunk_failures"][0]["chunk"], 2)
        self.assertEqual(result["chunk_failures"][0]["kind"], "timeout")
        self.assertIn(f"第 3–{chunks} 个分片", result["chunk_failures"][-1]["reason"])

        # 已完成的那一片照常落地。
        receipt = self._execute(result)
        self.assertEqual(receipt["status"], "partial")
        self.assertEqual(receipt["new_count"], 1)

    def test_sustained_model_timeouts_stop_before_grinding_through_every_chunk(self):
        text, _ = build_log(chats=(("班群", 60), ("课题组群", 60)))
        chunks = len(llm_service.split_log_chunks(text))
        attempts = llm_service.ANALYSIS_CHUNK_MAX_ATTEMPTS
        self.assertGreater(chunks, llm_service.ANALYSIS_TIMEOUT_STREAK)
        calls = []

        def slow(prompt, timeout=75, **_options):
            calls.append(prompt)
            if len(calls) == 1:
                return True, json.dumps({"proposals": [create_proposal()]}, ensure_ascii=False), "fixture"
            return False, "连接主力模型超时，请检查网络后重试。", ""

        with (patch.object(llm_service, "call_llm_with_meta", side_effect=slow),
              patch("time.sleep")):
            result = llm_service.analyze_text_to_proposals(text, "微信增量采集记录")

        # 首片成功，之后连着三个分片都只剩超时 → 收手，而不是把剩余分片逐个耗完。
        self.assertEqual(len(calls), 1 + llm_service.ANALYSIS_TIMEOUT_STREAK * attempts)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["incomplete_reason"], "model_unavailable")
        self.assertGreater(result["unprocessed_chunks"], 0)
        self.assertEqual(result["chunks"]["succeeded"], 1)
        self.assertEqual(result["chunk_failures"][-1]["kind"], "timeout")
        self.assertIn("提前收手", result["chunk_failures"][-1]["reason"])

    # --- 12. 分析结果落盘：部分成功也看得见，重试仍会重算 -------------------
    def _archive(self, name="fixture_partial_wechat_raw.md"):
        text, _ = build_log()
        path = config.WECHAT_DIR / name
        path.write_text(text, encoding="utf-8")
        self.addCleanup(path.unlink, missing_ok=True)
        self.addCleanup(wechat_archive.wechat_proposals_path(path).unlink, missing_ok=True)
        return path

    def _analyze_via_handler(self, path):
        handler = Mock(spec=server.WorkbenchHandler)
        server.WorkbenchHandler.handle_wechat_analyze_proposals(handler, {"md_path": str(path)})
        return handler.send_json.call_args.args

    def test_partial_analysis_is_persisted_so_the_panel_can_show_it(self):
        path = self._archive()
        calls = []
        evidence = next(line for line in path.read_text(encoding="utf-8").splitlines() if message_markers(line))

        def fake_llm(prompt, timeout=75, **_options):
            calls.append(prompt)
            if len(calls) == 2:
                raise collect_deadline.CollectionTimeout(collect_deadline.TIMEOUT_DETAIL)
            return True, json.dumps({"proposals": [create_proposal(evidence=evidence)]}, ensure_ascii=False), "fixture"

        with patch.object(llm_service, "call_llm_with_meta", side_effect=fake_llm):
            code, body = self._analyze_via_handler(path)

        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "partial")
        self.assertEqual(body["incomplete_reason"], "budget")
        stored = server.load_json(wechat_archive.wechat_proposals_path(path))
        self.assertEqual(stored["status"], "partial")
        self.assertEqual(len(stored["proposals"]), 1)
        self.assertTrue(stored["generated_at"])

    def test_partial_result_is_recomputed_instead_of_served_from_cache(self):
        path = self._archive()
        server.atomic_write_json(wechat_archive.wechat_proposals_path(path),
                                 {"ok": True, "status": "partial", "proposals": []})
        answer = (True, json.dumps({"proposals": [create_proposal()]}, ensure_ascii=False), "fixture")
        with patch.object(llm_service, "call_llm_with_meta", return_value=answer) as call:
            code, body = self._analyze_via_handler(path)
        self.assertTrue(call.called, "部分成功的缓存不能挡住重试")
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "success")
        self.assertEqual(server.load_json(wechat_archive.wechat_proposals_path(path))["status"], "success")

    def test_complete_result_is_reused_without_calling_the_model(self):
        path = self._archive()
        server.atomic_write_json(wechat_archive.wechat_proposals_path(path),
                                 {"ok": True, "status": "success", "proposals": []})
        with patch.object(llm_service, "call_llm_with_meta") as call:
            code, body = self._analyze_via_handler(path)
        call.assert_not_called()
        self.assertEqual((code, body["status"]), (200, "success"))

    # --- 13. 分片分析关掉推理：同样的候选，几十秒变成几秒 -------------------
    def test_analysis_asks_the_model_not_to_reason(self):
        text, _ = build_log()
        seen = []

        def fake_llm(prompt, timeout=75, **options):
            seen.append(options)
            return True, json.dumps({"proposals": [create_proposal()]}, ensure_ascii=False), "fixture"

        with patch.object(llm_service, "call_llm_with_meta", side_effect=fake_llm):
            llm_service.analyze_text_to_proposals(text, "微信增量采集记录")

        self.assertTrue(seen)
        self.assertTrue(all(row.get("no_reasoning") for row in seen),
                        "分片分析必须显式要求模型不要先推理")

    def test_reasoning_switch_only_lands_in_the_payload_when_asked(self):
        plain = llm_protocol.openai_payload("fixture-model", "prompt", None, None)
        terse = llm_protocol.openai_payload("fixture-model", "prompt", None, None, no_reasoning=True)
        self.assertNotIn(llm_protocol.NO_REASONING_FIELD, plain)
        self.assertEqual(terse[llm_protocol.NO_REASONING_FIELD], "none")
        self.assertEqual(terse["messages"], plain["messages"])

    def test_endpoint_that_rejects_the_switch_is_retried_without_it(self):
        payloads = []

        def open_(request, timeout=None):
            body = json.loads(request.data.decode())
            payloads.append(body)
            if llm_protocol.NO_REASONING_FIELD in body:
                raise urllib.error.HTTPError(
                    request.full_url, 400, "Bad Request", {},
                    io.BytesIO(b'{"error":{"message":"unknown parameter: reasoning_effort"}}'))
            return _FakeResponse({"choices": [{"message": {"content": '{"proposals": []}'}}]})

        opener = Mock()
        opener.open.side_effect = open_
        with patch.object(onboarding, "provider_opener", return_value=opener):
            ok, output, _ = llm_service.call_openai_compatible(
                "prompt", "https://example.invalid/v1", "fixture-model", "synthetic-key", 30,
                no_reasoning=True)

        self.assertTrue(ok, output)
        self.assertEqual(len(payloads), 2)
        self.assertEqual(payloads[0][llm_protocol.NO_REASONING_FIELD], "none")
        self.assertNotIn(llm_protocol.NO_REASONING_FIELD, payloads[1])

    def test_rejected_switch_is_not_retried_twice(self):
        calls = []

        def open_(request, timeout=None):
            calls.append(json.loads(request.data.decode()))
            raise urllib.error.HTTPError(
                request.full_url, 400, "Bad Request", {},
                io.BytesIO(b'{"error":{"message":"unknown parameter: reasoning_effort"}}'))

        opener = Mock()
        opener.open.side_effect = open_
        with patch.object(onboarding, "provider_opener", return_value=opener):
            ok, _, _ = llm_service.call_openai_compatible(
                "prompt", "https://example.invalid/v1", "fixture-model", "synthetic-key", 30,
                no_reasoning=True)

        self.assertFalse(ok)
        self.assertEqual(len(calls), 2, "去掉开关只该重试一次，不能一直重试")

    def test_unrelated_bad_request_does_not_buy_a_second_call(self):
        calls = []

        def open_(request, timeout=None):
            calls.append(json.loads(request.data.decode()))
            raise urllib.error.HTTPError(
                request.full_url, 400, "Bad Request", {},
                io.BytesIO(b'{"error":{"message":"invalid_request_error: model not found"}}'))

        opener = Mock()
        opener.open.side_effect = open_
        with patch.object(onboarding, "provider_opener", return_value=opener):
            ok, _, _ = llm_service.call_openai_compatible(
                "prompt", "https://example.invalid/v1", "fixture-model", "synthetic-key", 30,
                no_reasoning=True)

        self.assertFalse(ok)
        self.assertEqual(len(calls), 1, "没说是「不认识这个字段」就别重试，别把真正的错盖掉")

    # --- 14. 输入上限：大归档不再被切掉排在前面的大会话 ---------------------
    def test_a_big_archive_is_no_longer_cut_down_to_the_last_24000_chars(self):
        text, total = build_log(chats=(("早期大群", 400), ("后期私聊", 40)))
        self.assertGreater(len(text), 24000, "夹具要跨过旧口径的上限才有意义")
        self.assertLessEqual(len(text), llm_service.ANALYSIS_INPUT_CHAR_CAP)

        analyzed, truncated = llm_service.analysis_input(text)

        self.assertFalse(truncated)
        self.assertEqual(len(analyzed), len(text.strip()))
        # 旧口径「只留最后 24000 字」恰好会把排在正文最前面的大会话整段丢掉。
        self.assertIn("### 早期大群", analyzed)
        self.assertIn("### 后期私聊", analyzed)
        self.assertEqual(total, 440)

    # --- 15. 仅归档会话的正文不交给模型 ------------------------------------
    def _rule_config(self, names):
        cfg = config.DATA_DIR / "config" / "wechat-fixture-rules.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({
            "isolated_sessions": [{"chat": name, "subfolder": "fixture-only"} for name in names],
        }, ensure_ascii=False), encoding="utf-8")
        self.addCleanup(cfg.unlink, missing_ok=True)
        patcher = patch.object(onboarding, "wechat_config_path", return_value=cfg)
        patcher.start()
        self.addCleanup(patcher.stop)
        return cfg

    def _rule_archive(self, chats):
        text, _ = build_log(chats=chats)
        path = config.WECHAT_DIR / "fixture_rules_wechat_raw.md"
        path.write_text(text, encoding="utf-8")
        self.addCleanup(path.unlink, missing_ok=True)
        self.addCleanup(wechat_archive.wechat_proposals_path(path).unlink, missing_ok=True)
        return path

    def test_archive_only_session_never_reaches_the_model(self):
        self._rule_config(["只归档的会话"])
        path = self._rule_archive((("只归档的会话", 3), ("普通群", 3)))
        prompts = []

        def fake_llm(prompt, timeout=75, **_options):
            prompts.append(prompt)
            return True, json.dumps({"proposals": []}, ensure_ascii=False), "fixture"

        with patch.object(llm_service, "call_llm_with_meta", side_effect=fake_llm):
            code, body = self._analyze_via_handler(path)

        self.assertEqual(code, 200)
        self.assertEqual(body["excluded_sessions"], ["只归档的会话"])
        joined = "\n".join(prompts)
        self.assertTrue(joined, "分析应该照常跑普通会话")
        self.assertIn("普通群", joined)
        self.assertNotIn("只归档的会话", joined, "仅归档会话的名字和正文都不该进模型")
        self.assertNotIn("第1条通知", joined)
        self.assertIn("第4条通知", joined)

    def test_sessions_not_marked_archive_only_are_untouched(self):
        self._rule_config(["只归档的会话"])
        path = self._rule_archive((("甲方群", 3), ("乙方群", 3)))
        prompts = []

        def fake_llm(prompt, timeout=75, **_options):
            prompts.append(prompt)
            return True, json.dumps({"proposals": []}, ensure_ascii=False), "fixture"

        with patch.object(llm_service, "call_llm_with_meta", side_effect=fake_llm):
            code, body = self._analyze_via_handler(path)

        self.assertEqual(code, 200)
        self.assertEqual(body["excluded_sessions"], [])
        joined = "\n".join(prompts)
        self.assertIn("甲方群", joined)
        self.assertIn("乙方群", joined)

    def test_off_model_names_come_from_the_one_rule_model(self):
        cfg = self._rule_config(["只归档的会话"])
        self.assertEqual(collect_runtime.off_model_rules(cfg), ({"只归档的会话"}, 0))
        # 三态规则（新写法）与旧的 isolated_sessions（现场那份配置的写法）都要认。
        cfg.write_text(json.dumps({"rules": [
            {"match": "name", "value": "不采集的会话", "scope": "private", "action": "exclude"},
            {"match": "name", "value": "照常采集的会话", "scope": "private", "action": "collect"},
            {"match": "keyword", "value": "外卖|福利群", "scope": "group", "action": "exclude"},
            {"match": "id", "value": "wxid_fixture", "scope": "private", "action": "archive_only"},
        ]}, ensure_ascii=False), encoding="utf-8")
        # 归档正文里只有会话名，按 ID/关键词写的规则在那一层判断不了 —— 数出来如实上报，
        # 不能假装挡住了。
        self.assertEqual(collect_runtime.off_model_rules(cfg), ({"不采集的会话"}, 2))
        cfg.unlink()
        self.assertEqual(collect_runtime.off_model_rules(cfg), (set(), 0))

    def test_unresolved_rules_are_reported_but_names_are_not(self):
        self._rule_config(["只归档的会话"])
        cfg = onboarding.wechat_config_path()
        # 有 rules 时它就是唯一在用的规则表（effective_rules 的口径），旧的
        # isolated_sessions 不再参与翻译，所以这里两条都写进 rules。
        cfg.write_text(json.dumps({"rules": [
            {"match": "name", "value": "只归档的会话", "scope": "private", "action": "archive_only"},
            {"match": "id", "value": "wxid_fixture", "scope": "private", "action": "archive_only"},
        ]}, ensure_ascii=False), encoding="utf-8")
        path = self._rule_archive((("只归档的会话", 3), ("普通群", 3)))
        prompts = []

        def fake_llm(prompt, timeout=75, **_options):
            prompts.append(prompt)
            return True, json.dumps({"proposals": []}, ensure_ascii=False), "fixture"

        with patch.object(llm_service, "call_llm_with_meta", side_effect=fake_llm):
            code, body = self._analyze_via_handler(path)

        self.assertEqual(code, 200)
        self.assertEqual(body["unresolved_off_model_rules"], 1)
        self.assertEqual(body["excluded_sessions"], ["只归档的会话"])
        self.assertNotIn("只归档的会话", "\n".join(prompts))

    def test_the_brief_excerpt_also_drops_archive_only_sessions(self):
        # 简报和分析都从归档原文里取字，只挡一处等于没挡。
        self._rule_config(["只归档的会话"])
        self._rule_archive((("只归档的会话", 3), ("普通群", 3)))
        excerpt = wechat_archive._latest_wechat_excerpt()
        self.assertIn("普通群", excerpt)
        self.assertNotIn("只归档的会话", excerpt)
        self.assertNotIn("第1条通知", excerpt)
        self.assertIn("第4条通知", excerpt)

    def test_analysis_budget_does_not_shrink_the_rest_of_the_chain(self):
        text, _ = build_log()
        outer = collect_deadline.deadline.set(time.monotonic() + 1800)
        try:
            with patch.object(llm_service, "call_llm_with_meta",
                              return_value=(True, json.dumps({"proposals": []}), "fixture")):
                llm_service.analyze_text_to_proposals(text, "微信增量采集记录")
            # 分析只该在分片期间收紧自己的预算：后面还有自动落地与简报。
            self.assertGreater(collect_deadline.remaining(10 ** 6), 1700)
        finally:
            collect_deadline.deadline.reset(outer)

    def test_truncation_is_reported_against_the_real_archive_size(self):
        text, _ = build_log(chats=(("一个大群", 400), ("另一个群", 400)))
        long_text = text + "填充" * llm_service.ANALYSIS_INPUT_CHAR_CAP
        self.assertGreater(len(long_text), llm_service.ANALYSIS_INPUT_CHAR_CAP)

        with patch.object(llm_service, "call_llm_with_meta",
                          return_value=(True, json.dumps({"proposals": []}), "fixture")):
            result = llm_service.analyze_text_to_proposals(long_text, "微信增量采集记录")

        self.assertTrue(result["truncated"])
        self.assertEqual(result["archive_chars"], len(long_text.strip()))
        self.assertEqual(result["analyzed_chars"], llm_service.ANALYSIS_INPUT_CHAR_CAP)
        self.assertLess(result["analyzed_chars"], result["archive_chars"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
