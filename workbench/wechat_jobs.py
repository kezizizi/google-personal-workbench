"""Short HTTP admission and progress snapshots for manual WeChat operations."""

import logging
import threading
import uuid

from collect_deadline import CollectionTimeout, deadline
import workbench_runtime

_lock = threading.Lock()
_jobs = {}
_RESULT_SECONDS = 3600
_MAX_RESULTS = 20
# 分析的真实预算是按分片数算的（llm_service.analysis_budget_seconds），这里只放一个
# 硬上限兜住「连分片都还没切出来就卡住」的情况。原来所有归档共用 900 秒，
# 大归档在模型变慢时必然撞线，而撞线会把已经分析好的分片一起丢掉。
ANALYSIS_DEADLINE_CEILING = 3600


def _snapshot(row):
    return {**row, "elapsed_seconds": int((row["finished_at"] or workbench_runtime.clock().time()) - row["started_at"])}


def status(job_id):
    with _lock:
        row = _jobs.get(job_id)
        if row and (not row["finished_at"] or workbench_runtime.clock().time() - row["finished_at"] < _RESULT_SECONDS):
            return _snapshot(row)
    return None


def progress(job_id, completed, total, failed):
    with _lock:
        _jobs[job_id]["progress"] = {"completed": completed, "total": total, "failed": failed}
        _jobs[job_id]["last_progress_at"] = workbench_runtime.clock().time()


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

    def run():
        token = deadline.set(workbench_runtime.clock().monotonic() + ANALYSIS_DEADLINE_CEILING) if kind == "analysis" else None
        try:
            code, result = operation(job_id)
        except CollectionTimeout:
            code, result = 504, {"ok": False, "error": "分析超出时间上限，已停止本轮分析。"}
        except Exception as exc:
            logging.getLogger(__name__).warning("WeChat %s worker failed: %s", kind, type(exc).__name__)
            code, result = 500, {"ok": False, "error": "操作中断，请稍后重试。"}
        finally:
            if token is not None:
                deadline.reset(token)
        with _lock:
            row.update(state="finished", finished_at=workbench_runtime.clock().time(), status=code, result=result)

    try:
        workbench_runtime.spawn(f"wechat-{kind}", run)
    except RuntimeError:
        with _lock:
            del _jobs[job_id]
        return 503, {"ok": False, "error": "无法启动微信任务，请稍后重试。"}
    with _lock:
        return 202, _snapshot(row)
