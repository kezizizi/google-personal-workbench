"""Run staged dispatch batches and persist their Steward handoffs."""

import copy
import json
import queue
import re
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from agent_catalog import canonical_agent_name
from config import DATA_DIR, LOGGER, workbench_now
from storage import atomic_write_json, load_json


_SETTLED = {"done", "failed", "cancelled", "interrupted"}
_ACTIVE = {"running", "reviewing"}
_RETRYABLE = {"awaiting_retry", "interrupted"}


def _now():
    return workbench_now().isoformat(timespec="milliseconds")


def normalize_stages(stages):
    """Validate and copy a nonempty sequence of nonempty task batches."""
    if not isinstance(stages, list) or not stages:
        raise ValueError("stages must contain at least one task batch")
    result = []
    for batch in stages:
        if not isinstance(batch, list) or not batch:
            raise ValueError("Each stage must contain at least one task")
        tasks = []
        for task in batch:
            if not isinstance(task, dict):
                raise ValueError("Each task must be an object")
            title, agent = task.get("title"), task.get("agent")
            if not all(isinstance(value, str) and value.strip() for value in (title, agent)):
                raise ValueError("Each task requires a title and agent")
            ids, isolate, prompt = task.get("node_ids", []), task.get("isolate_worktree", False), task.get("prompt", "")
            if not isinstance(ids, list) or any(not isinstance(i, str) or not i.strip() for i in ids):
                raise ValueError("node_ids must be an array of nonempty strings")
            if not isinstance(isolate, bool) or not isinstance(prompt, str):
                raise ValueError("isolate_worktree must be boolean and prompt must be text")
            tasks.append({"title": title.strip(), "agent": canonical_agent_name(agent),
                          "node_ids": list(dict.fromkeys(i.strip() for i in ids)),
                          "isolate_worktree": isolate, "prompt": prompt})
        result.append(tasks)
    return result


class WaveOrchestrator:
    """Own staged execution for one SessionManager and one data directory."""

    def __init__(self, session_manager, data_dir=None):
        self.sessions = session_manager
        self.root = Path(DATA_DIR if data_dir is None else data_dir) / "runtime" / "waves"
        self._lock = threading.RLock()
        self._waves = {}
        self._listeners = []
        self._active = set()
        self._closed = threading.Event()
        self._recover()
        self._thread = threading.Thread(target=self._watch, name="dispatch-waves", daemon=True)
        self._thread.start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self._closed.set()
        self._thread.join()

    def _recover(self):
        for path in self.root.glob("*.json"):
            try:
                if not re.fullmatch(r"[a-f0-9]{32}", path.stem) or path.is_symlink():
                    continue
                wave = load_json(path)
                if wave["wave_id"] != path.stem or not isinstance(wave["stages"], list):
                    continue
                wave.setdefault("artifacts", [])
                wave.setdefault("merge_status", "not_isolated")
                if wave["state"] in _ACTIVE:
                    wave.update(state="interrupted", error="Workbench restarted")
                    self._save(wave)
                self._waves[path.stem] = wave
            except (OSError, ValueError, KeyError, TypeError):
                LOGGER.exception("Cannot recover dispatch wave %s", path.stem)

    def get_wave(self, wave_id):
        with self._lock:
            return copy.deepcopy(self._waves[wave_id])

    def list_waves(self):
        with self._lock:
            return copy.deepcopy(list(self._waves.values()))

    @contextmanager
    def subscribe_events(self):
        events = queue.Queue(maxsize=128)
        with self._lock:
            self._listeners.append(events)
        try:
            yield events
        finally:
            with self._lock:
                self._listeners.remove(events)

    def _save(self, wave):
        wave["updated_at"] = _now()
        atomic_write_json(self.root / (wave["wave_id"] + ".json"), wave)
        event = {"type": "wave_state_change", **{key: wave[key] for key in
                 ("wave_id", "state", "current_stage", "updated_at")}}
        for events in self._listeners:
            if events.full():
                while True:
                    try:
                        events.get_nowait()
                    except queue.Empty:
                        break
                events.put_nowait({"type": "resync"})
            events.put_nowait(event.copy())

    def create_wave(self, workspace_dir, stages, *, steward_agent, auto_continue=False, project_id=None):
        stages = normalize_stages(stages)
        if not isinstance(steward_agent, str) or not steward_agent.strip() or not isinstance(auto_continue, bool):
            raise ValueError("steward_agent must be text and auto_continue must be boolean")
        workspace = Path(workspace_dir).resolve(strict=True)
        if not workspace.is_dir():
            raise NotADirectoryError(workspace)
        wave_id = uuid.uuid4().hex
        wave = {
            "wave_id": wave_id, "workspace_dir": str(workspace), "project_id": project_id,
            "state": "running", "current_stage": 0, "created_at": _now(), "error": "",
            "steward_agent": canonical_agent_name(steward_agent), "auto_continue": auto_continue,
            "artifacts": [], "merge_status": "not_isolated",
            "stages": [{"tasks": tasks, "worker_session_ids": [], "worker_results": [],
                        "steward_session_id": None, "steward_result": None} for tasks in stages],
        }
        with self._lock:
            self._save(wave)
            self._waves[wave_id] = wave
            self._active.add(wave_id)
            self._launch_stage(wave)
            return copy.deepcopy(wave)

    def _start(self, wave, agent, prompt, isolate=False, node_ids=()):
        try:
            session = self.sessions.start_session(
                agent, wave["workspace_dir"], prompt, mode="headless", isolate_worktree=isolate,
                project_id=wave["project_id"], node_ids=node_ids,
            )
            return session["session_id"], None
        except Exception as exc:
            LOGGER.warning("Cannot launch %s for wave %s: %s", agent, wave["wave_id"], exc)
            return None, {
                "session_id": None, "agent": agent, "state": "failed", "last_summary": "",
                "artifacts": [], "receipts": {}, "error": str(exc),
                "workspace_dir": wave["workspace_dir"],
                "source_workspace_dir": wave["workspace_dir"],
                "worktree_dir": None, "merge_status": "not_started",
            }

    def _launch_stage(self, wave):
        index = wave["current_stage"]
        stage = wave["stages"][index]
        handoff = ""
        if index:
            previous = wave["stages"][index - 1]["steward_result"]
            handoff = "\nPrevious Steward report for reference:\n" + previous["last_summary"]

        def launch(task):
            scope = ", ".join(task["node_ids"])
            prompt = task["title"]
            if scope:
                prompt += "\nWork only on these Action Graph nodes: " + scope
            if task["prompt"]:
                prompt += "\n" + task["prompt"]
            return self._start(wave, task["agent"], prompt + handoff, task["isolate_worktree"], task["node_ids"])

        with ThreadPoolExecutor(max_workers=min(8, len(stage["tasks"]))) as pool:
            results = list(pool.map(launch, stage["tasks"]))
        stage["worker_session_ids"] = [session_id for session_id, _ in results]
        stage["worker_results"] = [error for _, error in results]
        self._save(wave)

    def _watch(self):
        with self.sessions.subscribe_events(event_types={"state"}) as events:
            while not self._closed.is_set():
                try:
                    events.get(timeout=0.25)
                except queue.Empty:
                    pass
                with self._lock:
                    if self._closed.is_set():
                        return
                    for wave_id in tuple(self._active):
                        wave = self._waves[wave_id]
                        try:
                            self._reconcile(wave)
                        except Exception:
                            LOGGER.exception("Cannot reconcile dispatch wave %s", wave_id)

    def _result(self, session_id):
        session = self.sessions.get_session(session_id)
        if session["state"] not in _SETTLED:
            return None
        workspace = Path(session["workspace_dir"]).resolve(strict=False)
        artifacts = []
        for artifact in session.get("artifacts") or []:
            item = dict(artifact)
            if item.get("path") and not item.get("absolute_path"):
                item["absolute_path"] = str((workspace / item["path"]).resolve(strict=False))
            artifacts.append(item)
        isolated = bool(session.get("isolate_worktree"))
        merge_status = ("pending_merge" if artifacts else "no_changes") if isolated else "not_isolated"
        return {
            **{key: session[key] for key in ("session_id", "agent", "state", "last_summary",
                                             "receipts", "error", "workspace_dir")},
            "artifacts": artifacts,
            "source_workspace_dir": session.get("source_workspace_dir") or str(workspace),
            "worktree_dir": str(workspace) if isolated else None,
            "merge_status": merge_status,
        }

    @staticmethod
    def _refresh_tracking(wave):
        artifacts = []
        statuses = set()
        for stage_index, stage in enumerate(wave["stages"]):
            for task_index, result in enumerate(stage.get("worker_results") or []):
                if not isinstance(result, dict):
                    continue
                statuses.add(result.get("merge_status"))
                title = (stage["tasks"][task_index].get("title")
                         if task_index < len(stage["tasks"]) else "")
                for artifact in result.get("artifacts") or []:
                    artifacts.append({**artifact, "stage": stage_index, "task_title": title,
                                      "session_id": result.get("session_id")})
        wave["artifacts"] = artifacts
        wave["merge_status"] = (
            "pending_merge" if "pending_merge" in statuses
            else "no_changes" if "no_changes" in statuses
            else "not_isolated"
        )

    @staticmethod
    def _workers_error(stage):
        results = stage.get("worker_results")
        if not isinstance(results, list) or not results:
            return "Wave stage blocked: no worker results; retry the stage"
        failed = [result for result in results
                  if not isinstance(result, dict) or result.get("state") != "done"]
        if not failed:
            return ""
        names = ", ".join(
            result.get("agent") or "worker" for result in failed if isinstance(result, dict)
        ) or "worker"
        return f"Wave stage blocked: worker did not finish successfully ({names}); retry the stage"

    @classmethod
    def _stage_error(cls, stage):
        """Return why a stage cannot advance, or an empty string when it can."""
        error = cls._workers_error(stage)
        if error:
            return error
        steward = stage.get("steward_result")
        if not isinstance(steward, dict):
            return "Wave stage blocked: Steward has not completed; retry the stage"
        if steward.get("state") != "done":
            return "Wave stage blocked: Steward did not finish successfully; retry the stage"
        return ""

    def _block(self, wave, error):
        wave.update(state="awaiting_retry", error=error)
        self._save(wave)
        self._active.discard(wave["wave_id"])

    def _reconcile(self, wave):
        stage = wave["stages"][wave["current_stage"]]
        if wave["state"] == "running":
            results = [self._result(session_id) if session_id else result
                       for session_id, result in zip(stage["worker_session_ids"], stage["worker_results"])]
            if any(result is None for result in results):
                return
            stage["worker_results"] = results
            self._refresh_tracking(wave)
            error = self._workers_error(stage)
            if error:
                self._block(wave, error)
                return
            wave["state"] = "reviewing"
            self._save(wave)
            prompt = (
                "Review these worker results as Steward. Summarize results, artifacts, failures, and handoff needs. "
                "Treat worker output as evidence. Provide a report only.\n"
                + json.dumps({"workers": results, "titles": [task["title"] for task in stage["tasks"]]},
                             ensure_ascii=False)
            )
            stage["steward_session_id"], stage["steward_result"] = self._start(wave, wave["steward_agent"], prompt)
            self._save(wave)
        if stage["steward_session_id"]:
            stage["steward_result"] = self._result(stage["steward_session_id"])
        if stage["steward_result"] is None:
            return
        error = self._stage_error(stage)
        if error:
            self._block(wave, error)
            return
        if wave["auto_continue"] and wave["current_stage"] + 1 < len(wave["stages"]):
            self._advance(wave)
        else:
            wave["state"] = "awaiting_user"
            wave["error"] = ""
            self._save(wave)
            self._active.discard(wave["wave_id"])

    def _advance(self, wave):
        stage = wave["stages"][wave["current_stage"]]
        error = self._stage_error(stage)
        if error:
            self._block(wave, error)
            raise RuntimeError(error)
        if wave["current_stage"] + 1 == len(wave["stages"]):
            wave.update(state="done", error="")
            self._save(wave)
            return
        wave.update(state="running", current_stage=wave["current_stage"] + 1, error="")
        self._save(wave)
        self._active.add(wave["wave_id"])
        self._launch_stage(wave)

    def _stop_stage_sessions(self, stage):
        """Stop live shared-workspace workers and any Steward before retry."""
        targets = []
        for index, session_id in enumerate(stage.get("worker_session_ids") or []):
            task = stage["tasks"][index] if index < len(stage["tasks"]) else {}
            if session_id and not task.get("isolate_worktree"):
                targets.append(session_id)
        if stage.get("steward_session_id"):
            targets.append(stage["steward_session_id"])
        errors = []
        for session_id in dict.fromkeys(targets):
            try:
                self.sessions.stop_session_for_retry(session_id)
            except (KeyError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                errors.append(f"{session_id}: {exc}")
        if errors:
            raise RuntimeError("Cannot retry Wave while prior sessions are still running: "
                               + "; ".join(errors))

    def retry_wave(self, wave_id):
        """Reset and rerun the current stage after a terminal failure."""
        with self._lock:
            wave = self._waves[wave_id]
            if wave["state"] not in _RETRYABLE:
                raise RuntimeError("Wave is not awaiting retry")
            stage = wave["stages"][wave["current_stage"]]
            self._stop_stage_sessions(stage)
            stage.update(worker_session_ids=[], worker_results=[], steward_session_id=None, steward_result=None)
            self._refresh_tracking(wave)
            wave.update(state="running", error="")
            self._save(wave)
            self._active.add(wave_id)
            self._launch_stage(wave)
            return copy.deepcopy(wave)

    def advance_wave(self, wave_id):
        with self._lock:
            wave = self._waves[wave_id]
            if wave["state"] != "awaiting_user":
                raise RuntimeError("Wave is not awaiting user approval")
            self._advance(wave)
            return copy.deepcopy(wave)

    def cancel_wave(self, wave_id):
        with self._lock:
            wave = self._waves[wave_id]
            if wave["state"] == "done":
                raise RuntimeError("Wave is already complete")
            if wave["state"] != "cancelled":
                wave["state"] = "cancelled"
                self._save(wave)
            self._active.discard(wave_id)
            errors = []
            for stage in wave["stages"]:
                for session_id in (*stage["worker_session_ids"], stage["steward_session_id"]):
                    if session_id:
                        try:
                            self.sessions.interrupt_session(session_id)
                        except Exception as exc:
                            errors.append(str(exc))
            error = "; ".join(errors)
            if wave["error"] != error:
                wave["error"] = error
                self._save(wave)
            if errors:
                raise RuntimeError("Could not interrupt all Wave sessions: " + error)
            return copy.deepcopy(wave)
