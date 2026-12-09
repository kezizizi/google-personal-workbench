#!/usr/bin/env python3
"""
个人工作台（v2）一键回归 Smoke Test
验证：
1. 全部 .py 编译；根路径提供 React 构建入口及其 JS/CSS 资源
2. server.py 向后兼容导出与结构化备注（含 本地文件路径：）往返
3. wechat_collector.py 跨进程文件锁
4. 隔离测试端口的实时接口、restricted 隔离、工作区与派单历史沉淀
"""

from __future__ import annotations

import datetime as dt
import json
import py_compile
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from live_server import live_server

BASE_DIR = Path(__file__).resolve().parent.parent.parent
WORKBENCH_DIR = BASE_DIR / "workbench"
SCRIPTS_DIR = BASE_DIR / "scripts"
CSRF_TOKEN = ""


def get_json(path: str):
    with urllib.request.urlopen(f"{BASE_URL}{path}", timeout=60) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def post_json(path: str, payload: dict):
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-CSRF-Token": CSRF_TOKEN},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def main() -> int:
    global CSRF_TOKEN
    st, health = get_json("/api/health")
    assert st == 200 and health.get("mode") == "test" and health.get("port") == PORT, health
    with urllib.request.urlopen(f"{BASE_URL}/api/wechat/collect/status?limit=1", timeout=10) as resp:
        assert resp.status == 200 and resp.headers.get("Cache-Control") == "no-store"
        status = json.load(resp)
        assert status["ok"] and {"active_runs", "last_run", "recent_runs", "watermark"} <= status.keys(), status
        assert status["watermark"]["source"] in {"file", "legacy_archive", "unset"}, status
        assert len(status["recent_runs"]) <= 1
    with urllib.request.urlopen(f"{BASE_URL}/", timeout=10) as resp:
        index_html = resp.read()
        match = re.search(rb'name="workbench-csrf" content="([^"]+)"', index_html)
        assert match, "index.html did not contain CSRF meta"
        CSRF_TOKEN = match.group(1).decode("ascii")
    # 1. Compile check all .py files
    py_files = sorted(list(WORKBENCH_DIR.glob("*.py")) + [SCRIPTS_DIR / "wechat_collector.py"])
    for pf in py_files:
        py_compile.compile(str(pf), doraise=True)
    print(f"1. PY_COMPILE_OK count={len(py_files)}")

    # 2. The root serves the React build and every asset it references
    assert b'id="root"' in index_html, "GET / did not serve the React build; run npm run build"
    assets = re.findall(rb'(?:src|href)="(/dist/assets/[^"]+\.(js|css))"', index_html)
    assert {kind for _, kind in assets} == {b"js", b"css"}, assets
    for asset, kind in assets:
        with urllib.request.urlopen(f"{BASE_URL}{asset.decode('ascii')}", timeout=10) as resp:
            expected = "text/javascript" if kind == b"js" else "text/css"
            assert resp.status == 200 and resp.headers.get_content_type() == expected, (asset, resp.headers)
            assert resp.read(), asset
    print(f"2. FRONTEND_OK assets={len(assets)}")

    # 3. Module imports, backward re-exports, structured notes round-trip
    sys.path.insert(0, str(WORKBENCH_DIR))
    sys.path.insert(0, str(SCRIPTS_DIR))
    import server as srv  # noqa: WPS433
    import config as srv_config  # noqa: WPS433
    assert callable(srv.render_projects_markdown)
    assert callable(srv.parse_structured_notes)
    assert callable(srv.format_structured_notes)

    from action_graph import (
        materialize_graph_from_legacy, project_graph_to_legacy_fields,
        reconcile_legacy_updates_into_graph,
    )
    from llm_service import build_scoped_dispatch_context, build_fallback_dispatch_prompt
    migrated = materialize_graph_from_legacy(["prepare alpha", "review beta"], ["missing alpha data"])
    assert len(migrated["nodes"]) == 2 and migrated["edges"][0]["to"] == "n_2"
    assert migrated["nodes"][0]["blocker"] == "missing alpha data"
    blocker_only = materialize_graph_from_legacy([], ["approval required"])
    assert blocker_only["nodes"][0]["text"] == "approval required" and blocker_only["nodes"][0]["owner"] == "agent"
    done_graph = {"nodes": [dict(migrated["nodes"][0], status="done"), migrated["nodes"][1]], "edges": migrated["edges"]}
    assert project_graph_to_legacy_fields(done_graph)[0] == ["review beta"]
    reconciled = reconcile_legacy_updates_into_graph(migrated, next_actions=["prepare alpha", "new gamma"], replace_next=True, fallback_next=["prepare alpha", "review beta"])
    assert reconciled["nodes"][0]["x"] == migrated["nodes"][0]["x"] and any(n["text"] == "new gamma" for n in reconciled["nodes"])
    scope_project = {"id": "SCOPE", "name": "scope", "goal": "WHOLE_GOAL_SENTINEL", "action_graph": {"nodes": [
        {"id": "N1", "text": "prepare alpha file", "owner": "agent", "status": "todo", "blocker": "missing alpha data", "x": 30, "y": 30},
        {"id": "N2", "text": "write beta report", "owner": "human", "status": "todo", "blocker": "pending beta review", "x": 300, "y": 30},
        {"id": "N3", "text": "send final to Alex", "owner": "human", "status": "todo", "blocker": "", "x": 570, "y": 30}], "edges": [
        {"id": "E12", "from": "N1", "to": "N2", "style": "arrow", "label": "\u524d\u7f6e"}, {"id": "E23", "from": "N2", "to": "N3", "style": "dashed"}]}}
    scoped, scope_meta, scope_error = build_scoped_dispatch_context(scope_project, ["N1"])
    assert not scope_error and "goal" not in scoped and "write beta report" not in json.dumps(scoped)
    fallback_scoped = build_fallback_dispatch_prompt(scoped, ["Antigravity"], "Antigravity", "", [], [], "local_cli", scope_meta)
    for forbidden in ("write beta report", "pending beta review", "send final to Alex", "WHOLE_GOAL_SENTINEL", "E12"):
        assert forbidden not in json.dumps(scoped, ensure_ascii=False) + fallback_scoped, forbidden
    assert "prepare alpha file" in fallback_scoped and "missing alpha data" in fallback_scoped
    _, two_meta, _ = build_scoped_dispatch_context(scope_project, ["N1", "N2"])
    assert len(two_meta["edges"]) == 1 and two_meta["edges"][0]["from_text"] == "prepare alpha file"
    assert "\uff08\u524d\u7f6e\uff09" in two_meta["relations_text"]
    print("3a. ACTION_GRAPH_AND_SCOPED_CONTEXT_OK")

    notes = srv.format_structured_notes(
        "测试背景",
        "测试目标",
        ["11-24 22:00 进展1"],
        ["暂无"],
        local_file_path=r"C:\fixture\workspace",
        always_include_local_path=True,
    )
    parsed = srv.parse_structured_notes(notes)
    assert parsed["background"] == "测试背景", parsed
    assert parsed["goal"] == "测试目标", parsed
    assert parsed["local_file_path"] == r"C:\fixture\workspace", parsed
    print("3. NOTES_AND_EXPORTS_OK")
    # 4. wechat_collector lock test
    import wechat_collector as wc  # noqa: WPS433
    inbox = DATA_DIR / "02_inbox" / "wechat"
    lock = wc.runtime.acquire_archive_lock(inbox)
    assert lock is not None
    with lock:
        assert wc.runtime.acquire_archive_lock(inbox) is None
    with wc.runtime.acquire_archive_lock(inbox):
        pass
    # wechat-cli 启动失败必须降级为错误元组，不能抛异常打断采集
    bad_rc, bad_out, bad_err = wc.run_wechat_cli(str(BASE_DIR / "no-such-wechat-cli.exe"), ["sessions"])
    assert bad_rc != 0 and bad_err and "启动失败" in bad_err, (bad_rc, bad_out, bad_err)
    print("4. WECHAT_LOCK_OK")

    # 5. Live HTTP checks
    with urllib.request.urlopen(f"{BASE_URL}/", timeout=10) as resp:
        assert resp.status == 200
    st, logs_res = get_json("/api/wechat/recent-logs")
    assert st == 200 and logs_res.get("ok")
    for lg in logs_res.get("logs", []):
        assert "restricted" not in (lg.get("md_path") or "").lower()


    t0 = time.perf_counter()
    st, ov = get_json("/api/overview?refresh=0")
    ov_elapsed = time.perf_counter() - t0
    assert st == 200
    assert ov_elapsed < 2.0, f"/api/overview?refresh=0 took too long: {ov_elapsed:.3f}s"
    assert ov.get("calendar_events") == [] and ov.get("tasks", {}).get("items") == []
    assert isinstance(ov.get("projects"), list)
    print(f"5. LIVE_OVERVIEW_OK elapsed={ov_elapsed:.3f}s projects={len(ov['projects'])}")

    # 6. Workspace card + dispatch history (generated vs final prompt) + full cleanup
    temp_pid = "SMOKE-TEST-9991"
    copy_id, envelope_path = None, None
    try:
        st, up = post_json("/api/projects/upsert", {
            "action": "create",
            "id": temp_pid,
            "name": "__SMOKE_TEST_CARD__",
            "category": "workbench",
            "workspace_dir": str(BASE_DIR),
            "goal": "WHOLE_GOAL_SENTINEL",
            "action_graph": scope_project["action_graph"],
        })
        assert st == 200 and up.get("ok"), up
        assert isinstance(up.get("project"), dict) and up["project"].get("id") == temp_pid, up
        state_dir = DATA_DIR / "01_state"
        assert not (state_dir / "ACTIVE_PROJECTS.md").exists(), "no Markdown copy is written on save any more"
        with urllib.request.urlopen(f"{BASE_URL}/api/store/export-card?id={temp_pid}", timeout=30) as resp:
            markdown = resp.read().decode("utf-8")
        assert "## \u6b65\u9aa4" in markdown and "## \u5361\u70b9" in markdown, markdown
        assert up["project"]["action_graph"]["nodes"][0]["text"] in markdown, markdown

        original_n1 = next(n for n in up["project"]["action_graph"]["nodes"] if n["id"] == "N1")
        st, legacy_update = post_json("/api/projects/upsert", {
            "action": "update", "id": temp_pid,
            "next_actions": ["prepare alpha file", "new delta task"],
            "blockers": ["missing alpha data", "new delta blocker"],
        })
        assert st == 200 and legacy_update.get("ok"), legacy_update
        updated_graph = legacy_update["project"]["action_graph"]
        updated_n1 = next(n for n in updated_graph["nodes"] if n["id"] == "N1")
        assert (updated_n1["x"], updated_n1["y"], updated_n1["owner"]) == (original_n1["x"], original_n1["y"], original_n1["owner"]), updated_n1
        assert next(n for n in updated_graph["nodes"] if n["id"] == "N2")["status"] == "done", updated_graph
        assert any(n["text"] == "new delta task" for n in updated_graph["nodes"]), updated_graph

        st, scoped_prompt = post_json("/api/llm/generate-prompt", {
            "project_id": temp_pid, "agents": ["Antigravity"], "lead_agent": "Antigravity",
            "channel": "orca", "objective": "", "selected_node_ids": ["N1"],
        })
        assert st == 200 and scoped_prompt.get("scoped") is True, scoped_prompt
        assert scoped_prompt.get("scoped_node_ids") == ["N1"], scoped_prompt
        prompt = scoped_prompt.get("prompt", "")
        for required in ("prepare alpha file", "missing alpha data", "\u4e00\u3001\u6838\u5fc3\u76ee\u6807", "\u4e8c\u3001\u4e8b\u52a1\u5f53\u524d\u72b6\u6001\u4e0e\u80cc\u666f", "\u4e09\u3001", "\u56db\u3001", "\u4e94\u3001"):
            assert required in prompt, required
        for forbidden in ("write beta report", "pending beta review", "send final to Alex", "WHOLE_GOAL_SENTINEL"):
            assert forbidden not in prompt, forbidden
        assert "固定格式回执模板" not in prompt
        invalid_req = urllib.request.Request(
            f"{BASE_URL}/api/llm/generate-prompt",
            data=json.dumps({"project_id": temp_pid, "agents": ["Antigravity"], "channel": "orca", "selected_node_ids": ["NOT_EXIST"]}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": CSRF_TOKEN}, method="POST",
        )
        try:
            urllib.request.urlopen(invalid_req, timeout=20)
            raise AssertionError("invalid selected node ID must return HTTP 400")
        except urllib.error.HTTPError as err:
            assert err.code == 400, err.code

        st, plan_prompt = post_json("/api/llm/generate-prompt", {
            "project_id": temp_pid, "agents": ["Antigravity"], "lead_agent": "Antigravity",
            "channel": "orca", "objective": "", "selected_node_ids": ["N1"],
            "plan_mode": True,
        })
        assert st == 200 and plan_prompt.get("plan_mode") is True, plan_prompt
        assert "先做 Plan" in plan_prompt.get("prompt", "") and "人工审批通过后再正式执行" in plan_prompt.get("prompt", "")
        print(f"6a. HTTP_DISPATCH_SCOPE_OK mode={scoped_prompt.get('mode')} plan_mode_verified=True")

        st, up2 = post_json("/api/projects/upsert", {
            "action": "update",
            "id": temp_pid,
            "status": "done",
        })
        assert st == 200 and up2.get("ok") and isinstance(up2.get("project"), dict), up2
        assert up2["project"].get("status") == "done", up2

        try:
            post_json("/api/dispatch/send", {"channel": "orca", "agents": ["Codex"], "prompt": "DO NOT RUN"})
            raise AssertionError("Test preview must keep Orca launch disabled")
        except urllib.error.HTTPError as err:
            assert err.code == 403, err.code

        st, del_res = post_json("/api/projects/upsert", {"action": "delete", "id": temp_pid})
        assert st == 200 and del_res.get("ok") and del_res.get("deleted_id") == temp_pid, del_res
        print("6. WORKSPACE_AND_DISPATCH_PREVIEW_OK")
    finally:
        # Clean up test card
        try:
            post_json("/api/projects/upsert", {"action": "delete", "id": temp_pid})
        except Exception:
            pass
        if envelope_path and envelope_path.is_relative_to(DATA_DIR):
            envelope_path.unlink(missing_ok=True)

    print("SMOKE_TEST_ALL_PASSED")
    return 0


if __name__ == "__main__":
    with live_server() as (PORT, DATA_DIR, _scratch):
        BASE_URL = f"http://127.0.0.1:{PORT}"
        raise SystemExit(main())
