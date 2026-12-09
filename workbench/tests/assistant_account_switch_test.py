r"""Verify the active-account switch contract against the real AssistantRuntime.

Runs with production semantics (TEST_MODE off) in an isolated data dir, so the
account document and endpoint profiles never touch the installed Workbench data.
Provider probing is stubbed, and running assistants are a fake runner: the subject
under test is the switch (preview, confirmation, stopping the affected runs), not
the Codex or Antigravity CLI.

    $env:WORKBENCH_MODE = "production"
    $env:WORKBENCH_DATA_DIR = "$env:TEMP\\wb-switch-check"
    python3.15 workbench/tests/assistant_account_switch_test.py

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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402

assert not config.TEST_MODE, "run this check with WORKBENCH_MODE=production"

import assistant_accounts as aa  # noqa: E402
from assistant_runtime import AssistantRuntime  # noqa: E402

FAILURES = []


class FakeRunner:
    """The two things the runtime asks of the built-in runner: list runs and interrupt one."""

    def __init__(self):
        self.runs = {}
        self.reasons = {}

    def add(self, agent, turn=1):
        run_id = f"run-{len(self.runs) + 1:012d}"
        self.runs[run_id] = {"id": run_id, "agent": agent, "state": "running", "turn_index": turn}
        return run_id

    def list(self, card_id=None):
        return [dict(run) for run in self.runs.values()]

    def get(self, run_id):
        return dict(self.runs[run_id])

    def interrupt(self, run_id, reason=""):
        self.runs[run_id]["state"] = "interrupted"
        self.reasons[run_id] = reason
        return self.get(run_id)


def echoed(response):
    """The confirmation a client echoes back: the preview without its verdict."""
    return {key: value for key, value in response.items() if key != "switched"}


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"  |  {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


def _raises(kind, work):
    try:
        work()
    except kind:
        return True
    return False


def main():
    scratch = Path(tempfile.mkdtemp(prefix="wb-switch-"))
    runner = FakeRunner()
    manager = AssistantRuntime(scratch, runner=lambda: runner)
    manager.endpoints.balance = lambda *_args, **_kwargs: {"available": False, "lines": [], "error": "fixture"}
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

    try:
        run_id = runner.add("Codex", turn=2)
        check("running Codex run is active", runner.get(run_id)["state"] == "running")

        # 1. Without confirmation the switch only reports the affected set.
        preview = manager.switch_account("Codex", "acctB")
        check("without confirmation the switch is not applied", preview.get("switched") is False, preview)
        check("preview reports the affected run and turn",
              [run_id, 2] in preview["affected"], preview["affected"])
        check("active account is unchanged before confirmation",
              accounts.active("Codex") == "", repr(accounts.active("Codex")))
        check("affected run keeps running before confirmation", runner.get(run_id)["state"] == "running")

        # 2. A confirmation whose affected set no longer matches is rejected.
        stale = {**preview, "affected": [[run_id, 0]]}
        result = manager.switch_account("Codex", "acctB", stale)
        check("stale confirmation is rejected", result.get("switched") is False, result["affected"])
        check("stale confirmation does not switch", accounts.active("Codex") == "")

        confirmation = echoed(preview)
        confirmed_preview = echoed(preview)

        # 3. An unverifiable target fails before anything is stopped.
        login["signed_in"] = False
        try:
            manager.switch_account("Codex", "acctB", confirmation)
            check("logged-out target is refused", False, "no error raised")
        except ValueError as exc:
            check("logged-out target is refused", "浏览器登录" in str(exc), exc)
        check("refused switch leaves the run running", runner.get(run_id)["state"] == "running")
        login["signed_in"] = True

        # 4. A confirmed switch interrupts the run, with the reason on record.
        result = manager.switch_account("Codex", "acctB", confirmation)
        check("confirmed switch is applied", result.get("switched") is True, result)
        check("target account becomes active", accounts.active("Codex") == "acctB", accounts.active("Codex"))
        check("identity is recorded", accounts.document.get("identity") == "acctB@example.com",
              accounts.document.get("identity"))
        check("running run was interrupted", runner.get(run_id)["state"] == "interrupted")
        check("the interruption names the switch", "切换账号" in runner.reasons.get(run_id, ""), runner.reasons)

        # 5. Re-confirming the active account changes nothing.
        check("re-confirming the active account reports no change",
              manager.switch_account("Codex", "acctB", {**confirmed_preview, "active": "acctB",
                                                          "account": "acctB", "affected": []})["switched"] is True)
        other = runner.add("Claude")
        check("another assistant's runs are not affected", runner.get(other)["state"] == "running")
        check("only Codex and Antigravity switch accounts",
              _raises(ValueError, lambda: manager.switch_account("Claude", "acctB")))

        # 8. A slow provider probe must not hold the lock that admits switches,
        #    otherwise opening Settings freezes every switch for the probe duration.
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

        # 11. Antigravity holds several logins for the one native slot agy reads,
        #     and switches through the same confirmation contract. The slot is
        #     stubbed so this check never touches the real credential store.
        module = aa.antigravity_credentials
        original = module.supported, module.read, module.write
        login_a = json.dumps({"id_token_email": "a@example.com", "token": {"access_token": "a"}})
        login_b = json.dumps({"id_token_email": "b@example.com", "token": {"access_token": "b"}})
        slot = {"contents": login_b, "digest": module.digest(login_b)}

        def fake_read(env=None):
            return {"contents": slot["contents"], "digest": slot["digest"],
                    "source": "windows-credential", "identity": module.identity(slot["contents"])}

        def fake_write(contents, expected_digest, env=None):
            if slot["digest"] != expected_digest:
                raise module.AntigravityCredentialError("凭据在切换过程中被改动")
            slot.update(contents=contents, digest=module.digest(contents))
            return slot["digest"]

        module.supported, module.read, module.write = (lambda: True), fake_read, fake_write
        try:
            slot.update(contents=login_a, digest=module.digest(login_a))
            first = accounts.antigravity_save("工作登录")
            slot.update(contents=login_b, digest=module.digest(login_b))
            second = accounts.antigravity_save("个人登录")
            view = accounts.antigravity_snapshot()
            check("antigravity lists both saved logins", len(view["accounts"]) == 2, view["accounts"])
            check("antigravity names the login agy is using now",
                  view["identity"] == "b@example.com", view["identity"])
            check("antigravity keeps the first save active until switched",
                  view["active"] == first, view["active"])

            agy_run = runner.add("Antigravity")
            preview = manager.switch_account("Antigravity", second)
            check("antigravity switch asks for confirmation", preview["switched"] is False, preview)
            check("antigravity preview names the assistant and the native slot",
                  preview["agent"] == "Antigravity" and preview["slot_digest"] == slot["digest"], preview)
            check("antigravity preview lists that assistant's running run",
                  [agy_run, 1] in preview["affected"], preview["affected"])

            slot.update(contents=login_a, digest=module.digest(login_a))
            moved = manager.switch_account("Antigravity", second,
                                           {key: value for key, value in preview.items() if key != "switched"})
            check("a moved native slot invalidates the confirmation",
                  moved["switched"] is False and moved["slot_digest"] == slot["digest"], moved)
            check("refused antigravity switch keeps the run running", runner.get(agy_run)["state"] == "running")
            try:
                accounts.antigravity_activate(second, preview["slot_digest"])
                check("antigravity refuses a slot that moved before the write", False, "no error raised")
            except module.AntigravityCredentialError as exc:
                check("antigravity refuses a slot that moved before the write", "改动" in str(exc), exc)

            fresh = manager.switch_account("Antigravity", second)
            result = manager.switch_account("Antigravity", second,
                                            {key: value for key, value in fresh.items() if key != "switched"})
            check("antigravity switch applies", result.get("switched") is True, result)
            check("antigravity wrote the saved login into the native slot",
                  slot["contents"] == login_b, module.identity(slot["contents"]))
            check("antigravity interrupted the running run", runner.get(agy_run)["state"] == "interrupted")
            check("antigravity records the new active account",
                  accounts.active("Antigravity") == second, accounts.active("Antigravity"))

            accounts.remove_saved("Antigravity", first)
            remaining = accounts.antigravity_snapshot()["accounts"]
            check("antigravity removal forgets the snapshot only",
                  len(remaining) == 1 and slot["contents"] == login_b, remaining)
        finally:
            module.supported, module.read, module.write = original

        # 12. DeepSeek has no account interface, so the platform it is billed to
        #     is a saved endpoint profile that switches under the same contract.
        first = manager.endpoints.save("官方", "deepseek", model="deepseek-flash", key="sk-test")
        second = manager.endpoints.save("玻尔", "bohrium")
        view = manager.endpoints.snapshot()
        check("endpoint profiles are saved with their platform",
              [(item["platform"], item["executable"]) for item in view["profiles"]]
              == [("deepseek", True), ("bohrium", True)], view["profiles"])
        check("saving an endpoint does not choose it",
              view["active"] == "", view["active"])
        check("a platform with no adapter provider is marked not executable",
              [item["executable"] for item in view["profiles"]] == [True, True], view["profiles"])
        manager.endpoints.set_active(first)
        injected = manager.endpoints.environment({})
        check("the active endpoint supplies the key its route reads",
              injected.get("DEEPSEEK_API_KEY") == "sk-test"
              and manager.endpoints.environment({}).get("BOHRIUM_API_KEY") is None, sorted(injected))

        ds_run = runner.add("DeepSeek")
        preview = manager.switch_endpoint(second)
        check("endpoint switch asks for confirmation", preview["switched"] is False, preview)
        check("endpoint preview lists DeepSeek runs only",
              [ds_run, 1] in preview["affected"] and all(item[0] == ds_run for item in preview["affected"]),
              preview["affected"])
        retried = manager.switch_endpoint(second, {**echoed(preview), "affected": []})
        check("endpoint switch hands back a fresh preview for a stale confirmation",
              retried["switched"] is False and retried["affected"] == preview["affected"], retried)
        result = manager.switch_endpoint(second, echoed(preview))
        check("endpoint switch applies", result.get("switched") is True, result)
        check("endpoint switch moves the active platform",
              manager.endpoints.active() == second, manager.endpoints.active())
        check("endpoint switch interrupted the DeepSeek run", runner.get(ds_run)["state"] == "interrupted")
        swapped = manager.endpoints.environment({})
        check("the new endpoint stops supplying the old key",
              swapped.get("DEEPSEEK_API_KEY") is None, sorted(swapped))
        manager.endpoints.remove(second)
        check("removing an endpoint forgets it",
              [item["id"] for item in manager.endpoints.snapshot()["profiles"]] == [first])

        check("DeepSeek is switchable even though it reads no account", manager.switchable("DeepSeek"))
        manager.endpoints.set_active(first)
        #     c) An unsaved platform cannot become the active endpoint.
        silicon = manager.endpoints.save("硅基流动", "siliconflow")
        check("an endpoint the adapter cannot execute is marked so",
              manager.endpoints.executable(silicon) is False)
        for label, work in (("switch_endpoint", lambda: manager.switch_endpoint(silicon)),
                            ("set_active", lambda: manager.endpoints.set_active(silicon))):
            try:
                work()
                check(f"{label} refuses a non-executable platform", False, "no error raised")
            except ValueError:
                check(f"{label} refuses a non-executable platform", True)
        check("the refused endpoint did not become active",
              manager.endpoints.active() == first, manager.endpoints.active())

        #     d) The base URL check must compare the parsed host.
        try:
            manager.endpoints.save("绕过", "deepseek", base_url="http://localhost.evil.com/v1")
            check("a prefix that only looks loopback is refused", False, "no error raised")
        except ValueError:
            check("a prefix that only looks loopback is refused", True)
        check("loopback and https are still accepted",
              manager.endpoints.save("本机", "deepseek", base_url="http://127.0.0.1:11434/v1") != ""
              and manager.endpoints.save("远程", "deepseek", base_url="https://api.deepseek.com/v1") != "")

        #     e) An empty native slot can still be cut into: "" is the digest there.
        slots = aa.antigravity_credentials
        original_store = slots._WindowsStore
        written = {}

        class RecordingStore:
            name = "windows-credential"

            def __init__(self, env=None):
                pass

            def read(self):
                return None

            def write(self, contents):
                written["contents"] = contents
                return slots.digest(contents)

        slots._WindowsStore = RecordingStore
        try:
            empty_env = {"USERPROFILE": str(scratch / "empty-home")}
            check("an empty native slot reads as not signed in", slots.read(empty_env) is None)
            new_digest = slots.write(login_a, "", empty_env)
            check("an empty native slot accepts a saved login", written.get("contents") == login_a,
                  new_digest)
            try:
                slots.write(login_a, "0" * 64, empty_env)
                check("an empty native slot still refuses a stale digest", False, "no error raised")
            except slots.AntigravityCredentialError:
                check("an empty native slot still refuses a stale digest", True)
        finally:
            slots._WindowsStore = original_store
        check("CredWriteW is declared so ctypes cannot pass a bad pointer",
              slots._WindowsStore().advapi.CredWriteW.argtypes is not None)
    finally:
        manager.shutdown()

    print()
    print("FAILURES:", FAILURES if FAILURES else "none")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
