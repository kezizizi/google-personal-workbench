#!/usr/bin/env python3
"""主导助手分工的端到端验收（#55）：隔离测试实例 + 假助手，经真实 HTTP。

假主导（fixtures/fake_assistant.py 的 lead 场景）拿 MCP 配置里的令牌，经 /api/tools/call 调用 start_assignment 与
read_assignments；假分工助手（nest 场景）尝试嵌套启动分工。不调用任何真实助手、模型或网络。
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from live_server import live_server  # noqa: E402

BASE, CSRF, WORK = "", "", ""


def request(method, path, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"X-CSRF-Token": CSRF}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))


def eventually(check, timeout=40):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.1)
    raise AssertionError("Condition did not become true")


class LeadAssignmentLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        status, body = request("POST", "/api/store/cards", {"op": "create", "fields": {"name": "写周报", "status": "in_progress"}})
        assert status == 200, body
        cls.card = body["item"]

    def start(self, prompt, **extra):
        body = {"action": "start", "card_id": self.card["id"], "workspace_dir": WORK, "prompt": prompt,
                "agents": ["Claude", "Codex"], "lead_agent": "Claude", **extra}
        return request("POST", "/api/runs", body)

    def get_run(self, run_id):
        return request("GET", f"/api/runs?id={run_id}")[1]["run"]

    def events(self, run_id):
        return request("GET", f"/api/runs/events?run_id={run_id}")[1]["events"]

    def finished(self, run_id):
        return eventually(lambda: (run := self.get_run(run_id))["state"] != "running" and run)

    def dispatch(self, lead_id):
        runs = request("GET", f"/api/runs?card_id={self.card['id']}")[1]["runs"]
        return [run for run in runs if run["dispatch_id"] == lead_id]

    def test_multi_assistant_dispatch_needs_a_lead(self):
        status, body = request("POST", "/api/runs", {"action": "start", "card_id": self.card["id"], "workspace_dir": WORK,
                                                    "prompt": "x", "agents": ["Claude", "Codex"]})
        self.assertEqual((status, body["code"]), (400, "run_error"))
        self.assertIn("必须指定主导", body["error"])

    def test_lead_starts_assignments_and_timeline_shows_the_relation(self):
        status, body = self.start("[[lead]] 协调周报")
        self.assertEqual(status, 200, body)
        lead = body["run"]
        self.assertEqual((lead["role"], lead["dispatch_id"], lead["team"]), ("lead", lead["id"], ["Claude", "Codex"]))
        done = self.finished(lead["id"])
        self.assertEqual(done["state"], "done", done)
        self.assertIn("Codex:done:", done["conclusion"])
        self.assertIn("Claude:done:", done["conclusion"])
        runs = self.dispatch(lead["id"])
        children = [run for run in runs if run["role"] == "assignment"]
        self.assertEqual(sorted(run["agent"] for run in children), ["Claude", "Codex"])
        for child in children:
            self.assertEqual(child["parent_run_id"], lead["id"])
            self.assertEqual(child["state"], "done")
        events = self.events(lead["id"])
        started = [e for e in events if e["kind"] == "assignment_started"]
        ended = [e for e in events if e["kind"] == "assignment_ended"]
        self.assertEqual({(e["agent"], e["instruction"]) for e in started},
                         {("Codex", "整理资料 [[basic]]"), ("Claude", "核验结果 [[basic]]")})
        self.assertEqual({e["run_id"] for e in started}, {child["id"] for child in children})
        eventually(lambda: len([e for e in self.events(lead["id"]) if e["kind"] == "assignment_ended"]) == 2)
        tools = [e for e in events if e["kind"] == "tool_call"]
        self.assertTrue(any("start_assignment" in (e.get("tool") or "") for e in tools))
        status, activity = request("GET", f"/api/store/activity?card_id={self.card['id']}")
        self.assertIn("assignment_started", json.dumps(activity))

    def test_fourth_assignment_is_rejected_over_http(self):
        plan = json.dumps([["Claude", "慢 [[slow]]"]] * 3, ensure_ascii=False)
        status, body = self.start(f"[[lead]] 并行\nFAKE_PLAN={plan}\nFAKE_EXTRA")
        lead = body["run"]
        eventually(lambda: any("额外分工" in (e.get("text") or "") for e in self.events(lead["id"])))
        text = next(e["text"] for e in self.events(lead["id"]) if "额外分工" in (e.get("text") or ""))
        self.assertIn("assignment_rejected", text)
        self.assertIn("最多 3 个", text)
        running = [run for run in self.dispatch(lead["id"]) if run["role"] == "assignment" and run["state"] == "running"]
        self.assertEqual(len(running), 3)
        for run in [*running, lead]:
            request("POST", "/api/runs", {"action": "interrupt", "run_id": run["id"]})
        for run in self.dispatch(lead["id"]):
            self.assertNotEqual(self.finished(run["id"])["state"], "running")

    def test_interrupting_the_lead_over_http_stops_running_assignments(self):
        plan = json.dumps([["Codex", "慢 [[slow]]"], ["Claude", "慢 [[slow]]"]], ensure_ascii=False)
        status, body = self.start(f"[[lead]] 并行\nFAKE_PLAN={plan}")
        lead = body["run"]
        eventually(lambda: len([run for run in self.dispatch(lead["id"]) if run["role"] == "assignment"]) == 2)
        status, _ = request("POST", "/api/runs", {"action": "interrupt", "run_id": lead["id"]})
        self.assertEqual(status, 200)
        for run in self.dispatch(lead["id"]):
            self.assertEqual(self.finished(run["id"])["state"], "interrupted", run)
        stopped = next(e for e in self.events(lead["id"]) if e["kind"] == "assignments_stopped")
        self.assertEqual(len(stopped["run_ids"]), 2)
        self.assertIn("自动停止", stopped["text"])

    def test_assignment_cannot_nest_or_end_the_dispatch(self):
        plan = json.dumps([["Claude", "试图嵌套 [[nest]]"]], ensure_ascii=False)
        status, body = self.start(f"[[lead]] 嵌套\nFAKE_PLAN={plan}")
        lead = body["run"]
        self.assertEqual(self.finished(lead["id"])["state"], "done")
        child = next(run for run in self.dispatch(lead["id"]) if run["role"] == "assignment")
        text = next(e["text"] for e in self.events(child["id"]) if "嵌套尝试" in (e.get("text") or ""))
        attempts = json.loads(text.split("：", 1)[1])
        self.assertEqual(attempts["start_assignment"]["code"], "unknown_tool")
        self.assertEqual(attempts["end_dispatch"]["code"], "unknown_tool")
        self.assertEqual(len(self.dispatch(lead["id"])), 2)


def main() -> int:
    global BASE, CSRF, WORK
    os.environ["WORKBENCH_TEST_FAKE_ASSISTANT"] = "1"
    with live_server() as (port, data_dir, scratch):
        work = Path(scratch) / "work"
        work.mkdir()
        WORK = str(work)
        BASE = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{BASE}/", timeout=10) as resp:
            match = re.search(rb'name="workbench-csrf" content="([^"]+)"', resp.read())
        assert match, "CSRF token missing from index"
        CSRF = match.group(1).decode("ascii")
        result = unittest.main(argv=[sys.argv[0], "-v"], exit=False).result
        return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
