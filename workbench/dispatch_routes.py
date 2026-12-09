"""Agent 会话（/api/sessions、/ws/events）、账号与端点的 HTTP 处理。"""

from __future__ import annotations

import json
import queue
import re
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

from config import DATA_DIR, LOCAL_AGENTS, LOGGER, TEST_MODE
from llm_service import build_scoped_dispatch_context
from agent_catalog import CHAT_AGENTS, canonical_agent_name
from execution_directory import validate_workspace
from session_manager import SessionManager
from dispatch_coordination import DispatchCoordination
from dispatch_brief import readiness
from dispatch_history import draft_record
from store import NotFound, Store
from store_routes import store_runtime
import onboarding
import ws_protocol
import workbench_runtime


_DISPATCH_RESOURCE = re.compile(r"/api/sessions(?:/([A-Za-z0-9_-]+)(?:/(.+))?)?\Z")


_DISPATCH_RUNTIME_LOCK = threading.Lock()


_DISPATCH_HEARTBEAT = 10


def _dispatch_runtime(http_server):
    with _DISPATCH_RUNTIME_LOCK:
        if not hasattr(http_server, "dispatch_runtime"):
            closing = getattr(http_server, "dispatch_closing", None)
            if closing is not None and closing.is_set():
                raise RuntimeError("Dispatch is shutting down")
            sessions = SessionManager(DATA_DIR)
            http_server.dispatch_coordination = DispatchCoordination(sessions, DATA_DIR)
            http_server.dispatch_runtime = sessions
        return http_server.dispatch_runtime


def _dispatch_text(body, key, default=""):
    value = body.get(key, default)
    if not isinstance(value, str) or any(
        0xD800 <= ord(char) <= 0xDFFF or char == "\x00" for char in value
    ):
        raise ValueError(f"{key} must be valid text without NUL")
    return value


def _dispatch_flag(body, key):
    value = body.get(key, False)
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be a boolean")
    return value


def _dispatch_strings(body, key, *, strip=True):
    values = body.get(key, [])
    if not isinstance(values, list):
        raise ValueError(f"{key} must be an array of strings")
    result = [_dispatch_text({key: item}, key) for item in values]
    if strip:
        result = [item.strip() for item in result]
    if not all(result):
        raise ValueError(f"{key} entries must be nonempty")
    return list(dict.fromkeys(result))


def _dispatch_agent(body, key, *, structured=False):
    agent = canonical_agent_name(_dispatch_text(body, key))
    if agent not in (CHAT_AGENTS if structured else LOCAL_AGENTS):
        raise ValueError(f"{key} must name a CLI agent from the Agent Catalog")
    return agent


def _dispatch_project(project_id):
    if not project_id:
        raise KeyError("Action Card not found")
    try:
        return Store().get_card_context(project_id)
    except NotFound as exc:
        raise KeyError("Action Card not found") from exc


def _dispatch_workspace(body):
    project_id = _dispatch_text(body, "project_id").strip()
    project = _dispatch_project(project_id) if project_id else None
    value = _dispatch_text(body, "workspace_dir").strip() or (project or {}).get("workspace_dir") or ""
    workspace = Path(value)
    if not workspace.is_absolute():
        raise ValueError("workspace_dir must be an existing absolute directory")
    try:
        workspace = validate_workspace(workspace)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise ValueError("workspace_dir must be an existing absolute directory") from exc
    return workspace, project_id or None, project


_DISPATCH_SCOPE_MARKER = "Work only on the selected Action Graph steps and their internal relations.\n"


def _dispatch_scoped_prompt(project, node_ids, prompt):
    if not node_ids:
        return prompt
    if project is None:
        raise ValueError("project_id is required for node_ids")
    _, scope, error = build_scoped_dispatch_context(project, node_ids)
    if error or set(scope["node_ids"]) != set(node_ids):
        raise ValueError(error or "One or more Action Graph nodes were not found")
    return (prompt + "\n" + _DISPATCH_SCOPE_MARKER
            + json.dumps({"steps": scope["nodes"], "relations": scope["edges"]}, ensure_ascii=False))


def _dispatch_frozen_scope(sessions, session, project=None):
    context = sessions.get_scope_context(session["session_id"])
    if context is not None:
        return context
    nodes = session.get("node_ids") or []
    if not nodes:
        return ""
    for turn in sessions.get_conversation(session["session_id"]):
        if _DISPATCH_SCOPE_MARKER in turn["prompt"]:
            suffix = turn["prompt"].rsplit(_DISPATCH_SCOPE_MARKER, 1)[1].lstrip()
            try:
                graph, _ = json.JSONDecoder().raw_decode(suffix)
            except ValueError:
                continue
            if (isinstance(graph, dict) and isinstance(graph.get("steps"), list) and isinstance(graph.get("relations"), list)
                    and all(isinstance(step, dict) and isinstance(step.get("id"), str) for step in graph["steps"])
                    and {step["id"] for step in graph["steps"]} == set(nodes)):
                return _DISPATCH_SCOPE_MARKER + json.dumps(graph, ensure_ascii=False)
    return _dispatch_scoped_prompt(project or _dispatch_project(session["project_id"]), nodes, "").strip()


def _dispatch_in_git_workspace(workspace):
    try:
        result = subprocess.run(
            ["git", "-C", str(workspace), "rev-parse", "--is-inside-work-tree"],
            capture_output=True, timeout=5, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.strip() == b"true"


def _dispatch_error(exc):
    if isinstance(exc, KeyError):
        return 404, {"error": "Dispatch resource not found", "code": "not_found"}
    if isinstance(exc, PermissionError):
        return 403, {"error": str(exc), "code": "forbidden"}
    if isinstance(exc, FileNotFoundError):
        return 404, {"error": str(exc), "code": "not_found"}
    if isinstance(exc, (ValueError, NotADirectoryError, RecursionError)):
        return 400, {"error": str(exc), "code": "invalid_request"}
    if isinstance(exc, RuntimeError):
        return 409, {"error": str(exc), "code": "conflict"}
    if isinstance(exc, subprocess.CalledProcessError):
        return 409, {"error": "Could not create an isolated Git worktree", "code": "conflict"}
    LOGGER.error("Dispatch operation failed", exc_info=exc)
    return 500, {"error": "Dispatch operation failed", "code": "internal_error"}


def _next_dispatch_events(events, stop, closing=None):
    """Yield queued events, or None on an idle connection's heartbeat interval."""
    deadline = time.monotonic() + _DISPATCH_HEARTBEAT
    while not stop.is_set() and (closing is None or not closing.is_set()):
        try:
            event = events.get_nowait()
            yield {**event, "type": "state_change"} if event["type"] == "state" else event
        except queue.Empty:
            pass
        if time.monotonic() >= deadline:
            deadline = time.monotonic() + _DISPATCH_HEARTBEAT
            yield None
        if events.empty():
            stop.wait(0.05)


class DispatchRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_dispatch_rest(self, path, body=None):
        match = _DISPATCH_RESOURCE.fullmatch(path)
        if not match:
            self.send_json(404, {"error": "Dispatch route not found", "code": "not_found"})
            return
        item_id, action = match.groups()
        try:
            sessions = _dispatch_runtime(self.server)
            if body is None and item_id and action == "conversation":
                status, payload = 200, {"turns": sessions.get_conversation(item_id)}
            elif body is None and item_id and action == "coordination":
                session = sessions.get_session(item_id)
                status, payload = 200, self.server.dispatch_coordination.get(session["coordination_id"])
            elif body is None and action is None:
                if item_id:
                    status, payload = 200, sessions.get_session(item_id)
                else:
                    query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    include_closed = (query.get("include_closed", ["0"])[0] or "").strip().lower() in {
                        "1", "true", "yes", "all",
                    }
                    raw_states = (query.get("states", query.get("state", [""]))[0] or "")
                    states = [item for item in re.split(r"[,\s]+", raw_states) if item]
                    items = sessions.list_sessions(
                        include_closed=include_closed, states=states or None,
                    )
                    if any(item.get("coordination_id") for item in items):
                        self.server.dispatch_coordination.label_worker_sessions(items)
                    payload = {"sessions": items}
                    status = 200
            elif body is not None:
                if TEST_MODE:
                    raise PermissionError("Test mode disables dispatch mutations")
                status, payload = self.dispatch_session_action(sessions, item_id, action, body)
            else:
                raise KeyError(path)
        except (KeyError, ValueError, RuntimeError, OSError, RecursionError, subprocess.SubprocessError) as exc:
            status, payload = _dispatch_error(exc)
        self.send_json(status, payload)

    def handle_endpoint_profiles(self, body=None):
        """Saved platform choices for DeepSeek: which subscription is billed."""
        try:
            sessions = _dispatch_runtime(self.server)
            endpoints = sessions.endpoints
            if body is None:
                result = endpoints.snapshot()
            else:
                if TEST_MODE:
                    raise PermissionError("隔离测试实例禁用本机端点变更")
                action = _dispatch_text(body, "action")
                if action == "save":
                    endpoints.save(_dispatch_text(body, "label"), _dispatch_text(body, "platform"),
                                   _dispatch_text(body, "base_url"), _dispatch_text(body, "model"),
                                   _dispatch_text(body, "key"))
                    result = endpoints.snapshot()
                elif action == "remove":
                    endpoints.remove(_dispatch_text(body, "profile"))
                    result = endpoints.snapshot()
                elif action == "switch":
                    result = sessions.switch_endpoint(_dispatch_text(body, "profile"), body.get("confirmation"))
                elif action == "refresh":
                    result = endpoints.snapshot(refresh=True)
                else:
                    raise KeyError(action)
            self.send_json(200, result)
        except (KeyError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            self.send_json(*_dispatch_error(exc))

    def handle_assistant_accounts(self, body=None):
        from assistant_accounts import PROVIDERS

        try:
            sessions = _dispatch_runtime(self.server)
            accounts = sessions.accounts
            if body is None:
                query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                names = set(query.get("agent", [])) & PROVIDERS
                if query.get("channel") == ["orca"]:
                    result = {name: {"active": "", "accounts": [], **accounts.status(name)}
                              for name in sorted(names)}
                else:
                    result = {name: accounts.snapshot(name) for name in sorted(names)}
            else:
                if TEST_MODE:
                    raise PermissionError("隔离测试实例禁用本机账号变更")
                action = _dispatch_text(body, "action")
                # Every account mutation names its assistant: switching decides
                # which subscription is billed, so the provider is never guessed.
                # `login` is Codex-only; `save` snapshots agy's current login.
                agent = canonical_agent_name(_dispatch_text(body, "agent", "Codex")) if "agent" in body else "Codex"
                if agent not in PROVIDERS:
                    raise ValueError(f"未知助手：{agent}")
                if action == "login":
                    if agent != "Codex":
                        raise ValueError(f"{agent} 没有工作台驱动的登录流程")
                    with accounts.lock:
                        result = {"account": accounts.login(_dispatch_text(body, "label"), _dispatch_text(body, "account"))}
                    result = accounts.snapshot("Codex")
                elif action == "save":
                    if agent != "Antigravity":
                        raise ValueError(f"{agent} 的账号由登录流程管理，无需保存当前登录")
                    accounts.antigravity_save(_dispatch_text(body, "label"))
                    result = accounts.snapshot("Antigravity")
                elif action == "switch":
                    result = sessions.switch_account(agent, _dispatch_text(body, "account"), body.get("confirmation"))
                elif action == "remove":
                    if agent == "Antigravity":
                        accounts.antigravity_remove(_dispatch_text(body, "account"))
                    else:
                        with accounts.lock:
                            accounts.remove_saved("Codex", _dispatch_text(body, "account"))
                    result = accounts.snapshot(agent)
                elif action == "refresh":
                    name = _dispatch_text(body, "agent")
                    if name not in PROVIDERS:
                        raise KeyError(name)
                    result = {name: accounts.snapshot(name, refresh=True)}
                else:
                    raise KeyError(action)
            self.send_json(200, result)
        except (KeyError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            self.send_json(*_dispatch_error(exc))

    def dispatch_session_action(self, sessions, session_id, action, body):
        if session_id is None:
            workspace, project_id, project = _dispatch_workspace(body)
            project_name = project.get("name") if project else None
            node_ids = _dispatch_strings(body, "node_ids")
            text = _dispatch_text(body, "prompt")
            scope_context = _dispatch_scoped_prompt(project, node_ids, "").strip()
            prompt = text + "\n" + scope_context if scope_context else text
            mode = _dispatch_text(body, "mode", "headless")
            if mode != "headless":
                raise ValueError("Only headless sessions are supported")
            conversation = _dispatch_flag(body, "conversation")
            agent = _dispatch_agent(body, "agent", structured=conversation)
            configured = {canonical_agent_name(key) for key in onboarding.settings().get("tools", [])}
            if conversation and agent not in configured:
                raise ValueError("请先在设置中选中此助手")
            record = None
            if project and "brief" in body:
                if readiness(project):
                    raise ValueError("请先保存卡片目标和完成标准")
                selected = set(node_ids)
                nodes = [node for node in project["action_graph"]["nodes"] if not selected or node["id"] in selected]
                record = {**draft_record(body), "submitted_prompt": text, "lead_agent": agent,
                          "agents": [agent], "category": project.get("category", ""),
                          "selected_node_ids": [node["id"] for node in nodes],
                          "selected_node_texts": [node["text"] for node in nodes],
                          "selected_skills": _dispatch_strings(body, "selected_skills")}
            if "assignments" in body:
                rows = body["assignments"]
                if not conversation or not project_id or not isinstance(rows, list) or not 2 <= len(rows) <= 6:
                    raise ValueError("多助手编排需要行动卡和至少两位执行助手")
                assignments = []
                options = {}
                for item in rows:
                    if not isinstance(item, dict):
                        raise ValueError("任务分工格式有误")
                    worker = _dispatch_agent(item, "agent", structured=True)
                    task = _dispatch_text(item, "task").strip()
                    if worker not in configured or not task or len(task) > 8000:
                        raise ValueError("任务分工须使用已选且支持卡内会话的助手，并填写任务")
                    assignments.append((worker, task))
                    model, effort = sessions.validate_options(
                        worker, _dispatch_text(item, "model"), _dispatch_text(item, "effort"), structured=True,
                    )
                    if model or effort:
                        options[worker] = {"model": model, "effort": effort}
                workers = {worker for worker, _ in assignments}
                if len(workers) != len(assignments) or agent not in workers:
                    raise ValueError("每位助手须有一项任务，编排助手须来自本次选项")
                isolate_requested = _dispatch_flag(body, "isolate_worktree")
                isolate = isolate_requested and _dispatch_in_git_workspace(workspace)
                if record is not None:
                    record["agents"] = [worker for worker, _ in assignments]
                return 201, self.server.dispatch_coordination.start(
                    workspace, project_id, node_ids, agent, assignments, prompt,
                    _dispatch_text(body, "request_id"), isolate, scope_context=scope_context,
                    project_name=project_name,
                    plan_mode=_dispatch_flag(body, "plan_mode"),
                    options=options,
                    **({"dispatch_record": record} if record is not None else {}),
                )
            return 201, sessions.start_session(
                agent, workspace, prompt,
                mode=mode, isolate_worktree=_dispatch_flag(body, "isolate_worktree"),
                plan_mode=_dispatch_flag(body, "plan_mode"), project_id=project_id, node_ids=node_ids,
                model=_dispatch_text(body, "model", "").strip() or None,
                effort=_dispatch_text(body, "effort", "").strip() or None,
                conversation=conversation, project_name=project_name, scope_context=scope_context,
                **({"dispatch_record": record} if record is not None else {}),
            )
        if action == "coordination/retry":
            session = sessions.get_session(session_id)
            configured = {canonical_agent_name(key) for key in onboarding.settings().get("tools", [])}
            task_number = body.get("task_number")
            if task_number is not None and (type(task_number) is not int or task_number < 1):
                raise ValueError("无效的任务编号。")
            return 200, self.server.dispatch_coordination.retry(session["coordination_id"], configured, task_number)
        if action == "coordination/approve":
            session = sessions.get_session(session_id)
            instructions = body.get("instructions")
            if instructions is not None and not isinstance(instructions, dict):
                raise ValueError("计划指令格式有误")
            return 200, self.server.dispatch_coordination.approve_plan(session["coordination_id"], instructions)
        if action == "coordination/replan":
            session = sessions.get_session(session_id)
            return 200, self.server.dispatch_coordination.replan(session["coordination_id"])
        if action == "handoff":
            source = sessions.get_session(session_id)
            project_id = source.get("project_id")
            if not project_id:
                raise ValueError("当前会话未关联行动卡")
            agent = _dispatch_agent(body, "agent", structured=True)
            configured = {canonical_agent_name(key) for key in onboarding.settings().get("tools", [])}
            if agent == source["agent"] or agent not in configured:
                raise ValueError("请选择另一位已启用卡内会话的助手")
            if _dispatch_strings(body, "paths"):
                raise ValueError("Please include artifact references in the handoff summary")
            text = _dispatch_text(body, "summary").strip()
            if not text:
                raise ValueError("请填写交接摘要")
            nodes = source.get("node_ids") or []
            project = _dispatch_project(project_id)
            scope_context = _dispatch_frozen_scope(sessions, source, project)
            return 201, sessions.start_session(
                agent, source["source_workspace_dir"], "\n\n".join(filter(None, [text, scope_context])),
                project_id=project_id, node_ids=nodes, mode="headless", conversation=True,
                project_name=project.get("name"), scope_context=scope_context,
            )
        if action in {"continue", "continuation"}:
            session = sessions.get_session(session_id)
            prompt = _dispatch_text(body, "prompt")
            if not prompt.strip():
                raise ValueError("A continuation requires a prompt")
            plan_mode = _dispatch_flag(body, "plan_mode")
            if session.get("structured_chat"):
                coordination = self.server.dispatch_coordination
                with coordination.lock:
                    if coordination.session_is_managed(session_id):
                        raise RuntimeError("编排正在运行，请在当前任务结束后发送消息。")
                    # Admission belongs to continue_session/start_session below,
                    # which read the provider before they take the account lock.
                    # Holding it here would probe inside it again.
                    session = sessions.get_session(session_id)
                    scope_context = _dispatch_frozen_scope(sessions, session)
                    parts = [prompt, scope_context]
                    if session.get("coordination_id"):
                        parts.append("这是用户追问。请直接用 Markdown 回答，不要使用编排 JSON 或启动执行任务。")
                    options = None
                    if action == "continuation":
                        agent = _dispatch_agent(body, "agent", structured=True)
                        configured = {canonical_agent_name(key) for key in onboarding.settings().get("tools", [])}
                        if agent != session["agent"] and agent not in configured:
                            raise ValueError("请选择已配置的卡内会话助手")
                        options = _dispatch_text(body, "model"), _dispatch_text(body, "effort")
                        if session["state"] in {"running", "idle", "waiting_input", "closed"} or session.get("orphaned"):
                            raise RuntimeError("请等待当前会话结束后再续聊")
                        needs_new = (agent != session["agent"] or not session.get("native_session_id")
                                     or session.get("assistant_account", "") != sessions.accounts.active(agent)
                                     or (not options[0] and bool(session.get("model")))
                                     or (not options[1] and bool(session.get("effort")))
                                     or (agent != "Codex" and options != (session.get("model", ""), session.get("effort", ""))))
                        confirmed = _dispatch_flag(body, "confirmed")
                        if needs_new or confirmed:
                            if not confirmed:
                                return 200, {"confirmation_required": True}
                            if type(body.get("turn_index")) is not int or body["turn_index"] != session["turn_index"]:
                                raise RuntimeError("原会话已有新消息，请重新确认续聊内容")
                            history = _dispatch_text(body, "history").strip()
                            text = "\n\n".join(filter(None, [history, prompt, scope_context]))
                            next_session = sessions.start_session(
                                agent, session["workspace_dir"], text, mode="headless", conversation=True,
                                model=options[0], effort=options[1], plan_mode=plan_mode,
                                project_id=session.get("project_id"), node_ids=session.get("node_ids", []),
                                project_name=session.get("project_name"), scope_context=scope_context,
                            )
                            return 201, {"session": next_session, "created": True}
                    result = sessions.continue_session(session_id, "\n\n".join(filter(None, parts)), plan_mode, options=options)
                    return 200, {"session": result} if action == "continuation" else result
            if action == "continuation":
                raise ValueError("当前会话不支持卡内续聊")
            if node_ids := session.get("node_ids"):
                prompt = _dispatch_scoped_prompt(_dispatch_project(session["project_id"]), node_ids, prompt)
            return 200, sessions.continue_session(session_id, prompt, plan_mode)
        if action == "cancel":
            return 200, {"ok": True, "interrupted": sessions.interrupt_session(session_id)}
        if action == "close":
            return 200, sessions.close_session(session_id)
        raise KeyError(action)

    def handle_dispatch_sse(self):
        sessions = _dispatch_runtime(self.server)
        stop = getattr(self.server, "dispatch_closing", None) or threading.Event()
        self.close_connection = True
        self.connection.settimeout(3 * _DISPATCH_HEARTBEAT)
        try:
            with sessions.subscribe_events() as session_events, store_runtime(self.server).changes.attach(session_events):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                for event in _next_dispatch_events(session_events, stop):
                    if event is None:
                        payload = b": heartbeat\n\n"
                    else:
                        payload = (
                            f"event: {event['type']}\n"
                            f"data: {json.dumps(event, ensure_ascii=True)}\n\n"
                        ).encode("ascii")
                    self.wfile.write(payload)
                    self.wfile.flush()
        except OSError:
            LOGGER.debug("Dispatch event stream disconnected")

    def read_dispatch_websocket(self, conn, stop):
        try:
            while not stop.is_set() and (frame := ws_protocol.recv_frame(conn)) is not None:
                opcode, _ = frame
                if opcode == ws_protocol.CLOSE:
                    break
                if opcode not in {ws_protocol.PING, ws_protocol.PONG}:
                    ws_protocol.send_json(conn, {"type": "error", "error": "This stream only sends events"})
        except (OSError, EOFError, ws_protocol.WebSocketError):
            LOGGER.debug("Dispatch WebSocket disconnected")
        finally:
            stop.set()

    def handle_dispatch_websocket(self, parsed):
        if parsed.path != "/ws/events":
            self.send_json(404, {"error": "WebSocket route not found", "code": "not_found"})
            return
        sessions = _dispatch_runtime(self.server)
        with sessions.subscribe_events() as events, store_runtime(self.server).changes.attach(events):
            conn = ws_protocol.accept_websocket(self)
            if conn is None:
                return
            stop = threading.Event()
            self.connection.settimeout(3 * _DISPATCH_HEARTBEAT)
            reader = None
            try:
                reader = workbench_runtime.spawn("dispatch-ws-reader", self.read_dispatch_websocket, conn, stop)
                closing = getattr(self.server, "dispatch_closing", None)
                for event in _next_dispatch_events(events, stop, closing):
                    if event is None:
                        ws_protocol.send_frame(conn, ws_protocol.PING, b"")
                    else:
                        ws_protocol.send_json(conn, event)
            except OSError:
                LOGGER.debug("Dispatch WebSocket disconnected")
            finally:
                stop.set()
                ws_protocol.close_ws(conn)
                if reader is not None:
                    reader.join(timeout=1)
