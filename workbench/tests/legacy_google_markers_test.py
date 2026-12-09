#!/usr/bin/env python3
"""v2.0 遗留的 Google 标记（meta.google_cutover、google_import.json）存在时，v2.1 照常启动（#63）。

新版代码不再读写这些标记，也不会因它们出错。全部使用隔离的临时数据目录与非默认端口。
"""

from __future__ import annotations

import json
import sys
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import store_db  # noqa: E402
from live_server import live_server  # noqa: E402
from store import Store  # noqa: E402
from workspace_temp import temp_directory  # noqa: E402

CUTOVER = {"state": "failed", "bindings": [["calendar", "work", "w1"]], "prepared_at": "2030-01-01T00:00:00",
           "attempted_at": "2030-01-01T00:00:05", "errors": 1}
REPORT = {"calendars": 1, "task_lists": 0, "entries": 0, "rules": 0, "expanded": 0, "skipped": 0,
          "errors": ["旧报告"], "warnings": [], "finished_at": "2030-01-01T00:00:05"}


def seed(data_dir: Path) -> None:
    store = Store(data_dir=data_dir)
    store._db.set_meta("google_cutover", CUTOVER)  # noqa: SLF001 - 模拟 v2.0 写下的遗留标记
    store.close()
    store_db.close_all()
    (data_dir / "google_import.json").write_text(json.dumps(REPORT, ensure_ascii=False), encoding="utf-8")


def get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


class LegacyGoogleMarkersTest(unittest.TestCase):
    def test_server_starts_and_ignores_legacy_markers(self):
        with live_server(prepare=seed) as (port, data_dir, _):
            self.assertTrue(get(port, "/api/health")["ok"])
            self.assertNotIn("google_import", get(port, "/api/setup"))
            self.assertNotIn("google_import", get(port, "/api/settings"))
            self.assertTrue((data_dir / "google_import.json").is_file())  # 用户数据不删除

    def test_store_opens_and_leaves_markers_untouched(self):
        with temp_directory() as scratch:
            data_dir = Path(scratch) / "data"
            seed(data_dir)
            store = Store(data_dir=data_dir)
            self.addCleanup(store_db.close_all)
            store.list_calendar_entries()
            self.assertEqual(store._db.meta("google_cutover"), CUTOVER)  # noqa: SLF001
            self.assertEqual(json.loads((data_dir / "google_import.json").read_text(encoding="utf-8")), REPORT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
