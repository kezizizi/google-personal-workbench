r"""Verify the active-account switch contract against a real SessionManager.

Runs with production semantics (TEST_MODE off) in an isolated data dir, so the
account document, session metadata and dispatch run records never touch the
installed Workbench data. Provider probing is stubbed: the subject under test is
the switch, not the Codex or Antigravity CLI.

    $env:WORKBENCH_MODE = "production"
    $env:WORKBENCH_DATA_DIR = "$env:TEMP\wb-switch-check"
    python3.12 workbench/tests/assistant_account_switch_test.py

Exits non-zero and prints FAIL lines when any check regresses.
"""

import json
import logging
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402

assert not config.TEST_MODE, "run this check with WORKBENCH_MODE=production"

import assistant_accounts as aa  # noqa: E402
from dispatch_adapters import DISPATCH_RUNS_DIR, _run_local_cli_worker, dispatch_unified  # noqa: E402
from session_manager import SessionManager  # noqa: E402

FAILURES = []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"  |  {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


def main():
    scratch = Path(tempfile.mkdtemp(prefix="wb-switch-"))
    workspace = scratch / "workspace"
    workspace.mkdir(parents=True)

    manager = SessionManager(scratch, allow_test_processes=True)
    accounts = manager.accounts
    accounts.document = {"active": "", "accounts": {"acctA": "账号 A", "acctB": "账号 B"}, "identity": ""}
    for name in ("acctA", "acctB"):
        (accounts.homes / name).mkdir(parents=True, exist_ok=True)

    # Keep the real AssistantAccounts.status, including its cache and its probe
    # lock, and stub only the CLI conversation. Replacing `status` outright would
    # hide the very cache behaviour these checks depend on.
    accounts.resolve_command = lambda agent: ["stub-cli"]
    login = {"signed_in": True}

    def account_of(env):
        home = env.get("CODEX_HOME")
        if not home:
            return ""
        path = Path(home)
        return path.name if path.parent == accounts.homes else ""

    def codex_status(command, env, cwd):
        name = account_of(env)
        if not login["signed_in"]:
            return {"identity": "", "signed_in": False, "models": {}, "models_known": False, "quota": []}
        return {"identity": f"{name}@example.com" if name else "", "signed_in": bool(name),
                "models": {}, "models_known": True, "quota": []}

    aa._codex_status = codex_status
    sleeper = [sys.executable, "-c",
               "import sys,time;sys.stdout.write('PARTIAL-OUTPUT-MARKER\\n');sys.stdout.flush();time.sleep(90)"]

    try:
        session = manager.start_session("Codex", str(workspace), "turn one", argv=sleeper, mode="headless")
        session_id = session["session_id"]
        time.sleep(1.5)
        row = manager.get_session(session_id)
        check("running Codex session is active", row["state"] in {"running", "idle"}, row["state"])

        # 1. Without confirmation the switch only reports the affected set.
        preview = manager.switch_account("acctB")
        check("without confirmation the switch is not applied", preview.get("switched") is False, preview)
        check("preview reports the affected session and turn",
              [session_id, row["turn_index"]] in preview["affected"], preview["affected"])
        check("active account is unchanged before confirmation",
              accounts.active("Codex") == "", repr(accounts.active("Codex")))
        check("affected session keeps running before confirmation",
              manager.get_session(session_id)["state"] in {"running", "idle"})

        # 2. A confirmation whose affected set no longer matches is rejected.
        stale = {"active": "", "account": "acctB", "affected": [[session_id, 0]]}
        result = manager.switch_account("acctB", stale)
        check("stale confirmation is rejected", result.get("switched") is False, result["affected"])
        check("stale confirmation does not switch", accounts.active("Codex") == "")

        confirmation = {"active": preview["active"], "account": preview["account"],
                        "affected": preview["affected"]}

        # 3. An unverifiable target fails before anything is stopped.
        login["signed_in"] = False
        try:
            manager.switch_account("acctB", confirmation)
            check("logged-out target is refused", False, "no error raised")
        except ValueError as exc:
            check("logged-out target is refused", "浏览器登录" in str(exc), exc)
        check("refused switch leaves the session running",
              manager.get_session(session_id)["state"] in {"running", "idle"},
              manager.get_session(session_id)["state"])
        login["signed_in"] = True

        # 4. A confirmed switch interrupts the session and preserves its output.
        before_log = (manager.root / session_id / "pty.log").read_text(encoding="utf-8", errors="replace")
        check("session wrote output before the switch", "PARTIAL-OUTPUT-MARKER" in before_log)
        result = manager.switch_account("acctB", confirmation)
        check("confirmed switch is applied", result.get("switched") is True, result)
        check("target account becomes active", accounts.active("Codex") == "acctB", accounts.active("Codex"))
        check("identity is recorded", accounts.document.get("identity") == "acctB@example.com",
              accounts.document.get("identity"))
        after = manager.get_session(session_id)
        check("running session was interrupted", after["state"] == "interrupted", after["state"])
        after_log = (manager.root / session_id / "pty.log").read_text(encoding="utf-8", errors="replace")
        check("earlier output is preserved", "PARTIAL-OUTPUT-MARKER" in after_log)

        # 5. Re-confirming the active account changes nothing.
        check("re-confirming the active account reports no change",
              manager.switch_account("acctB", {"active": "acctB", "account": "acctB",
                                               "affected": []})["switched"] is True)

        # 6. New sessions bind to the new account; the old session cannot continue.
        fresh = manager.start_session("Codex", str(workspace), "turn two", argv=sleeper, mode="headless")
        check("new session records the active account",
              manager.get_session(fresh["session_id"])["assistant_account"] == "acctB",
              manager.get_session(fresh["session_id"]).get("assistant_account"))
        try:
            manager.continue_session(session_id, "follow up")
            check("continuing a session bound to the old account is refused", False, "no error raised")
        except ValueError as exc:
            check("continuing a session bound to the old account is refused", "账号" in str(exc), exc)

        # 7. Direct local-cli runs are affected and report an interrupted state.
        run = SimpleNamespace(lock=threading.Lock(), process=None, interrupted=False,
                              finished=threading.Event(), terminate=lambda proc: proc.kill())
        accounts.runs["DSP-TEST-1"] = run
        worker = threading.Thread(target=_run_local_cli_worker,
                                  args=("DSP-TEST-1", sleeper, None, str(workspace)),
                                  kwargs={"actor": "Codex", "run": run}, daemon=True)
        worker.start()
        time.sleep(1.5)
        check("direct run is registered as active", "DSP-TEST-1" in accounts.direct_runs(),
              accounts.direct_runs())
        interrupted = manager.switch_account("acctA")
        check("direct run counts as affected", ["DSP-TEST-1", 0] in interrupted["affected"],
              interrupted["affected"])
        check("switch back requires confirmation", interrupted["switched"] is False)
        checked = manager.switch_account("acctA", {"active": interrupted["active"],
                                                   "account": "acctA",
                                                   "affected": interrupted["affected"]})
        check("confirmed switch back is applied", checked.get("switched") is True, checked)
        worker.join(10)
        check("interrupted direct run stops", not worker.is_alive())
        state = json.loads((DISPATCH_RUNS_DIR / "DSP-TEST-1.json").read_text(encoding="utf-8"))
        check("direct run reports interrupted", state["state"] == "interrupted", state["state"])
        check("direct run keeps its captured output", "PARTIAL-OUTPUT-MARKER" in state.get("output", ""),
              repr(state.get("output", ""))[:120])
        check("interrupted direct run is no longer active", "DSP-TEST-1" not in accounts.direct_runs(),
              accounts.direct_runs())

        # 8. A slow provider probe must not hold the lock that admits turns,
        #    otherwise opening Settings freezes every send for the probe duration.
        release = threading.Event()
        original = aa._codex_status
        aa._codex_status = lambda *a, **k: (release.wait(15),
                                            {"identity": "", "signed_in": False, "models": {},
                                             "models_known": True, "quota": []})[1]
        accounts.cache.clear()
        prober = threading.Thread(target=lambda: accounts.status("Codex", "acctA", refresh=True), daemon=True)
        prober.start()
        time.sleep(0.5)
        started = time.monotonic()
        with accounts.lock:
            waited = time.monotonic() - started
        release.set()
        prober.join(20)
        aa._codex_status = original
        check("slow provider probe does not hold the admission lock", waited < 0.5, f"waited {waited:.3f}s")

        # 9. A launch reads the provider before it takes admission. Otherwise a
        #    cold cache would freeze every other launch and every switch for the
        #    duration of the probe.
        def admission_free_during_probe(label, action):
            entered = threading.Event()
            release = threading.Event()
            original = aa._codex_status

            def blocking_probe(*a, **k):
                entered.set()
                release.wait(20)
                return {"identity": "", "signed_in": True, "models": {}, "models_known": True, "quota": []}

            aa._codex_status = blocking_probe
            accounts.cache.clear()
            outcome = []

            def run():
                try:
                    action()
                except Exception as exc:  # the probe returns no usable model, so the launch stops
                    outcome.append(exc)

            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            started_probe = entered.wait(20)
            free = False
            if started_probe:
                for _ in range(3):
                    if accounts.lock.acquire(timeout=0.3):
                        accounts.lock.release()
                        free = True
                        break
            release.set()
            worker.join(30)
            aa._codex_status = original
            check(label, started_probe and free,
                  f"probe_started={started_probe} admission_free={free} "
                  f"outcome={type(outcome[0]).__name__ if outcome else 'completed'}")

        admission_free_during_probe(
            "start_session reads the provider before admission",
            lambda: manager.start_session("Codex", str(workspace), "probe", mode="headless",
                                          conversation=True, model="probe-only-model"))

        quick = manager.start_session("Codex", str(workspace), "one",
                                      argv=[sys.executable, "-c", "print('ok')"], mode="headless")
        # Catalog-launched sessions run through the adapter, which is what makes a
        # continuation consult the active account. Mirror that shape here.
        manager._find(quick["session_id"]).meta["use_adapter"] = True
        for _ in range(60):
            if manager.get_session(quick["session_id"])["state"] not in {"running", "idle", "waiting_input"}:
                break
            time.sleep(0.2)
        check("quick session finished for the continuation check",
              manager.get_session(quick["session_id"])["state"] not in {"running", "idle", "waiting_input"},
              manager.get_session(quick["session_id"])["state"])
        admission_free_during_probe(
            "continue_session reads the provider before admission",
            lambda: manager.continue_session(quick["session_id"], "again"))

        admission_free_during_probe(
            "local CLI dispatch reads the provider before admission",
            lambda: dispatch_unified({"channel": "local_cli", "prompt": "probe", "agents": ["Codex"],
                                      "model": "probe-only-model", "workspace_dir": str(workspace)}, manager))

        # 10. A provider that cannot be read says so and is logged. An empty
        #     "unknown" with no trace is exactly the silent degradation the ADR
        #     forbids.
        records = []

        class Grab(logging.Handler):
            def emit(self, record):
                records.append(record)

        handler = Grab()
        aa.LOGGER.addHandler(handler)
        try:
            broken = aa._agy_status(["definitely-not-an-installed-cli"], dict(os.environ), str(scratch))
        finally:
            aa.LOGGER.removeHandler(handler)
        check("antigravity failure is logged",
              any(record.levelno >= logging.WARNING for record in records),
              [record.getMessage() for record in records])
        check("antigravity failure reason is returned",
              broken["models_known"] is False and "读取模型列表失败" in broken.get("error", "")
              and "读取额度失败" in broken.get("error", ""),
              broken.get("error"))
    finally:
        manager.shutdown()

    print()
    print("FAILURES:", FAILURES if FAILURES else "none")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
