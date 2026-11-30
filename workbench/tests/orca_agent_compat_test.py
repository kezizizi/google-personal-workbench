"""Synthetic coverage for Orca agent/channel compatibility (no real launches)."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))


def fake_run(ids, ok=True, error=""):
    import json

    def run(cmd, **kwargs):
        assert cmd[1:3] == ["agent", "installed"], cmd
        if ok:
            return 0, json.dumps({"ok": True, "result": {"agents": [
                {"id": item, "name": item} for item in ids]}}), ""
        return 1, "", error

    return run


def compat(ids, ok=True, error=""):
    import orca_service

    with patch.object(orca_service, "get_orca_bin", return_value="synthetic-orca"), \
            patch.object(orca_service, "run_cmd", side_effect=fake_run(ids, ok, error)), \
            patch.object(orca_service, "_ORCA_VERSION_CACHE", {"synthetic-orca": "1.4.280"}):
        return orca_service.get_orca_agent_compat(force=True)


def main():
    import config
    import onboarding
    import orca_service

    assert config.TEST_MODE and config.WORKBENCH_PROFILE == "private"

    # 1. 旧设置值兼容：Claude Code 归一到 Claude，且不重复。
    assert onboarding.normalize_assistant_keys(
        ["Claude Code", "Claude", "Codex CLI", "Claude Code"]
    ) == ["Claude", "Codex CLI"]
    assert "Claude Code" not in onboarding.PUBLIC_ASSISTANTS
    assert "Claude" in onboarding.PUBLIC_ASSISTANTS

    # 2. 审计映射：Claude/Cursor/Kimi 已接入直发；未接入的仍报「未接入」，不当成可用。
    assert orca_service.resolve_orca_target_agent("Claude", ["Claude"])[0] == "Claude"
    assert orca_service.resolve_orca_target_agent("Cursor", ["Cursor"])[0] == "Cursor"
    assert orca_service.resolve_orca_target_agent("Kimi", ["Kimi"])[0] == "Kimi"
    assert config.ORCA_AGENT_ID_MAP["Cursor"] == "cursor"
    assert config.ORCA_AGENT_ID_MAP["Kimi"] == "kimi"
    assert orca_service.resolve_orca_target_agent("", ["ChatGPT"])[0] == ""

    # 3. 运行时判定：Orca 报告 claude 才可用；缺失是不可用，探测失败是无法确认。
    all_ids = ["claude", "codex", "antigravity", "dsh", "cursor", "kimi"]
    doc = compat(all_ids)
    assert doc["available"] == ["Codex", "Antigravity", "DeepSeek", "Claude", "Cursor", "Kimi"], doc["available"]
    assert doc["agents"]["Claude"]["state"] == orca_service.COMPAT_AVAILABLE
    assert doc["agents"]["Cursor"]["state"] == orca_service.COMPAT_AVAILABLE
    assert doc["agents"]["Kimi"]["state"] == orca_service.COMPAT_AVAILABLE
    assert doc["agents"]["Gemini"]["state"] == orca_service.COMPAT_UNSUPPORTED
    assert "本机 Agent 聊天框" in doc["agents"]["Gemini"]["alternative_channels"]

    # 本机没订阅/没装：Cursor/Kimi 必须报“已支持但本机未安装”，不是“工作台未接入”。
    missing = compat(["codex", "antigravity", "dsh", "claude"])
    assert missing["agents"]["Claude"]["state"] == orca_service.COMPAT_AVAILABLE
    assert missing["agents"]["Cursor"]["state"] == orca_service.COMPAT_NOT_INSTALLED
    assert missing["agents"]["Kimi"]["state"] == orca_service.COMPAT_NOT_INSTALLED
    for name, cli in (("Cursor", "cursor-agent"), ("Kimi", "kimi")):
        reason = missing["agents"][name]["reason"]
        assert "Orca 与工作台已支持" in reason, reason
        assert "未列出 " + config.ORCA_AGENT_ID_MAP[name] in reason, reason
        assert cli in reason, reason
        assert "工作台还没有接入" not in reason, reason
        assert name not in missing["available"]
    assert "工作台还没有接入" in missing["agents"]["Gemini"]["reason"]

    broken = compat([], ok=False, error="runtime not ready")
    assert broken["agents"]["Claude"]["state"] == orca_service.COMPAT_UNKNOWN
    assert broken["available"] == []
    assert "无法确认" in broken["agents"]["Claude"]["reason"]

    # 4. 派单闸门：只有 available 放行；未安装/unknown 都必须被拦下并说明。
    assert orca_service.dispatch_block_reason("Claude", doc) == ""
    assert orca_service.dispatch_block_reason("Cursor", doc) == ""
    blocked = orca_service.dispatch_block_reason("Claude", broken)
    assert blocked and "本次没有启动任何 Agent" in blocked
    assert orca_service.dispatch_block_reason("Gemini", doc)
    not_installed = orca_service.dispatch_block_reason("Kimi", missing)
    assert "本机当前未安装" in not_installed and "本次没有启动任何 Agent" in not_installed

    # 4b. 真实入口闸门：已支持但本机未安装时，/api/dispatch/orca 在启动前返回 400，
    #     只做 agent installed 探测，不调用 agent launch / repo add。
    import tempfile
    ws = tempfile.mkdtemp(prefix="orca-compat-block-")
    calls = []

    def dispatch_run(cmd, **kwargs):
        calls.append(list(cmd))
        return fake_run(all_ids_for_dispatch)(cmd, **kwargs)

    all_ids_for_dispatch = ["claude", "codex", "antigravity", "dsh"]
    with patch.object(orca_service, "get_orca_bin", return_value="synthetic-orca"), \
            patch.object(orca_service, "run_cmd", side_effect=dispatch_run), \
            patch.object(orca_service, "_ensure_orca_runtime", return_value=None), \
            patch.object(orca_service, "TEST_MODE", False):
        status, payload = orca_service.send_orca_dispatch({
            "workspace_dir": ws,
            "agents": ["Cursor"],
            "lead_agent": "Cursor",
            "prompt": "synthetic block-canary",
        })
    assert status == 400, (status, payload)
    assert "已支持" in payload["error"] and "本机当前未安装" in payload["error"], payload
    assert payload["agent_compat"]["state"] == orca_service.COMPAT_NOT_INSTALLED
    assert calls and all(call[1:3] == ["agent", "installed"] for call in calls), calls
    assert not any(call[1:3] == ["agent", "launch"] for call in calls), calls

    # 5. 隔离 test-mode 默认禁止真派单，canary 仅限测试数据目录。
    with patch.dict(os.environ, {"WORKBENCH_TEST_ORCA_CANARY": ""}):
        assert not orca_service._test_canary_allowed(str(config.DATA_DIR))
    with patch.dict(os.environ, {"WORKBENCH_TEST_ORCA_CANARY": "1"}):
        assert orca_service._test_canary_allowed(str(config.DATA_DIR))
        assert not orca_service._test_canary_allowed(str(ROOT / "workbench"))
    with patch.object(orca_service, "TEST_MODE", False):
        with patch.dict(os.environ, {"WORKBENCH_TEST_ORCA_CANARY": "1"}):
            assert not orca_service._test_canary_allowed(str(config.DATA_DIR))

    # 6. 模型目录含 claude/cursor/kimi，且启动命令使用 orca agent launch。
    catalog = orca_service.get_orca_model_catalog(allow_discovery=False)
    assert catalog["agents"]["claude"]["label"] == "Claude", catalog["agents"].keys()
    assert catalog["agents"]["cursor"]["label"] == "Cursor", catalog["agents"].keys()
    assert catalog["agents"]["kimi"]["label"] == "Kimi", catalog["agents"].keys()
    cmd = orca_service.build_orca_launch_cmd(
        "orca.exe", "claude", "path:/tmp/synthetic", "CANARY", model="", effort="")
    assert cmd[:5] == ["orca.exe", "agent", "launch", "--agent", "claude"], cmd
    assert cmd[-1] == "--json"

    print("ORCA_AGENT_COMPAT_TEST_OK")


if __name__ == "__main__":
    main()
