"""Execution budget shared by the stages of an admitted WeChat collection."""

import concurrent.futures
import math
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar, copy_context

import workbench_runtime

deadline = ContextVar("wechat_collect_deadline", default=None)
TIMEOUT_ERROR_CODE = "wechat_collect_timeout"
TIMEOUT_DETAIL = "微信采集超过 30 分钟执行期限，本轮采集已中止。"


class CollectionTimeout(BaseException):
    """Unwind collection even through best-effort stages that catch Exception."""


def checkpoint():
    remaining(float("inf"))


def remaining(timeout):
    end = deadline.get()
    if end is None:
        return timeout
    budget = end - workbench_runtime.clock().monotonic()
    if budget <= 0:
        raise CollectionTimeout(TIMEOUT_DETAIL)
    return min(timeout, budget)


def limit(seconds):
    """Clamp the remaining budget to `seconds`; never extends it.

    A stage that knows the size of its work may narrow the budget it was
    admitted with, so a small run fails fast instead of sitting on the
    caller's whole allowance. Outside an admitted run there is no budget and
    this is a no-op.
    """
    end = deadline.get()
    if end is None:
        return
    deadline.set(min(end, workbench_runtime.clock().monotonic() + seconds))


def start(seconds):
    """Admit a run with a budget of ``seconds`` on the Runtime clock; return the ContextVar token."""
    return deadline.set(workbench_runtime.clock().monotonic() + seconds)


def wait_bounded(wait_once, timeout=math.inf):
    """Wait for something within ``timeout`` seconds and the run budget, on the Runtime clock.

    ``wait_once(seconds)`` blocks at most that many real seconds and returns True once
    the awaited thing is done. Returns False when ``timeout`` runs out; raises
    CollectionTimeout as soon as the run budget is spent. The run budget is always
    checked against the clock after a wait returns, so a timer that fires a few
    milliseconds early can never be mistaken for a finished wait or a local
    timeout (#28).
    """
    clock = workbench_runtime.clock()
    end = clock.monotonic() + timeout
    while True:
        left = end - clock.monotonic()
        if left <= 0:
            checkpoint()
            return False
        budget = remaining(left)
        if wait_once(clock.slice(budget)):
            return True


@contextmanager
def bounded_lock(lock):
    budget = remaining(-1 if deadline.get() is None else float("inf"))
    if not lock.acquire(timeout=budget):
        raise CollectionTimeout(TIMEOUT_DETAIL)
    try:
        checkpoint()
        yield
    finally:
        lock.release()


def call_transport(operation, timeout):
    """Bound an external I/O wait. The worker must never persist local state."""
    if deadline.get() is None:
        return operation(timeout)
    checkpoint()
    future = Future()
    context = copy_context()

    def invoke():
        try:
            future.set_result(context.run(lambda: operation(remaining(timeout))))
        except BaseException as exc:
            future.set_exception(exc)

    workbench_runtime.spawn("wechat-transport", invoke)
    try:
        wait_bounded(lambda seconds: bool(concurrent.futures.wait([future], timeout=seconds).done))
        return future.result()
    finally:
        checkpoint()
