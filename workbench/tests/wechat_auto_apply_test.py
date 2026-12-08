#!/usr/bin/env python3
"""v0.2.7 回归：微信采集自动落地与回执。

覆盖：
1. 私用档微信自动化开关按用户勾选存真值；发行版缺采集工具时明确提示降级
2. 谓词明确的新建类候选自动落成本地待办卡片，带来源标注 / 本轮标识 / 来源日志路径
3. 候选按「明确指代 / 同名任务 / 同来源」保守匹配，追加到已有卡片进展
4. 同轮标识 + 同候选幂等：重跑、删账本重启都不重复建卡
5. 模型失败、落地抛异常时不建卡不改卡，回执如实记录原因
6. 回执字段完整，并被日报「自动执行回执」区块与界面共用
7. 无截止日期的待办不丢条目，归入左栏「无截止日期 Tasks」

全部使用合成夹具，落在隔离测试目录内，不触碰真实卡片 / 日历 / 微信资料，
也不读取 02_inbox/wechat/restricted/。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import onboarding  # noqa: E402
import server  # noqa: E402
import daily_brief  # noqa: E402
import import_sources  # noqa: E402
import local_schedules  # noqa: E402
from overview import build_overview  # noqa: E402
import schedule_sources  # noqa: E402
import wechat_archive  # noqa: E402
import wechat_auto_apply  # noqa: E402
import wechat_landing  # noqa: E402
import wechat_pipeline  # noqa: E402
from split_patch import patch_server  # noqa: E402

RUN_STAMP = "2030-01-05_0900"
RUN_ID = RUN_STAMP
LOG_NAME = f"{RUN_STAMP}_wechat_raw.md"
NOW = dt.datetime(2030, 1, 5, 9, 0, tzinfo=config.named_time_zone("Asia/Shanghai"))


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


class WechatAutoApplyTests(unittest.TestCase):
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
            for pattern in ("*_auto_apply.json", f"{RUN_STAMP}_wechat_raw.md", f"{RUN_STAMP}_wechat_raw.json",
                            f"{RUN_STAMP}_wechat_raw_proposals.json"):
                for path in config.WECHAT_DIR.glob(pattern):
                    path.unlink(missing_ok=True)

    def _execute(self, proposals, **kwargs):
        analyzed = {"ok": True, "proposals": proposals, "md_path": str(self.log)}
        return wechat_auto_apply.execute(analyzed, self.log, wechat_landing._auto_apply_items, now=NOW, **kwargs)

    def _cards(self):
        return server.load_json(config.PROJECTS_JSON).get("projects", [])

    # --- 1. 开关 -----------------------------------------------------------
    def test_automation_switch_persists_user_choice(self):
        cli = config.DATA_DIR / "fixtures" / "wechat-cli.exe"
        cli.parent.mkdir(parents=True, exist_ok=True)
        cli.write_text("fixture", encoding="utf-8")
        with patch.object(onboarding, "discover_wechat", return_value=str(cli)):
            result = onboarding.save_step(
                "messages", {"wechat": True, "automation": True, "frequency": "morning_evening"})
            self.assertTrue(result["wechat"])
            self.assertTrue(result["automation"])
            self.assertNotIn("warning", result)
            stored = onboarding.settings()
            self.assertTrue(stored["wechat_automation"])
            self.assertEqual(stored["message_source"], "wechat")

            off = onboarding.save_step(
                "messages", {"wechat": True, "automation": False, "frequency": "morning_evening"})
            self.assertFalse(off["automation"])
            self.assertFalse(onboarding.settings()["wechat_automation"])

    def test_missing_collector_reports_explicit_hint(self):
        with patch.object(onboarding, "discover_wechat", return_value=None):
            result = onboarding.save_step(
                "messages", {"wechat": True, "automation": True, "frequency": "two_hours"})
            stored = onboarding.settings()
        self.assertFalse(result["wechat"])
        self.assertFalse(result["automation"])
        self.assertTrue(result["fallback"])
        self.assertIn("采集工具", result["warning"])
        self.assertFalse(stored["wechat"])
        self.assertFalse(stored["wechat_automation"])

    # --- 2. 自动建卡 -------------------------------------------------------
    def test_actionable_create_lands_local_card_with_annotation(self):
        receipt = self._execute([create_proposal()])
        self.assertTrue(receipt["model_ok"])
        self.assertEqual(receipt["new_count"], 1)
        self.assertEqual(receipt["updated_count"], 0)
        self.assertEqual(receipt["failures"], [])

        created = receipt["created"][0]
        self.assertEqual(created["name"], "提交学年材料")
        self.assertTrue(created["local"])
        self.assertTrue(created["item_id"].startswith("local:"))
        self.assertEqual(created["container_id"], "local")
        self.assertEqual(created["due_at"], "2030-01-08")

        cards = self._cards()
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card["id"], created["card_id"])
        self.assertTrue(card["provenance"].startswith("微信自动"))
        self.assertEqual(card["wechat_auto"]["run_id"], RUN_ID)
        self.assertEqual(card["wechat_auto"]["log_path"], str(self.log))
        self.assertEqual(card["wechat_auto"]["source_log"], LOG_NAME)
        self.assertEqual(card["local_file_path"], str(self.log))
        self.assertEqual(card["deadline_at"], "2030-01-08")
        self.assertEqual(card["goal"], "把学年材料交到学工办")

        # 落成本地待办后同时登记进左栏时间轴，点开就是来源详情那一套。
        local_items = server.load_local_schedules()
        self.assertTrue(any(item["id"] == created["item_id"] for item in local_items))
        overview = build_overview(local_only=True)
        row = next((t for t in overview["tasks"]["items"] if t["summary"] == "提交学年材料"), None)
        self.assertIsNotNone(row)
        self.assertTrue(row["local"])
        self.assertEqual(row["bound_project_id"], card["id"])

        stored = server.load_json(wechat_auto_apply.receipt_path(self.log))
        self.assertEqual(stored["run_id"], RUN_ID)
        self.assertEqual(stored["new_count"], 1)

    def test_undated_todo_lands_in_no_due_bucket(self):
        receipt = self._execute([create_proposal(due_at="")])
        self.assertEqual(receipt["new_count"], 1)
        card = self._cards()[0]
        self.assertEqual(card["deadline_at"], "")
        overview = build_overview(local_only=True)
        row = next(t for t in overview["tasks"]["items"] if t["summary"] == "提交学年材料")
        self.assertEqual(row["bucket"], "no_due")
        self.assertEqual(row["due_date"], "")

    def test_event_and_vague_candidates_are_skipped(self):
        receipt = self._execute([
            create_proposal(summary="明天下午的开会", kind="event", index=0, start_at="2030-01-06T15:00:00"),
            create_proposal(summary="好像有个事", goal="", index=1),
        ])
        self.assertEqual(receipt["new_count"], 0)
        self.assertEqual(self._cards(), [])
        reasons = " ".join(row["reason"] for row in receipt["skipped"])
        self.assertIn("日程", reasons)
        self.assertIn("不明确", reasons)

    # --- 3. 更新已有卡片 ---------------------------------------------------
    def test_explicit_reference_appends_progress(self):
        write_json(config.PROJECTS_JSON, {"projects": [{
            "id": "CARD-EXIST-1", "name": "学年材料汇总", "status": "in_progress",
            "background": "旧背景", "goal": "汇总材料", "completed": ["01-01 已建卡"],
            "next_actions": ["汇总材料"], "blockers": [],
        }]})
        append = create_proposal(index=0, mode="append", target_project_id="CARD-EXIST-1",
                                 summary="学年材料汇总", goal="补交电子版")
        receipt = self._execute([append])
        self.assertEqual(receipt["updated_count"], 1)
        self.assertEqual(receipt["new_count"], 0)
        self.assertEqual(len(self._cards()), 1)
        card = self._cards()[0]
        self.assertEqual(len(card["completed"]), 2)
        self.assertIn("微信自动更新", card["completed"][-1])
        self.assertIn(f"本轮 {RUN_ID}", card["completed"][-1])
        self.assertIn("补交电子版", card["completed"][-1])
        self.assertRegex(card["completed"][-1], r"^\d{2}-\d{2} \d{2}:\d{2} ")
        self.assertEqual(card["last_wechat_auto"]["run_id"], RUN_ID)
        self.assertIn("补交电子版", receipt["updated"][0]["progress_line"])

    def test_same_name_candidate_appends_instead_of_duplicating(self):
        write_json(config.PROJECTS_JSON, {"projects": [{
            "id": "CARD-SAME-1", "name": "回复导师邮件", "status": "in_progress",
            "completed": [], "next_actions": [], "blockers": [],
        }]})
        candidate = create_proposal(summary="回复导师邮件", goal="今天就回，说明进度")
        receipt = self._execute([candidate])
        self.assertEqual(receipt["new_count"], 0)
        self.assertEqual(receipt["updated_count"], 1)
        self.assertEqual(receipt["updated"][0]["card_id"], "CARD-SAME-1")
        self.assertIn("同名任务", receipt["updated"][0]["rule"])
        cards = self._cards()
        self.assertEqual(len(cards), 1)
        self.assertIn("今天就回，说明进度", cards[0]["completed"][-1])

    def test_append_to_missing_card_is_reported_not_written(self):
        append = create_proposal(index=0, mode="append", target_project_id="CARD-GONE",
                                 summary="已经不存在的卡", goal="补一条")
        receipt = self._execute([append])
        self.assertEqual(receipt["new_count"], 0)
        self.assertEqual(receipt["updated_count"], 0)
        self.assertEqual(self._cards(), [])
        self.assertIn("不存在或已归档", receipt["skipped"][0]["reason"])

    # --- 4. 幂等 -----------------------------------------------------------
    def test_repeat_run_and_ledger_loss_do_not_duplicate_cards(self):
        first = self._execute([create_proposal()])
        self.assertEqual(first["new_count"], 1)
        second = self._execute([create_proposal()])
        self.assertEqual(second["new_count"], 0)
        self.assertEqual(second["updated_count"], 0)
        self.assertEqual(len(self._cards()), 1)
        self.assertIn("跳过重复", " ".join(row["reason"] for row in second["skipped"]))

        wechat_auto_apply.ledger_path().unlink(missing_ok=True)
        third = self._execute([create_proposal()])
        self.assertEqual(third["new_count"], 0)
        self.assertEqual(third["updated_count"], 0)
        self.assertEqual(len(self._cards()), 1)
        self.assertIn("跳过重复", " ".join(row["reason"] for row in third["skipped"]))

    # --- 5. 失败兜底 -------------------------------------------------------
    def test_missing_and_failed_result_rows_are_partial_and_not_applied(self):
        write_json(config.PROJECTS_JSON, {"projects": [
            {"id": "FIXTURE-CARD", "name": "Fixture card", "status": "in_progress"},
        ]})
        analyzed = {"ok": True, "proposals": [
            create_proposal(index=0, mode="append", target_project_id="FIXTURE-CARD"),
            create_proposal(index=1, summary="Second fixture"),
        ]}
        receipt = wechat_auto_apply.execute(
            analyzed, self.log, lambda _items: {"results": [{"idx": 1, "error": "write failed"}]},
            now=NOW)
        self.assertEqual(receipt["status"], "partial")
        self.assertEqual(receipt["updated_count"], 0)
        self.assertEqual(len(receipt["failures"]), 2)
        self.assertEqual(wechat_auto_apply.load_ledger()["runs"][RUN_ID]["applied"], {})

    def test_numeric_string_result_index_is_not_treated_as_partial(self):
        receipt = wechat_auto_apply.execute(
            {"ok": True, "proposals": [create_proposal()]}, self.log,
            lambda _items: {"results": [
                {"idx": "0", "inserted": True, "card": {"id": "FIXTURE-CARD"}},
                {"idx": True, "error": "bool 不是序号，忽略"},
            ]},
            now=NOW)
        self.assertEqual(receipt["status"], "success")
        self.assertEqual(receipt["new_count"], 1)
        self.assertEqual(receipt["failures"], [])

    def test_ledger_write_failure_keeps_success_receipt_and_brief(self):
        collection = {"ok": True, "total_messages": 1, "md_path": str(self.log)}
        analyzed = {"ok": True, "proposals": [create_proposal(category=schedule_sources.get_categories({})[0]["id"],
                                                               evidence="提交学年材料")]}
        write = wechat_auto_apply.atomic_write_json

        def fail_ledger_only(path, doc):
            if path == wechat_auto_apply.ledger_path():
                raise OSError("fixture ledger unavailable")
            write(path, doc)

        with (patch_server("onboarding_settings", return_value={"wechat_automation": True}),
              patch_server("analyze_wechat_log", return_value=analyzed),
              patch_server("maybe_generate_brief_from_collection") as brief,
              patch.object(wechat_auto_apply, "atomic_write_json", side_effect=fail_ledger_only)):
            outcome = server.run_wechat_follow_up(collection)
        brief.assert_called_once()
        self.assertEqual(outcome["receipt"]["status"], "success")
        stored = server.load_json(wechat_auto_apply.receipt_path(self.log))
        self.assertEqual(stored["status"], "success")
        self.assertEqual(stored["new_count"], 1)
        self.assertFalse(wechat_auto_apply.ledger_path().exists())
        retry = wechat_pipeline.apply_automatic_import(analyzed, self.log)
        self.assertEqual((retry["new_count"], retry["updated_count"], len(self._cards())), (1, 0, 0))
        self.assertEqual(len(server.load_local_schedules()), 1)

    def test_model_failure_creates_nothing_but_records_reason(self):
        analyzed = {"ok": False, "proposals": [], "error": "连接主力模型超时"}
        receipt = wechat_auto_apply.execute(analyzed, self.log, wechat_landing._auto_apply_items, now=NOW)
        self.assertFalse(receipt["model_ok"])
        self.assertEqual(receipt["new_count"], 0)
        self.assertEqual(receipt["updated_count"], 0)
        self.assertEqual(self._cards(), [])
        self.assertEqual(receipt["failures"][0]["reason"], "连接主力模型超时")
        stored = server.load_json(wechat_auto_apply.receipt_path(self.log))
        self.assertFalse(stored["model_ok"])

    def test_apply_exception_does_not_break_the_round(self):
        def boom(_items):
            raise RuntimeError("远端写入异常")

        analyzed = {"ok": True, "proposals": [create_proposal()]}
        receipt = wechat_auto_apply.execute(analyzed, self.log, boom, now=NOW)
        self.assertEqual(self._cards(), [])
        self.assertEqual(receipt["new_count"], 0)
        self.assertIn("自动落地整体失败", receipt["failures"][0]["reason"])
        self.assertTrue(wechat_auto_apply.receipt_path(self.log).is_file())

    def test_follow_up_writes_failure_receipt_when_analysis_raises(self):
        collection = {"ok": True, "total_messages": 2, "md_path": str(self.log)}
        with (patch_server("onboarding_settings", return_value={"wechat_automation": True}),
              patch_server("analyze_wechat_log", side_effect=ValueError("bad log")),
              patch_server("maybe_generate_brief_from_collection") as brief):
            server.run_wechat_follow_up(collection)
        brief.assert_called_once()
        receipt = server.load_json(wechat_auto_apply.receipt_path(self.log))
        self.assertFalse(receipt["model_ok"])
        self.assertIn("ValueError", receipt["failures"][0]["reason"])
        self.assertEqual(self._cards(), [])

    def test_follow_up_with_model_failure_receipt_and_no_cards(self):
        collection = {"ok": True, "total_messages": 2, "md_path": str(self.log)}
        with (patch_server("onboarding_settings", return_value={"wechat_automation": True}),
              patch_server("analyze_wechat_log",
                           return_value={"ok": False, "proposals": [], "error": "模型暂不可用"}),
              patch_server("maybe_generate_brief_from_collection")):
            server.run_wechat_follow_up(collection)
        receipt = server.load_json(wechat_auto_apply.receipt_path(self.log))
        self.assertFalse(receipt["model_ok"])
        self.assertEqual(receipt["failures"][0]["reason"], "模型暂不可用")
        self.assertEqual(self._cards(), [])

    def test_follow_up_accepts_sources_when_automation_on(self):
        collection = {"ok": True, "total_messages": 2, "md_path": str(self.log)}
        analyzed = {"ok": True, "status": "success",
                    "proposals": [create_proposal(category=schedule_sources.get_categories({})[0]["id"],
                                                  evidence="提交学年材料")], "model_used": "fixture"}
        with (patch_server("onboarding_settings", return_value={"wechat_automation": True}),
              patch_server("analyze_wechat_log", return_value=analyzed),
              patch_server("maybe_generate_brief_from_collection")):
            server.run_wechat_follow_up(collection)
        self.assertEqual(len(server.load_local_schedules()), 1)
        self.assertEqual(self._cards(), [])
        proposals_file = wechat_archive.wechat_proposals_path(self.log)
        self.assertTrue(proposals_file.is_file())

    # --- 6. 回执字段与日报 / 界面共用 --------------------------------------
    def test_receipt_fields_are_complete(self):
        write_json(config.PROJECTS_JSON, {"projects": [{
            "id": "CARD-EXIST-2", "name": "学年材料汇总", "status": "in_progress",
            "completed": [], "next_actions": [], "blockers": [],
        }]})
        receipt = self._execute([
            create_proposal(index=0),
            create_proposal(summary="不明确的候选", goal="", index=1),
        ])
        required = {"version", "run_id", "generated_at", "md_path", "source_log", "model_ok",
                    "created", "updated", "skipped", "failures", "new_count", "updated_count"}
        self.assertLessEqual(required, set(receipt))
        self.assertLessEqual(
            {"card_id", "name", "kind", "item_id", "container_id", "local", "source_key", "run_id", "log_path"},
            set(receipt["created"][0]))
        self.assertEqual(receipt["version"], "1.0")
        self.assertEqual(receipt["md_path"], str(self.log))
        self.assertEqual(server.load_json(wechat_auto_apply.receipt_path(self.log))["run_id"], RUN_ID)

    def test_overview_exposes_latest_receipt(self):
        self._execute([create_proposal()])
        overview = build_overview(local_only=True)
        receipt = overview["wechat_auto_apply"]
        self.assertEqual(receipt["run_id"], RUN_ID)
        self.assertEqual(receipt["new_count"], 1)
        self.assertEqual(receipt["created"][0]["name"], "提交学年材料")

    def test_brief_receipt_section_is_deterministic(self):
        write_json(config.PROJECTS_JSON, {"projects": [{
            "id": "CARD-EXIST-3", "name": "学年材料汇总", "status": "in_progress",
            "completed": [], "next_actions": [], "blockers": [],
        }]})
        append = create_proposal(index=0, mode="append", target_project_id="CARD-EXIST-3",
                                 summary="学年材料汇总", goal="补交电子版")
        self._execute([create_proposal(index=9), append])
        empty_context = ([], [], {"items": []}, [], [], "")
        model_text = "\n\n".join(
            f"## {title}\n\n" + ("模型自述的回执" if i == 4 else "")
            for i, title in enumerate(daily_brief.BRIEF_SECTION_TITLES))
        with (patch_server("_brief_context", return_value=empty_context),
              patch_server("call_llm_with_meta", return_value=(True, model_text, "fixture-model"))):
            content, mode = daily_brief._build_brief_content(NOW)
        self.assertEqual(mode, "llm")
        self.assertEqual(content.count(f"## {daily_brief.BRIEF_SECTION_TITLES[4]}"), 1)
        self.assertNotIn("模型自述的回执", content)
        self.assertIn("本轮自动新增 1 张待办", content)
        self.assertIn("提交学年材料", content)
        self.assertIn("本轮自动更新 1 张卡片", content)
        self.assertIn("学年材料汇总", content)
        self.assertEqual(len([line for line in content.splitlines() if line.startswith("## ")]), 5)

    def test_brief_without_receipt_keeps_placeholder(self):
        empty_context = ([], [], {"items": []}, [], [], "")
        with (patch_server("_brief_context", return_value=empty_context),
              patch_server("call_llm_with_meta", return_value=(False, "unavailable", ""))):
            content, mode = daily_brief._build_brief_content(NOW)
        self.assertEqual(mode, "local_fallback")
        self.assertTrue(all(f"## {title}\n\n暂无" in content for title in daily_brief.BRIEF_SECTION_TITLES))


if __name__ == "__main__":
    unittest.main(verbosity=2)
