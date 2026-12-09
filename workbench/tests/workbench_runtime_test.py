"""The Workbench Runtime: fake clock, scheduler shutdown, bounded waits and the thread inventory (ADR-0020)."""

import re
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))

import collect_deadline  # noqa: E402
import workbench_runtime  # noqa: E402
from workbench_runtime import (  # noqa: E402
    EventBus, FakeClock, ManualScheduler, Runtime, Scheduler, SchedulerStopped, SystemClock,
)


def wait_until(condition, seconds=5.0):
    """Wait for an observable condition (not for a duration); fail instead of hanging."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


class FakeClockTest(unittest.TestCase):
    def test_time_moves_only_when_advanced(self):
        clock = FakeClock()
        first, mono = clock.time(), clock.monotonic()
        time.sleep(0.02)
        self.assertEqual((first, mono), (clock.time(), clock.monotonic()))
        clock.advance(90)
        self.assertEqual((first + 90, mono + 90), (clock.time(), clock.monotonic()))
        self.assertEqual(clock.now().timestamp(), clock.time())
        with self.assertRaises(ValueError):
            clock.advance(-1)

    def test_sleep_advances_the_clock_without_waiting(self):
        clock = FakeClock()
        before, started = clock.monotonic(), time.monotonic()
        clock.sleep(3600)
        self.assertEqual(before + 3600, clock.monotonic())
        self.assertLess(time.monotonic() - started, 1)

    def test_wait_ends_when_the_event_is_set_or_the_clock_passes_the_timeout(self):
        clock = FakeClock()
        event = threading.Event()
        results = []
        waiter = threading.Thread(target=lambda: results.append(clock.wait(event, 60)))
        waiter.start()
        self.assertTrue(wait_until(waiter.is_alive))
        clock.advance(59)
        waiter.join(0.1)
        self.assertTrue(waiter.is_alive(), "Timeout not reached yet")
        clock.advance(2)
        waiter.join(5)
        self.assertEqual([False], results)
        event.set()
        self.assertTrue(clock.wait(event, 60))

    def test_system_clock_slice_never_hands_infinity_to_the_os(self):
        self.assertEqual(SystemClock.MAX_SLICE, SystemClock().slice(float("inf")))
        self.assertEqual(0.0, SystemClock().slice(-3))


class SchedulerTest(unittest.TestCase):
    def test_stop_joins_every_thread_and_refuses_new_work(self):
        scheduler = Scheduler(SystemClock())
        release = threading.Event()
        started = threading.Event()
        scheduler.spawn("worker", lambda: (started.set(), release.wait(5)))
        self.assertTrue(started.wait(5))
        self.assertEqual(["worker"], scheduler.active())
        release.set()
        self.assertEqual([], scheduler.stop())
        self.assertEqual([], scheduler.active())
        with self.assertRaises(SchedulerStopped):
            scheduler.spawn("late", lambda: None)

    def test_a_failing_task_is_logged_and_does_not_stop_the_others(self):
        scheduler = Scheduler(SystemClock())
        ran = threading.Event()
        with self.assertLogs("workbench.runtime", "ERROR"):
            scheduler.spawn("broken", lambda: 1 / 0).join(5)
        scheduler.spawn("fine", ran.set).join(5)
        self.assertTrue(ran.is_set())
        self.assertEqual([], scheduler.stop())

    def test_periodic_task_runs_on_the_runtime_clock_and_stop_ends_it_promptly(self):
        clock = FakeClock()
        scheduler = Scheduler(clock)
        ticks = []
        scheduler.every("ticker", 120, lambda: ticks.append(clock.monotonic()))
        self.assertTrue(wait_until(lambda: len(ticks) == 1 and clock.waiters == 1))
        time.sleep(0.05)
        self.assertEqual(1, len(ticks), "The interval has not elapsed on the fake clock")
        clock.advance(120)
        self.assertTrue(wait_until(lambda: len(ticks) == 2))
        started = time.monotonic()
        self.assertEqual([], scheduler.stop())
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual([], scheduler.active())

    def test_periodic_task_survives_an_exception(self):
        clock = FakeClock()
        scheduler = Scheduler(clock)
        calls = []

        def task():
            calls.append(1)
            if len(calls) == 1:
                raise OSError("synthetic")

        with self.assertLogs("workbench.runtime", "ERROR"):
            scheduler.every("flaky", 10, task)
            self.assertTrue(wait_until(lambda: len(calls) == 1 and clock.waiters == 1))
            clock.advance(10)
            self.assertTrue(wait_until(lambda: len(calls) == 2))
        self.assertEqual([], scheduler.stop())

    def test_system_clock_loop_stops_without_waiting_for_its_interval(self):
        scheduler = Scheduler(SystemClock())
        ran = threading.Event()
        scheduler.every("hour-loop", 3600, ran.set)
        self.assertTrue(ran.wait(5))
        started = time.monotonic()
        self.assertEqual([], scheduler.stop())
        self.assertLess(time.monotonic() - started, 3)

    def test_manual_scheduler_runs_work_only_when_asked(self):
        scheduler = ManualScheduler(FakeClock())
        order = []
        scheduler.spawn("first", lambda: (order.append("first"), scheduler.spawn("child", lambda: order.append("child"))))
        self.assertEqual(["first"], scheduler.pending())
        self.assertEqual([], order)
        self.assertEqual(2, scheduler.run_pending())
        self.assertEqual(["first", "child"], order)
        scheduler.spawn("dropped", lambda: order.append("dropped"))
        self.assertEqual(["dropped"], scheduler.stop())
        self.assertEqual(["first", "child"], order)


class RuntimeModuleTest(unittest.TestCase):
    def test_using_installs_a_runtime_and_restores_the_previous_one(self):
        outer = workbench_runtime.current()
        fake = Runtime(FakeClock(), manual=True)
        with workbench_runtime.using(fake) as inside:
            self.assertIs(fake, inside)
            self.assertIs(fake.clock, workbench_runtime.clock())
            workbench_runtime.spawn("queued", lambda: None)
            self.assertEqual(["queued"], fake.scheduler.pending())
        self.assertIs(outer, workbench_runtime.current())
        self.assertTrue(fake.stopping)
        self.assertFalse(outer.stopping)

    def test_module_wait_reports_a_stopping_runtime(self):
        with workbench_runtime.using(Runtime(FakeClock())) as runtime:
            runtime.stop()
            self.assertTrue(workbench_runtime.wait(60))

    def test_event_bus_isolates_a_failing_subscriber(self):
        bus = EventBus()
        seen = []
        bus.subscribe("changed", lambda payload: 1 / 0)
        unsubscribe = bus.subscribe("changed", seen.append)
        with self.assertLogs("workbench.runtime", "ERROR"):
            self.assertEqual(2, bus.publish("changed", {"id": 1}))
        unsubscribe()
        self.assertEqual(1, bus.publish("changed", {"id": 2}))
        self.assertEqual([{"id": 1}], seen)


class BoundedWaitTest(unittest.TestCase):
    """collect_deadline.wait_bounded: the #28 root cause, a wait that returns before the clock says so."""

    def setUp(self):
        self.clock = FakeClock()
        context = workbench_runtime.using(Runtime(self.clock))
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def test_a_timer_that_fires_early_is_not_taken_for_a_timeout_or_for_completion(self):
        token = collect_deadline.start(10)
        self.addCleanup(collect_deadline.deadline.reset, token)
        calls = []

        def early_wait(_seconds):
            calls.append(self.clock.monotonic())
            self.clock.advance(4)  # the wait reports "not done" 6 seconds before the budget ends
            return False

        with self.assertRaises(collect_deadline.CollectionTimeout):
            collect_deadline.wait_bounded(early_wait, 3600)
        self.assertEqual(3, len(calls), "It kept waiting until the clock really passed the budget")

    def test_local_timeout_returns_false_and_completion_returns_true(self):
        self.assertFalse(collect_deadline.wait_bounded(lambda seconds: self.clock.advance(seconds) or False, 5))
        self.assertTrue(collect_deadline.wait_bounded(lambda seconds: True, 5))

    def test_unbounded_wait_without_a_budget_never_passes_infinity_to_the_wait(self):
        workbench_runtime.install(Runtime(SystemClock()))  # restored by setUp's using()
        seen = []
        self.assertTrue(collect_deadline.wait_bounded(lambda seconds: seen.append(seconds) or True))
        self.assertEqual([SystemClock.MAX_SLICE], seen)


class ThreadInventoryTest(unittest.TestCase):
    """ADR-0020: every background thread is started by the Runtime scheduler."""

    # Scoped pools: the caller joins them before returning, they never outlive the request.
    SCOPED_POOLS = {"google_sync.py", "remote_refresh.py", "wechat_landing.py"}

    def test_no_module_starts_its_own_thread(self):
        offenders = []
        pattern = re.compile(r"\bthreading\.(Thread|Timer)\b|\bstart_new_thread\b|\bimport _thread\b"
                             r"|from threading import[^\n]*\b(Thread|Timer)\b")
        for path in sorted((ROOT / "workbench").glob("*.py")):
            if path.name == "workbench_runtime.py":
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line.split("#", 1)[0]):
                    offenders.append(f"{path.name}:{number}: {line.strip()}")
        self.assertEqual([], offenders)

    def test_thread_pools_are_limited_to_scoped_helpers(self):
        users = {path.name for path in (ROOT / "workbench").glob("*.py")
                 if "ThreadPoolExecutor" in path.read_text(encoding="utf-8")}
        self.assertEqual(self.SCOPED_POOLS, users)

    def test_time_is_read_through_the_runtime_clock_in_business_logic(self):
        pattern = re.compile(r"\b(?:dt\.)?datetime\.now\(|\bdatetime\.utcnow\(|\btime\.time\(\)|\bdate\.today\(\)")
        allowed = {"workbench_runtime.py"}
        offenders = []
        for path in sorted((ROOT / "workbench").glob("*.py")):
            if path.name in allowed:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line.split("#", 1)[0]) and "# os-time:" not in line:
                    offenders.append(f"{path.name}:{number}: {line.strip()}")
        self.assertEqual([], offenders)


if __name__ == "__main__":
    unittest.main()
