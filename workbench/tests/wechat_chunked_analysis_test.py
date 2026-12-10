#!/usr/bin/env python3
"""手动采集接上与定时任务同一条链条，以及整批分析与仅归档会话的衔接。

覆盖：界面「立即采集」成功后跑完整链条（归档 → 登记待审候选 → 日报）、失败不触发后续链条、
同一条候选只登记一次、仅归档会话的正文不进模型、分析不占用采集链后续阶段的额度。
整批请求、分批、失败原因见 wechat_whole_run_test.py。
全部使用合成夹具，落在隔离测试目录内。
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

import analysis_stream  # noqa: E402
import collect_deadline  # noqa: E402
import config  # noqa: E402
import llm_protocol  # noqa: E402
import llm_service  # noqa: E402
import onboarding  # noqa: E402
import server  # noqa: E402
import store_fixtures  # noqa: E402
from store import Store  # noqa: E402
import import_sources  # noqa: E402
import local_schedules  # noqa: E402
import wechat_archive  # noqa: E402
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


def adapt(old_style):
    """旧夹具返回 (ok, 正文, 模型名)；新接口返回 (正文, 模型名)，失败抛 AnalysisFailure。"""
    def call(prompt, **_options):
        ok, output, model = old_style(prompt)
        if not ok:
            raise analysis_stream.AnalysisFailure(analysis_stream.PROVIDER, output)
        return output, model
    return call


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
    """取出文本里每条消息的编号，用来核对有没有丢消息或重复。"""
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
    def tearDown(self):
        self._reset_state()

    def _reset_state(self):
        store_fixtures.reset()
        if config.WECHAT_DIR.exists():
            for pattern in ("*_auto_apply.json", f"{RUN_STAMP}_wechat_raw*"):
                for path in config.WECHAT_DIR.glob(pattern):
                    path.unlink(missing_ok=True)

    def _cards(self):
        return store_fixtures.cards()

    # --- 1~3. 手动采集接链 ------------------------------------------------
    def test_manual_collect_runs_the_full_chain(self):
        handler = Mock(spec=server.WorkbenchHandler)
        collected = {"ok": True, "total_messages": 68, "md_path": str(self.log)}
        analyzed = {"ok": True, "status": "success", "proposals": [create_proposal(category="workbench", evidence="合成消息")],
                    "batches": {"total": 1, "succeeded": 1}}
        with (patch_server("run_cmd", return_value=(0, json.dumps(collected), "")),
              patch_server("analyze_wechat_log", return_value=analyzed) as analyzed_call,
              patch_server("maybe_generate_brief_from_collection") as brief):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 3})

        analyzed_call.assert_called_once_with(Path(self.log))
        brief.assert_called_once()
        status, body = handler.send_json.call_args.args
        self.assertEqual(status, 200)
        self.assertEqual(body["total_messages"], 68)
        self.assertNotIn("wechat_auto_apply", body)
        analysis = body["analysis"]
        self.assertTrue(analysis["analyzed"])
        self.assertEqual(analysis["status"], "success")
        self.assertEqual(analysis["pending_count"], 1)
        self.assertEqual(analysis["error"], "")
        self.assertEqual(self._cards(), [])
        self.assertEqual(server.load_local_schedules(), [])
        candidates = list(store_fixtures.candidates().values())
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["state"], "pending")
        self.assertEqual(candidates[0]["summary"], "提交学年材料")
        self.assertFalse((config.WECHAT_DIR / f"{RUN_STAMP}_wechat_raw_auto_apply.json").exists())

    def test_manual_collect_ignores_legacy_wechat_automation_setting(self):
        handler = Mock(spec=server.WorkbenchHandler)
        collected = {"ok": True, "total_messages": 68, "md_path": str(self.log)}
        with (patch_server("run_cmd", return_value=(0, json.dumps(collected), "")),
              patch_server("analyze_wechat_log", return_value={
                  "ok": True, "status": "success", "proposals": [create_proposal(evidence="合成消息")],
              }) as analyzed_call,
              patch_server("onboarding_settings", return_value={"wechat_automation": True}),
              patch_server("maybe_generate_brief_from_collection") as brief):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 3})

        analyzed_call.assert_called_once()
        brief.assert_called_once()
        status, body = handler.send_json.call_args.args
        self.assertEqual(status, 200)
        self.assertEqual(body["analysis"]["pending_count"], 1)
        self.assertEqual(self._cards(), [])
        self.assertEqual(server.load_local_schedules(), [])

    def test_failed_collect_does_not_run_the_chain(self):
        handler = Mock(spec=server.WorkbenchHandler)
        with (patch_server("run_cmd", return_value=(1, json.dumps({"ok": False}), "")),
              patch_server("run_wechat_follow_up") as follow_up):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 3})
        follow_up.assert_not_called()
        self.assertEqual(handler.send_json.call_args.args[0], 500)





    def test_duplicate_candidate_creates_one_card(self):
        text, _ = build_log()
        evidence = next(line for line in text.splitlines() if message_markers(line) == ["20"])
        same = {"proposals": [create_proposal(index=0, evidence=evidence)]}

        def fake_llm(prompt, timeout=75, **_options):
            return True, json.dumps(same, ensure_ascii=False), "fixture"

        # 走 server 的分析入口，source_key 才和真实链路一致。
        big_log = config.WECHAT_DIR / "fixture_chunked_wechat_raw.md"
        big_log.write_text(text, encoding="utf-8")
        try:
            with patch.object(llm_service, "call_analysis_model", side_effect=adapt(fake_llm)):
                analyzed = wechat_pipeline.analyze_wechat_log(big_log)
            self.assertEqual(len(analyzed["proposals"]), 1)
            rows = wechat_pipeline.register_wechat_analysis(analyzed, big_log)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["state"], "pending")
            self.assertEqual(self._cards(), [])
        finally:
            for pattern in ("fixture_chunked_wechat_raw*", "fixture_chunked_wechat_raw_auto_apply.json"):
                for path in config.WECHAT_DIR.glob(pattern):
                    path.unlink(missing_ok=True)

    # --- 6. 单片重试 -------------------------------------------------------



    # --- 7. 部分成功 -------------------------------------------------------


    # --- 8. 全部失败 -------------------------------------------------------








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



    def test_complete_result_is_reused_without_calling_the_model(self):
        path = self._archive()
        server.atomic_write_json(wechat_archive.wechat_proposals_path(path),
                                 {"ok": True, "status": "success", "proposals": []})
        with patch.object(llm_service, "call_analysis_model") as call:
            code, body = self._analyze_via_handler(path)
        call.assert_not_called()
        self.assertEqual((code, body["status"]), (200, "success"))

    # --- 13. 分片分析关掉推理：同样的候选，几十秒变成几秒 -------------------





    # --- 14. 输入上限：大归档不再被切掉排在前面的大会话 ---------------------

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

        with patch.object(llm_service, "call_analysis_model", side_effect=adapt(fake_llm)):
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

        with patch.object(llm_service, "call_analysis_model", side_effect=adapt(fake_llm)):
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

        with patch.object(llm_service, "call_analysis_model", side_effect=adapt(fake_llm)):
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
            with patch.object(llm_service, "call_analysis_model", return_value=(json.dumps({"proposals": []}), "fixture")):
                llm_service.analyze_text_to_proposals(text, "微信增量采集记录")
            # 分析只该在分析期间摘掉它的时限、结束后补回：后面还有自动落地与简报。
            self.assertGreater(collect_deadline.remaining(10 ** 6), 1700)
        finally:
            collect_deadline.deadline.reset(outer)



if __name__ == "__main__":
    unittest.main(verbosity=2)
