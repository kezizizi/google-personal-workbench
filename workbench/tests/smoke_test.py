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
    with urllib.request.urlopen(req, timeout=20) as resp:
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
    html = (WORKBENCH_DIR / "static" / "index.html").read_text(encoding="utf-8")
    js = (WORKBENCH_DIR / "static" / "app.js").read_text(encoding="utf-8")
    ids = sorted(set(re.findall(r'\$\(\s*"([a-zA-Z0-9_-]+)"\s*\)', js)))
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
    print("4. WECHAT_LOCK_OK")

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
        })
        assert st == 200 and up.get("ok") and up.get("drive_sync") == "disabled", up
        assert isinstance(up.get("project"), dict) and up["project"].get("id") == temp_pid, up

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

    print("SMOKE_TEST_ALL_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
