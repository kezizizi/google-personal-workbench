#!/usr/bin/env python3
"""#81 / ADR 0042：他人提出的要求原文照抄进卡片（分析校验、落卡、派单简报）。

夹具全部合成；只用临时目录里的隔离 Store，不碰真实数据目录。
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
import evidence_lines  # noqa: E402
import import_sources  # noqa: E402
import llm_service  # noqa: E402
import store_fixtures  # noqa: E402
import wechat_pipeline  # noqa: E402
from dispatch_brief import build_brief, render_brief  # noqa: E402
from store import Actor, Store  # noqa: E402
from workspace_temp import temp_directory  # noqa: E402

NOW = dt.datetime(2031, 5, 8, 9, 30, tzinfo=dt.timezone(dt.timedelta(hours=8)))
FEEDBACK = "- [2030-01-06 10:05] 王老师: 第三章的实验部分要补三组对照，下周一前发我，数据表单独成文件"
REPLY = "- [2030-01-06 10:09] 我: 收到，周日晚上发您"
FOLLOW = "- [2030-01-06 10:12] 王老师: 好，另外附上 [文件] 对照表.xlsx"
NOISE = "- [2030-01-06 10:01] 李同学: 今晚吃什么"
LINES = ["### 课题组（5 条）", "", NOISE, FEEDBACK, REPLY, FOLLOW, ""]
SOURCE_REPLY = [FOLLOW, "  - [2030-01-06 10:05]  王老师： 第三章的实验部分要补三组对照，下周一前发我，数据表单独成文件", "编造的一行", REPLY]


def proposal(**extra):
    row = {"mode": "create", "kind": "task", "summary": "补充实验对照", "goal": "补三组对照", "category": "",
           "background": "老师反馈", "evidence": FEEDBACK, "supporting_evidence": [], "due_at": "2030-01-13",
           "source_text": [FEEDBACK, REPLY, FOLLOW]}
    row.update(extra)
    return row


def analyze(rows, text="\n".join(LINES)):
    with patch.object(llm_service, "_proposal_context", return_value={}), \
            patch.object(llm_service, "_proposal_prompt", return_value="prompt"), \
            patch.object(llm_service, "call_analysis_model",
                         return_value=(json.dumps({"proposals": rows}, ensure_ascii=False), "model")):
        return llm_service.analyze_text_to_proposals(text, "微信增量采集记录")


class SourceLines(unittest.TestCase):
    def test_every_line_is_a_real_archive_line_and_fabricated_or_ambiguous_ones_are_dropped(self):
        twin = ["- [2030-01-06 10:20] 甲: 收到", "- [2030-01-06 10:20] 乙: 收到", "- [2030-01-06 10:20] 甲: 收到"]
        archive = [*LINES, *twin]
        got = evidence_lines.resolve_source_lines(archive, SOURCE_REPLY + [twin[0]])
        # 去掉行首符/多余空白、全角冒号都对回归档原行（存储的是归档原行）；编造的与有歧义的丢弃；按时间排序。
        self.assertEqual(got, [FEEDBACK, REPLY, FOLLOW])
        self.assertTrue(all(line in archive for line in got))

    def test_merge_dedupes_and_orders_by_message_time(self):
        merged = evidence_lines.merge_source_lines([FOLLOW, FEEDBACK], [REPLY, FEEDBACK, NOISE])
        self.assertEqual(merged, [NOISE, FEEDBACK, REPLY, FOLLOW])

    def test_long_source_is_cut_on_a_line_boundary_with_a_note(self):
        rows = [f"- [2030-01-06 10:{n % 60:02d}] 王老师: " + "要求" * 40 for n in range(60)]
        clipped = evidence_lines.clip_source_text("\n".join(rows))
        self.assertLessEqual(len(clipped), evidence_lines.SOURCE_TEXT_LIMIT + len(evidence_lines.TRUNCATED_NOTE) + 1)
        self.assertTrue(clipped.endswith("其余见归档）"))
        body = clipped.splitlines()[:-1]
        self.assertTrue(all(line in rows for line in body))
        short = "\n".join(rows[:3])
        self.assertEqual(evidence_lines.clip_source_text(short), short)

    def test_one_giant_line_is_cut_too(self):
        clipped = evidence_lines.clip_source_text("字" * 5000)
        self.assertIn("其余见归档", clipped)
        self.assertLess(len(clipped), 3100)


class Analysis(unittest.TestCase):
    def test_model_source_text_is_resolved_against_the_archive(self):
        result = analyze([proposal(source_text=SOURCE_REPLY)])
        row, = result["proposals"]
        self.assertEqual(row["source_text"], [FEEDBACK, REPLY, FOLLOW])
        self.assertFalse(row["source_text_unmatched"])

    def test_nothing_matching_falls_back_to_evidence_only_and_is_flagged(self):
        result = analyze([proposal(source_text=["老师说要补实验", "另一句编造"])])
        row, = result["proposals"]
        self.assertTrue(result["ok"])
        self.assertEqual((row["source_text"], row["source_text_unmatched"], row["evidence"]), ([], True, FEEDBACK))
        missing, = analyze([{k: v for k, v in proposal().items() if k != "source_text"}])["proposals"]
        self.assertTrue(missing["source_text_unmatched"])

    def test_prompt_demands_verbatim_quotes_and_the_source_text_field(self):
        context = {"actor": "我", "now_str": "2030-01-06 10:00", "existing_cards": [], "existing_cal": [],
                   "existing_tasks": []}
        prompt = llm_service._proposal_prompt(context, "微信增量采集记录", "\n".join(LINES))
        self.assertIn("逐字保留原话", prompt)
        self.assertIn('"source_text"', prompt)

    def test_batches_merge_into_one_matter_with_deduped_time_ordered_source(self):
        first = proposal(source_text=[REPLY, FEEDBACK])
        second = proposal(source_text=[FOLLOW, REPLY])
        for row in (first, second):
            row["source_text"] = evidence_lines.resolve_source_lines(LINES, row["source_text"])
        merged = llm_service.merge_batch_proposals([first], [second])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["source_text"], [FEEDBACK, REPLY, FOLLOW])

    def test_qualifying_keeps_source_text_and_merges_duplicates(self):
        rows = [dict(analyze([proposal()])["proposals"][0], evidence_refs=[]),
                dict(analyze([proposal(source_text=[FEEDBACK, FOLLOW])])["proposals"][0], evidence_refs=[])]
        for row in rows:
            row["source_session"] = "课题组"
        with patch.object(wechat_pipeline, "workspace_store") as store:
            store.return_value.read_projects_doc.return_value = {"projects": []}
            store.return_value.list_calendar_entries.return_value = []
            result = {"proposals": rows}
            wechat_pipeline.qualify_wechat_proposals(result)
        row, = result["proposals"]
        self.assertEqual(row["source_text"], [FEEDBACK, REPLY, FOLLOW])


class Landing(unittest.TestCase):
    def setUp(self):
        self.assertTrue(config.TEST_MODE, "只能在隔离测试模式下运行")
        self.assertNotEqual(Path(config.DATA_DIR), Path.home() / ".personal-workbench")
        folder = temp_directory()
        root = folder.__enter__()
        self.addCleanup(folder.__exit__, None, None, None)
        isolated = store_fixtures.isolated_store(Path(root) / "store")
        self.store = isolated.__enter__()
        self.addCleanup(isolated.__exit__, None, None, None)

    def register(self, **extra):
        rows = analyze([proposal(**extra)])["proposals"]
        for row in rows:
            row["evidence_refs"] = [row["evidence"]]
        row, = import_sources.register_import_candidates(rows, "微信", "batch")
        return self.store.get_candidate(row["id"])

    def test_registered_candidate_carries_source_text_as_newline_joined_lines(self):
        view = self.register()
        self.assertEqual(view["source_text"], "\n".join([FEEDBACK, REPLY, FOLLOW]))
        self.assertFalse(view["source_text_unmatched"])
        self.assertTrue(self.register(source_text=["编造"], summary="另一件事", goal="另一个目标")["source_text_unmatched"])

    def test_new_card_background_keeps_the_summary_then_the_verbatim_section(self):
        view = self.register(kind="task")
        _, result, _ = self.store.confirm_candidate(view["id"], view["revision"], {"action": "entry"})
        entry = self.store.get_calendar_entry(result["id"])
        promoted, _ = self.store.create_card_from_entry(entry["id"], None, entry["revision"], Actor(source="test"))
        background = self.store.get_card(promoted["card_id"])["background"]
        self.assertIn("老师反馈", background)
        self.assertIn("\n\n原文：\n", background)
        for line in (FEEDBACK, REPLY, FOLLOW):
            self.assertIn(line, background)

    def test_append_progress_is_summary_plus_quote_block(self):
        card, _ = self.store.create_card({"name": "论文修改"}, Actor(source="test"))
        view = self.register(mode="append", target_project_id=card["id"], goal="补对照组")
        _, result, _ = self.store.confirm_candidate(
            view["id"], view["revision"], {"action": "append", "card_id": card["id"]})
        entry = self.store.get_card(card["id"])["progress"][-1]
        self.assertIn("补对照组\n> " + FEEDBACK + "\n> " + REPLY + "\n> " + FOLLOW, entry)

    def test_edited_source_text_is_what_lands_and_is_cut_when_too_long(self):
        view = self.register(kind="task")
        edited = FEEDBACK + "\n我补充：以老师口头说的为准"
        _, result, _ = self.store.confirm_candidate(
            view["id"], view["revision"], {"action": "entry", "source_text": edited})
        notes = self.store.get_calendar_entry(result["id"])["notes"]
        self.assertIn("我补充：以老师口头说的为准", notes)
        self.assertNotIn(FOLLOW, notes)
        long_view = self.register(kind="task", summary="另一件", goal="另一个目标", source_text=[FEEDBACK])
        huge = "\n".join(f"- [2030-01-06 11:{n % 60:02d}] 王老师: " + "字" * 100 for n in range(80))
        _, result, _ = self.store.confirm_candidate(
            long_view["id"], long_view["revision"], {"action": "entry", "source_text": huge})
        self.assertTrue(self.store.get_calendar_entry(result["id"])["notes"].endswith("其余见归档）"))

    def test_calendar_entry_notes_carry_the_source_too(self):
        view = self.register(kind="task", mode="create")
        _, result, _ = self.store.confirm_candidate(view["id"], view["revision"], {"action": "entry"})
        notes = next(row for row in self.store.list_calendar_entries() if row["id"] == result["id"])["notes"]
        self.assertIn("原文：\n" + FEEDBACK, notes)

    def test_candidate_without_source_lands_exactly_as_before(self):
        row, _ = self.store.create_candidate({"summary": "交材料", "kind": "task", "goal": "按时交", "background": "背景"},
                                             Actor(source="粘贴文本"))
        _, result, _ = self.store.confirm_candidate(row["id"], row["revision"], {"action": "entry"})
        self.assertEqual(self.store.get_calendar_entry(result["id"])["notes"], "背景\n\n按时交")

    def test_chain_from_model_answer_to_dispatch_brief_keeps_the_teachers_words(self):
        view = self.register(kind="task")
        _, result, _ = self.store.confirm_candidate(view["id"], view["revision"], {"action": "entry"})
        entry = self.store.get_calendar_entry(result["id"])
        promoted, _ = self.store.create_card_from_entry(entry["id"], None, entry["revision"], Actor(source="test"))
        card = self.store.get_card(promoted["card_id"])
        scope = {"nodes": [], "node_ids": [], "edges": [], "relations_text": "", "selected": False}
        as_project = lambda row: {**row, "name": row["name"], "completed": row["progress"]}  # noqa: E731
        brief = build_brief(as_project(card), scope, ["codex"], "codex", "", [], [], "orca", False, [], [], [], {"codex"})
        text = render_brief(brief, {})
        self.assertIn(FEEDBACK, text)
        self.assertIn(FOLLOW, text)
        # 追加进展走另一条路径：进展写进卡片后同样进简报
        view2 = self.register(mode="append", target_project_id=card["id"], summary="补对照", goal="补对照组", evidence=REPLY, source_text=[FEEDBACK, REPLY])
        self.store.confirm_candidate(view2["id"], view2["revision"], {"action": "append", "card_id": card["id"]})
        card = self.store.get_card(card["id"])
        brief = build_brief(as_project(card), scope, ["codex"], "codex", "", [], [], "orca",
                            False, [], [], [], {"codex"})
        self.assertIn("> " + FEEDBACK, render_brief(brief, {}))


if __name__ == "__main__":
    unittest.main()
