#!/usr/bin/env python3
"""
个人工作台（v2）一键回归 Smoke Test
验证：
1. 全部 .py 编译与 app.js 语法、index.html/app.js DOM ID 匹配
2. server.py 向后兼容导出与结构化备注（含 本地文件路径：）往返
3. wechat_collector.py 跨进程文件锁
4. 本地服务 http://127.0.0.1:18765/ 实时接口、zhaoqing 隔离、工作区与派单历史沉淀（并彻底清理测试数据）
"""

from __future__ import annotations

import datetime as dt
import json
import os
import py_compile
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
WORKBENCH_DIR = BASE_DIR / "workbench"
SCRIPTS_DIR = BASE_DIR / "scripts"
PORT = int(os.environ.get("WORKBENCH_PORT", "18767"))
BASE_URL = f"http://127.0.0.1:{PORT}"


def get_json(path: str):
    with urllib.request.urlopen(f"{BASE_URL}{path}", timeout=60) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def post_json(path: str, payload: dict):
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def main() -> int:
    st, health = get_json("/api/health")
    assert st == 200 and health.get("mode") == "test" and health.get("port") == PORT, health
    # 1. Compile check all .py files
    py_files = sorted(list(WORKBENCH_DIR.glob("*.py")) + [SCRIPTS_DIR / "wechat_collector.py", SCRIPTS_DIR / "gtasks_cli.py"])
    for pf in py_files:
        py_compile.compile(str(pf), doraise=True)
    print(f"1. PY_COMPILE_OK count={len(py_files)}")

    # 2. JS syntax & DOM ID check
    node_res = subprocess.run(["node", "--check", str(WORKBENCH_DIR / "static" / "app.js")], capture_output=True, text=True)
    assert node_res.returncode == 0, node_res.stderr
    canvas_res = subprocess.run(["node", "--check", str(WORKBENCH_DIR / "static" / "action_canvas.js")], capture_output=True, text=True)
    assert canvas_res.returncode == 0, canvas_res.stderr
    html = (WORKBENCH_DIR / "static" / "index.html").read_text(encoding="utf-8")
    js = (WORKBENCH_DIR / "static" / "app.js").read_text(encoding="utf-8")
    canvas_js = (WORKBENCH_DIR / "static" / "action_canvas.js").read_text(encoding="utf-8")
    app_ids = re.findall(r'\$\(\s*"([a-zA-Z0-9_-]+)"\s*\)', js)
    canvas_ids = re.findall(r'querySelector\("#((?:action-canvas|canvas|btn-canvas)-[\w-]+)"\)', canvas_js)
    ids = sorted(set(app_ids + canvas_ids))
    assert "btn-canvas-select-agent" in canvas_ids
    assert 'id="btn-canvas-connect"' not in html
    missing = [i for i in ids if f'id="{i}"' not in html]
    assert not missing, f"Missing DOM IDs: {missing}"
    print(f"2. FRONTEND_OK ids={len(ids)}")

    # 3. Module imports, backward re-exports, structured notes round-trip
    sys.path.insert(0, str(WORKBENCH_DIR))
    sys.path.insert(0, str(SCRIPTS_DIR))
    import server as srv  # noqa: WPS433
    assert callable(srv.render_projects_markdown)
    assert callable(srv.parse_structured_notes)
    assert callable(srv.format_structured_notes)

    from action_graph import (
        materialize_graph_from_legacy, project_graph_to_legacy_fields,
        reconcile_legacy_updates_into_graph, merge_action_graphs,
    )
    from llm_service import build_scoped_dispatch_context, build_fallback_dispatch_prompt
    migrated = materialize_graph_from_legacy(["prepare alpha", "review beta"], ["missing alpha data"])
    assert len(migrated["nodes"]) == 2 and migrated["edges"][0]["to"] == "n_2"
    assert migrated["nodes"][0]["blocker"] == "missing alpha data"
    blocker_only = materialize_graph_from_legacy([], ["approval required"])
    assert blocker_only["nodes"][0]["text"] == "approval required" and blocker_only["nodes"][0]["owner"] == "human"
    done_graph = {"nodes": [dict(migrated["nodes"][0], status="done"), migrated["nodes"][1]], "edges": migrated["edges"]}
    assert project_graph_to_legacy_fields(done_graph)[0] == ["review beta"]
    reconciled = reconcile_legacy_updates_into_graph(migrated, next_actions=["prepare alpha", "new gamma"], replace_next=True, fallback_next=["prepare alpha", "review beta"])
    assert reconciled["nodes"][0]["x"] == migrated["nodes"][0]["x"] and any(n["text"] == "new gamma" for n in reconciled["nodes"])
    drive_graph, drive_next, _ = merge_action_graphs({"action_graph": migrated, "next_actions": ["prepare alpha", "review beta"], "blockers": ["missing alpha data"]}, {"next_actions": ["prepare alpha", "remote gamma"], "blockers": ["missing alpha data", "remote approval"]}, 2, 1)
    assert drive_graph and drive_graph["nodes"][0]["x"] == migrated["nodes"][0]["x"] and "remote gamma" in drive_next
    scope_project = {"id": "SCOPE", "name": "scope", "goal": "WHOLE_GOAL_SENTINEL", "action_graph": {"nodes": [
        {"id": "N1", "text": "prepare alpha file", "owner": "agent", "status": "todo", "blocker": "missing alpha data", "x": 30, "y": 30},
        {"id": "N2", "text": "write beta report", "owner": "human", "status": "todo", "blocker": "pending beta review", "x": 300, "y": 30},
        {"id": "N3", "text": "send final to Alex", "owner": "human", "status": "todo", "blocker": "", "x": 570, "y": 30}], "edges": [
        {"id": "E12", "from": "N1", "to": "N2", "style": "arrow", "label": "\u524d\u7f6e"}, {"id": "E23", "from": "N2", "to": "N3", "style": "dashed"}]}}
    scoped, scope_meta, scope_error = build_scoped_dispatch_context(scope_project, ["N1"])
    assert not scope_error and "goal" not in scoped and "write beta report" not in json.dumps(scoped)
    fallback_scoped = build_fallback_dispatch_prompt(scoped, ["Antigravity"], "Antigravity", "", [], [], "direct_chat", scope_meta)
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
        local_file_path=r"E:\Kezi\test_dir",
        always_include_local_path=True,
    )
    parsed = srv.parse_structured_notes(notes)
    assert parsed["background"] == "测试背景", parsed
    assert parsed["goal"] == "测试目标", parsed
    assert parsed["local_file_path"] == r"E:\Kezi\test_dir", parsed
    print("3. NOTES_AND_EXPORTS_OK")
    # 3b. 通道感知：Orca 直发以主导 Agent 为准且不含 Pachat 内容；Pachat 反向不带 Orca Skill
    from llm_service import (  # noqa: WPS433
        build_fallback_dispatch_prompt,
        prefilter_skills,
        sanitize_prompt_for_channel,
    )
    from orca_service import resolve_orca_target_agent  # noqa: WPS433

    assert resolve_orca_target_agent("Antigravity", ["Codex", "Antigravity", "DeepSeek"])[0] == "Antigravity"
    assert resolve_orca_target_agent("", ["Codex", "Antigravity"])[0] == "Codex"
    bad_target, bad_err = resolve_orca_target_agent("ChatGPT", ["Antigravity"])
    assert bad_target == "" and "Orca" in bad_err, (bad_target, bad_err)

    ch_proj = {"id": "SMOKE-CH", "name": "通道测试", "status": "in_progress"}
    ch_skills = [
        {"name": "orchestration", "description": "Orca worker 编排与 supervision"},
        {"name": "pachat", "description": "Pachat 群聊轮询与收发"},
        {"name": "todocx", "description": "markdown 转 Word"},
    ]
    p_orca = build_fallback_dispatch_prompt(ch_proj, ["Antigravity", "Codex"], "Antigravity", "做 A", [], ch_skills, "orca")
    assert "pachat" not in p_orca.lower() and "@Antigravity" not in p_orca and "orchestration" in p_orca, p_orca
    p_pachat = build_fallback_dispatch_prompt(ch_proj, ["Antigravity", "Codex"], "Antigravity", "做 A", [], ch_skills, "pachat")
    assert p_pachat.startswith("@Antigravity") and "群聊协作硬规则" in p_pachat, p_pachat

    dirty = "【任务派单】\n- **Pachat 协作硬规则**：@某人\n正文 /pachat 残留\n@Codex 开会"
    clean = sanitize_prompt_for_channel(dirty, "orca")
    assert "pachat" not in clean.lower() and "@Codex" not in clean and "开会" in clean, clean
    assert sanitize_prompt_for_channel(dirty, "pachat") == dirty

    orca_pool, _ = prefilter_skills(ch_proj, "编排多 Agent", ch_skills, channel="orca")
    assert all(s["name"] != "pachat" for s in orca_pool), [s["name"] for s in orca_pool]
    pachat_pool, _ = prefilter_skills(ch_proj, "群聊收发", ch_skills, channel="pachat")
    assert all(s["name"] != "orchestration" for s in pachat_pool), [s["name"] for s in pachat_pool]
    print("3b. CHANNEL_ROUTING_OK")

    # 3c. Orca 模型 / 思考强度目录与启动命令拼装（新增模型只需改 orca_models.json）
    from orca_service import build_orca_launch_cmd, get_orca_model_catalog  # noqa: WPS433

    plain_cmd = build_orca_launch_cmd("orca.exe", "antigravity", "id:wt", "PROMPT")
    assert "--model" not in plain_cmd and "--effort" not in plain_cmd, plain_cmd
    assert plain_cmd[-1] == "--json" and "PROMPT" in plain_cmd, plain_cmd
    tuned_cmd = build_orca_launch_cmd("orca.exe", "codex", "id:wt", "PROMPT", model="gpt-6-luna", effort="high")
    assert tuned_cmd[tuned_cmd.index("--model") + 1] == "gpt-6-luna", tuned_cmd
    assert tuned_cmd[tuned_cmd.index("--effort") + 1] == "high", tuned_cmd
    effort_only = build_orca_launch_cmd("orca.exe", "codex", "id:wt", "PROMPT", effort="high")
    assert "--effort" not in effort_only, effort_only

    catalog = get_orca_model_catalog(allow_discovery=False)
    assert catalog["ok"] and catalog["efforts"], catalog
    for agent_key in ("codex", "antigravity", "dsh"):
        assert agent_key in catalog["agents"], list(catalog["agents"])
    assert catalog["agents"]["antigravity"]["effort_mode"] == "model", catalog["agents"]["antigravity"]
    assert catalog["agents"]["codex"]["effort_mode"] == "separate", catalog["agents"]["codex"]
    print(f"3c. ORCA_MODELS_OK agents={len(catalog['agents'])} efforts={len(catalog['efforts'])}")
    # 3d. 文件型自动发现（Codex 读 ~/.codex/models_cache.json 的同一套解析）
    import tempfile  # noqa: WPS433
    from orca_service import _discover_from_file  # noqa: WPS433

    sample = {
        "models": [
            {
                "slug": "gpt-test-1",
                "display_name": "GPT Test 1",
                "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}],
            }
        ]
    }
    tmp_json = Path(tempfile.gettempdir()) / "wb_smoke_models.json"
    tmp_json.write_text(json.dumps(sample), encoding="utf-8")
    try:
        found, ferr = _discover_from_file("codex", {"type": "file_json", "path": str(tmp_json)})
        assert not ferr and found[0]["id"] == "gpt-test-1", (ferr, found)
        assert found[0]["efforts"] == ["low", "high"], found
    finally:
        tmp_json.unlink(missing_ok=True)
    print("3d. FILE_DISCOVERY_OK")

    # 4. wechat_collector lock test
    import wechat_collector as wc  # noqa: WPS433
    wc.INBOX_DIR = BASE_DIR / ".workbench-test" / str(PORT) / "02_inbox" / "wechat"
    wc.LOCK_PATH = wc.INBOX_DIR / ".collector.lock"
    wc.release_collector_lock()
    assert wc.acquire_collector_lock() is True
    assert wc.acquire_collector_lock() is False
    wc.release_collector_lock()
    # wechat-cli 启动失败必须降级为错误元组，不能抛异常打断采集
    bad_rc, bad_out, bad_err = wc.run_wechat_cli(str(BASE_DIR / "no-such-wechat-cli.exe"), ["sessions"])
    assert bad_rc != 0 and bad_err and "启动失败" in bad_err, (bad_rc, bad_out, bad_err)
    print("4. WECHAT_LOCK_OK")

    # 4b. 采集文件 → 事务卡绑定：阈值判定、幂等、重新判定、LLM 失败不阻塞
    import attachment_binder as ab  # noqa: WPS433

    d_auto = ab.decide([{"project_id": "A", "confidence": 0.92}, {"project_id": "B", "confidence": 0.81}, {"project_id": "C", "confidence": 0.62}])
    assert d_auto["status"] == "auto" and len(d_auto["accepted"]) == 2 and len(d_auto["below"]) == 1, d_auto
    assert ab.decide([{"project_id": "A", "confidence": 0.71}])["status"] == "pending"
    assert ab.decide([])["status"] == "unmatched"
    d_cap = ab.decide([{"project_id": "K%d" % i, "confidence": 0.9} for i in range(4)])
    assert len(d_cap["accepted"]) == 3 and len(d_cap["overflow"]) == 1, d_cap

    bind_root = Path(tempfile.mkdtemp(prefix="wb_bind_"))
    bind_proj = bind_root / "ACTIVE_PROJECTS.json"
    bind_md = bind_root / "ACTIVE_PROJECTS.md"
    bind_ledger = bind_root / "inbox" / "_bindings.json"
    bind_ledger.parent.mkdir(parents=True, exist_ok=True)
    bind_proj.write_text(json.dumps({"version": "2.0", "projects": [
        {"id": "BIND-A", "name": "A 卡", "status": "in_progress", "attachments": []},
        {"id": "BIND-B", "name": "B 卡", "status": "in_progress", "attachments": []},
        {"id": "BIND-OLD", "name": "归档卡", "status": "archived"},
    ]}, ensure_ascii=False), encoding="utf-8")
    bind_f1 = bind_root / "f1.xlsx"
    bind_f2 = bind_root / "f2.xlsx"
    bind_f1.write_text("x", encoding="utf-8")
    bind_f2.write_text("x", encoding="utf-8")
    bind_recs = [
        {"chat": "C", "time": "t", "sender": "s", "filename": "f1.xlsx", "local_path": str(bind_f1), "eligible": True, "sha256": "1" * 64, "preview": "p"},
        {"chat": "C", "time": "t", "sender": "s", "filename": "f2.xlsx", "local_path": str(bind_f2), "eligible": True, "sha256": "2" * 64, "preview": "p"},
    ]
    bind_calls: list = []

    def _fake_bind_llm(_prompt: str):
        bind_calls.append(_prompt)
        return True, json.dumps({"bindings": [
            {"file_ref": "F1", "candidates": [
                {"project_id": "BIND-OLD", "confidence": 0.95, "reason": "归档卡应被丢弃"},
                {"project_id": "BIND-A", "confidence": 0.90, "reason": "命中 A 卡"}]},
            {"file_ref": "F2", "candidates": [{"project_id": "BIND-B", "confidence": 0.50, "reason": "只算主题相近"}]},
        ]}, ensure_ascii=False)

    bind_kw = dict(projects_json=bind_proj, projects_md=bind_md, ledger_path=bind_ledger, llm_call=_fake_bind_llm, run_id="R1")
    s_bind = ab.run_binding(bind_recs, [], **bind_kw)
    assert s_bind["auto_bound"] == 1 and s_bind["pending"] == 1 and s_bind["failed"] == 0, s_bind
    bind_doc = json.loads(bind_proj.read_text(encoding="utf-8"))
    bind_by_id = {p["id"]: p for p in bind_doc["projects"]}
    assert str(bind_f1) in bind_by_id["BIND-A"]["attachments"], bind_by_id["BIND-A"]
    assert not bind_by_id["BIND-OLD"].get("attachments"), bind_by_id["BIND-OLD"]
    assert "workspace_dir" not in bind_by_id["BIND-A"]
    bind_ledger_doc = json.loads(bind_ledger.read_text(encoding="utf-8"))
    assert bind_ledger_doc["files"]["2" * 64]["status"] == "pending", bind_ledger_doc["files"]

    calls_before = len(bind_calls)
    s_bind2 = ab.run_binding(bind_recs, [], **bind_kw)
    assert s_bind2["attempted"] == 0 and s_bind2["skipped"] == 2 and len(bind_calls) == calls_before, s_bind2

    bind_doc["projects"][0]["status"] = "archived"
    bind_proj.write_text(json.dumps(bind_doc, ensure_ascii=False), encoding="utf-8")
    s_bind3 = ab.run_binding([bind_recs[0]], [], **bind_kw)
    assert s_bind3["attempted"] == 1, s_bind3

    bind_ledger.unlink()
    s_bind4 = ab.run_binding(bind_recs, [], projects_json=bind_proj, projects_md=bind_md, ledger_path=bind_ledger,
                             llm_call=lambda _p: (False, "timeout"), run_id="R4")
    assert s_bind4["failed"] == 2 and s_bind4["llm_ok"] is False, s_bind4
    assert not json.loads(bind_ledger.read_text(encoding="utf-8"))["files"]
    print("4b. ATTACHMENT_BINDING_ENGINE_OK")

    # 4c. 回退本期自动绑定：只撤 auto，保留 manual；重复回退幂等
    rb_root = Path(tempfile.mkdtemp(prefix="wb_rb_"))
    rb_proj = rb_root / "ACTIVE_PROJECTS.json"
    rb_md = rb_root / "ACTIVE_PROJECTS.md"
    rb_ledger = rb_root / "inbox" / "_bindings.json"
    rb_ledger.parent.mkdir(parents=True, exist_ok=True)
    rb_file = rb_root / "rb.docx"
    rb_file.write_text("x", encoding="utf-8")
    rb_proj.write_text(json.dumps({"projects": [
        {"id": "RB-A", "name": "A", "status": "in_progress", "attachments": [str(rb_file)]},
        {"id": "RB-B", "name": "B", "status": "in_progress", "attachments": [str(rb_file)]},
    ]}, ensure_ascii=False), encoding="utf-8")
    rb_sha = "a" * 64
    rb_ledger.write_text(json.dumps({
        "version": "1.0",
        "runs": [{"run_id": "RB-RUN-1", "at": "t1"}, {"run_id": "RB-RUN-2", "at": "t2"}],
        "files": {rb_sha: {
            "sha256": rb_sha, "filename": "rb.docx", "chat": "C", "sender": "s", "time": "t",
            "local_path": str(rb_file), "status": "auto", "last_run": "RB-RUN-2",
            "candidates": [{"project_id": "RB-A", "confidence": 0.9}],
            "bindings": [
                {"project_id": "RB-A", "source": "auto", "confidence": 0.9, "run_id": "RB-RUN-2"},
                {"project_id": "RB-B", "source": "manual", "confidence": 1.0, "run_id": ""},
            ],
        }},
    }, ensure_ascii=False), encoding="utf-8")
    rb_kw = dict(projects_json=rb_proj, projects_md=rb_md, ledger_path=rb_ledger)
    rb_prev = ab.rollback_run(preview=True, **rb_kw)
    assert rb_prev["ok"] and rb_prev["files"] == 1 and rb_prev["bindings"] == 1, rb_prev
    rb_preview_doc = json.loads(rb_proj.read_text(encoding="utf-8"))
    assert str(rb_file) in {p["id"]: p for p in rb_preview_doc["projects"]}["RB-A"]["attachments"], rb_preview_doc

    rb_res = ab.rollback_run(**rb_kw)
    assert rb_res["files"] == 1 and rb_res["cards"] == 1 and rb_res["bindings"] == 1, rb_res
    rb_doc = json.loads(rb_proj.read_text(encoding="utf-8"))
    rb_by_id = {p["id"]: p for p in rb_doc["projects"]}
    assert rb_by_id["RB-A"]["attachments"] == [], rb_by_id["RB-A"]
    assert str(rb_file) in rb_by_id["RB-B"]["attachments"], rb_by_id["RB-B"]
    rb_led = json.loads(rb_ledger.read_text(encoding="utf-8"))
    rb_entry = rb_led["files"][rb_sha]
    assert rb_entry["status"] == "manual", rb_entry
    assert [b["project_id"] for b in rb_entry["bindings"]] == ["RB-B"], rb_entry["bindings"]
    assert rb_led["runs"][-1].get("rolled_back_at"), rb_led["runs"]
    assert ab.rollback_run(**rb_kw).get("already") is True
    rb_rejudge = ab.run_binding([{
        "chat": "C", "time": "t", "sender": "s", "filename": "rb.docx",
        "local_path": str(rb_file), "eligible": True, "sha256": rb_sha, "preview": "p",
    }], [], llm_call=lambda _p: (True, json.dumps({"bindings": [
        {"file_ref": "F1", "candidates": [{"project_id": "RB-B", "confidence": 0.9, "reason": "回退后重判"}]}
    ]}, ensure_ascii=False)), run_id="RB-RUN-3", **rb_kw)
    assert rb_rejudge["attempted"] == 1, rb_rejudge
    rb_led2 = json.loads(rb_ledger.read_text(encoding="utf-8"))
    assert rb_led2["files"][rb_sha]["last_run"] == "RB-RUN-3" and not rb_led2["files"][rb_sha].get("rolled_back_at"), rb_led2["files"][rb_sha]
    print("4c. ATTACHMENT_BINDING_ROLLBACK_OK")

    # 5. Live HTTP checks
    with urllib.request.urlopen(f"{BASE_URL}/", timeout=10) as resp:
        assert resp.status == 200
    st, logs_res = get_json("/api/wechat/recent-logs")
    assert st == 200 and logs_res.get("ok")
    for lg in logs_res.get("logs", []):
        assert "zhaoqing" not in (lg.get("md_path") or "").lower()

    st, sync_st = get_json("/api/sync/status")
    assert st == 200 and sync_st.get("ok") is True, sync_st
    for req_key in ("remote_refreshing", "revision", "drive_sync", "source_sync"):
        assert req_key in sync_st, f"Missing {req_key} in /api/sync/status: {sync_st}"

    st, models_res = get_json("/api/orca/models")
    assert st == 200 and models_res.get("ok") and models_res.get("agents"), models_res

    t0 = time.perf_counter()
    st, ov = get_json("/api/overview?refresh=0")
    ov_elapsed = time.perf_counter() - t0
    assert st == 200
    assert ov_elapsed < 2.0, f"/api/overview?refresh=0 took too long: {ov_elapsed:.3f}s"
    assert isinstance(ov.get("sync_meta"), dict), ov.get("sync_meta")
    assert ov.get("pachat_groups") == []
    assert ov.get("drive_sync", {}).get("state") == "disabled"
    assert ov.get("calendar_events") == [] and ov.get("tasks", {}).get("items") == []
    assert isinstance(ov.get("projects"), list)
    print(f"5. LIVE_OVERVIEW_OK elapsed={ov_elapsed:.3f}s pachat_groups={len(ov['pachat_groups'])} projects={len(ov['projects'])}")

    # 6. Workspace card + dispatch history (generated vs final prompt) + full cleanup
    temp_pid = "SMOKE-TEST-9991"
    dispatch_id = None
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
        assert st == 200 and up.get("ok") and up.get("drive_sync") == "disabled", up
        assert isinstance(up.get("project"), dict) and up["project"].get("id") == temp_pid, up
        state_dir = BASE_DIR / ".workbench-test" / str(PORT) / "01_state"
        markdown = (state_dir / "ACTIVE_PROJECTS.md").read_text(encoding="utf-8")
        assert "[Agent|" in markdown and "[\u4eba|" in markdown, markdown
        assert "- **\u6b65\u9aa4\u5173\u7cfb**\uff1a" in markdown and "- **\u5361\u70b9**\uff1a" in markdown, markdown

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
            "channel": "direct_chat", "objective": "", "selected_node_ids": ["N1"],
        })
        assert st == 200 and scoped_prompt.get("scoped") is True, scoped_prompt
        assert scoped_prompt.get("scoped_node_ids") == ["N1"], scoped_prompt
        prompt = scoped_prompt.get("prompt", "")
        for required in ("prepare alpha file", "missing alpha data", "\u4e00\u3001\u6838\u5fc3\u76ee\u6807", "\u4e8c\u3001\u4e8b\u52a1\u5f53\u524d\u72b6\u6001\u4e0e\u80cc\u666f", "\u4e09\u3001", "\u56db\u3001", "\u4e94\u3001"):
            assert required in prompt, required
        for forbidden in ("write beta report", "pending beta review", "send final to Alex", "WHOLE_GOAL_SENTINEL"):
            assert forbidden not in prompt, forbidden
        invalid_req = urllib.request.Request(
            f"{BASE_URL}/api/llm/generate-prompt",
            data=json.dumps({"project_id": temp_pid, "agents": ["Antigravity"], "channel": "direct_chat", "selected_node_ids": ["NOT_EXIST"]}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            urllib.request.urlopen(invalid_req, timeout=20)
            raise AssertionError("invalid selected node ID must return HTTP 400")
        except urllib.error.HTTPError as err:
            assert err.code == 400, err.code

        st, plan_prompt = post_json("/api/llm/generate-prompt", {
            "project_id": temp_pid, "agents": ["Antigravity"], "lead_agent": "Antigravity",
            "channel": "direct_chat", "objective": "", "selected_node_ids": ["N1"],
            "plan_mode": True,
        })
        assert st == 200 and plan_prompt.get("plan_mode") is True, plan_prompt
        assert "先做 Plan" in plan_prompt.get("prompt", "") and "人工审批通过后再正式执行" in plan_prompt.get("prompt", "")
        print(f"6a. HTTP_SCOPE_AND_RECONCILE_OK mode={scoped_prompt.get('mode')} plan_mode_verified=True")

        st, up2 = post_json("/api/projects/upsert", {
            "action": "update",
            "id": temp_pid,
            "status": "done",
        })
        assert st == 200 and up2.get("ok") and isinstance(up2.get("project"), dict), up2
        assert up2["project"].get("status") == "done", up2

        st, dlog = post_json("/api/dispatch/log", {
            "project_id": temp_pid,
            "channel": "direct_chat",
            "agents": ["Antigravity"],
            "generated_prompt": "AI_DRAFT_PROMPT",
            "final_prompt": "USER_EDITED_FINAL_PROMPT",
            "sync_drive": False,
            "source": "smoke_test",
        })
        assert st == 200 and dlog.get("ok") and dlog["item"]["user_edited"] is True, dlog
        dispatch_id = dlog["item"]["id"]

        st, hist = get_json(f"/api/dispatch/history?project_id={temp_pid}")
        assert st == 200 and any(it.get("id") == dispatch_id and it.get("user_edited") is True for it in hist.get("items", []))

        st, del_res = post_json("/api/projects/upsert", {"action": "delete", "id": temp_pid})
        assert st == 200 and del_res.get("ok") and del_res.get("deleted_id") == temp_pid, del_res
        print("6. WORKSPACE_AND_DISPATCH_LOG_OK")
    finally:
        # Clean up test card
        try:
            post_json("/api/projects/upsert", {"action": "delete", "id": temp_pid})
        except Exception:
            pass
        # Clean up test record from 05_dispatch_logs/
        d_dir = BASE_DIR / ".workbench-test" / str(PORT) / "05_dispatch_logs"
        jsonl = d_dir / "dispatch_history.jsonl"
        if jsonl.exists():
            kept = [ln for ln in jsonl.read_text(encoding="utf-8").splitlines() if temp_pid not in ln and (not dispatch_id or dispatch_id not in ln)]
            jsonl.write_text(("\n".join(kept) + "\n") if kept else "", encoding="utf-8")
        month_md = d_dir / f"{dt.datetime.now().strftime('%Y-%m')}_dispatch_log.md"
        if month_md.exists() and dispatch_id:
            txt = month_md.read_text(encoding="utf-8")
            cleaned = re.sub(rf"## [^\n]*{re.escape(dispatch_id)}[\s\S]*?(?=\n## |\Z)", "", txt)
            month_md.write_text(cleaned.strip() + "\n\n", encoding="utf-8")

    # 7. 绑定台账 HTTP 接口（GET 列表 + POST 人工绑定），含清理
    live_pid = "SMOKE-BIND-9992"
    live_dir = srv.DATA_DIR / "02_inbox" / "wechat"
    live_dir.mkdir(parents=True, exist_ok=True)
    live_ledger = live_dir / "_bindings.json"
    live_file = Path(tempfile.mkdtemp(prefix="wb_bind_live_")) / "live.docx"
    live_file.write_text("x", encoding="utf-8")
    live_ledger.write_text(json.dumps({
        "version": "1.0", "runs": [], "files": {"3" * 64: {
            "sha256": "3" * 64, "filename": "live.docx", "chat": "C", "sender": "s", "time": "t",
            "local_path": str(live_file), "status": "pending", "bindings": [], "candidates": [],
            "last_run": "smoke", "last_run_at": dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        }},
    }, ensure_ascii=False), encoding="utf-8")
    try:
        st, bind_list = get_json("/api/attachments/bindings?status=pending")
        assert st == 200 and bind_list.get("ok"), bind_list
        assert any(it.get("filename") == "live.docx" for it in bind_list.get("items", [])), bind_list
        st, up_bind = post_json("/api/projects/upsert", {
            "action": "create", "id": live_pid, "name": "__SMOKE_BIND_CARD__", "category": "workbench",
        })
        assert st == 200 and up_bind.get("ok"), up_bind
        st, applied = post_json("/api/attachments/bindings/apply", {"sha256": "3" * 64, "project_id": live_pid})
        assert st == 200 and applied.get("ok") and applied.get("applied") == [live_pid], applied
        st, ov_bind = get_json("/api/overview?refresh=0")
        bind_card = next((p for p in ov_bind.get("projects", []) if p.get("id") == live_pid), None)
        assert bind_card and str(live_file) in (bind_card.get("attachments") or []), bind_card
        st, manual_list = get_json("/api/attachments/bindings?status=manual")
        assert any(it.get("status") == "manual" for it in manual_list.get("items", [])), manual_list
        try:
            post_json("/api/attachments/bindings/apply", {"sha256": "9" * 64, "project_id": live_pid})
            raise AssertionError("台账缺失的文件绑定必须返回 HTTP 400")
        except urllib.error.HTTPError as err:
            assert err.code == 400, err.code
        print("7. ATTACHMENT_BINDING_API_OK")

        # 7b. 回退本期自动绑定（preview 不写盘；二次调用幂等）
        rb_pid = "SMOKE-BIND-RB"
        rb_live = Path(tempfile.mkdtemp(prefix="wb_rb_live_")) / "rb_live.docx"
        rb_live.write_text("x", encoding="utf-8")
        try:
            st, up_rb = post_json("/api/projects/upsert", {
                "action": "create", "id": rb_pid, "name": "__SMOKE_RB_CARD__", "category": "workbench",
                "attachments": [str(rb_live)],
            })
            assert st == 200 and up_rb.get("ok"), up_rb
            live_ledger.write_text(json.dumps({
                "version": "1.0", "runs": [{"run_id": "SMOKE-RUN-RB", "at": "t"}],
                "files": {"4" * 64: {
                    "sha256": "4" * 64, "filename": "rb_live.docx", "chat": "C", "sender": "s", "time": "t",
                    "local_path": str(rb_live), "status": "auto", "last_run": "SMOKE-RUN-RB",
                    "candidates": [{"project_id": rb_pid, "confidence": 0.9}],
                    "bindings": [{"project_id": rb_pid, "source": "auto", "confidence": 0.9, "run_id": "SMOKE-RUN-RB"}],
                }},
            }, ensure_ascii=False), encoding="utf-8")
            st, rb_prev = post_json("/api/attachments/bindings/rollback", {"preview": True})
            assert st == 200 and rb_prev["files"] == 1 and rb_prev["bindings"] == 1, rb_prev
            st, ov_pre = get_json("/api/overview?refresh=0")
            pre_card = next((p for p in ov_pre.get("projects", []) if p.get("id") == rb_pid), None)
            assert pre_card and str(rb_live) in (pre_card.get("attachments") or []), pre_card
            st, rb_res = post_json("/api/attachments/bindings/rollback", {})
            assert st == 200 and rb_res["files"] == 1 and rb_res["cards"] == 1, rb_res
            st, ov_rb = get_json("/api/overview?refresh=0")
            post_card = next((p for p in ov_rb.get("projects", []) if p.get("id") == rb_pid), None)
            assert post_card and str(rb_live) not in (post_card.get("attachments") or []), post_card
            st, rb_again = post_json("/api/attachments/bindings/rollback", {})
            assert rb_again.get("already") is True, rb_again
            print("7b. ATTACHMENT_BINDING_ROLLBACK_API_OK")
        finally:
            try:
                post_json("/api/projects/upsert", {"action": "delete", "id": rb_pid})
            except Exception:
                pass
    finally:
        try:
            post_json("/api/projects/upsert", {"action": "delete", "id": live_pid})
        except Exception:
            pass
        live_ledger.unlink(missing_ok=True)

    print("SMOKE_TEST_ALL_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
