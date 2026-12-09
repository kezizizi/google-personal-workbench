"""The Workbench Runtime: one clock, one background scheduler and one event bus.

ADR-0020: module-level mutable state and ad-hoc background threads move into a
Runtime created at startup. Modules ask for the clock with ``clock()`` and start
background work with ``spawn()`` / ``every()``; the server installs its Runtime
in ``main()`` and stops it on shutdown, which joins every background thread.
Tests install a Runtime with a ``FakeClock`` and, where useful, a
``ManualScheduler`` that runs spawned work only when the test asks for it.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from typing import Any, Callable, Dict, List, Optional

LOGGER = logging.getLogger("workbench.runtime")


# ---------------------------------------------------------------- clocks
class SystemClock:
    """Wall and monotonic time from the operating system."""

    MAX_SLICE = 5.0

    def time(self) -> float:
        return time.time()

    def monotonic(self) -> float:
        return time.monotonic()

    def now(self, tz: Optional[dt.tzinfo] = None) -> dt.datetime:
        return dt.datetime.now(tz)

    def today(self) -> dt.date:
        return self.now().date()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)

    def wait(self, event: threading.Event, timeout: Optional[float]) -> bool:
        """Wait for ``event`` at most ``timeout`` clock seconds; return whether it was set."""
        return event.wait(timeout)

    def slice(self, seconds: float) -> float:
        """Real seconds a poll loop may block before it must look at this clock again.

        Capped so an unbounded budget never reaches an OS wait as ``inf``.
        """
        return min(max(0.0, seconds), self.MAX_SLICE)


class FakeClock:
    """A clock that only moves when a test advances it.

    ``sleep`` is a delay the caller chose for itself (a retry backoff): it
    advances the clock and returns at once. ``wait`` is a timer driven by
    someone else: it blocks until the event is set or a test advances the clock
    past the timeout.
    """

    def __init__(self, start: Optional[dt.datetime] = None, *, monotonic: float = 1000.0):
        start = start or dt.datetime(2030, 1, 7, 9, 0, tzinfo=dt.timezone.utc)
        if start.tzinfo is None:
            start = start.astimezone()
        self._epoch = start.timestamp()
        self._monotonic = monotonic
        self._changed = threading.Condition()
        self._waiters = 0

    @property
    def waiters(self) -> int:
        """Threads blocked in ``wait``; a test advances the clock once its loop is among them."""
        with self._changed:
            return self._waiters

    def time(self) -> float:
        with self._changed:
            return self._epoch

    def monotonic(self) -> float:
        with self._changed:
            return self._monotonic

    def now(self, tz: Optional[dt.tzinfo] = None) -> dt.datetime:
        stamp = self.time()
        if tz is None:
            return dt.datetime.fromtimestamp(stamp)
        return dt.datetime.fromtimestamp(stamp, tz)

    def today(self) -> dt.date:
        return self.now().date()

    def advance(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("A clock cannot move backwards")
        with self._changed:
            self._epoch += seconds
            self._monotonic += seconds
            self._changed.notify_all()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self.advance(seconds)

    def wait(self, event: threading.Event, timeout: Optional[float]) -> bool:
        with self._changed:
            end = None if timeout is None else self._monotonic + timeout
            self._waiters += 1
            try:
                while not event.is_set():
                    if end is not None and self._monotonic >= end:
                        return False
                    # Event.set() does not notify this condition, so look again shortly.
                    self._changed.wait(0.01)
            finally:
                self._waiters -= 1
        return True

    def slice(self, seconds: float) -> float:
        return 0.01


# ---------------------------------------------------------------- scheduler
class SchedulerStopped(RuntimeError):
    """The Runtime is shutting down and accepts no new background work."""


class Scheduler:
    """Starts, tracks and stops every background thread of the Workbench."""

    def __init__(self, clock):
        self.clock = clock
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._threads: set[threading.Thread] = set()

    @property
    def stopping(self) -> bool:
        return self._stopping.is_set()

    def spawn(self, name: str, target: Callable[..., Any], *args: Any, **kwargs: Any) -> threading.Thread:
        """Run ``target`` on a tracked daemon thread; raise SchedulerStopped after stop()."""

        def run():
            try:
                target(*args, **kwargs)
            except Exception:  # noqa: BLE001 - one failed task must not go unnoticed or kill others
                LOGGER.exception("Background task %s failed", name)
            finally:
                with self._lock:
                    self._threads.discard(thread)

        thread = threading.Thread(target=run, name=name, daemon=True)
        with self._lock:
            if self._stopping.is_set():
                raise SchedulerStopped(f"Runtime stopped; refused background task {name}")
            self._threads.add(thread)
        try:
            thread.start()
        except BaseException:
            with self._lock:
                self._threads.discard(thread)
            raise
        return thread

    def every(self, name: str, interval: float, task: Callable[[], Any], *, initial_delay: float = 0.0):
        """Run ``task`` now (or after ``initial_delay``) and then every ``interval`` seconds until stop()."""

        def loop():
            if initial_delay and self.wait(initial_delay):
                return
            while not self.stopping:
                try:
                    task()
                except Exception:  # noqa: BLE001 - a periodic job keeps its schedule after a failure
                    LOGGER.exception("Periodic task %s failed", name)
                if self.wait(interval):
                    return

        return self.spawn(name, loop)

    def wait(self, seconds: float) -> bool:
        """Sleep ``seconds`` on the Runtime clock; return True as soon as the Runtime is stopping."""
        return self.clock.wait(self._stopping, seconds)

    def active(self) -> List[str]:
        with self._lock:
            return sorted(thread.name for thread in self._threads if thread.is_alive())

    def stop(self, timeout: float = 5.0) -> List[str]:
        """Refuse new work, wake every loop and join the threads; return names still running."""
        with self._lock:
            self._stopping.set()
            threads = list(self._threads)
        end = time.monotonic() + timeout
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join(max(0.0, end - time.monotonic()))
        left = [thread.name for thread in threads if thread.is_alive()]
        if left:
            LOGGER.warning("Background tasks still running at shutdown: %s", ", ".join(sorted(left)))
        return left


class ManualScheduler(Scheduler):
    """Test scheduler: spawned work waits in a queue until ``run_pending()``.

    Nothing runs on another thread, so a test sees every state change in order
    and nothing is left writing to its temporary directory after the test.
    """

    def __init__(self, clock):
        super().__init__(clock)
        self._queue: List[tuple] = []

    def spawn(self, name, target, *args, **kwargs):
        with self._lock:
            if self._stopping.is_set():
                raise SchedulerStopped(f"Runtime stopped; refused background task {name}")
            self._queue.append((name, target, args, kwargs))
        return None

    def every(self, name, interval, task, *, initial_delay=0.0):
        return self.spawn(name, task)

    def pending(self) -> List[str]:
        with self._lock:
            return [item[0] for item in self._queue]

    def run_pending(self, limit: int = 1000) -> int:
        """Run queued work, including work it queues, in this thread; return how many tasks ran."""
        ran = 0
        while ran < limit:
            with self._lock:
                if not self._queue:
                    return ran
                name, target, args, kwargs = self._queue.pop(0)
            target(*args, **kwargs)
            ran += 1
        raise RuntimeError("Background work kept queueing more work")

    def stop(self, timeout: float = 5.0) -> List[str]:
        with self._lock:
            self._stopping.set()
            left = [item[0] for item in self._queue]
            self._queue.clear()
        return left


# ---------------------------------------------------------------- events
class EventBus:
    """In-process publish/subscribe for change notifications."""

    def __init__(self):
        self._lock = threading.Lock()
        self._subscribers: Dict[str, List[Callable[[Any], None]]] = defaultdict(list)

    def subscribe(self, topic: str, callback: Callable[[Any], None]) -> Callable[[], None]:
        with self._lock:
            self._subscribers[topic].append(callback)

        def unsubscribe():
            with self._lock:
                if callback in self._subscribers.get(topic, []):
                    self._subscribers[topic].remove(callback)

        return unsubscribe

    def publish(self, topic: str, payload: Any = None) -> int:
        with self._lock:
            callbacks = list(self._subscribers.get(topic, ()))
        for callback in callbacks:
            try:
                callback(payload)
            except Exception:  # noqa: BLE001 - one subscriber must not break the publisher
                LOGGER.exception("Event subscriber for %s failed", topic)
        return len(callbacks)


# ---------------------------------------------------------------- runtime
class Runtime:
    def __init__(self, clock=None, scheduler=None, events=None, *, manual: bool = False):
        self.clock = clock or SystemClock()
        self.scheduler = scheduler or (ManualScheduler(self.clock) if manual else Scheduler(self.clock))
        self.events = events or EventBus()

    @property
    def stopping(self) -> bool:
        return self.scheduler.stopping

    def stop(self, timeout: float = 5.0) -> List[str]:
        return self.scheduler.stop(timeout)


_current = Runtime()
_current_lock = threading.Lock()


def current() -> Runtime:
    return _current


def install(runtime: Runtime) -> Runtime:
    """Make ``runtime`` the process Runtime and return the one it replaced."""
    global _current
    with _current_lock:
        previous, _current = _current, runtime
    return previous


@contextmanager
def using(runtime: Runtime):
    """Install ``runtime`` for a test; stop it and restore the previous one afterwards."""
    previous = install(runtime)
    try:
        yield runtime
    finally:
        runtime.stop()
        install(previous)


def clock():
    return _current.clock


def spawn(name: str, target: Callable[..., Any], *args: Any, **kwargs: Any):
    return _current.scheduler.spawn(name, target, *args, **kwargs)


def every(name: str, interval: float, task: Callable[[], Any], *, initial_delay: float = 0.0):
    return _current.scheduler.every(name, interval, task, initial_delay=initial_delay)


def wait(seconds: float) -> bool:
    """Sleep on the Runtime clock; return True as soon as the Runtime is stopping (end your loop)."""
    return _current.scheduler.wait(seconds)
