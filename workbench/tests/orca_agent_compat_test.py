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

    # 2. 审计映射：Claude 已接入直发；未接入的仍报「未接入」，不当成可用。
    assert orca_service.resolve_orca_target_agent("Claude", ["Claude"])[0] == "Claude"
    assert orca_service.resolve_orca_target_agent("", ["ChatGPT"])[0] == ""

    # 3. 运行时判定：Orca 报告 claude 才可用；缺失是不可用，探测失败是无法确认。
    all_ids = ["claude", "codex", "antigravity", "dsh"]
    doc = compat(all_ids)
    assert doc["available"] == ["Codex", "Antigravity", "DeepSeek", "Claude"], doc["available"]
    assert doc["agents"]["Claude"]["state"] == orca_service.COMPAT_AVAILABLE
    assert doc["agents"]["Gemini"]["state"] == orca_service.COMPAT_UNSUPPORTED
    assert "本机 Agent 聊天框" in doc["agents"]["Gemini"]["alternative_channels"]

    missing = compat(["codex", "antigravity", "dsh"])
    assert missing["agents"]["Claude"]["state"] == orca_service.COMPAT_UNAVAILABLE
    assert "未列出 claude" in missing["agents"]["Claude"]["reason"]
    assert "Claude" not in missing["available"]

    broken = compat([], ok=False, error="runtime not ready")
    assert broken["agents"]["Claude"]["state"] == orca_service.COMPAT_UNKNOWN
    assert broken["available"] == []
    assert "无法确认" in broken["agents"]["Claude"]["reason"]

    # 4. 派单闸门：只有 available 放行；unknown 必须被拦下并说明。
    assert orca_service.dispatch_block_reason("Claude", doc) == ""
    blocked = orca_service.dispatch_block_reason("Claude", broken)
    assert blocked and "本次没有启动任何 Agent" in blocked
    assert orca_service.dispatch_block_reason("Gemini", doc)

    # 5. 隔离 test-mode 默认禁止真派单，canary 仅限测试数据目录。
    with patch.dict(os.environ, {"WORKBENCH_TEST_ORCA_CANARY": ""}):
        assert not orca_service._test_canary_allowed(str(config.DATA_DIR))
    with patch.dict(os.environ, {"WORKBENCH_TEST_ORCA_CANARY": "1"}):
        assert orca_service._test_canary_allowed(str(config.DATA_DIR))
        assert not orca_service._test_canary_allowed(str(ROOT / "workbench"))
    with patch.object(orca_service, "TEST_MODE", False):
        with patch.dict(os.environ, {"WORKBENCH_TEST_ORCA_CANARY": "1"}):
            assert not orca_service._test_canary_allowed(str(config.DATA_DIR))

    # 6. 模型目录含 claude，且启动命令使用 orca agent launch。
    catalog = orca_service.get_orca_model_catalog(allow_discovery=False)
    assert catalog["agents"]["claude"]["label"] == "Claude", catalog["agents"].keys()
    cmd = orca_service.build_orca_launch_cmd(
        "orca.exe", "claude", "path:/tmp/synthetic", "CANARY", model="", effort="")
    assert cmd[:5] == ["orca.exe", "agent", "launch", "--agent", "claude"], cmd
    assert cmd[-1] == "--json"

    print("ORCA_AGENT_COMPAT_TEST_OK")


if __name__ == "__main__":
    main()
