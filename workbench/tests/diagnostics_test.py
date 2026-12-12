"""Read-only run diagnostics and redaction at the persistence boundary."""
import json
import logging
import os
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from live_server import live_server, versions_context

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DISPATCH = "run-diagnostic-fixture"
ORCA_DISPATCH = "DSP-12345-abcd"
COLLECTION = "a" * 32
LEGACY = "b" * 32
SECRET = "fixture-" + "secret-value"
ENV_SECRET = "fixture-" + "environment-value"
PERSONAL = "Q:" + chr(92) + "Sample Account" + chr(92) + "private"
ERROR = f"请求失败 Authorization: Basic {SECRET}\n文件 {PERSONAL}"
COOKIE = "fixture-" + "second-cookie"


def seed(data):
    from store import Actor, Store
    from onboarding import update_settings
    import dispatch_history
    import wechat_collect_runtime as collection
    from runtime_environment import _DiagnosticFormatter

    with patch("onboarding.SETTINGS", data / "config" / "onboarding.json"):
        update_settings(complete=True)
    store = Store(data)
    actor = Actor(kind="user", dispatch_id=DISPATCH)
    card, _ = store.create_card({"name": "示例行动卡"}, Actor(kind="user"))
    for run_id in (DISPATCH, "assignment-fixture"):
        store.save_run({"id": run_id, "card_id": card["id"], "dispatch_id": DISPATCH,
                        "state": "failed", "created_at": "2026-01-01T00:00:00Z", "error": ERROR})
    for index in range(1001):
        store.append_agent_event(DISPATCH, {"kind": "message", "text": str(index)})
    with patch.dict(os.environ, {"SYNTHETIC_PROVIDER_KEY": ENV_SECRET}):
        stored = store.append_agent_event("assignment-fixture", {"kind": "error", "text": ERROR,
            "nested": {"api_key": SECRET, "message": f"provider rejected {ENV_SECRET}",
                       "headers": {"Set-Cookie": f"second={COOKIE}", "Proxy-Authorization": f"Basic {SECRET}"},
                       "text_headers": f"Cookie: one=example; two={COOKIE}"}})
    assert stored["nested"]["api_key"] == "[redacted]"
    persisted = json.dumps(store.list_agent_events("assignment-fixture"))
    for private in (SECRET, ENV_SECRET, COOKIE, "Sample Account"):
        assert private not in persisted
    assert "[path]" in persisted
    entry = logging.LogRecord("fixture", logging.WARNING, "", 0, "%s", (ERROR,), None)
    written = _DiagnosticFormatter().format(entry)
    assert SECRET not in written and "Sample Account" not in written
    store.record_dispatch_event(card["id"], DISPATCH, "answered", actor, {"answer": PERSONAL})
    assert store.list_dispatch_answers(card["id"], DISPATCH)[0]["answer"] == PERSONAL
    assert store.list_activity(card_id=card["id"], entity="dispatch")[0]["answer"] == "[path]"
    with patch.object(dispatch_history, "DISPATCH_LOGS_DIR", data / "05_dispatch_logs"):
        dispatch_history.record_dispatch_history({"id": ORCA_DISPATCH, "channel": "orca",
            "project_id": card["id"], "agents": ["Codex"], "workspace_dir": PERSONAL, "final_prompt": ERROR,
            "outcome": {"state": "launched"}})
    store.record_dispatch_event(card["id"], ORCA_DISPATCH, "asked",
                                Actor(kind="assistant", name="Codex", dispatch_id=ORCA_DISPATCH), {"question": PERSONAL})
    assert store.pending_dispatch_question(card["id"], ORCA_DISPATCH) == PERSONAL

    with patch.object(collection, "RUNTIME_DIR", data / "runtime"):
        with collection.track("cli", run_id=COLLECTION):
            collection.begin("analysis", unit="chunks", total=2)
            collection.advance(failed=True, error_detail=ERROR)
            collection.complete("failed", error_detail=ERROR)
    journal = data / "runtime" / "wechat-collect"
    legacy = json.loads((journal / f"{COLLECTION}.json").read_text(encoding="utf-8"))
    assert SECRET not in json.dumps(legacy) and "Sample Account" not in json.dumps(legacy)
    legacy.pop("events")
    legacy.update(run_id=LEGACY, error_detail=ERROR, future_field={"future": True})
    (journal / f"{LEGACY}.json").write_text(json.dumps(legacy), encoding="utf-8")


def check_browser(url):
    with sync_playwright() as playwright:
        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
        page = versions_context(browser, "next", viewport={"width": 1440, "height": 900}).new_page()  # 诊断页以新版设置页为准
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url + "/#/settings/diagnostics")
        pane = page.get_by_role("region", name="诊断", exact=True)
        pane.get_by_label("派单编号").fill(DISPATCH)
        pane.get_by_role("button", name="查询").click()
        results = pane.get_by_role("region", name="查询结果")
        expect(results.get_by_role("listitem")).to_have_count(1003)
        expect(results).not_to_contain_text(SECRET)

        page.set_viewport_size({"width": 390, "height": 844})
        pane.get_by_role("combobox", name="记录类型").click()
        page.get_by_role("option", name="微信采集").click()
        pane.get_by_label("采集轮次编号").fill(COLLECTION)
        pane.get_by_role("button", name="查询").click()
        expect(results).to_contain_text("阶段进度")
        expect(results).to_contain_text("请求失败")
        results.get_by_text("查看详情", exact=True).last.click()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()


def main():
    with live_server(seed) as (port, data, _):
        url = f"http://127.0.0.1:{port}"

        def lookup(kind, identifier):
            with urlopen(f"{url}/api/diagnostics?kind={kind}&id={identifier}") as response:
                return json.load(response)

        dispatch = lookup("dispatch", DISPATCH)
        assert len(dispatch["events"]) == 1003, dispatch.keys()
        assert dispatch["events"][-2]["source_run_id"] == "assignment-fixture"
        assert dispatch["events"][-1]["activity"]["answer"] == "[path]"
        orca = lookup("dispatch", ORCA_DISPATCH)
        assert [event["kind"] for event in orca["events"]] == ["orca_launch", "activity"]
        assert orca["events"][0]["outcome"]["state"] == "launched"
        card = orca["events"][1]["activity"]["card_id"]
        with urlopen(f"{url}/api/dispatch/status?project_id={card}&dispatch_id={ORCA_DISPATCH}") as response:
            assert json.load(response)["pending_question"] == PERSONAL
        collection = lookup("collection", COLLECTION)
        assert [event["kind"] for event in collection["events"]][-3:] == [
            "stage_progress", "stage_finished", "collection_finished"]
        assert "请求失败" in json.dumps(collection, ensure_ascii=False)
        legacy_path = data / "runtime" / "wechat-collect" / f"{LEGACY}.json"
        before = legacy_path.read_bytes()
        legacy = lookup("collection", LEGACY)
        assert all(event["kind"] == "stage_snapshot" for event in legacy["events"])
        assert legacy_path.read_bytes() == before
        for payload in (dispatch, orca, collection, legacy):
            assert SECRET not in json.dumps(payload)
            assert "Sample Account" not in json.dumps(payload)
        try:
            lookup("collection", "..%2Fsecret")
        except HTTPError as exc:
            assert exc.code == 400
        else:
            raise AssertionError("Expected invalid ID to be rejected")
        check_browser(url)
    print("DIAGNOSTICS_OK dispatch collection legacy redaction desktop narrow")


if __name__ == "__main__":
    main()
