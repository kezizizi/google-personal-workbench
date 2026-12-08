#!/usr/bin/env python3
"""回归：一份微信归档「是什么、分析了什么、落地了什么」要能在界面上查得到。

覆盖：
1. 归档明细带出实际窗口、消息数、会话分布（原来界面只有一个笼统的
   「微信消息归档」+ 修改时间，用户认不出自己说的是哪一份）
2. 没有同目录 json 的老归档，退回到 markdown 抬头里的窗口与条数
3. 明细同时带出这一轮分析跑到哪一段（分片数、未分析片数、输入是否被截断）
   和自动落地逐条结果（新建 / 更新 / 跳过 / 失败）
4. 只能查本机归档目录里的 *_wechat_raw.md，别处一律拒绝
5. 近期归档列表也带上窗口与落地计数

全部使用合成夹具，落在隔离测试目录内，不触碰真实卡片 / 日历 / 微信资料。
"""

from __future__ import annotations

import json
import shutil
import sys
import unittest
import urllib.parse
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import server  # noqa: E402
import wechat_archive  # noqa: E402
import wechat_auto_apply  # noqa: E402
from split_patch import patch_server  # noqa: E402

ARCHIVE = "2030-01-06_090000_" + "a" * 32 + "_wechat_raw"
NOMINAL = "2030-01-05 09:00:00"

HEADER_TEMPLATE = """# 微信原始聊天增量归档（不脱敏）

- **实际窗口**：`{actual_start}` ~ `{end}`（跨度 {hours} 小时）
- **标称窗口**：`{nominal}` ~ `{end}`
- **补扫触发**：{backfill}
- **消息总数**：{messages} 条
- **检索异常数**：0

## 会话扫描统计
| 层级 | 会话名 | 新消息数 | 状态 |
| :--- | :--- | ---: | :--- |
| 动态活跃私聊 | 班群 | 40 | 正常 |
| 动态活跃私聊 | 课题组群 | 22 | 正常

## 动态活跃私聊消息原文

### 班群（40 条）

- 2030-01-06 08:10:00 张三：周六前把学年材料交到学工办
"""


class WechatArchiveDetailTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(config.TEST_MODE)
        self.root = config.DATA_DIR / ("archive-detail-" + uuid.uuid4().hex)
        self.inbox = self.root / "inbox" / "wechat"
        self.inbox.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.root)
        patcher = patch_server("WECHAT_DIR", self.inbox)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _archive(self, *, sibling_json=True, header_actual_start="2030-01-04 17:01:00", messages=62):
        md = self.inbox / f"{ARCHIVE}.md"
        md.write_text(HEADER_TEMPLATE.format(actual_start=header_actual_start,
                                             end="2030-01-06 09:00:00", hours=39.98,
                                             nominal=NOMINAL, backfill="是", messages=messages),
                      encoding="utf-8")
        if sibling_json:
            (self.inbox / f"{ARCHIVE}.json").write_text(json.dumps({
                "window": {"nominal_start": NOMINAL, "actual_start": "2030-01-04 17:01:00",
                           "end": "2030-01-06 09:00:00", "window_hours": 39.98, "backfill_used": True},
                "errors": [],
                "tiers": {"动态活跃私聊": [{"chat": "班群", "ok": True, "count": 40, "messages": ["正文不外露"]},
                                          {"chat": "课题组群", "ok": True, "count": 22, "messages": []}]},
            }, ensure_ascii=False), encoding="utf-8")
        return md

    def _proposals(self, md, **overrides):
        document = {
            "ok": True, "status": "partial", "run_id": ARCHIVE, "md_path": str(md),
            "model_used": "fixture-model", "generated_at": "2030-01-06 09:05:00",
            "chunks": {"total": 23, "succeeded": 9, "failed": 14},
            "unprocessed_chunks": 8, "incomplete_reason": "model_unavailable",
            "input_chars": 43826, "analyzed_chars": 24000, "truncated": True,
            "chunk_failures": [{"chunk": 2, "reason": "连接主力模型超时", "kind": "timeout"}],
            "proposals": [{"mode": "create", "kind": "task", "summary": "交学年材料",
                           "container_name": "工作", "due_at": "2030-01-08", "start_at": "",
                           "goal": "把学年材料交到学工办", "background": "来自班群",
                           "progress": [], "blockers": [], "local_file_path": ""}],
        }
        document.update(overrides)
        server.atomic_write_json(wechat_archive.wechat_proposals_path(md), document)

    def _receipt(self, md, **overrides):
        document = {
            "version": "1.0", "run_id": ARCHIVE, "generated_at": "2030-01-06 09:06:00",
            "md_path": str(md), "source_log": md.name, "model_ok": True,
            "status": "partial",
            "created": [{"card_id": "CARD-fixture", "name": "交学年材料", "kind": "task",
                         "category": "work", "due_at": "2030-01-08"}],
            "updated": [{"card_id": "CARD-existing", "name": "写学年总结",
                         "progress_line": "01-06 09:06 微信采集自动补进展"}],
            "skipped": [{"summary": "群里通知的报到", "reason": "日程类候选留待人工确认，不自动落地"}],
            "failures": [{"summary": "", "reason": "连接主力模型超时", "kind": "timeout"}],
            "new_count": 1, "updated_count": 1,
            "chunks": {"total": 23, "succeeded": 9, "failed": 14},
            "chunk_failures": [],
        }
        document.update(overrides)
        wechat_auto_apply.receipt_path(md).write_text(
            json.dumps(document, ensure_ascii=False), encoding="utf-8")

    def _handler(self, path):
        """A mock request whose WeChat handlers are the real ones (routing included)."""
        handler = Mock(spec=server.WorkbenchHandler)
        handler.path = path
        for name in ("handle_wechat_archive", "handle_wechat_recent_logs"):
            setattr(handler, name, getattr(server.WorkbenchHandler, name).__get__(handler))
        return handler

    def _get(self, query):
        handler = self._handler("/api/wechat/archive?" + query)
        server.WorkbenchHandler.do_GET(handler)
        return handler.send_json.call_args.args

    # --- 1 & 3. 明细：归档是什么 + 分析了什么 + 落地了什么 -------------------
    def test_detail_reports_the_archive_its_analysis_and_what_landed(self):
        md = self._archive()
        self._proposals(md)
        self._receipt(md)

        code, body = self._get(urllib.parse.urlencode({"md_path": str(md)}))

        self.assertEqual(code, 200)
        archive = body["archive"]
        self.assertEqual(archive["filename"], f"{ARCHIVE}.md")
        self.assertEqual(archive["md_path"], str(md))
        self.assertEqual(archive["window"]["start"], "2030-01-04 17:01:00")
        self.assertEqual(archive["window"]["end"], "2030-01-06 09:00:00")
        self.assertEqual(archive["window"]["hours"], 39.98)
        self.assertTrue(archive["window"]["backfilled"])
        self.assertEqual(archive["messages"], 62)
        self.assertEqual(archive["chats"], [{"chat": "班群", "count": 40},
                                            {"chat": "课题组群", "count": 22}])
        self.assertTrue(archive["analyzed"])
        self.assertEqual(archive["landed"], {"new_count": 1, "updated_count": 1})

        analysis = body["analysis"]
        self.assertEqual(analysis["status"], "partial")
        self.assertEqual(analysis["model_used"], "fixture-model")
        self.assertEqual(analysis["chunks"], {"total": 23, "succeeded": 9, "failed": 14})
        self.assertEqual(analysis["unprocessed_chunks"], 8)
        self.assertEqual(analysis["incomplete_reason"], "model_unavailable")
        self.assertTrue(analysis["truncated"])
        self.assertEqual((analysis["input_chars"], analysis["analyzed_chars"]), (43826, 24000))
        self.assertEqual([row["summary"] for row in analysis["proposals"]], ["交学年材料"])
        self.assertEqual(analysis["proposals"][0]["goal"], "把学年材料交到学工办")

        landed = body["landed"]
        self.assertEqual(landed["status"], "partial")
        self.assertEqual([row["name"] for row in landed["created"]], ["交学年材料"])
        self.assertEqual(landed["created"][0]["card_id"], "CARD-fixture")
        self.assertEqual([row["name"] for row in landed["updated"]], ["写学年总结"])
        self.assertIn("自动补进展", landed["updated"][0]["progress_line"])
        self.assertIn("留待人工确认", landed["skipped"][0]["reason"])
        self.assertEqual(landed["failures"][0]["kind"], "timeout")

    def test_detail_without_results_yet_says_so_instead_of_guessing(self):
        md = self._archive()
        code, body = self._get(urllib.parse.urlencode({"filename": md.name}))
        self.assertEqual(code, 200)
        self.assertIsNone(body["analysis"])
        self.assertIsNone(body["landed"])
        self.assertFalse(body["archive"]["analyzed"])
        self.assertIsNone(body["archive"]["landed"])

    # --- 2. 老归档退回 markdown 抬头 ---------------------------------------
    def test_detail_falls_back_to_the_markdown_header(self):
        md = self._archive(sibling_json=False, messages=1234)
        code, body = self._get(urllib.parse.urlencode({"filename": md.name}))
        self.assertEqual(code, 200)
        archive = body["archive"]
        self.assertEqual(archive["window"]["start"], "2030-01-04 17:01:00")
        self.assertEqual(archive["window"]["end"], "2030-01-06 09:00:00")
        self.assertTrue(archive["window"]["backfilled"])
        self.assertEqual(archive["messages"], 1234)
        self.assertEqual(archive["chats"], [])
        self.assertEqual(archive["chats_count"], 0)

    # --- 4. 只认本机归档目录里的归档 ---------------------------------------
    def test_detail_rejects_paths_outside_the_archive_folder(self):
        md = self._archive()
        outside = self.root / "outside_wechat_raw.md"
        outside.write_text("# fixture", encoding="utf-8")
        for query in (urllib.parse.urlencode({"md_path": str(outside)}),
                      urllib.parse.urlencode({"md_path": str(self.inbox / ".." / f"{ARCHIVE}.md")}),
                      urllib.parse.urlencode({"md_path": "C:/Windows/win_wechat_raw.md"}),
                      urllib.parse.urlencode({"filename": "_attachments_ledger.json"})):
            code, body = self._get(query)
            self.assertEqual(code, 400, query)
            self.assertIn("微信归档", body["error"])
        self.assertTrue(md.is_file())

    def test_detail_requires_exactly_one_target(self):
        code, body = self._get("")
        self.assertEqual((code, body["error"]), (400, "请选择一份微信归档。"))

    # --- 5. 近期归档列表 ---------------------------------------------------
    def test_recent_logs_carry_the_window_and_landed_counts(self):
        md = self._archive()
        self._proposals(md)
        self._receipt(md)
        handler = self._handler("/api/wechat/recent-logs")
        server.WorkbenchHandler.do_GET(handler)
        code, body = handler.send_json.call_args.args
        self.assertEqual(code, 200)
        row = body["logs"][0]
        self.assertEqual(row["filename"], f"{ARCHIVE}.md")
        self.assertEqual(row["window"]["end"], "2030-01-06 09:00:00")
        self.assertEqual(row["window"]["hours"], 39.98)
        self.assertEqual(row["messages"], 62)
        self.assertEqual(row["chats_count"], 2)
        self.assertTrue(row["analyzed"])
        self.assertEqual(row["landed"], {"new_count": 1, "updated_count": 1})


if __name__ == "__main__":
    unittest.main(verbosity=2)
