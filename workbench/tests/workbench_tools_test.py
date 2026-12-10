"""Workbench Tool surface (ADR 0023): registry, Dispatch Grant, MCP JSON-RPC and the internal tool command.

Everything runs against an isolated Store, a temporary runtime directory and a loopback server on a
random port; no assistant CLI, model or network is used.
"""
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["WORKBENCH_MODE"] = "test"

import dispatch_grants  # noqa: E402
import server  # noqa: E402
import store_fixtures  # noqa: E402
import workbench_mcp as mcp  # noqa: E402
import workbench_tool  # noqa: E402
import workbench_tool_client as client  # noqa: E402
import workbench_tools as tools  # noqa: E402
from split_patch import patch_server  # noqa: E402

WORKBENCH = Path(__file__).resolve().parents[1]
DISPATCH_TOOLS = {"read_card", "read_schedule", "read_memory", "update_steps", "append_progress", "report_blocker",
                  "register_artifact", "ask_user", "end_dispatch", "propose_schedule"}


def card(card_id, *steps):
    nodes = [{"id": step, "text": f"Step {step}", "owner": "agent", "status": "todo", "blocker": ""}
             for step in steps]
    return {"id": card_id, "name": f"Card {card_id}", "goal": "Private goal", "status": "in_progress",
            "action_graph": {"version": 1, "nodes": nodes, "edges": []}}


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class ToolSurfaceTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(temp_directory()))
        stack.enter_context(store_fixtures.isolated_store(self.root / "store"))
        stack.enter_context(patch.object(dispatch_grants, "RUNTIME_DIR", self.root / "runtime"))
        store_fixtures.seed(projects={"projects": [card("P1", "N1", "N2"), card("P2", "M1")]})
        self.store = store_fixtures.default_store()
        self.grants = dispatch_grants.default_grants()
        self.now = 1_000_000.0
        stack.enter_context(patch.object(dispatch_grants.GrantStore, "_now", staticmethod(lambda: self.now)))
        self.token = self.grants.mint("DSP-1", "P1", ["N1"], agent="Codex")

    @contextmanager
    def service(self):
        with server.WorkbenchServer(("127.0.0.1", 0), server.WorkbenchHandler) as http:
            port = http.server_address[1]
            worker = threading.Thread(target=http.serve_forever, daemon=True)
            worker.start()
            try:
                with patch_server("PORT", port):
                    yield port
            finally:
                http.shutdown()
                worker.join()

    def rpc(self, port, method, token=None, **params):
        response = mcp.handle_rpc({"jsonrpc": "2.0", "id": 7, "method": method, "params": params},
                                  port=port, token=token or self.token)
        self.assertEqual((response["jsonrpc"], response["id"]), ("2.0", 7))
        return response

    def call(self, port, name, token=None, **arguments):
        """Call through MCP JSON-RPC; returns (is_error, payload)."""
        result = self.rpc(port, "tools/call", token, name=name, arguments=arguments)["result"]
        return bool(result.get("isError")), json.loads(result["content"][0]["text"])

    def cli(self, port, *argv, token=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = workbench_tool.main(["--port", str(port), "--token", token or self.token, *argv])
        return code, (json.loads(out.getvalue()) if out.getvalue() else None), \
            (json.loads(err.getvalue()) if err.getvalue() else None)

    # ------------------------------------------------------------ 工具列表

    def test_tool_list_is_one_table_offline_and_scoped(self):
        offline = free_port()
        listed = self.rpc(offline, "tools/list")["result"]["tools"]  # 离线也能列出，不连工作台
        self.assertEqual({tool["name"] for tool in listed}, DISPATCH_TOOLS)
        for tool in listed:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertIs(tool["inputSchema"]["additionalProperties"], False)
            self.assertTrue(tool["description"])
        by_name = {tool["name"]: tool for tool in listed}
        self.assertIn("call_id", by_name["update_steps"]["inputSchema"]["properties"])
        self.assertNotIn("call_id", by_name["read_card"]["inputSchema"]["properties"])
        code, listing, _ = self.cli(offline, "list")
        self.assertEqual((code, {tool["name"] for tool in listing["tools"]}), (0, DISPATCH_TOOLS))
        # 内置助手用同一张表，但看到的是自己授权范围内的工具。
        import assistant_chat  # noqa: F401  注册内置助手工具

        assistant = {tool.name for tool in tools.tools_for({tools.SCOPE_ASSISTANT})}
        self.assertTrue({"list_cards", "get_card_detail", "update_card", "read_memory", "read_schedule"} <= assistant)
        self.assertFalse(assistant & {"update_steps", "end_dispatch", "ask_user"})
        self.assertFalse({tool.name for tool in tools.tools_for(tools.DISPATCH_SCOPES)} - DISPATCH_TOOLS
                         - {"list_cards"} - assistant)
        missing = self.rpc(offline, "tools/call", name="update_card", arguments={})
        self.assertEqual(missing["error"]["code"], -32601)  # 助手专属工具对派单授权不可见

    def test_validator_rejects_bad_arguments(self):
        schema = tools.get("update_steps").schema
        for bad in ({}, {"steps": "N1"}, {"steps": [{"id": "N1", "status": "finished"}]},
                    {"steps": [{"id": "N1", "extra": 1}]}, {"steps": [{"id": 1}]}, {"steps": [], "x": 1}):
            with self.subTest(bad=bad), self.assertRaises(tools.ToolError) as caught:
                tools.validate(schema, bad)
            self.assertEqual(caught.exception.code, "invalid_arguments")
        with self.assertRaises(tools.ToolError):
            tools.validate(tools.get("read_schedule").schema, {"days": True})

    # ------------------------------------------------------------ 授权范围

    def test_scope_is_the_dispatch_card_and_selected_steps(self):
        with self.service() as port:
            failed, read = self.call(port, "read_card")
            self.assertFalse(failed)
            self.assertEqual(read["card"]["id"], "P1")
            self.assertEqual([step["id"] for step in read["card"]["selected_steps"]], ["N1"])
            self.assertNotIn("goal", read["card"])
            self.assertEqual(read["selected_step_ids"], ["N1"])
            for name, arguments in (("update_steps", {"steps": [{"id": "N2", "status": "done"}]}),
                                    ("update_steps", {"steps": [{"id": "N1", "status": "done"}, {"id": "N2"}]}),
                                    ("report_blocker", {"step_id": "N2", "blocker": "stuck"})):
                failed, payload = self.call(port, name, **arguments)
                self.assertTrue(failed, arguments)
                self.assertEqual(payload["code"], "out_of_scope")
            self.assertEqual(self.store.list_verifications(), [])  # 越界的一条也没有写入
            failed, payload = self.call(port, "update_steps", steps=[{"id": "N1", "status": "done"}])
            self.assertFalse(failed, payload)
            self.assertTrue(payload["pending_verification"])
            # 工具参数里没有“换一张卡”的入口：card_id 之类参数一律被拒绝。
            failed, payload = self.call(port, "append_progress", progress="x", card_id="P2")
            self.assertEqual((failed, payload["code"]), (True, "invalid_arguments"))
            code, _, error = self.cli(port, "call", "update_steps", "--args",
                                      json.dumps({"steps": [{"id": "N2", "status": "done"}]}))
            self.assertEqual((code, error["code"]), (1, "out_of_scope"))
        # 回写只登记待核验，卡片不变；动态里有一条助手提议。
        saved = {node["id"]: node for node in store_fixtures.cards()[0]["action_graph"]["nodes"]}
        self.assertEqual(saved["N1"]["status"], "todo")
        self.assertEqual(len(self.store.list_verifications(card_id="P1", dispatch_id="DSP-1")), 1)
        actors = {(row["actor"]["kind"], row["actor"]["name"], row["actor"]["dispatch_id"])
                  for row in self.store.list_activity(card_id="P1")}
        self.assertIn(("assistant", "Codex", "DSP-1"), actors)

    def test_unscoped_grant_covers_the_whole_card_but_never_another_card(self):
        token = self.grants.mint("DSP-2", "P2", [], agent="Claude")
        with self.service() as port:
            _, read = self.call(port, "read_card", token=token)
            self.assertEqual(read["card"]["id"], "P2")
            failed, payload = self.call(port, "update_steps", token=token, steps=[{"id": "M1", "status": "done"}])
            self.assertFalse(failed, payload)
            failed, payload = self.call(port, "update_steps", token=token, steps=[{"id": "N1", "status": "done"}])
            self.assertTrue(failed)  # N1 属于 P1，在 P2 上不存在
        self.assertEqual({row["card_id"] for row in self.store.list_verifications()}, {"P2"})

    def test_tools_map_onto_existing_records(self):
        with self.service() as port:
            outputs = {
                "progress": self.call(port, "append_progress", progress="Checked", status="in_progress"),
                "blocker": self.call(port, "report_blocker", blocker="No access"),
                "step_blocker": self.call(port, "report_blocker", blocker="Waiting", step_id="N1"),
                "artifact": self.call(port, "register_artifact", path="C:/work/out.md", description="报告"),
                "ask": self.call(port, "ask_user", question="用哪个版本？"),
                "schedule": self.call(port, "propose_schedule", summary="评审会", kind="event",
                                      start_at="2026-12-20T10:00"),
                "schedule_bad_kind": self.call(port, "propose_schedule", summary="x", kind="card"),
                "memory": self.call(port, "read_memory"),
                "calendar": self.call(port, "read_schedule", days=7),
            }
            self.assertTrue(all(not failed for key, (failed, _) in outputs.items() if key != "schedule_bad_kind"),
                            outputs)
            self.assertTrue(outputs["schedule_bad_kind"][0])
            self.assertEqual(outputs["calendar"][1]["items"], [])
            self.assertIn("memory", outputs["memory"][1])
        summaries = sorted(row["summary"] for row in self.store.list_verifications())
        self.assertEqual(len(summaries), 4)
        attachments = [row["changes"].get("attachments") for row in self.store.list_verifications()]
        self.assertIn(["C:/work/out.md"], attachments)
        (candidate,) = self.store.list_candidates()
        self.assertEqual((candidate["summary"], candidate["kind"], candidate["target_project_id"], candidate["state"]),
                         ("评审会", "event", "P1", "pending"))
        asked = [row for row in self.store.list_activity(card_id="P1") if row["entity"] == "dispatch"]
        self.assertEqual([(row["action"], row["question"]) for row in asked], [("asked", "用哪个版本？")])

    # ------------------------------------------------------------ 令牌生命周期

    def test_invalid_expired_and_ended_grants_are_rejected(self):
        with self.service() as port:
            for token in ("pwg_" + "x" * 43, "not-a-token"):
                failed, payload = self.call(port, "read_card", token=token)
                self.assertEqual((failed, payload["code"]), (True, "invalid_grant"))
            self.now += 24 * 3600 + 1  # 到期时间兜底
            failed, payload = self.call(port, "read_card")
            self.assertEqual((failed, payload["code"]), (True, "grant_expired"))
            fresh = self.grants.mint("DSP-3", "P1", ["N1"], agent="Codex", ttl=60)
            self.assertFalse(self.call(port, "read_card", token=fresh)[0])
            self.assertEqual(self.grants.revoke("DSP-3", "ended_by_user"), 1)
            failed, payload = self.call(port, "read_card", token=fresh)
            self.assertEqual((failed, payload["code"]), (True, "grant_ended"))
            code, _, error = self.cli(port, "call", "read_card", token=fresh)
            self.assertEqual((code, error["code"]), (1, "grant_ended"))

    def test_end_dispatch_revokes_the_grant_and_a_retry_replays(self):
        with self.service() as port:
            first = self.call(port, "end_dispatch", summary="全部完成", call_id="end-1")
            self.assertEqual(first[1]["ended"], True)
            self.assertEqual(self.call(port, "end_dispatch", summary="全部完成", call_id="end-1"), first)
            failed, payload = self.call(port, "read_card")
            self.assertEqual((failed, payload["code"]), (True, "grant_ended"))
            failed, payload = self.call(port, "end_dispatch", summary="别的", call_id="end-1")
            self.assertEqual((failed, payload["code"]), (True, "call_id_conflict"))
        ended = [row for row in self.store.list_activity(card_id="P1") if row["entity"] == "dispatch"]
        self.assertEqual([row["action"] for row in ended], ["ended"])  # 重放没有重复记录

    def test_only_token_hashes_are_stored(self):
        text = (self.root / "runtime" / "dispatch-grants.json").read_text(encoding="utf-8")
        self.assertNotIn(self.token, text)
        self.assertIn(dispatch_grants._digest(self.token), text)

    # ------------------------------------------------------------ 幂等

    def test_call_id_makes_a_write_take_effect_once(self):
        with self.service() as port:
            results = [self.call(port, "append_progress", progress="Once", call_id="c-1") for _ in range(3)]
            self.assertEqual(results[0], results[1])
            self.assertEqual(results[1], results[2])
            self.assertEqual(len(self.store.list_verifications()), 1)
            failed, payload = self.call(port, "append_progress", progress="Different", call_id="c-1")
            self.assertEqual((failed, payload["code"]), (True, "call_id_conflict"))
            # 没有 call_id 的写入各自生效；内部命令用 --call-id。
            self.call(port, "append_progress", progress="No id")
            for _ in range(2):
                code, body, _ = self.cli(port, "call", "append_progress", "--args",
                                         json.dumps({"progress": "Via CLI"}), "--call-id", "cli-1")
                self.assertEqual(code, 0)
            self.assertEqual(len(self.store.list_verifications()), 3)
            # 失败的调用不占用编号，修正后可以用同一编号重试。
            failed, _ = self.call(port, "update_steps", steps=[{"id": "N2", "status": "done"}], call_id="c-2")
            self.assertTrue(failed)
            self.assertFalse(self.call(port, "update_steps", steps=[{"id": "N1", "status": "done"}], call_id="c-2")[0])

    def test_concurrent_retries_run_once(self):
        with self.service() as port:
            outcomes = []

            def attempt():
                outcomes.append(client.call_tool("append_progress", {"progress": "Race"}, port=port,
                                                 token=self.token, call_id="race-1"))

            threads = [threading.Thread(target=attempt) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len(outcomes), 6)
        self.assertEqual(len({json.dumps(item, sort_keys=True) for item in outcomes}), 1)
        self.assertEqual(len(self.store.list_verifications()), 1)

    # ------------------------------------------------------------ 认证与离线

    def test_route_needs_a_grant_not_a_page_token(self):
        with self.service() as port:
            def post(headers, body=None):
                import urllib.request

                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/tools/call", method="POST",
                    data=json.dumps(body or {"name": "read_memory", "arguments": {}}).encode(),
                    headers={"Content-Type": "application/json", **headers})
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                try:
                    with opener.open(request, timeout=10) as response:
                        return response.status
                except urllib.error.HTTPError as exc:
                    exc.close()
                    return exc.code

            self.assertEqual(post({}), 401)
            self.assertEqual(post({"X-CSRF-Token": server.CSRF_TOKEN}), 401)  # 页面令牌不能代替授权
            self.assertEqual(post({"Authorization": "Bearer nope"}), 401)
            self.assertEqual(post({"Authorization": f"Bearer {self.token}"}), 200)
            self.assertEqual(post({"Authorization": f"Bearer {self.token}"}, {"arguments": {}}), 400)
            self.assertEqual(post({"Authorization": f"Bearer {self.token}", "Origin": "http://evil.example"}), 403)

    def test_rejected_post_with_unread_body_still_gets_its_status(self):
        # 回归 #74：拒绝路径先回应、没读请求体就关连接，Windows 上客户端会收到连接中止而非状态码。
        big = {"name": "read_memory", "arguments": {"pad": "x" * 400_000}}
        with self.service() as port:
            for _ in range(40):
                for headers, want in (({"Origin": "http://evil.example", "Authorization": f"Bearer {self.token}"}, 403),
                                      ({}, 401), ({"X-CSRF-Token": "bad"}, 401)):
                    request = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/tools/call", method="POST", data=json.dumps(big).encode(),
                        headers={"Content-Type": "application/json", **headers})
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    try:
                        opener.open(request, timeout=10)
                        self.fail("expected rejection")
                    except urllib.error.HTTPError as exc:
                        exc.close()
                        self.assertEqual(exc.code, want)

    def test_offline_errors_clearly_and_writes_nothing(self):
        port = free_port()
        before = sorted(path.name for path in self.root.rglob("*"))
        failed, payload = self.call(port, "append_progress", progress="Lost")
        self.assertEqual((failed, payload["code"]), (True, "workbench_offline"))
        self.assertIn("工作台没有运行", payload["error"])
        self.assertIn("不会直接写文件", payload["error"])
        code, _, error = self.cli(port, "call", "append_progress", "--args", json.dumps({"progress": "Lost"}))
        self.assertEqual((code, error["code"]), (1, "workbench_offline"))
        self.assertEqual(sorted(path.name for path in self.root.rglob("*")), before)
        self.assertEqual(self.store.list_verifications(), [])

    def test_command_and_mcp_run_as_real_hidden_processes(self):
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with self.service() as port:
            env = {**os.environ, client.ENV_PORT: str(port), client.ENV_TOKEN: self.token}
            done = subprocess.run([sys.executable, str(WORKBENCH / "workbench_tool.py"), "call", "append_progress",
                                   "--args", '{"progress":"From process"}', "--call-id", "p-1"],
                                  env=env, capture_output=True, text=True, encoding="utf-8", timeout=60,
                                  creationflags=flags)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(json.loads(done.stdout)["result"]["pending_verification"])
            lines = "\n".join(json.dumps(message) for message in (
                {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "read_card", "arguments": {}}})) + "\n"
            served = subprocess.run([sys.executable, str(WORKBENCH / "workbench_mcp.py")], input=lines, env=env,
                                    capture_output=True, text=True, encoding="utf-8", timeout=60,
                                    creationflags=flags)
        replies = [json.loads(line) for line in served.stdout.splitlines()]
        self.assertEqual([reply["id"] for reply in replies], [1, 2, 3])
        self.assertEqual({tool["name"] for tool in replies[1]["result"]["tools"]}, DISPATCH_TOOLS)
        self.assertEqual(json.loads(replies[2]["result"]["content"][0]["text"])["card"]["id"], "P1")

    # ------------------------------------------------------------ 启动配置与助手配置

    def test_launch_specs_carry_the_grant_and_touch_no_config(self):
        spec = client.mcp_server_spec("pwg_demo", 18880)
        self.assertEqual(spec["command"], sys.executable)
        self.assertEqual(spec["env"], {client.ENV_PORT: "18880", client.ENV_TOKEN: "pwg_demo"})
        self.assertEqual(spec["args"], [str((WORKBENCH / "workbench_mcp.py").resolve())])
        command = client.tool_command("pwg_demo", 18880)
        self.assertEqual(command["args"], [str((WORKBENCH / "workbench_tool.py").resolve())])
        with patch.object(sys, "frozen", True, create=True):
            self.assertEqual(client.mcp_server_spec("t", 1)["args"], ["--mcp"])
            self.assertEqual(client.tool_command("t", 1)["args"], ["--tool"])

    def test_workbench_writes_no_assistant_config_files(self):
        # 助手自己的 MCP 配置只能经启动命令临时传入；唯一会写它们的是用户点击后的 assistant_connections。
        forbidden = (r"mcp_bindings", r"mcpServers", r"mcp_servers", r"\.claude\.json", r"\.mcp\.json")
        # 唯一例外是"助手连接"（ADR 0039）：只在用户点击时写助手配置，由 assistant_connections_test 守住。
        transport_keys = {"builtin_runner.py": (r"mcpServers", r"mcp_servers"), "agy_acp.py": (r"mcpServers",),
                          "assistant_connections.py": (r"mcpServers", r"mcp_servers", r"\.claude\.json")}
        offenders = []
        for path in sorted(WORKBENCH.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            # 内置执行器经 CLI 参数或 ACP 请求注入 MCP，使用原生传输字段。
            skipped = transport_keys.get(path.name, ())
            offenders += [f"{path.name}: {pattern}" for pattern in forbidden
                          if pattern not in skipped and re.search(pattern, text)]
        self.assertEqual(offenders, [])
        self.assertFalse((WORKBENCH / "mcp_bindings.py").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
