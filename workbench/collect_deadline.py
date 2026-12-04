"""Execution budget shared by the stages of an admitted WeChat collection."""

import concurrent.futures
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar, copy_context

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
    budget = end - time.monotonic()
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
    deadline.set(min(end, time.monotonic() + seconds))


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

    threading.Thread(target=invoke, name="wechat-transport", daemon=True).start()
    try:
        return future.result(timeout=remaining(float("inf")))
    except (TimeoutError, concurrent.futures.TimeoutError):
        if not future.done():
            raise CollectionTimeout(TIMEOUT_DETAIL) from None
        raise
    finally:
        checkpoint()
