#!/usr/bin/env python3
"""v0.2.6 复现：读取句柄与状态文件替换撞车。

现象：工作台保存卡片状态时先写临时文件、再整体替换目标文件；只要还有读句柄
持有目标文件，替换就报拒绝访问。前端定时刷新、读状态、上传同步、渲染清单
都会读这份文件，于是保存随机失败。

覆盖：
1. 外部普通读句柄长期占用：替换必然失败，但必须另存恢复副本并明确报错
2. 同一进程内的读取端持着句柄时，写入仍然成功（修复前失败，这是复现主线）
3. 外部进程短暂占用后释放：写入自动重试成功
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))

import storage  # noqa: E402

_HOLD_SCRIPT = (
    "import sys, time\n"
    "handle = open(sys.argv[1], 'r', encoding='utf-8')\n"
    "handle.read(1)\n"
    "time.sleep(float(sys.argv[2]))\n"
    "handle.close()\n"
)

_WRITE_ELSEWHERE = (
    "import sys\n"
    "sys.path.insert(0, sys.argv[2])\n"
    "import storage\n"
    "from pathlib import Path\n"
    "storage.atomic_write_json(Path(sys.argv[1]), {'cards': [7]})\n"
)


class ReadHoldTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.target = self.dir / "ACTIVE_PROJECTS.json"
        self.target.write_text(json.dumps({"cards": [1]}, ensure_ascii=False), encoding="utf-8")

    def _leftovers(self):
        return sorted(p.name for p in self.dir.iterdir() if p.name != self.target.name)

    def test_foreign_handle_blocks_replace_but_keeps_recovery_copy(self):
        """外部普通读句柄一直不放手：重试耗尽后仍要另存副本、明确报错，不留临时件。"""
        holder = self.target.open("r", encoding="utf-8")
        try:
            with patch.object(storage.time, "sleep", return_value=None):
                with self.assertRaises(storage.StateWriteError) as ctx:
                    storage.atomic_write_json(self.target, {"cards": [2]})
        finally:
            holder.close()

        err = ctx.exception
        self.assertEqual(err.attempts, len(storage._REPLACE_BACKOFF_SECONDS))
        self.assertIsNotNone(err.recovery_path)
        self.assertEqual(
            json.loads(err.recovery_path.read_text(encoding="utf-8")),
            {"cards": [2]},
        )
        self.assertFalse(any(name.endswith(".tmp") for name in self._leftovers()))

        storage.atomic_write_json(self.target, {"cards": [3]})
        self.assertEqual(json.loads(self.target.read_text(encoding="utf-8")), {"cards": [3]})

    def test_write_succeeds_while_reader_holds_state_file(self):
        """同一进程内的读取端持着句柄时，写入必须成功（修复前这里是失败的）。"""
        with storage.open_state_file(self.target) as handle:
            self.assertIn("\"cards\"", handle.read())
            with patch.object(storage.time, "sleep", return_value=None):
                storage.atomic_write_json(self.target, {"cards": [2]})
            self.assertEqual(json.loads(self.target.read_text(encoding="utf-8")), {"cards": [2]})

    def test_write_succeeds_after_foreign_process_releases(self):
        """外部进程短暂占用、随后释放：写入靠重试自动成功，不报错也不留副本。"""
        holder = subprocess.Popen(
            [sys.executable, "-c", _HOLD_SCRIPT, str(self.target), "0.4"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(lambda: holder.poll() is None and holder.kill())
        time.sleep(0.15)
        started = time.monotonic()
        storage.atomic_write_json(self.target, {"cards": [4]})
        elapsed = time.monotonic() - started
        holder.wait(timeout=10)

        self.assertEqual(holder.returncode, 0)
        self.assertLess(elapsed, 5.0)
        self.assertEqual(json.loads(self.target.read_text(encoding="utf-8")), {"cards": [4]})
        self.assertEqual(self._leftovers(), [])

    def test_concurrent_readers_do_not_block_write(self):
        """6 个读取线程持续读（含解析耗时），写入 10 次必须全部成功，且读到的都是完整内容。"""
        stop = threading.Event()
        errors = []
        reads = {"n": 0}

        def reader():
            while not stop.is_set():
                try:
                    with storage.open_state_file(self.target) as handle:
                        payload = json.load(handle)
                        time.sleep(0.005)  # 模拟解析耗时，让句柄多握一会儿
                        reads["n"] += 1
                    if not isinstance(payload.get("cards"), list):
                        errors.append(f"读到不完整内容：{payload!r}")
                except BaseException as exc:  # noqa: BLE001 - 线程内的异常要带回主线程
                    errors.append(repr(exc))

        threads = [threading.Thread(target=reader) for _ in range(6)]
        for t in threads:
            t.start()
        try:
            for i in range(10):
                storage.atomic_write_json(self.target, {"cards": [100 + i]})
        finally:
            stop.set()
            for t in threads:
                t.join(10)

        self.assertEqual(errors, [])
        self.assertGreater(reads["n"], 0)
        self.assertEqual(json.loads(self.target.read_text(encoding="utf-8")), {"cards": [109]})

    def test_other_writer_succeeds_while_we_hold_reader_handle(self):
        """我们的读取句柄开着时，另一个进程（另一实例/脚本）的写入仍能完成。"""
        with storage.open_state_file(self.target) as handle:
            self.assertIn("\"cards\"", handle.read())
            child = subprocess.run(
                [sys.executable, "-c", _WRITE_ELSEWHERE, str(self.target), str(ROOT / "workbench")],
                capture_output=True,
                text=True,
            )
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(json.loads(self.target.read_text(encoding="utf-8")), {"cards": [7]})


    def test_markdown_export_writes_while_reader_holds_copy(self):
        """派生清单（Markdown）也整体替换：读端正开着它时，重新渲染仍能落盘。"""
        markdown = self.dir / "ACTIVE_PROJECTS.md"
        markdown.write_text("# 旧清单\n", encoding="utf-8")
        with storage.open_state_file(markdown) as handle:
            self.assertIn("旧清单", handle.read())
            storage.atomic_write_text(markdown, "# 新清单\n")
            self.assertEqual(storage.read_state_text(markdown), "# 新清单\n")
        self.assertEqual(markdown.read_text(encoding="utf-8"), "# 新清单\n")
        self.assertEqual(self._leftovers(), ["ACTIVE_PROJECTS.md"])

    def test_render_and_hash_reads_survive_concurrent_writes(self):
        """算哈希与读文本都走共享读：写入期间不抛错，读到的永远是完整清单。"""
        markdown = self.dir / "ACTIVE_PROJECTS.md"
        storage.atomic_write_text(markdown, "# 完整清单\n")
        stop = threading.Event()
        errors = []

        def reader():
            while not stop.is_set():
                try:
                    text = storage.read_state_text(markdown)
                    if text not in ("# 完整清单\n",) and not text.startswith(("# 完整清单", "# 第")):
                        errors.append(f"读到半截内容：{text!r}")
                    storage.read_state_bytes(markdown)
                except BaseException as exc:  # noqa: BLE001
                    errors.append(repr(exc))

        threads = [threading.Thread(target=reader) for _ in range(3)]
        for t in threads:
            t.start()
        try:
            for i in range(10):
                storage.atomic_write_text(markdown, f"# 第 {i} 版完整清单\n")
        finally:
            stop.set()
            for t in threads:
                t.join(10)

        self.assertEqual(errors, [])
        self.assertEqual(storage.read_state_text(markdown), "# 第 9 版完整清单\n")


if __name__ == "__main__":
    unittest.main()
