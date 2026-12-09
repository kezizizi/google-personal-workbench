#!/usr/bin/env python3
"""ADR-0024 回归：删除微信自动落地与附件自动绑定。

覆盖：
1. 采集分析结果只进入待审候选，不自动修改任何卡片或日程，不生成自动落地回执或账本
2. 「自动整理」设置项移除，旧配置中的 wechat_automation / automation 平滑忽略
3. overview 不再暴露 wechat_auto_apply 回执
4. 附件绑定结果全部为待审，由用户确认后才挂卡
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))

import attachment_binder as ab  # noqa: E402
import config  # noqa: E402
import import_sources  # noqa: E402
import local_schedules  # noqa: E402
import onboarding  # noqa: E402
from overview import build_overview  # noqa: E402
import server  # noqa: E402
import wechat_pipeline  # noqa: E402
from split_patch import patch_server  # noqa: E402

RUN_STAMP = "2030-01-05_0900"
LOG_NAME = f"{RUN_STAMP}_wechat_raw.md"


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
        "evidence": "合成消息：周六前把学年材料交到学工办",
        "source_key": f"{LOG_NAME}:{index}",
    }
    proposal.update(overrides)
    return proposal


class NoAutoApplyTests(unittest.TestCase):
    def setUp(self):
        assert config.TEST_MODE and config.RUNTIME_PROFILE == "public"
        assert onboarding.SETTINGS.is_relative_to(config.DATA_DIR)
        self.log = config.WECHAT_DIR / LOG_NAME
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text("合成夹具：群里通知周六前把学年材料交到学工办。", encoding="utf-8")
        self._reset_state()
        patcher = patch_server("sync_source_back_async")
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._reset_state()

    def _reset_state(self):
        write_json(config.PROJECTS_JSON, {"projects": []})
        local_schedules.LOCAL_SCHEDULES_JSON.unlink(missing_ok=True)
        import_sources.import_candidate_path().unlink(missing_ok=True)
        (config.WECHAT_DIR / ".wechat_auto_apply_ledger.json").unlink(missing_ok=True)
        for path in config.WECHAT_DIR.glob("*_auto_apply.json"):
            path.unlink(missing_ok=True)

    def test_follow_up_registers_pending_candidates_without_modifying_cards_or_schedules(self):
        existing_card = {"id": "CARD-1", "name": "已有卡片", "status": "in_progress", "completed": []}
        write_json(config.PROJECTS_JSON, {"projects": [existing_card]})
        analyzed = {
            "ok": True,
            "status": "success",
            "proposals": [
                create_proposal(index=0),
                create_proposal(mode="append", target_project_id="CARD-1", summary="已有卡片", goal="补充新进展", index=1),
            ],
            "chunks": {"total": 1, "succeeded": 1, "failed": 0},
            "chunk_failures": [],
        }
        with (patch_server("analyze_wechat_log", return_value=analyzed),
              patch_server("maybe_generate_brief_from_collection", return_value={"ok": True})):
            outcome = wechat_pipeline.run_wechat_follow_up({"total_messages": 2, "md_path": str(self.log)})

        self.assertTrue(outcome["analyzed"])
        self.assertEqual(outcome["status"], "success")
        self.assertEqual(outcome["pending_count"], 2)
        cards = server.load_json(config.PROJECTS_JSON)["projects"]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["completed"], [])
        self.assertEqual(local_schedules.load_local_schedules(), [])
        candidates = list(import_sources.load_import_candidates().values())
        self.assertEqual(len(candidates), 2)
        self.assertTrue(all(row["state"] == "pending" for row in candidates))
        self.assertFalse((config.WECHAT_DIR / f"{RUN_STAMP}_wechat_raw_auto_apply.json").exists())
        self.assertFalse((config.WECHAT_DIR / ".wechat_auto_apply_ledger.json").exists())

    def test_legacy_wechat_automation_setting_is_smoothly_ignored(self):
        original = onboarding.SETTINGS.read_text(encoding="utf-8") if onboarding.SETTINGS.exists() else None
        try:
            write_json(onboarding.SETTINGS, {"wechat": True, "wechat_automation": True, "frequency": "two_hours"})
            loaded = onboarding.settings()
            self.assertNotIn("wechat_automation", loaded)

            with patch.object(onboarding, "discover_wechat", return_value="fake-cli"):
                saved = onboarding.save_step("messages", {"wechat": True, "automation": True, "schedule_mode": "manual"})
            self.assertNotIn("automation", saved)
            self.assertNotIn("wechat_automation", onboarding.settings())
        finally:
            if original is None:
                onboarding.SETTINGS.unlink(missing_ok=True)
            else:
                onboarding.SETTINGS.write_text(original, encoding="utf-8")

    def test_overview_omits_wechat_auto_apply_receipt(self):
        overview = build_overview(local_only=True)
        self.assertNotIn("wechat_auto_apply", overview)

    def test_attachment_binding_always_pending_until_confirmed(self):
        with tempfile.TemporaryDirectory(prefix="wb_no_autobind_") as tmp:
            root = Path(tmp)
            proj_json = root / "ACTIVE_PROJECTS.json"
            proj_md = root / "ACTIVE_PROJECTS.md"
            ledger_path = root / "_bindings.json"
            doc_file = root / "report.pdf"
            doc_file.write_text("pdf", encoding="utf-8")
            write_json(proj_json, {"version": "2.0", "projects": [
                {"id": "CARD-A", "name": "汇报材料", "status": "in_progress", "attachments": []},
            ]})
            sha = "a" * 64
            records = [{
                "chat": "群", "time": "2030-01-05 09:00", "sender": "张三",
                "filename": "report.pdf", "local_path": str(doc_file),
                "eligible": True, "sha256": sha, "preview": "材料",
            }]
            llm_reply = json.dumps({"bindings": [{
                "file_ref": "F1",
                "candidates": [{"project_id": "CARD-A", "confidence": 0.98, "reason": "高度匹配"}],
            }]}, ensure_ascii=False)
            summary = ab.run_binding(
                records, [],
                projects_json=proj_json, projects_md=proj_md, ledger_path=ledger_path,
                llm_call=lambda _p: (True, llm_reply), run_id="R1",
            )
            self.assertEqual(summary["auto_bound"], 0)
            self.assertEqual(summary["changed_cards"], 0)
            self.assertEqual(summary["pending"], 1)
            self.assertEqual(server.load_json(proj_json)["projects"][0]["attachments"], [])
            ledger = ab.load_ledger(ledger_path)
            self.assertEqual(ledger["files"][sha]["status"], "pending")

            confirmed = ab.apply_manual_binding(
                "CARD-A", sha256=sha,
                projects_json=proj_json, projects_md=proj_md, ledger_path=ledger_path,
            )
            self.assertTrue(confirmed["ok"])
            self.assertEqual(server.load_json(proj_json)["projects"][0]["attachments"], [str(doc_file)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
