"""Select and run the conversation or background Model Source (ADR 0028)."""

from __future__ import annotations

import json
import os
import queue
import secrets
import subprocess
import threading
from tempfile import TemporaryDirectory

import workbench_runtime
from agent_events import EventParser
from assistant_accounts import AssistantAccounts
from builtin_runner import RunError, _stop_process, launch_model_process
from collect_deadline import remaining
from config import DATA_DIR, PORT
from workbench_tool_client import mcp_server_spec
from workbench_tools import SCOPE_ASSISTANT, ToolError, mcp_tool_list

SUBSCRIPTIONS = {"claude": ("Claude", "Claude Code"), "codex": ("Codex", "Codex")}
_INIT_LOCK = threading.Lock()


class _State:
    def __init__(self):
        self.lock = threading.Lock()
        self.chat_lock = threading.Lock()
        self.chat = None
        self.processes = set()
        self.turns = {}
        self.closing = False


def _state():
    runtime = workbench_runtime.current()
    with _INIT_LOCK:
        if not hasattr(runtime, "model_sources"):
            runtime.model_sources = _State()
        return runtime.model_sources


def selected(preferences, *, conversation=False):
    chat = preferences.get("conversation_model_source", "api")
    background = preferences.get("background_model_source", "follow")
    source = chat if conversation or background == "follow" else background
    return source if isinstance(source, str) else ""


def save_sources(body):
    from onboarding import LOCK, settings, update_settings

    chat, background = body.get("conversation_model_source"), body.get("background_model_source")
    choices = ("api", *SUBSCRIPTIONS)
    if chat not in choices or background not in (*choices, "follow"):
        raise ValueError("请选择可用的模型来源")
    with LOCK:
        previous = selected(settings(), conversation=True)
        update_settings(conversation_model_source=chat, background_model_source=background)
    if previous != chat:
        clear_conversation()
    return {}


def call_conversation_tool(token, name, arguments, call_id):
    if not token.startswith("model-"):
        return None, False
    state = _state()
    with state.lock:
        turn = state.turns.get(token)
    if turn is None:
        raise ToolError("invalid_grant", "本轮对话的工具授权已结束", 403)
    callback, results, lock = turn
    with lock:
        with state.lock:
            if state.turns.get(token) is not turn:
                raise ToolError("invalid_grant", "本轮对话的工具授权已结束", 403)
        key = (name, call_id)
        if call_id and key in results:
            return results[key], True
        if len(results) >= 40 or not call_id:
            raise ToolError("invalid_arguments", "缺少调用编号或本轮工具调用已达上限")
        result = callback(name, arguments)
        results[key] = result
        return result, True


def _environment(agent):
    # Reload the active account from the same atomic document used by the account UI.
    accounts = AssistantAccounts(DATA_DIR, None)
    account = accounts.active(agent)
    excluded = {
        "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
        "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_BASE_URL",
        "OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "CHATGPT_BASE_URL",
    }
    inherited = {key: value for key, value in os.environ.items()
                 if key.upper() not in excluded and not key.upper().startswith(
                     ("ANTHROPIC_", "WORKBENCH_GRANT_TOKEN", "WORKBENCH_MCP_TOOLS"))}
    return account, accounts.environment(agent, account, inherited)


class _Session:
    def __init__(self, state, agent, account, conversation):
        self.state = state
        self.agent = agent
        self.account = account
        self.conversation = conversation
        parent = DATA_DIR / "runtime" / "model-sources"
        parent.mkdir(parents=True, exist_ok=True)
        self.directory = TemporaryDirectory(dir=parent)
        self.token = "model-" + secrets.token_urlsafe(32)
        self.process = None
        self.native_id = ""
        self.history = []

    def matches(self, agent, account, history):
        if (self.agent, self.account) != (agent, account) or not history or self.history[-len(history):] != history:
            return False
        if self.process is not None:
            return self.process.poll() is None
        return bool(self.native_id)

    def _reader(self, process, events):
        parser = EventParser(self.agent, response_limit=128_000)
        try:
            with process.stdout:
                for raw in process.stdout:
                    for event in parser.feed(raw.decode("utf-8", errors="replace")):
                        if event["kind"] in {"session", "turn_ended", "error"}:
                            events.put(event)
        finally:
            events.put(None)

    def _send(self, process, prompt, keep_open):
        if self.agent == "Claude":
            prompt = json.dumps({"type": "user", "message": {"role": "user",
                                 "content": [{"type": "text", "text": prompt}]}}, ensure_ascii=False) + "\n"
        try:
            process.stdin.write(prompt.encode("utf-8"))
            process.stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            if not keep_open:
                try:
                    process.stdin.close()
                except OSError:
                    pass

    def turn(self, prompt, env, timeout, callback):
        budget = remaining(90 if timeout is None else min(timeout, 90))
        deadline = workbench_runtime.clock().monotonic() + budget
        keep_open = self.conversation and self.agent == "Claude"
        spec = mcp_server_spec(self.token, PORT, scopes=(SCOPE_ASSISTANT,)) if callback else {}
        if spec:
            spec["env"]["WORKBENCH_MCP_TOOLS"] = json.dumps(mcp_tool_list((SCOPE_ASSISTANT,)))
        turn = (callback, {}, threading.Lock())
        with self.state.lock:
            if callback:
                self.state.turns[self.token] = turn
        try:
            if self.process is None:
                self.events = queue.Queue()
                with self.state.lock:
                    runtime = workbench_runtime.current()
                    if runtime.stopping or self.state.closing:
                        raise RunError("工作台正在关闭")
                    self.process = launch_model_process(self.agent, self.directory.name, env, spec,
                                                        conversation=self.conversation, resume_id=self.native_id,
                                                        account=self.account)
                    self.state.processes.add(self.process)
                workbench_runtime.spawn("model-source-output", self._reader, self.process, self.events)
            workbench_runtime.spawn("model-source-input", self._send, self.process, prompt, keep_open)
            error = ""
            while (budget := deadline - workbench_runtime.clock().monotonic()) > 0:
                event = self.events.get(timeout=budget)
                if event is None:
                    raise RunError(error or "订阅助手已退出，请检查本机登录与额度")
                if event["kind"] == "session":
                    self.native_id = event["native_id"]
                elif event["kind"] == "error":
                    error = event["text"]
                elif event["kind"] == "turn_ended":
                    answer = event["text"].strip()
                    if not event["ok"] or not answer:
                        raise RunError(answer or "订阅助手未返回回答")
                    if not keep_open and self.process.wait(timeout=max(0, deadline - workbench_runtime.clock().monotonic())):
                        raise RunError("订阅助手异常退出，请检查本机登录与额度")
                    return answer
        except (queue.Empty, subprocess.TimeoutExpired):
            pass
        finally:
            # Drain any admitted tool call before returning its proposals to the caller.
            with turn[2], self.state.lock:
                self.state.turns.pop(self.token, None)
            if not keep_open:
                self.stop()
        raise RunError("订阅助手响应超时")

    def stop(self):
        if self.process is not None:
            process, self.process = self.process, None
            _stop_process(process)
            process.wait(timeout=5)
            try:
                process.stdin.close()
            except OSError:
                pass
            with self.state.lock:
                self.state.processes.discard(process)

    def close(self):
        self.stop()
        self.directory.cleanup()


def _prompt(prompt, messages):
    if not messages:
        return prompt
    return "\n\n".join(f"{message['role']}: {message['content']}" for message in messages)


def subscription_reply(source, prompt, timeout, *, messages=None, callback=None):
    if source not in SUBSCRIPTIONS:
        return False, "所选订阅来源暂不可用", ""
    agent, label = SUBSCRIPTIONS[source]
    state = _state()
    try:
        if callback is None:
            account, env = _environment(agent)
            session = _Session(state, agent, account, False)
            try:
                return True, session.turn(prompt, env, timeout, None), label
            finally:
                session.close()
        with state.chat_lock:
            account, env = _environment(agent)
            history = messages[1:-1]
            session = state.chat
            if session is None or not session.matches(agent, account, history):
                _clear_locked(state)
                session = state.chat = _Session(state, agent, account, True)
                sent = messages
            else:
                sent = [messages[0], messages[-1]]
            try:
                answer = session.turn(_prompt(prompt, sent), env, timeout, callback)
                session.history = [*history, messages[-1], {"role": "assistant", "content": answer}]
                return True, answer, label
            except BaseException:
                _clear_locked(state)
                raise
    except RunError as exc:
        return False, str(exc), label
    except (OSError, subprocess.SubprocessError):
        return False, "无法启动订阅助手，请检查本机安装与登录", label


def _clear_locked(state):
    if state.chat is not None:
        session, state.chat = state.chat, None
        session.close()


def clear_conversation():
    state = _state()
    with state.chat_lock:
        _clear_locked(state)


def shutdown():
    state = _state()
    with state.lock:
        state.closing = True
        processes = tuple(state.processes)
    for process in processes:
        _stop_process(process)
    clear_conversation()
