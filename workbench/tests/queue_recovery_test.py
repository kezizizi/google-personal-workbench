"""同目录排队与重启恢复（#56，ADR 0022）：目录占用归整个派单、位次与自动开始、隔离工作区、重启后状态与恢复。

全部用仓库内的假助手（fixtures/fake_assistant.py）；不调用任何真实助手、模型或网络。
"""
import json
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["WORKBENCH_MODE"] = "test"

import builtin_runner  # noqa: E402
import dispatch_grants  # noqa: E402
import store_fixtures  # noqa: E402
from builtin_runner_test import FAKE, PYTHON, card, eventually  # noqa: E402

SLOW = "[[slow]]"


class QueueTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(temp_directory()))
        stack.enter_context(store_fixtures.isolated_store(self.root / "store"))
        stack.enter_context(patch.object(dispatch_grants, "RUNTIME_DIR", self.root / "runtime"))
        store_fixtures.seed(projects={"projects": [card("P1"), card("P2")]})
        self.store = store_fixtures.default_store()
        self.work = self.root / "work"
        self.work.mkdir()
        self.other = self.root / "other"
        self.other.mkdir()
        self.record = self.root / "record.jsonl"
        stack.enter_context(patch.dict(os.environ, {"FAKE_ASSISTANT_RECORD": str(self.record), "FAKE_SCENARIO": "basic"}))
        self.runners = []
        self.runner = self.make_runner()

    def make_runner(self):
        runner = builtin_runner.BuiltinRunner(
            self.store, self.root / "data", port=45125,
            resolver=lambda agent: [PYTHON, str(FAKE), agent.lower()])
        self.addCleanup(runner.shutdown)
        self.runners.append(runner)
        return runner

    def start(self, prompt="做一件事", directory=None, card_id="P1", **kw):
        return self.runner.start("Claude", card_id, str(directory or self.work), prompt, **kw)

    def state(self, run_id):
        return self.runner.get(run_id)["state"]

    def settled(self, run_id, state="done"):
        return eventually(lambda: self.state(run_id) == state and self.runner.get(run_id))

    def running(self, prompt=SLOW, **kw):
        run = self.start(prompt, **kw)
        eventually(lambda: "turn_started" in [e["kind"] for e in self.runner.events(run["id"])])
        return run

    def test_free_directory_starts_immediately(self):
        run = self.start()
        self.assertEqual(run["state"], "running")
        self.assertEqual(run["queue_position"], 0)
        self.settled(run["id"])

    def test_queue_order_positions_and_auto_start(self):
        first = self.running()
        second = self.start("第二个 " + SLOW)
        third = self.start("第三个")
        self.assertEqual((second["state"], second["queue_position"]), ("queued", 1))
        self.assertEqual((third["state"], third["queue_position"]), ("queued", 2))
        self.assertEqual(second["queue_holder"], first["id"])
        self.assertNotIn("queued_text", second)
        self.assertIn("queued", [e["kind"] for e in self.runner.events(second["id"])])
        # 其他目录不受影响
        free = self.start(directory=self.other)
        self.assertEqual(free["state"], "running")
        self.settled(free["id"])
        # 前者结束 → 队首自动开始、位次前移
        self.runner.interrupt(first["id"])
        eventually(lambda: self.state(second["id"]) == "running")
        eventually(lambda: self.runner.get(third["id"])["queue_position"] == 1)
        self.assertEqual(self.state(third["id"]), "queued")
        self.runner.interrupt(second["id"])
        self.settled(third["id"])
        self.assertEqual(self.runner.get(third["id"])["queue_position"], 0)
        starts = [row for row in self.records()]
        self.assertGreaterEqual(len(starts), 3)

    def records(self):
        return [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]

    def test_directory_variants_are_the_same_directory(self):
        first = self.running()
        queued = self.start(directory=str(self.work) + os.sep + ".")
        self.assertEqual(queued["state"], "queued")
        self.runner.interrupt(first["id"])
        self.settled(queued["id"])

    def test_dispatch_holds_directory_until_assignments_end(self):
        lead = self.running(team=["Claude", "Codex"], lead_agent="Claude")
        # 分工在同一派单里启动，不排队
        assignment = self.runner.start_assignment(lead["id"], "Codex", "写测试 " + SLOW)
        waiting = self.start("另一个派单")
        self.assertEqual(waiting["state"], "queued")
        # 主导自己结束，分工还在运行：目录仍被这个派单占用
        with self.runner.lock:
            run = self.store.get_run(lead["id"])
            live = self.runner._live[lead["id"]]
            live.interrupted = True
        builtin_runner._stop_process(live.process)
        eventually(lambda: self.state(lead["id"]) == "interrupted")
        self.assertEqual(self.state(waiting["id"]), "queued")
        self.assertEqual(self.state(assignment["assignment_id"]), "running")
        # 分工也结束，队首才开始
        self.runner.interrupt(assignment["assignment_id"])
        self.settled(waiting["id"])

    def test_cancel_queued_leaves_queue_and_can_requeue(self):
        first = self.running()
        second = self.start("第二个")
        third = self.start("第三个")
        cancelled = self.runner.interrupt(second["id"])
        self.assertEqual(cancelled["state"], "interrupted")
        self.assertEqual(cancelled["error"], "已取消排队")
        self.assertEqual(self.runner.get(third["id"])["queue_position"], 1)
        # 从没启动过的取消项可按原提示词重新排队
        again = self.runner.resume(second["id"])
        self.assertEqual((again["state"], again["queue_position"]), ("queued", 2))
        with self.assertRaises(builtin_runner.RunError):
            self.runner.send(second["id"], "追加")
        self.runner.interrupt(first["id"])
        self.settled(third["id"])
        self.settled(second["id"])
        self.assertEqual(self.records()[-1]["argv"].count("--resume"), 0)

    def test_resume_of_settled_run_waits_for_other_dispatch(self):
        done = self.start()
        self.settled(done["id"])
        holder = self.running()
        queued = self.runner.resume(done["id"], "接着做")
        self.assertEqual((queued["state"], queued["queue_position"]), ("queued", 1))
        self.runner.interrupt(holder["id"])
        self.settled(done["id"])
        self.assertIn("--resume", self.records()[-1]["argv"])
        kinds = [e for e in self.runner.events(done["id"]) if e["kind"] == "user_message"]
        self.assertEqual(kinds[-1]["text"], "接着做")

    def test_shutdown_during_queue_does_not_start_next(self):
        first = self.running()
        second = self.start("第二个")
        self.runner.shutdown()
        self.assertEqual(self.state(second["id"]), "queued")
        eventually(lambda: self.state(first["id"]) == "interrupted")
        self.assertEqual(self.state(second["id"]), "queued")

    # ------------------------------------------------------------ 重启

    def test_restart_marks_running_interrupted_keeps_queue_and_resumes(self):
        holder = self.running()
        queued = self.start("排队的 " + SLOW)
        later = self.start("再后面的 " + SLOW)
        native = eventually(lambda: self.runner.get(holder["id"])["native_session_id"])
        # 模拟进程被整体杀死：运行记录仍是 running / queued（SQLite 里的持久状态）
        self.runner._closing = True
        live = self.runner._live[holder["id"]]
        live.interrupted = True
        builtin_runner._stop_process(live.process)
        live.process.wait(timeout=10)
        eventually(lambda: self.state(holder["id"]) == "interrupted")
        record = self.store.get_run(holder["id"])
        record.update(state="running", pid=None, finished_at=None)
        self.store.save_run(record)
        self.assertEqual(self.state(queued["id"]), "queued")

        again = self.make_runner()
        # 运行中的标为已中断；原本排队的队首在目录空出后自动开始，后面的位次前移
        interrupted = again.get(holder["id"])
        self.assertEqual(interrupted["state"], "interrupted")
        self.assertTrue(interrupted["restart_interrupted"])
        self.assertEqual(interrupted["native_session_id"], native)
        eventually(lambda: again.get(queued["id"])["state"] == "running")
        eventually(lambda: again.get(later["id"])["queue_position"] == 1)
        # 一键恢复原生会话：目录被占用 → 排在最后
        resumed = again.resume(holder["id"])
        self.assertEqual((resumed["state"], resumed["queue_position"]), ("queued", 2))
        again.interrupt(queued["id"])
        eventually(lambda: again.get(later["id"])["state"] == "running")
        again.interrupt(later["id"])
        done = eventually(lambda: again.get(holder["id"])["state"] == "done" and again.get(holder["id"]))
        self.assertFalse(done.get("restart_interrupted"))
        resume_rows = [row for row in self.records() if "--resume" in row["argv"]]
        self.assertTrue(resume_rows)
        self.assertEqual(resume_rows[-1]["argv"][resume_rows[-1]["argv"].index("--resume") + 1], native)

    def test_normal_shutdown_then_restart_is_resumable(self):
        holder = self.running()
        native = eventually(lambda: self.runner.get(holder["id"])["native_session_id"])
        queued = self.start("排队的")
        self.runner.shutdown()
        eventually(lambda: self.state(holder["id"]) == "interrupted")
        view = self.runner.get(holder["id"])
        self.assertTrue(view["restart_interrupted"])
        self.assertEqual(self.state(queued["id"]), "queued")
        again = self.make_runner()
        # 排队的先开始（先来先服务），恢复的会话排在它后面
        eventually(lambda: again.get(queued["id"])["state"] in ("running", "done"))
        resumed = again.resume(holder["id"])
        self.assertIn(resumed["state"], ("queued", "running"))
        done = eventually(lambda: again.get(holder["id"])["state"] == "done" and again.get(holder["id"]))
        self.assertFalse(done.get("restart_interrupted"))
        rows = [row for row in self.records() if "--resume" in row["argv"]]
        self.assertEqual(rows[-1]["argv"][rows[-1]["argv"].index("--resume") + 1], native)

    def test_restart_resume_with_free_directory(self):
        holder = self.running()
        native = eventually(lambda: self.runner.get(holder["id"])["native_session_id"])
        self.runner._closing = True
        live = self.runner._live[holder["id"]]
        live.interrupted = True
        builtin_runner._stop_process(live.process)
        live.process.wait(timeout=10)
        eventually(lambda: self.state(holder["id"]) == "interrupted")
        record = self.store.get_run(holder["id"])
        record.update(state="running", pid=None, finished_at=None)
        self.store.save_run(record)
        again = self.make_runner()
        self.assertEqual(again.get(holder["id"])["state"], "interrupted")
        resumed = again.resume(holder["id"])
        self.assertEqual(resumed["state"], "running")
        self.assertEqual(resumed["native_session_id"], native)
        again.interrupt(holder["id"])


@unittest.skipUnless(shutil.which("git"), "需要 git")
class IsolationTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(temp_directory()))
        stack.enter_context(store_fixtures.isolated_store(self.root / "store"))
        stack.enter_context(patch.object(dispatch_grants, "RUNTIME_DIR", self.root / "runtime"))
        store_fixtures.seed(projects={"projects": [card("P1")]})
        self.store = store_fixtures.default_store()
        self.repo = self.root / "repo"
        (self.repo / "sub").mkdir(parents=True)
        (self.repo / "sub" / "a.txt").write_text("a", encoding="utf-8")
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                                    "commit", "-qm", "init"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, **flags)
        stack.enter_context(patch.dict(os.environ, {"FAKE_ASSISTANT_RECORD": str(self.root / "record.jsonl"),
                                                   "FAKE_SCENARIO": "basic"}))
        self.runner = builtin_runner.BuiltinRunner(
            self.store, self.root / "data", port=45126, resolver=lambda agent: [PYTHON, str(FAKE), agent.lower()])
        self.addCleanup(self.runner.shutdown)

    def test_isolated_run_uses_worktree_and_never_queues(self):
        holder = self.runner.start("Claude", "P1", str(self.repo / "sub"), "占着 " + SLOW)
        eventually(lambda: "turn_started" in [e["kind"] for e in self.runner.events(holder["id"])])
        isolated = self.runner.start("Claude", "P1", str(self.repo / "sub"), "隔离做", isolate=True)
        self.assertEqual(isolated["state"], "running")
        self.assertTrue(isolated["isolated"])
        self.assertEqual(Path(isolated["origin_dir"]), (self.repo / "sub").resolve())
        work = Path(isolated["workspace_dir"])
        self.assertNotEqual(work, (self.repo / "sub").resolve())
        self.assertTrue((work / "a.txt").is_file())
        eventually(lambda: self.runner.get(isolated["id"])["state"] == "done")
        self.runner.interrupt(holder["id"])

    def test_isolation_needs_git_repository(self):
        plain = self.root / "plain"
        plain.mkdir()
        # 测试目录本身在一个 git 检出里：用上限目录让 git 不再往上找
        with patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}), self.assertRaises(builtin_runner.RunError):
            self.runner.start("Claude", "P1", str(plain), "x", isolate=True)
        self.assertEqual(self.store.list_runs(), [])


if __name__ == "__main__":
    unittest.main()
