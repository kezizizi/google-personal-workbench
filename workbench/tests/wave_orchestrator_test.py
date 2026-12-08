"""Wave lifecycle and local dispatch transport contracts."""

import base64
import json
import os
import queue
import shutil
import signal
import socket
import subprocess
import threading
import time
import unittest
from contextlib import ExitStack, contextmanager
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .pty_session_test import PYTHON, eventually, masked_frame
    from .workspace_temp import temp_directory
else:
    from pty_session_test import PYTHON, eventually, masked_frame
    from workspace_temp import temp_directory


class ScriptedSessionManager:
    """Minimal SessionManager surface whose settled outcomes the test scripts.

    It stands in for the real manager so Wave tests can prove the orchestrator
    consumes the settled-outcome interface instead of interpreting sessions.
    """

    def __init__(self):
        self.outcomes = {}
        self.failures = {}
        self.launches = []

    @contextmanager
    def subscribe_events(self, event_types=None):
        yield queue.Queue()

    def start_session(self, agent, workspace_dir, prompt, *, mode, isolate_worktree,
                      project_id, node_ids):
        if agent in self.failures:
            raise self.failures[agent]
        session_id = f"scripted-{len(self.launches)}"
        self.launches.append({"agent": agent, "prompt": prompt,
                              "isolate_worktree": isolate_worktree})
        self.outcomes[session_id] = None
        return {"session_id": session_id}

    def get_settled_outcome(self, session_id):
        return self.outcomes.get(session_id)

    @staticmethod
    def unstarted_outcome(agent, workspace_dir, error):
        from session_manager import SessionManager
        return SessionManager.unstarted_outcome(agent, workspace_dir, error)

    def stop_session_for_retry(self, session_id):
        return False

    def interrupt_session(self, session_id):
        return False


def scripted_outcome(session_id, workspace, *, agent="Codex", state="done",
                     merge_status="not_isolated", artifacts=()):
    return {
        "session_id": session_id, "agent": agent, "state": state, "last_summary": state,
        "artifacts": [dict(artifact) for artifact in artifacts], "receipts": {}, "error": "",
        "workspace_dir": str(workspace), "source_workspace_dir": str(workspace),
        "worktree_dir": None, "merge_status": merge_status,
    }


class WaveTest(unittest.TestCase):
    def test_steward_reviews_artifacts_before_manual_advance(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        worker = (
            "import sys; from pathlib import Path; prompt=sys.stdin.read(); "
            "name='first' if 'first' in prompt else 'second'; "
            "Path(name + '.txt').write_text(prompt); print(name + ' outcome')"
        )
        steward = (
            "import sys; import json; prompt=json.loads(sys.stdin.read().split('\\n', 1)[1]); "
            "print('reviewed ' + ','.join(a['path'] for w in prompt['workers'] for a in w['artifacts']))"
        )
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = SessionManager(root, allow_test_processes=True)
            launch = manager.start_session

            def synthetic(agent, path, prompt, **kwargs):
                script = steward if agent == "Claude" else worker
                return launch(agent, path, prompt, **kwargs, argv=[PYTHON, "-u", "-c", script])

            with patch.object(manager, "start_session", side_effect=synthetic), WaveOrchestrator(manager, root) as waves:
                wave_id = waves.create_wave(workspace, [
                    [{"agent": "Codex", "title": "first"}],
                    [{"agent": "Codex", "title": "second"}],
                ], steward_agent="Claude")["wave_id"]
                outcome = eventually(lambda: self.awaiting(waves, wave_id, 0))
                stage = outcome["stages"][0]
                self.assertIn("first outcome", stage["worker_results"][0]["last_summary"])
                self.assertEqual(stage["steward_result"]["last_summary"], "reviewed first.txt")
                self.assertFalse((workspace / "second.txt").exists())
                self.assertEqual(json.loads((waves.root / f"{wave_id}.json").read_text(encoding="utf-8")), outcome)
                waves.advance_wave(wave_id)
                eventually(lambda: self.awaiting(waves, wave_id, 1))
                self.assertEqual(waves.advance_wave(wave_id)["state"], "done")

    def test_headless_idle_does_not_launch_steward_or_advance_stage(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        worker = (
            "import sys, time; from pathlib import Path; prompt=sys.stdin.read(); "
            "print('started', flush=True); time.sleep(0.8); "
            "Path('late.txt').write_text('late'); print('finished')"
        )
        steward = "print('reviewed')"
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = SessionManager(root, idle_after=0.2, allow_test_processes=True)
            launch = manager.start_session

            def synthetic(agent, path, prompt, **kwargs):
                script = steward if agent == "Claude" else worker
                return launch(agent, path, prompt, **kwargs, argv=[PYTHON, "-u", "-c", script])

            with patch.object(manager, "start_session", side_effect=synthetic), WaveOrchestrator(manager, root) as waves:
                wave_id = waves.create_wave(workspace, [
                    [{"agent": "Codex", "title": "slow"}],
                ], steward_agent="Claude")["wave_id"]
                time.sleep(0.5)
                early = waves.get_wave(wave_id)
                self.assertIsNone(early["stages"][0]["steward_session_id"])
                self.assertNotIn(early["state"], {"awaiting_user", "done"})
                self.assertFalse((workspace / "late.txt").exists())
                outcome = eventually(lambda: self.awaiting(waves, wave_id, 0))
                self.assertEqual(outcome["stages"][0]["worker_results"][0]["state"], "done")
                self.assertEqual((workspace / "late.txt").read_text(), "late")
                self.assertEqual(outcome["stages"][0]["steward_result"]["last_summary"], "reviewed")

    def test_stage_error_reports_worker_failures_before_missing_steward(self):
        from wave_orchestrator import WaveOrchestrator

        self.assertIn("worker", WaveOrchestrator._stage_error({
            "worker_results": [None], "steward_result": None,
        }))
        self.assertIn("worker", WaveOrchestrator._workers_error({
            "worker_results": [{"agent": "Codex", "state": "failed"}],
        }))
        self.assertIn("Steward", WaveOrchestrator._stage_error({
            "worker_results": [{"agent": "Codex", "state": "done"}], "steward_result": None,
        }))

    def test_wave_progression_consumes_settled_outcomes_from_session_manager(self):
        from wave_orchestrator import WaveOrchestrator

        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = ScriptedSessionManager()
            with WaveOrchestrator(manager, root) as waves:
                wave_id = waves.create_wave(workspace, [
                    [{"agent": "Codex", "title": "first"}],
                    [{"agent": "Codex", "title": "second"}],
                ], steward_agent="Claude")["wave_id"]
                worker_id = waves.get_wave(wave_id)["stages"][0]["worker_session_ids"][0]
                # An unsettled worker (None from the manager) never launches the Steward.
                time.sleep(0.4)
                self.assertEqual(waves.get_wave(wave_id)["state"], "running")
                self.assertIsNone(waves.get_wave(wave_id)["stages"][0]["steward_session_id"])
                artifact = {"path": "out.txt", "change": "created", "size": 3, "mtime_ns": 0,
                            "absolute_path": str(workspace / "from-manager.txt")}
                manager.outcomes[worker_id] = scripted_outcome(
                    worker_id, workspace, merge_status="pending_merge", artifacts=[artifact],
                )
                reviewing = eventually(lambda: waves.get_wave(wave_id)["state"] == "reviewing"
                                       and waves.get_wave(wave_id))
                steward_id = reviewing["stages"][0]["steward_session_id"]
                self.assertTrue(steward_id)
                # Provenance and merge status come from the manager verbatim: the
                # orchestrator does not rebuild paths or recompute the worktree state.
                self.assertEqual(reviewing["stages"][0]["worker_results"][0]["merge_status"],
                                 "pending_merge")
                self.assertEqual(reviewing["merge_status"], "pending_merge")
                self.assertEqual(reviewing["artifacts"][0]["absolute_path"],
                                 str(workspace / "from-manager.txt"))
                self.assertEqual(reviewing["artifacts"][0]["task_title"], "first")
                # A missing Steward outcome keeps the stage in review.
                time.sleep(0.4)
                self.assertEqual(waves.get_wave(wave_id)["state"], "reviewing")
                manager.outcomes[steward_id] = scripted_outcome(steward_id, workspace, agent="Claude")
                outcome = eventually(lambda: self.awaiting(waves, wave_id, 0))
                self.assertEqual(outcome["stages"][0]["steward_result"]["state"], "done")
                self.assertEqual(waves.advance_wave(wave_id)["state"], "running")
                started = eventually(lambda: waves.get_wave(wave_id)["stages"][1]["worker_session_ids"]
                                     and waves.get_wave(wave_id))
                second_id = started["stages"][1]["worker_session_ids"][0]
                manager.outcomes[second_id] = scripted_outcome(second_id, workspace)
                second_review = eventually(
                    lambda: waves.get_wave(wave_id)["stages"][1]["steward_session_id"]
                    and waves.get_wave(wave_id)["state"] == "reviewing"
                    and waves.get_wave(wave_id)
                )
                manager.outcomes[second_review["stages"][1]["steward_session_id"]] = scripted_outcome(
                    second_review["stages"][1]["steward_session_id"], workspace, agent="Claude",
                )
                eventually(lambda: self.awaiting(waves, wave_id, 1))
                self.assertEqual(waves.advance_wave(wave_id)["state"], "done")

    def test_launch_failure_reports_manager_unstarted_outcome(self):
        from wave_orchestrator import WaveOrchestrator

        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = ScriptedSessionManager()
            manager.failures["Broken"] = FileNotFoundError("no executable for Broken")
            with WaveOrchestrator(manager, root) as waves:
                wave_id = waves.create_wave(workspace, [
                    [{"agent": "Broken", "title": "cannot launch"}],
                ], steward_agent="Claude")["wave_id"]
                blocked = eventually(lambda: waves.get_wave(wave_id)["state"] == "awaiting_retry"
                                     and waves.get_wave(wave_id))
                result = blocked["stages"][0]["worker_results"][0]
                self.assertIsNone(result["session_id"])
                self.assertEqual(result["state"], "failed")
                self.assertEqual(result["merge_status"], "not_started")
                self.assertIn("no executable for Broken", result["error"])
                self.assertIsNone(blocked["stages"][0]["steward_session_id"])

    def test_worker_failure_blocks_steward_and_retry_reruns_stage(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        worker = """
import sys
from pathlib import Path
if not Path("retry-once").exists():
    Path("retry-once").touch()
    print("worker failed once", flush=True)
    raise SystemExit(5)
Path("recovered.txt").write_text("recovered")
print("worker recovered")
"""
        steward = "print('reviewed')"
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = SessionManager(root, idle_after=0.2, allow_test_processes=True)
            launch = manager.start_session

            def synthetic(agent, path, prompt, **kwargs):
                script = steward if agent == "Claude" else worker
                return launch(agent, path, prompt, **kwargs, argv=[PYTHON, "-u", "-c", script])

            with patch.object(manager, "start_session", side_effect=synthetic), WaveOrchestrator(manager, root) as waves:
                wave_id = waves.create_wave(workspace, [
                    [{"agent": "Codex", "title": "retryable"}],
                ], steward_agent="Claude")["wave_id"]
                blocked = eventually(lambda: waves.get_wave(wave_id)["state"] == "awaiting_retry"
                                     and waves.get_wave(wave_id))
                stage = blocked["stages"][0]
                self.assertIsNone(stage["steward_session_id"])
                self.assertEqual(stage["worker_results"][0]["state"], "failed")
                original_id = stage["worker_session_ids"][0]
                with self.assertRaisesRegex(RuntimeError, "not awaiting user approval"):
                    waves.advance_wave(wave_id)
                retried = waves.retry_wave(wave_id)
                self.assertEqual(retried["state"], "running")
                self.assertNotEqual(retried["stages"][0]["worker_session_ids"][0], original_id)
                outcome = eventually(lambda: self.awaiting(waves, wave_id, 0))
                self.assertEqual(outcome["stages"][0]["worker_results"][0]["state"], "done")
                self.assertEqual((workspace / "recovered.txt").read_text(), "recovered")
                self.assertEqual(outcome["stages"][0]["steward_result"]["last_summary"], "reviewed")
                with self.assertRaisesRegex(RuntimeError, "not awaiting retry"):
                    waves.retry_wave(wave_id)

    def test_retry_interrupted_stops_live_shared_worker_before_rerun(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        worker = """
import sys, time
from pathlib import Path
print("long worker", flush=True)
Path("started.txt").touch()
time.sleep(30)
"""
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = SessionManager(root, idle_after=20, allow_test_processes=True)
            launch = manager.start_session

            def synthetic(agent, path, prompt, **kwargs):
                return launch(agent, path, prompt, **kwargs, argv=[PYTHON, "-u", "-c", worker])

            retry = None
            with patch.object(manager, "start_session", side_effect=synthetic):
                waves = WaveOrchestrator(manager, root)
                try:
                    wave_id = waves.create_wave(workspace, [
                        [{"agent": "Codex", "title": "shared"}],
                    ], steward_agent="Claude")["wave_id"]
                    started = eventually(lambda: waves.get_wave(wave_id)["stages"][0]["worker_session_ids"]
                                         and (workspace / "started.txt").exists()
                                         and waves.get_wave(wave_id))
                    old_id = started["stages"][0]["worker_session_ids"][0]
                finally:
                    waves.close()
                path = waves.root / f"{wave_id}.json"
                interrupted = json.loads(path.read_text(encoding="utf-8"))
                interrupted["state"] = "interrupted"
                path.write_text(json.dumps(interrupted), encoding="utf-8")

                retry = WaveOrchestrator(manager, root)
                try:
                    def stop_tree(pid):
                        os.kill(pid, signal.SIGTERM)
                    with patch("session_manager.terminate_windows_tree", side_effect=stop_tree):
                        retried = retry.retry_wave(wave_id)
                        self.assertEqual(retried["state"], "running")
                        eventually(lambda: manager.get_session(old_id)["state"] == "interrupted")
                        eventually(lambda: retry.get_wave(wave_id)["stages"][0]["worker_session_ids"][0] != old_id)
                finally:
                    try:
                        retry.cancel_wave(wave_id)
                    except RuntimeError:
                        pass
                    retry.close()
                    manager.shutdown()

    def test_retry_refuses_when_shared_worker_cannot_stop(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        worker = "import time; print('long worker', flush=True); time.sleep(30)"
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = SessionManager(root, idle_after=20, allow_test_processes=True)
            launch = manager.start_session

            def synthetic(agent, path, prompt, **kwargs):
                return launch(agent, path, prompt, **kwargs, argv=[PYTHON, "-u", "-c", worker])

            retry = None
            old_id = None
            try:
                with patch.object(manager, "start_session", side_effect=synthetic):
                    waves = WaveOrchestrator(manager, root)
                    try:
                        wave_id = waves.create_wave(workspace, [
                            [{"agent": "Codex", "title": "shared"}],
                        ], steward_agent="Claude")["wave_id"]
                        started = eventually(lambda: waves.get_wave(wave_id)["stages"][0]["worker_session_ids"]
                                             and waves.get_wave(wave_id))
                        old_id = started["stages"][0]["worker_session_ids"][0]
                    finally:
                        waves.close()
                    path = waves.root / f"{wave_id}.json"
                    interrupted = json.loads(path.read_text(encoding="utf-8"))
                    interrupted["state"] = "interrupted"
                    path.write_text(json.dumps(interrupted), encoding="utf-8")
                    retry = WaveOrchestrator(manager, root)
                    with patch.object(manager, "interrupt_session", side_effect=OSError("still alive")):
                        with self.assertRaisesRegex(RuntimeError, "still running"):
                            retry.retry_wave(wave_id)
                    self.assertEqual(retry.get_wave(wave_id)["state"], "interrupted")
            finally:
                def stop_tree(pid):
                    os.kill(pid, signal.SIGTERM)
                with patch("session_manager.terminate_windows_tree", side_effect=stop_tree):
                    try:
                        if old_id:
                            manager.interrupt_session(old_id)
                    except (OSError, ValueError):
                        pass
                if retry is not None:
                    retry.close()
                manager.shutdown()

    def test_retry_interrupted_stops_live_steward_before_rerun(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        worker = "print('worker done')"
        steward = "import time; print('steward alive', flush=True); time.sleep(30)"
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = SessionManager(root, idle_after=20, allow_test_processes=True)
            launch = manager.start_session

            def synthetic(agent, path, prompt, **kwargs):
                script = steward if agent == "Claude" else worker
                return launch(agent, path, prompt, **kwargs, argv=[PYTHON, "-u", "-c", script])

            retry = None
            wave_id = None
            try:
                with patch.object(manager, "start_session", side_effect=synthetic):
                    waves = WaveOrchestrator(manager, root)
                    try:
                        wave_id = waves.create_wave(workspace, [
                            [{"agent": "Codex", "title": "shared"}],
                        ], steward_agent="Claude")["wave_id"]
                        started = eventually(
                            lambda: waves.get_wave(wave_id)["stages"][0]["steward_session_id"]
                            and manager.get_session(
                                waves.get_wave(wave_id)["stages"][0]["steward_session_id"]
                            )["state"] == "running"
                            and waves.get_wave(wave_id)
                        )
                        steward_id = started["stages"][0]["steward_session_id"]
                    finally:
                        waves.close()
                    path = waves.root / f"{wave_id}.json"
                    interrupted = json.loads(path.read_text(encoding="utf-8"))
                    interrupted["state"] = "interrupted"
                    path.write_text(json.dumps(interrupted), encoding="utf-8")
                    retry = WaveOrchestrator(manager, root)
                    with patch("session_manager.terminate_windows_tree",
                               side_effect=lambda pid: os.kill(pid, signal.SIGTERM)):
                        with patch.object(manager, "interrupt_session", side_effect=OSError("steward stuck")):
                            with self.assertRaisesRegex(RuntimeError, "still running"):
                                retry.retry_wave(wave_id)
                        self.assertEqual(retry.get_wave(wave_id)["state"], "interrupted")
                        self.assertEqual(retry.retry_wave(wave_id)["state"], "running")
                        eventually(lambda: manager.get_session(steward_id)["state"] == "interrupted")
                        eventually(lambda: retry.get_wave(wave_id)["stages"][0]["steward_session_id"]
                                   not in (None, steward_id))
            finally:
                if retry is not None:
                    with patch("session_manager.terminate_windows_tree",
                               side_effect=lambda pid: os.kill(pid, signal.SIGTERM)):
                        try:
                            if wave_id:
                                retry.cancel_wave(wave_id)
                        except RuntimeError:
                            pass
                    retry.close()
                manager.shutdown()

    @unittest.skipUnless(shutil.which("git"), "git is required for an isolated worktree")
    def test_isolated_artifact_paths_reach_steward_and_final_wave_state(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        worker = "from pathlib import Path; Path('isolated.txt').write_text('artifact'); print('isolated done')"
        steward = """
import json, sys
payload = json.loads(sys.stdin.read().split("\\n", 1)[1])
worker = payload["workers"][0]
artifact = worker["artifacts"][0]
print(json.dumps({
    "workspace_dir": worker["workspace_dir"],
    "source_workspace_dir": worker["source_workspace_dir"],
    "worktree_dir": worker["worktree_dir"],
    "merge_status": worker["merge_status"],
    "absolute_path": artifact["absolute_path"],
}))
"""
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            subprocess.run(["git", "-C", str(workspace), "init"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(workspace), "-c", "user.name=Wave Test",
                            "-c", "user.email=wave@example.invalid", "commit", "--allow-empty",
                            "-m", "initial"], check=True, capture_output=True)
            manager = SessionManager(root, idle_after=0.2, allow_test_processes=True)
            launch = manager.start_session

            def synthetic(agent, path, prompt, **kwargs):
                script = steward if agent == "Claude" else worker
                return launch(agent, path, prompt, **kwargs, argv=[PYTHON, "-u", "-c", script])

            with patch.object(manager, "start_session", side_effect=synthetic), WaveOrchestrator(manager, root) as waves:
                wave_id = waves.create_wave(workspace, [
                    [{"agent": "Codex", "title": "isolate", "isolate_worktree": True}],
                ], steward_agent="Claude")["wave_id"]
                outcome = eventually(lambda: self.awaiting(waves, wave_id, 0))
                stage = outcome["stages"][0]
                result = stage["worker_results"][0]
                artifact = result["artifacts"][0]
                worktree = Path(result["workspace_dir"])
                expected = worktree / "isolated.txt"
                self.assertTrue(expected.is_file())
                self.assertFalse((workspace / "isolated.txt").exists())
                self.assertEqual(result["source_workspace_dir"], str(workspace.resolve()))
                self.assertEqual(result["worktree_dir"], str(worktree))
                self.assertEqual(result["merge_status"], "pending_merge")
                self.assertEqual(artifact["absolute_path"], str(expected))
                reviewed = json.loads(stage["steward_result"]["last_summary"])
                self.assertEqual(reviewed["absolute_path"], str(expected))
                self.assertEqual(reviewed["worktree_dir"], str(worktree))
                self.assertEqual(outcome["merge_status"], "pending_merge")
                self.assertEqual(outcome["artifacts"][0]["absolute_path"], str(expected))
                persisted = json.loads((waves.root / f"{wave_id}.json").read_text(encoding="utf-8"))
                self.assertEqual(persisted, outcome)

    @unittest.skipUnless(shutil.which("git"), "git is required for an isolated worktree")
    def test_isolated_worker_without_changes_reports_no_changes(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        worker = "print('nothing changed')"
        steward = "print('reviewed no changes')"
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            subprocess.run(["git", "-C", str(workspace), "init"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(workspace), "-c", "user.name=Wave Test",
                            "-c", "user.email=wave@example.invalid", "commit", "--allow-empty",
                            "-m", "initial"], check=True, capture_output=True)
            manager = SessionManager(root, idle_after=0.2, allow_test_processes=True)
            launch = manager.start_session

            def synthetic(agent, path, prompt, **kwargs):
                script = steward if agent == "Claude" else worker
                return launch(agent, path, prompt, **kwargs, argv=[PYTHON, "-u", "-c", script])

            with patch.object(manager, "start_session", side_effect=synthetic), WaveOrchestrator(manager, root) as waves:
                wave_id = waves.create_wave(workspace, [
                    [{"agent": "Codex", "title": "noop", "isolate_worktree": True}],
                ], steward_agent="Claude")["wave_id"]
                outcome = eventually(lambda: self.awaiting(waves, wave_id, 0))
                result = outcome["stages"][0]["worker_results"][0]
                self.assertEqual(result["artifacts"], [])
                self.assertEqual(result["merge_status"], "no_changes")
                self.assertEqual(outcome["merge_status"], "no_changes")
                self.assertEqual(outcome["artifacts"], [])

    def test_steward_failure_blocks_advance(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        worker = "from pathlib import Path; Path('worker.txt').touch(); print('worker done')"
        steward = "import sys; print('steward failed'); raise SystemExit(3)"
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = SessionManager(root, idle_after=0.2, allow_test_processes=True)
            launch = manager.start_session

            def synthetic(agent, path, prompt, **kwargs):
                script = steward if agent == "Claude" else worker
                return launch(agent, path, prompt, **kwargs, argv=[PYTHON, "-u", "-c", script])

            with patch.object(manager, "start_session", side_effect=synthetic), WaveOrchestrator(manager, root) as waves:
                wave_id = waves.create_wave(workspace, [
                    [{"agent": "Codex", "title": "work"}],
                    [{"agent": "Codex", "title": "next"}],
                ], steward_agent="Claude", auto_continue=True)["wave_id"]
                blocked = eventually(lambda: waves.get_wave(wave_id)["state"] == "awaiting_retry"
                                     and waves.get_wave(wave_id))
                stage = blocked["stages"][0]
                self.assertEqual(stage["worker_results"][0]["state"], "done")
                self.assertEqual(stage["steward_result"]["state"], "failed")
                self.assertEqual(blocked["current_stage"], 0)
                self.assertFalse((workspace / "next.txt").exists())
                with self.assertRaisesRegex(RuntimeError, "not awaiting user approval"):
                    waves.advance_wave(wave_id)
                self.assertEqual(waves.get_wave(wave_id)["state"], "awaiting_retry")

    @staticmethod
    def awaiting(waves, wave_id, current_stage):
        wave = waves.get_wave(wave_id)
        return wave if wave["state"] == "awaiting_user" and wave["current_stage"] == current_stage else None

    def test_concurrent_workers_auto_advance_then_cancel(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        script = """
from pathlib import Path
import sys, time
task = sys.stdin.read().splitlines()[0]
if task in {"left", "right"}:
    Path(task).touch()
    peer = Path("right" if task == "left" else "left")
    while not peer.exists():
        time.sleep(0.02)
    print("parallel " + task)
elif task == "long":
    print("running", flush=True)
    time.sleep(60)
else:
    print("handoff")
"""
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = SessionManager(root, idle_after=20, allow_test_processes=True)
            launch = manager.start_session
            with patch.object(manager, "start_session", side_effect=lambda *a, **kw: launch(
                *a, **kw, argv=[PYTHON, "-u", "-c", script],
            )), WaveOrchestrator(manager, root) as waves:
                wave_id = waves.create_wave(workspace, [
                    [{"agent": "Codex", "title": "left"}, {"agent": "Codex", "title": "right"}],
                    [{"agent": "Codex", "title": "long"}],
                ], steward_agent="Claude", auto_continue=True)["wave_id"]
                wave = eventually(lambda: self.started_stage(waves, wave_id, 1))
                session_id = wave["stages"][1]["worker_session_ids"][0]
                try:
                    self.assertEqual(
                        [result["last_summary"] for result in wave["stages"][0]["worker_results"]],
                        ["parallel left", "parallel right"],
                    )
                    self.assertEqual(wave["stages"][0]["steward_result"]["last_summary"], "handoff")
                finally:
                    # The restricted Windows test token denies taskkill enumeration.
                    with patch("session_manager.terminate_windows_tree",
                               side_effect=lambda pid: os.kill(pid, signal.SIGTERM)):
                        self.assertEqual(waves.cancel_wave(wave_id)["state"], "cancelled")
                eventually(lambda: manager.get_session(session_id)["state"] == "interrupted")
                self.assertIsNone(waves.get_wave(wave_id)["stages"][1]["steward_session_id"])

    @staticmethod
    def started_stage(waves, wave_id, stage):
        wave = waves.get_wave(wave_id)
        return wave if wave["current_stage"] == stage and wave["stages"][stage]["worker_session_ids"] else None


class DispatchTransportTest(unittest.TestCase):
    def setUp(self):
        import server
        from split_patch import patch_server_multiple  # noqa: E402
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        stack = ExitStack()
        self.addCleanup(stack.close)
        root = stack.enter_context(temp_directory())
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.projects = root / "projects.json"
        self.projects.write_text(json.dumps({"projects": [{
            "id": "P1", "name": "Transport", "workspace_dir": str(self.workspace),
            "action_graph": {"nodes": [
                {"id": "N1", "text": "Selected task", "owner": "agent"},
                {"id": "N2", "text": "Unselected task", "owner": "agent"},
            ], "edges": []},
        }]}), encoding="utf-8")
        self.manager = SessionManager(root, allow_test_processes=True)
        self.waves = stack.enter_context(WaveOrchestrator(self.manager, root))
        app = stack.enter_context(server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler))
        app.dispatch_runtime = self.manager, self.waves
        self.port = app.server_port
        self.origin = f"http://127.0.0.1:{self.port}"
        self.headers = {"Content-Type": "application/json", "X-CSRF-Token": server.CSRF_TOKEN}
        stack.enter_context(patch_server_multiple(
            PORT=self.port, TEST_MODE=False, PROJECTS_JSON=self.projects,
            PROJECTS_MD=root / "projects.md", sync_projects_to_drive_async=lambda: None,
        ))
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(app.shutdown)
        launch = self.manager.start_session
        pty_script = """
from pathlib import Path
import os
print("ready", flush=True)
answer = input()
Path("result.txt").write_text(answer)
print(f"answer={answer}; cols={os.get_terminal_size().columns}", flush=True)
"""
        headless_script = "import sys; print(sys.stdin.read().splitlines()[0])"
        stack.enter_context(patch.object(self.manager, "start_session", side_effect=lambda *a, **kw: launch(
            *a, **kw, argv=[PYTHON, "-u", "-c", headless_script if kw["mode"] == "headless" else pty_script],
        )))

    def request(self, path, body=None, headers=None):
        with self.connection() as conn:
            conn.request("GET" if body is None else "POST", path,
                         json.dumps(body) if body is not None and headers is None else None,
                         self.headers if headers is None else headers)
            with conn.getresponse() as response:
                return response.status, json.loads(response.read())

    @contextmanager
    def connection(self):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def websocket(self, path, *, origin=None, status=101):
        with socket.create_connection(("127.0.0.1", self.port), timeout=6) as sock, sock.makefile("rb") as reader:
            request = (
                f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                f"Origin: {origin or self.origin}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                "Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
            )
            sock.sendall(request.encode("ascii"))
            self.assertEqual(int(reader.readline().split()[1]), status)
            while reader.readline() not in (b"\r\n", b""):
                pass
            try:
                yield sock, reader
            finally:
                if status == 101:
                    sock.sendall(masked_frame(8, b"\x03\xe8"))

    @staticmethod
    def ws_event(reader, match):
        while True:
            first, size = reader.read(2)
            if size in (126, 127):
                size = int.from_bytes(reader.read(2 if size == 126 else 8), "big")
            payload = reader.read(size)
            if first == 0x81 and match(event := json.loads(payload)):
                return event

    def test_sessions_rest_and_websocket_replay_input_resize_attach(self):
        self.assertEqual(self.request("/api/sessions", {}, {"Content-Type": "application/json"})[0], 403)
        status, session = self.request("/api/sessions", {"project_id": "P1", "agent": "Codex"})
        self.assertEqual(status, 201)
        sid = session["session_id"]
        path = f"/api/sessions/{sid}"
        self.assertEqual(self.request("/api/sessions")[1]["sessions"][0]["session_id"], sid)
        self.assertEqual(self.request(path)[1]["project_id"], "P1")
        self.assertEqual(self.request(path + "/resize", {"cols": True, "rows": 24})[0], 400)
        self.assertEqual(self.request(path + "/resize", {"cols": 90, "rows": 24})[0], 200)
        self.assertEqual(self.request(path + "/continue", {"prompt": ""})[0], 400)
        self.assertEqual(self.request(path + "/input", {"data": "r"})[1]["bytes_written"], 1)
        eventually(lambda: b"ready" in self.manager.read_log_tail(sid))
        ws = f"/ws/sessions/{sid}?replay=1"
        with self.websocket(ws, origin="https://example.invalid", status=403):
            pass
        with self.websocket(ws) as (sock, reader):
            replay = self.ws_event(reader, lambda e: e["type"] == "pty_output")
            self.assertTrue(replay["replay"])
            self.assertIn(b"ready", base64.b64decode(replay["data"]))
            for obj in ({"type": "resize", "cols": 105, "rows": 25},
                        {"type": "stdin", "data": "est\r" if os.name == "nt" else "est\n"}):
                sock.sendall(masked_frame(1, json.dumps(obj).encode()))
            artifact = self.ws_event(reader, lambda e: e["type"] == "artifacts_found")
            self.assertEqual(artifact["artifacts"][0]["path"], "result.txt")
            self.ws_event(reader, lambda e: e["type"] == "state_change" and e["state"] == "done")
        self.assertIn("answer=rest; cols=105", self.request(path)[1]["last_summary"])
        attach = path + "/artifacts/attach"
        self.assertEqual(self.request(attach, {"paths": ["../projects.json"]})[0], 400)
        status, linked = self.request(attach, {"paths": ["result.txt"]})
        self.assertEqual(status, 200, linked)
        self.assertEqual(linked["added"], [str(self.workspace / "result.txt")])
        self.assertEqual(self.request(attach, {"paths": ["result.txt"]})[1]["added"], [])
        self.assertEqual(json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]["attachments"],
                         linked["added"])
        self.assertEqual(self.request(path + "/cancel", {})[1]["interrupted"], False)

    def test_wave_retry_rest_reruns_failed_stage_once(self):
        worker = """
import sys
from pathlib import Path
if not Path("rest-retry-once").exists():
    Path("rest-retry-once").touch()
    print("worker failed")
    raise SystemExit(4)
Path("rest-recovered.txt").write_text("ok")
print("worker recovered")
"""
        steward = "print('reviewed')"
        launch = type(self.manager).start_session

        def synthetic(agent, path, prompt, **kwargs):
            script = steward if agent == "Claude" else worker
            return launch(self.manager, agent, path, prompt, **kwargs, argv=[PYTHON, "-u", "-c", script])

        with patch.object(self.manager, "start_session", side_effect=synthetic):
            status, wave = self.request("/api/waves", {
                "project_id": "P1", "steward_agent": "Claude",
                "stages": [[{"title": "retryable", "agent": "Codex", "node_ids": ["N1"]}]],
            })
            self.assertEqual(status, 201, wave)
            wave_id = wave["wave_id"]
            path = f"/api/waves/{wave_id}"
            eventually(lambda: self.request(path)[1]["state"] == "awaiting_retry")
            status, retried = self.request(path + "/retry", {})
            self.assertEqual(status, 200, retried)
            self.assertEqual(retried["state"], "running")
            eventually(lambda: self.request(path)[1]["state"] == "awaiting_user")
            self.assertEqual((self.workspace / "rest-recovered.txt").read_text(), "ok")
            self.assertEqual(self.request(path + "/retry", {})[0], 409)
            self.assertEqual(self.request("/api/waves/missing/retry", {})[0], 404)

    def test_wave_rest_global_websocket_and_sse_emit_live_state(self):
        with self.websocket("/ws/events") as (_, reader), self.connection() as stream:
            stream.request("GET", "/api/events/stream")
            with stream.getresponse() as response:
                self.assertEqual(response.status, 200)
                self.assertTrue(response.getheader("Content-Type").startswith("text/event-stream"))
                self.assertEqual(response.readline(), b": connected\n")
                self.assertEqual(self.request("/api/waves", {
                    "project_id": "P1", "steward_agent": "Claude",
                    "stages": [[{"title": "invalid", "agent": "Codex", "node_ids": ["N1", "missing"]}]],
                })[0], 400)
                status, wave = self.request("/api/waves", {
                    "project_id": "P1", "steward_agent": "Claude",
                    "stages": [[{"title": "implement", "agent": "Codex", "node_ids": ["N1"]}]],
                })
                self.assertEqual(status, 201)
                wave_id = wave["wave_id"]
                self.assertEqual(self.ws_event(reader, lambda e: e["type"] == "wave_state_change")["wave_id"], wave_id)
                while (line := response.readline()) != b"event: wave_state_change\n":
                    self.assertTrue(line)
                self.assertEqual(json.loads(response.readline().removeprefix(b"data: "))["wave_id"], wave_id)
                self.ws_event(reader, lambda e: e["type"] == "state_change" and e["state"] == "done")
        path = f"/api/waves/{wave_id}"
        eventually(lambda: self.request(path)[1]["state"] == "awaiting_user")
        prompt = self.request(path)[1]["stages"][0]["tasks"][0]["prompt"]
        self.assertIn("Selected task", prompt)
        self.assertNotIn("Unselected task", prompt)
        self.assertEqual(self.request("/api/waves")[1]["waves"][0]["wave_id"], wave_id)
        self.assertEqual(self.request(path + "/advance", {})[1]["state"], "done")
        self.assertEqual(self.request(path + "/advance", {})[0], 409)
        self.assertEqual(self.request(path + "/cancel", {})[0], 409)
        self.assertEqual(self.request("/api/waves/missing")[0], 404)


if __name__ == "__main__":
    unittest.main()
