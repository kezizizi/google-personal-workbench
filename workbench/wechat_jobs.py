"""Short HTTP admission and progress snapshots for manual WeChat operations."""

import logging
import threading
import uuid

import workbench_runtime
from collect_deadline import CollectionTimeout

_lock = threading.Lock()
_jobs = {}
_RESULT_SECONDS = 3600
_MAX_RESULTS = 20
_cancels = {}


def _snapshot(row):
    return {**row, "elapsed_seconds": int((row["finished_at"] or workbench_runtime.clock().time()) - row["started_at"])}


def status(job_id):
    with _lock:
        row = _jobs.get(job_id)
        if row and (not row["finished_at"] or workbench_runtime.clock().time() - row["finished_at"] < _RESULT_SECONDS):
            return _snapshot(row)
    return None


def progress(job_id, stage, batch, batches):
    """Record the analysis stage ("preparing", "sending", "thinking", "writing", "reviewing") and batch n of N."""
    with _lock:
        row = _jobs.get(job_id)
        if row is None:
            return
        row["stage"] = stage
        row["progress"] = {"completed": max(batch - 1, 0), "total": batches, "failed": 0, "unit": "batches"}
        row["last_progress_at"] = workbench_runtime.clock().time()


def cancel_event(job_id):
    with _lock:
        return _cancels.get(job_id)


def cancel(job_id):
    """Ask a running job to stop; returns its snapshot, or None when there is no such running job."""
    with _lock:
        row, event = _jobs.get(job_id), _cancels.get(job_id)
        if row is None or event is None or row["state"] != "running":
            return None
        event.set()
        return _snapshot(row)


def start(kind, operation, *, archive=None):
    with _lock:
        for row in list(_jobs.values()):
            if row["finished_at"] and workbench_runtime.clock().time() - row["finished_at"] >= _RESULT_SECONDS:
                del _jobs[row["job_id"]]
            elif row["kind"] == kind and row["state"] == "running":
                if kind == "analysis" and row["archive"] == archive:
                    return 202, _snapshot(row)
                return 409, {"error": ("已有微信采集正在运行。" if kind == "collect"
                                       else "已有另一份微信归档正在分析，请等待分析完成。")}
        finished = [row for row in _jobs.values() if row["finished_at"]]
        while len(finished) >= _MAX_RESULTS:
            del _jobs[finished.pop(0)["job_id"]]
        job_id = uuid.uuid4().hex
        row = {"job_id": job_id, "kind": kind, "archive": archive, "state": "running",
               "started_at": workbench_runtime.clock().time(), "finished_at": None}
        _jobs[job_id] = row
        _cancels[job_id] = threading.Event()

    def run():
        try:
            code, result = operation(job_id)
        except CollectionTimeout:
            code, result = 504, {"ok": False, "error": "操作超出时间上限，已停止。"}
        except Exception as exc:
            logging.getLogger(__name__).warning("WeChat %s worker failed: %s", kind, type(exc).__name__)
            code, result = 500, {"ok": False, "error": "操作中断，请稍后重试。"}
        with _lock:
            _cancels.pop(job_id, None)
            row.update(state="finished", finished_at=workbench_runtime.clock().time(), status=code, result=result)

    try:
        workbench_runtime.spawn(f"wechat-{kind}", run)
    except RuntimeError:
        with _lock:
            del _jobs[job_id]
            _cancels.pop(job_id, None)
        return 503, {"ok": False, "error": "无法启动微信任务，请稍后重试。"}
    with _lock:
        return 202, _snapshot(row)
