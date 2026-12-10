"""Tests for the synthetic fixture instance (19066), guardrails, reproducibility, and mock models."""

from __future__ import annotations

import datetime as dt
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from live_server import isolated_test_port  # noqa: E402
from workspace_temp import temp_directory  # noqa: E402


class FixtureInstanceTests(unittest.TestCase):
    def test_guardrail_rejects_real_data_dir_and_nonempty_dir(self):
        import fixture_instance

        real_dir = (Path.home() / ".personal-workbench").resolve()
        with self.assertRaises(ValueError):
            fixture_instance.validate_fixture_data_dir(real_dir)
        with self.assertRaises(ValueError):
            fixture_instance.validate_fixture_data_dir(real_dir / "nested")

        with temp_directory() as scratch:
            non_empty = Path(scratch) / "existing_real_like"
            non_empty.mkdir()
            (non_empty / "workbench.db").write_text("real", encoding="utf-8")
            with self.assertRaises(ValueError):
                fixture_instance.validate_fixture_data_dir(non_empty)

            empty = Path(scratch) / "empty_dir"
            empty.mkdir()
            self.assertEqual(fixture_instance.validate_fixture_data_dir(empty), empty.resolve())

        with self.assertRaises(ValueError):
            fixture_instance.validate_fixture_port(19065)
        with self.assertRaises(ValueError):
            fixture_instance.validate_fixture_port(18000)
        self.assertEqual(fixture_instance.validate_fixture_port(19066), 19066)

    def test_seed_is_reproducible_and_resets_mutations(self):
        import fixture_data
        import fixture_instance

        with temp_directory() as scratch:
            data_dir = Path(scratch) / "fixture"
            anchor = dt.date(2026, 12, 10)
            fixture_instance.prepare_fixture_dir(data_dir, today=anchor)
            snap1 = fixture_data.snapshot_fixture_summary(data_dir)

            # Mutate the seeded directory as if a patrol/user interacted with it.
            (data_dir / "01_state" / "extra.txt").write_text("dirty", encoding="utf-8")
            fixture_instance.prepare_fixture_dir(data_dir, today=anchor)
            snap2 = fixture_data.snapshot_fixture_summary(data_dir)

            self.assertEqual(snap1, snap2)
            self.assertFalse((data_dir / "01_state" / "extra.txt").exists())
            self.assertGreaterEqual(snap1["cards"], 4)
            self.assertGreaterEqual(snap1["categories"], 3)
            self.assertGreaterEqual(snap1["schedules"], 6)
            self.assertGreaterEqual(snap1["candidates"], 2)
            self.assertGreaterEqual(snap1["verifications"], 1)
            self.assertGreaterEqual(snap1["proposals"], 1)
            self.assertGreaterEqual(snap1["runs"], 1)

    def test_fixture_mode_models_never_hit_external_network(self):
        with temp_directory() as scratch:
            data_dir = Path(scratch) / "fixture"
            env = {
                **os.environ,
                "WORKBENCH_MODE": "test",
                "WORKBENCH_FIXTURE_MODE": "1",
                "WORKBENCH_FIXTURE_DATA_DIR": str(data_dir),
                "WORKBENCH_PORT": "19067",
                "PYTHONUTF8": "1",
            }
            code = """
import json, sys, urllib.request, http.client
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path("workbench").resolve()))
import fixture_instance
data_dir = Path(r"%s")
fixture_instance.prepare_fixture_dir(data_dir)
import llm_service
import endpoint_profiles
import assistant_accounts

def forbid(*args, **kwargs):
    raise AssertionError("External network call attempted in fixture mode")

with patch.object(urllib.request, "urlopen", side_effect=forbid), \\
     patch.object(http.client.HTTPConnection, "connect", side_effect=forbid), \\
     patch.object(http.client.HTTPSConnection, "connect", side_effect=forbid):
    ok, text, label = llm_service.call_llm_with_meta("请生成今日简报", source="claude_code")
    assert ok and text.strip(), (ok, text, label)
    out, model = llm_service.call_analysis_model("请分析聊天记录")
    parsed = json.loads(out)
    assert isinstance(parsed.get("proposals"), list) and parsed["proposals"], parsed
    res = llm_service.analyze_text_to_proposals("张三：明天下午三点开评审会", "手工粘贴")
    assert res["ok"] and res["proposals"], res
    ep = endpoint_profiles.EndpointProfiles(data_dir).snapshot(refresh=True)
    assert ep["profiles"] and ep["profiles"][0]["balance"]["available"], ep
    ac = assistant_accounts.AssistantAccounts(data_dir, lambda *_: None).snapshot("Codex", refresh=True)
    assert ac["accounts"], ac
print("MOCK_OK")
""" % str(data_dir)
            proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                                  capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("MOCK_OK", proc.stdout)

    def test_cli_starts_serves_and_resets_via_http(self):
        with temp_directory() as scratch, isolated_test_port() as (port, _unused):
            data_dir = Path(scratch) / "fixture_http"
            env = {
                **os.environ,
                "NO_PROXY": ",".join(filter(None, [os.environ.get("NO_PROXY"), "127.0.0.1", "localhost"])),
                "PYTHONUTF8": "1",
            }
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "workbench" / "fixture_instance.py"),
                 "--port", str(port), "--data-dir", str(data_dir), "--today", "2026-12-10"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                # Wait for /api/health
                import time
                deadline = time.monotonic() + 20
                health = None
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        out = proc.stdout.read().decode("utf-8", errors="replace") if proc.stdout else ""
                        self.fail(f"fixture_instance exited early: {out}")
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as resp:
                            health = json.loads(resp.read().decode("utf-8"))
                            break
                    except (urllib.error.URLError, OSError):
                        time.sleep(0.1)
                self.assertIsNotNone(health)
                self.assertTrue(health["ok"])
                self.assertEqual(health["port"], port)

                # Verify store data is populated over HTTP
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/store/cards", timeout=5) as resp:
                    cards_doc = json.loads(resp.read().decode("utf-8"))
                self.assertGreaterEqual(len(cards_doc.get("items", [])), 4)

                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/inbox", timeout=5) as resp:
                    inbox_doc = json.loads(resp.read().decode("utf-8"))
                self.assertGreaterEqual(len(inbox_doc.get("items", [])), 3)
            finally:
                proc.terminate()
                proc.wait(timeout=10)
                if proc.stdout is not None:
                    proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
