"""Agent 会话与波次（/api/sessions、/api/waves、/ws/*）、账号与端点的 HTTP 处理。"""

from __future__ import annotations

import base64
import json
import queue
import re
import subprocess
import threading
import time
import urllib.parse
from contextlib import ExitStack
from pathlib import Path

from config import DATA_DIR, LOGGER, PROJECTS_JSON, PROJECTS_MD, STATE_LOCK, TEST_MODE, workbench_now
from llm_service import build_scoped_dispatch_context
from storage import atomic_write_json, atomic_write_text, load_json, render_projects_markdown
from agent_catalog import CHAT_AGENTS, canonical_agent_name, pty_metadata
from artifact_discovery import validate_workspace
from session_manager import SessionManager
from wave_orchestrator import WaveOrchestrator, normalize_stages
from dispatch_coordination import DispatchCoordination
import onboarding
import ws_protocol


_DISPATCH_RESOURCE = re.compile(r"/api/(sessions|waves)(?:/([A-Za-z0-9_-]+)(?:/(.+))?)?\Z")


_DISPATCH_WS_SESSION = re.compile(r"/ws/sessions/([A-Za-z0-9_-]+)\Z")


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
            http_server.dispatch_runtime = sessions, WaveOrchestrator(sessions, DATA_DIR)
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
    if not (agent in CHAT_AGENTS if structured else pty_metadata(agent)[0]):
        raise ValueError(f"{key} must name a CLI agent from the Agent Catalog")
    return agent


def _dispatch_project(project_id):
    doc = load_json(PROJECTS_JSON) if PROJECTS_JSON.exists() else {}
    project = next((p for p in doc.get("projects", []) if p.get("id") == project_id), None)
    if project is None:
        raise KeyError("Action Card not found")
    return project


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
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.strip() == b"true"


def _dispatch_terminal_action(sessions, session_id, action, body, *, disconnected=None):
    if action == "input":
        data = body.get("data")
        if not isinstance(data, str) or not data:
            raise ValueError("data must be nonempty terminal input text")
        submit = body.get("submit")
        if submit is not None and not isinstance(submit, bool):
            raise ValueError("submit must be a boolean")
        encoded = data.encode("utf-8")
        if disconnected is not None:
            sessions.queue_input(session_id, encoded, disconnected)
            return {"ok": True}
        return {"ok": True, "bytes_written": sessions.write_input(
            session_id, encoded, submit=submit,
        )}
    cols, rows = body.get("cols"), body.get("rows")
    if any(type(value) is not int or not 1 <= value <= 32767 for value in (cols, rows)):
        raise ValueError("cols and rows must be integers between 1 and 32767")
    sessions.resize(session_id, cols, rows)
    return {"ok": True}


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


def _dispatch_wire_event(event):
    renamed = {"output": "pty_output", "state": "state_change", "artifacts": "artifacts_found"}
    kind = event["type"]
    event = {**event, "type": renamed.get(kind, kind)}
    if kind == "output":
        event.update(data=base64.b64encode(event["data"]).decode("ascii"), encoding="base64")
    return event


def _next_dispatch_events(queues, stop, closing=None):
    """Yield queued events, or None on an idle connection's heartbeat interval."""
    deadline = time.monotonic() + _DISPATCH_HEARTBEAT
    while not stop.is_set() and (closing is None or not closing.is_set()):
        for events in queues:
            try:
                yield events.get_nowait()
            except queue.Empty:
                continue
        if time.monotonic() >= deadline:
            deadline = time.monotonic() + _DISPATCH_HEARTBEAT
            yield None
        if not any(not events.empty() for events in queues):
            stop.wait(0.05)


class DispatchRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_dispatch_rest(self, path, body=None):
        match = _DISPATCH_RESOURCE.fullmatch(path)
        if not match:
            self.send_json(404, {"error": "Dispatch route not found", "code": "not_found"})
            return
        resource, item_id, action = match.groups()
        try:
            sessions, waves = _dispatch_runtime(self.server)
            is_session = resource == "sessions"
            if body is None and is_session and item_id and action == "conversation":
                status, payload = 200, {"turns": sessions.get_conversation(item_id)}
            elif body is None and is_session and item_id and action == "coordination":
                session = sessions.get_session(item_id)
                status, payload = 200, self.server.dispatch_coordination.get(session["coordination_id"])
            elif body is None and action is None:
                getter = sessions.get_session if is_session else waves.get_wave
                if item_id:
                    status, payload = 200, getter(item_id)
                else:
                    query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    if is_session:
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
                        payload = {resource: items}
                    else:
                        payload = {resource: waves.list_waves()}
                    status = 200
            elif body is not None:
                if TEST_MODE:
                    raise PermissionError("Test mode disables dispatch mutations")
                status, payload = (
                    self.dispatch_session_action(sessions, item_id, action, body)
                    if is_session else self.dispatch_wave_action(waves, item_id, action, body)
                )
            else:
                raise KeyError(path)
        except (KeyError, ValueError, RuntimeError, OSError, RecursionError, subprocess.SubprocessError) as exc:
            status, payload = _dispatch_error(exc)
        self.send_json(status, payload)

    def handle_endpoint_profiles(self, body=None):
        """Saved platform choices for DeepSeek: which subscription is billed."""
        try:
            sessions, _ = _dispatch_runtime(self.server)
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
            sessions, _ = _dispatch_runtime(self.server)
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
            conversation = _dispatch_flag(body, "conversation")
            agent = _dispatch_agent(body, "agent", structured=conversation)
            configured = {canonical_agent_name(key) for key in onboarding.settings().get("tools", [])}
            if conversation and agent not in configured:
                raise ValueError("请先在设置中选中此助手")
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
                return 201, self.server.dispatch_coordination.start(
                    workspace, project_id, node_ids, agent, assignments, prompt,
                    _dispatch_text(body, "request_id"), isolate, scope_context=scope_context,
                    project_name=project_name,
                    plan_mode=_dispatch_flag(body, "plan_mode"),
                    options=options,
                )
            return 201, sessions.start_session(
                agent, workspace, prompt,
                mode=_dispatch_text(body, "mode", "pty"), isolate_worktree=_dispatch_flag(body, "isolate_worktree"),
                plan_mode=_dispatch_flag(body, "plan_mode"), project_id=project_id, node_ids=node_ids,
                model=_dispatch_text(body, "model", "").strip() or None,
                effort=_dispatch_text(body, "effort", "").strip() or None,
                conversation=conversation, project_name=project_name, scope_context=scope_context,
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
            paths = _dispatch_strings(body, "paths")
            summary = _dispatch_text(body, "summary").strip()
            if not summary and not paths:
                raise ValueError("请填写交接摘要或选择产物")
            files = [str(path) for path in sessions.resolve_artifacts(session_id, paths)]
            text = summary + ("\n\n交接产物：\n" + "\n".join(files) if files else "")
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
        if action in {"input", "resize"}:
            return 200, _dispatch_terminal_action(sessions, session_id, action, body)
        if action == "cancel":
            return 200, {"ok": True, "interrupted": sessions.interrupt_session(session_id)}
        if action == "close":
            return 200, sessions.close_session(session_id)
        if action == "artifacts/attach":
            return 200, self.attach_dispatch_artifacts(sessions, session_id, body)
        raise KeyError(action)

    def attach_dispatch_artifacts(self, sessions, session_id, body):
        paths = _dispatch_strings(body, "paths", strip=False)
        if not paths:
            raise ValueError("paths must contain at least one discovered artifact path")
        session = sessions.get_session(session_id)
        project_id = _dispatch_text(body, "project_id", session.get("project_id") or "").strip()
        if not project_id or (session.get("project_id") and session["project_id"] != project_id):
            raise ValueError("A valid project_id matching the session's Action Card is required")
        absolute = [str(path) for path in sessions.resolve_artifacts(session_id, paths)]
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON) if PROJECTS_JSON.exists() else {}
            card = next((p for p in doc.get("projects", []) if p.get("id") == project_id), None)
            if card is None:
                raise KeyError(project_id)
            attachments = card.setdefault("attachments", [])
            added = [path for path in absolute if path not in attachments]
            if added:
                attachments.extend(added)
                doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
                atomic_write_json(PROJECTS_JSON, doc)
                atomic_write_text(PROJECTS_MD, render_projects_markdown(doc))
        return {"ok": True, "project_id": project_id, "attached": absolute, "added": added}

    def dispatch_wave_action(self, waves, wave_id, action, body):
        if wave_id is None:
            workspace, project_id, project = _dispatch_workspace(body)
            stages = normalize_stages(body.get("stages"))
            for stage in stages:
                for task in stage:
                    task["agent"] = _dispatch_agent(task, "agent")
                    _dispatch_text(task, "title")
                    node_ids = _dispatch_strings(task, "node_ids")
                    task["prompt"] = _dispatch_scoped_prompt(project, node_ids, _dispatch_text(task, "prompt"))
            return 201, waves.create_wave(
                workspace, stages, steward_agent=_dispatch_agent(body, "steward_agent"),
                auto_continue=_dispatch_flag(body, "auto_continue"), project_id=project_id,
            )
        if action == "advance":
            return 200, waves.advance_wave(wave_id)
        if action == "retry":
            return 200, waves.retry_wave(wave_id)
        if action == "cancel":
            return 200, waves.cancel_wave(wave_id)
        raise KeyError(action)

    def handle_dispatch_sse(self):
        sessions, waves = _dispatch_runtime(self.server)
        stop = getattr(self.server, "dispatch_closing", None) or threading.Event()
        self.close_connection = True
        self.connection.settimeout(3 * _DISPATCH_HEARTBEAT)
        try:
            with sessions.subscribe_events() as session_events, waves.subscribe_events() as wave_events:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                for event in _next_dispatch_events((session_events, wave_events), stop):
                    if event is None:
                        payload = b": heartbeat\n\n"
                    else:
                        event = _dispatch_wire_event(event)
                        payload = (
                            f"event: {event['type']}\n"
                            f"data: {json.dumps(event, ensure_ascii=True)}\n\n"
                        ).encode("ascii")
                    self.wfile.write(payload)
                    self.wfile.flush()
        except OSError:
            LOGGER.debug("Dispatch event stream disconnected")

    def read_dispatch_websocket(self, conn, sessions, session_id, stop):
        try:
            while not stop.is_set() and (frame := ws_protocol.recv_frame(conn)) is not None:
                opcode, payload = frame
                if opcode == ws_protocol.CLOSE:
                    break
                if opcode in {ws_protocol.PING, ws_protocol.PONG}:
                    continue
                try:
                    if not session_id or opcode != ws_protocol.TEXT:
                        raise ValueError("This endpoint does not accept that WebSocket message")
                    if TEST_MODE:
                        raise PermissionError("Test mode disables terminal mutations")
                    body = json.loads(payload.decode("utf-8"))
                    if not isinstance(body, dict):
                        raise ValueError("Expected a JSON object")
                    if body.get("type") == "stdin":
                        _dispatch_terminal_action(sessions, session_id, "input", body, disconnected=stop)
                    elif body.get("type") == "resize":
                        _dispatch_terminal_action(sessions, session_id, "resize", body)
                    else:
                        raise ValueError("Expected stdin or resize")
                except (ValueError, OSError, RuntimeError, RecursionError) as exc:
                    _, error = _dispatch_error(exc)
                    ws_protocol.send_json(conn, {"type": "error", **error})
        except (OSError, EOFError, ws_protocol.WebSocketError):
            LOGGER.debug("Dispatch WebSocket disconnected")
        finally:
            stop.set()

    def handle_dispatch_websocket(self, parsed):
        match = _DISPATCH_WS_SESSION.fullmatch(parsed.path)
        session_id = match[1] if match else None
        if not session_id and parsed.path != "/ws/events":
            self.send_json(404, {"error": "WebSocket route not found", "code": "not_found"})
            return
        sessions, waves = _dispatch_runtime(self.server)
        with ExitStack() as stack:
            try:
                queues = [stack.enter_context(sessions.subscribe_events(session_id))]
            except KeyError as exc:
                self.send_json(*_dispatch_error(exc))
                return
            if session_id is None:
                queues.append(stack.enter_context(waves.subscribe_events()))
            conn = ws_protocol.accept_websocket(self)
            if conn is None:
                return
            stop = threading.Event()
            self.connection.settimeout(3 * _DISPATCH_HEARTBEAT)
            reader = threading.Thread(target=self.read_dispatch_websocket,
                                      args=(conn, sessions, session_id, stop), daemon=True)
            replay_end = 0
            try:
                if session_id and urllib.parse.parse_qs(parsed.query).get("replay") == ["1"]:
                    offset, data = sessions.replay_log(session_id)
                    replay_end = offset + len(data)
                    if data:
                        ws_protocol.send_json(conn, _dispatch_wire_event({
                            "type": "output", "session_id": session_id,
                            "offset": offset, "data": data, "replay": True,
                        }))
                reader.start()
                closing = getattr(self.server, "dispatch_closing", None)
                for event in _next_dispatch_events(queues, stop, closing):
                    if event is None:
                        ws_protocol.send_frame(conn, ws_protocol.PING, b"")
                        continue
                    if session_id and event["type"] == "output" and event["offset"] < replay_end:
                        data = event["data"][replay_end - event["offset"]:]
                        if not data:
                            continue
                        event = {**event, "offset": replay_end, "data": data}
                    ws_protocol.send_json(conn, _dispatch_wire_event(event))
            except OSError:
                LOGGER.debug("Dispatch WebSocket disconnected")
            finally:
                stop.set()
                ws_protocol.close_ws(conn)
                if reader.ident is not None:
                    reader.join(timeout=1)
