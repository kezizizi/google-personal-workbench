"""Exercise source selection and the restricted launch via repository fake assistants."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assistant_chat import _run_chat_turn
from config import DATA_DIR
from llm_service import call_llm_with_meta
from model_sources import call_conversation_tool, clear_conversation, shutdown
from onboarding_preferences import save_step
from workbench_tools import ToolError
from workbench_mcp import handle_rpc


def main():
    with TemporaryDirectory(dir=DATA_DIR) as directory:
        record = Path(directory) / "launches.jsonl"
        os.environ.update(WORKBENCH_TEST_FAKE_ASSISTANT="1", FAKE_ASSISTANT_RECORD=str(record))
        try:
            save_step("model-sources", {"conversation_model_source": "claude", "background_model_source": "codex"})
            ok, reply, *_ = _run_chat_turn([], "first")
            assert ok and reply == "claude fixture", reply
            history = [{"role": "user", "content": "first"}, {"role": "assistant", "content": reply}]
            assert _run_chat_turn(history, "second")[0]
            assert call_llm_with_meta("background", timeout=5)[:2] == (True, "codex fixture")
            save_step("model-sources", {"conversation_model_source": "codex", "background_model_source": "follow"})
            ok, reply, *_ = _run_chat_turn([], "third")
            assert ok and reply == "codex fixture", reply
            history = [{"role": "user", "content": "third"}, {"role": "assistant", "content": reply}]
            assert _run_chat_turn(history, "fourth")[0]
            assert call_llm_with_meta("background", timeout=5)[:2] == (True, "codex fixture")
            launches = [json.loads(row) for row in record.read_text(encoding="utf-8").splitlines()]
            assert [row["kind"] for row in launches] == ["claude", "codex", "codex", "codex", "codex"]
            assert all(row["empty_cwd"] and Path(row["cwd"]).is_relative_to(DATA_DIR) for row in launches)
            assert {"--tools=", "--strict-mcp-config", "dontAsk", "mcp__workbench__*"} <= set(launches[0]["argv"])
            assert launches[0]["mcp_config"]["mcpServers"].keys() == {"workbench"}
            mcp_env = launches[0]["mcp_config"]["mcpServers"]["workbench"]["env"]
            with patch.dict(os.environ, mcp_env):
                catalog = handle_rpc({"id": 1, "method": "tools/list"})
            tools = {tool["name"] for tool in catalog["result"]["tools"]}
            assert "save_memory" in tools and "end_dispatch" not in tools
            try:
                call_conversation_tool(mcp_env["WORKBENCH_GRANT_TOKEN"], "save_memory", {}, "fixture")
            except ToolError as exc:
                assert exc.code == "invalid_grant"
            else:
                raise AssertionError("A finished model turn retained its tool grant")
            for launch in launches[1:]:
                argv = launch["argv"]
                disabled = {name for flag, name in zip(argv, argv[1:]) if flag == "--disable"}
                assert {"shell_tool", "apps", "browser_use", "computer_use"} <= disabled
                assert {"--ignore-user-config", 'sandbox_mode="read-only"', 'web_search="disabled"'} <= set(argv)
            assert "resume" in launches[3]["argv"] and "--ephemeral" in launches[4]["argv"]
            assert not any("mcp_servers.workbench" in arg for arg in launches[4]["argv"])
            fake_api = Path(directory) / "api.json"
            fake_api.write_text('[{"text":"api fixture"}]', encoding="utf-8")
            os.environ["WORKBENCH_FAKE_MODEL_SCRIPT"] = str(fake_api)
            save_step("model-sources", {"conversation_model_source": "codex", "background_model_source": "api"})
            assert call_llm_with_meta("api background", timeout=5)[:2] == (True, "api fixture")
            clear_conversation()
        finally:
            shutdown()


if __name__ == "__main__":
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    main()
