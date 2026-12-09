"""内置执行器（Built-in Runner，ADR 0022）：在后台以结构化输出模式启动助手。

- 不显示窗口：Windows 上带 CREATE_NO_WINDOW；助手状态只来自结构化事件，不解析终端文字。
- 每次启动临时注入 MCP 配置，
  绝不改写助手自己的配置文件；授权令牌随每一轮签发、该轮进程退出即撤销，也不写进运行记录。
- 逐行事件经 agent_events 转成统一事件，写入 Store 并经变更推送送到浏览器。
- 支持中断、追加一句话、恢复。追加：Claude 进程还在时直接写入输入流；其余情况排队，进程退出后用
  助手自己的会话恢复接口接着跑。Codex 没有运行中追加入口，同样排队等本轮结束再恢复。
- 计划模式用助手原生参数（Claude --permission-mode plan、Codex 只读沙箱）；默认完整权限。
- 输入是已经渲染好的派单提示词；本模块不生成简报。
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import workbench_runtime
from agent_catalog import agent_option_args, canonical_agent_name
from agent_events import EventParser, SUPPORTED_AGENTS
from agy_acp import AgyTurn
from config import LOGGER, TEST_MODE
from dispatch_grants import GRANT_PLACEHOLDER, default_grants, redact_grant_tokens
from execution_directory import validate_workspace
from session_process_identity import process_identity, stop_recovered_process, terminate_windows_tree
import workbench_tool_client as tool_client

PROMPT_LIMIT = 200_000
MESSAGE_LIMIT = 8_000
RESUME_PROMPT = "请从中断的地方继续。"
ACTIVE_STATES = ("running",)
SETTLED_STATES = ("done", "failed", "interrupted")
_STDERR_TAIL = 2000
_CODEX_FULL_ACCESS = ["--dangerously-bypass-approvals-and-sandbox"]


class RunError(ValueError):
    """请求本身有问题（助手不可用、状态不对）；消息是给用户看的原因。"""


# ---------------------------------------------------------------- 命令构造（纯函数，便于用假助手核对参数）


def _toml(value: str) -> str:
    """TOML 字面量：优先用单引号（Windows 路径不用转义），含单引号或换行时退回带转义的字符串。"""
    if "'" not in value and "\n" not in value and "\r" not in value:
        return f"'{value}'"
    return json.dumps(value, ensure_ascii=False)


def codex_mcp_overrides(spec: Dict[str, Any]) -> List[str]:
    """`-c mcp_servers.workbench.*` 覆盖项：只作用于本次进程，不改 config.toml。"""
    env = ",".join(f"{key}={_toml(str(value))}" for key, value in spec["env"].items())
    args = ",".join(_toml(str(item)) for item in spec["args"])
    prefix = "mcp_servers.workbench"
    return ["-c", f"{prefix}.command={_toml(str(spec['command']))}", "-c", f"{prefix}.args=[{args}]",
            "-c", f"{prefix}.env={{{env}}}"]


def claude_mcp_config(spec: Dict[str, Any]) -> Dict[str, Any]:
    return {"mcpServers": {"workbench": {"command": spec["command"], "args": list(spec["args"]),
                                         "env": dict(spec["env"])}}}


def claude_command(executable: Sequence[str], *, mcp_config: Path, plan_mode: bool, resume_id: str = "",
                   flags: Sequence[str] = ()) -> List[str]:
    command = [*executable, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--mcp-config", str(mcp_config), "--strict-mcp-config"]
    command += ["--permission-mode", "plan"] if plan_mode else ["--dangerously-skip-permissions"]
    if resume_id:
        command += ["--resume", resume_id]
    return [*command, *flags]


def codex_command(executable: Sequence[str], *, mcp_spec: Dict[str, Any], plan_mode: bool, resume_id: str = "",
                  flags: Sequence[str] = ()) -> List[str]:
    command = [*executable, "exec", *(["resume"] if resume_id else []), "--skip-git-repo-check", "--json", *flags,
               *codex_mcp_overrides(mcp_spec)]
    command += ["-c", 'sandbox_mode="read-only"'] if plan_mode else _CODEX_FULL_ACCESS
    return [*command, *([resume_id] if resume_id else []), "-"]


def agy_command(executable, *, plan_mode):
    access = ["--sandbox"] if plan_mode else ["--dangerously-skip-permissions"]
    return [*executable, "acp", "--stdio", *access]


def dsh_mcp_patch(spec):
    # JSON flow syntax is valid YAML and preserves backslashes in Windows paths.
    return json.dumps([{"insert": [{
        "id": "workbench-mcp", "name": "@deepseek-ai/dsh-mcp-client",
        "config": {"serverName": "workbench", "transport": "stdio", **spec},
    }]}])


def dsh_command(executable, *, mcp_file, plan_mode, resume_id):
    mode = "read-only" if plan_mode else "danger-full-access"
    resume = ["--session-id", resume_id] if resume_id else []
    return [*executable, "--profile", "headless", "--patch", str(mcp_file), "--json",
            "--permission-mode", mode, "--approval-policy", "never", *resume, "--", "-"]


def hidden_window_options() -> Dict[str, Any]:
    """工作台启动的子进程在 Windows 上不弹控制台；其他系统开新会话，便于整组结束。"""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


TEST_FAKE_ASSISTANT = Path(__file__).resolve().parent / "tests" / "fixtures" / "fake_assistant.py"


def default_resolver(agent: str) -> List[str]:
    if TEST_MODE:
        # 隔离测试实例绝不启动真实助手；只有验收测试显式开启时，才用仓库内的假助手夹具。
        if os.environ.get("WORKBENCH_TEST_FAKE_ASSISTANT") == "1" and TEST_FAKE_ASSISTANT.is_file():
            return [sys.executable, str(TEST_FAKE_ASSISTANT), agent.lower()]
        raise RunError("隔离测试实例不启动真实助手")
    from dispatch_adapters import _resolve_cli_binary
    from session_manager import _native_argv

    _, path = _resolve_cli_binary(agent, structured=True)
    if not path:
        raise RunError(f"没有找到 {agent} 的命令行程序，请先安装并登录。")
    try:
        return _native_argv([path])
    except (OSError, ValueError) as exc:
        raise RunError(str(exc)) from exc


def _stop_process(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name != "nt":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return
    try:
        terminate_windows_tree(process.pid)
    except (OSError, subprocess.SubprocessError):
        if process.poll() is None:
            raise


# ---------------------------------------------------------------- 执行器


@dataclass
class _Live:
    process: subprocess.Popen
    parser: EventParser
    stderr_path: Path
    mcp_file: Optional[Path] = None
    acp: Optional[AgyTurn] = None
    interrupted: bool = False
    stdin_open: bool = True
    turn_ok: Optional[bool] = None
    last_error: str = ""
    stdin_lock: threading.Lock = field(default_factory=threading.Lock)


class BuiltinRunner:
    def __init__(self, store, data_dir: Path, *, port: int, resolver: Optional[Callable[[str], List[str]]] = None,
                 popen: Callable[..., subprocess.Popen] = subprocess.Popen, grants=None) -> None:
        self.store = store
        self.data_dir = Path(data_dir)
        self.port = port
        self.resolver = resolver or default_resolver
        self.popen = popen
        self.grants = grants or default_grants()
        self.lock = threading.RLock()
        self._live: Dict[str, _Live] = {}
        self._closing = False
        self._recover()

    # ------------------------------------------------------------ 查询

    def get(self, run_id: str) -> Dict[str, Any]:
        from store import run_view

        return run_view(self.store.get_run(run_id))

    def list(self, card_id: Optional[str] = None) -> List[Dict[str, Any]]:
        from store import run_view

        return [run_view(run) for run in self.store.list_runs(card_id=card_id)]

    def events(self, run_id: str, after: int = 0) -> List[Dict[str, Any]]:
        self.store.get_run(run_id)
        return self.store.list_agent_events(run_id, after=after)

    # ------------------------------------------------------------ 启动

    def start(self, agent: str, card_id: str, workspace_dir: str, prompt: str, *, step_ids: Sequence[str] = (),
              plan_mode: bool = False, model: str = "", effort: str = "") -> Dict[str, Any]:
        agent = canonical_agent_name(agent)
        if agent not in SUPPORTED_AGENTS:
            raise RunError(f"内置执行器目前支持 {'、'.join(SUPPORTED_AGENTS)}")
        if not isinstance(prompt, str) or not prompt.strip():
            raise RunError("需要已渲染好的派单提示词")
        if len(prompt) > PROMPT_LIMIT:
            raise RunError("派单提示词过长")
        try:
            workspace = validate_workspace(workspace_dir)
        except (OSError, ValueError) as exc:
            raise RunError(f"执行目录不可用：{exc}") from exc
        self.store.get_card(card_id)  # 行动卡不存在时抛 NotFound
        model, effort = str(model or "").strip(), str(effort or "").strip()
        if agent == "DeepSeek" and (model or effort):
            raise RunError("DeepSeek 内置执行器使用 headless profile 的模型设置")
        now = self.store._now()
        run = {"id": "run-" + uuid.uuid4().hex[:12], "agent": agent, "card_id": card_id,
               "step_ids": [str(item) for item in step_ids], "workspace_dir": str(workspace),
               "plan_mode": bool(plan_mode), "model": model, "effort": effort, "state": "running",
               "native_session_id": "", "turn_index": 0, "pending": [], "awaiting_answer": False, "pid": None,
               "prompt": prompt, "error": "", "exit_code": None, "created_at": now, "updated_at": now,
               "finished_at": None}
        with self.lock:
            self._check_open()
            self.store.save_run(run)
            try:
                self._begin_turn(run, prompt, resume=False)
            except RunError as exc:
                self._finish(run, "failed", error=str(exc))
                raise
            return self.get(run["id"])

    def _check_open(self) -> None:
        if self._closing:
            raise RunError("工作台正在关闭，不能启动新的运行")

    # ------------------------------------------------------------ 一轮

    def _run_dir(self, run_id: str) -> Path:
        path = self.data_dir / "runtime" / "runs" / run_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _begin_turn(self, run: Dict[str, Any], text: str, *, resume: bool) -> None:
        """启动一轮（调用方持有 self.lock）。失败抛 RunError，运行状态由调用方决定。"""
        agent, run_id = run["agent"], run["id"]
        mcp_file = None
        acp = None
        try:
            if resume and not run.get("native_session_id"):
                raise RunError("助手没有报告会话编号，无法恢复这次运行")
            executable = self.resolver(agent)
            token = self.grants.mint(run_id, run["card_id"], run["step_ids"], agent=agent)
            spec = tool_client.mcp_server_spec(token, self.port)
            flags = agent_option_args(agent, run.get("model") or "", run.get("effort") or "")
            native_id = run["native_session_id"] if resume else ""
            # 简报已渲染好授权说明（令牌占位符）；这里只在送进进程的文本里换入本轮令牌，记录里仍是占位符。
            sent = text.replace(GRANT_PLACEHOLDER, token)
            directory = self._run_dir(run_id)
            if agent == "Claude":
                mcp_file = directory / "mcp.json"
                mcp_file.write_text(json.dumps(claude_mcp_config(spec)), encoding="utf-8")
                command = claude_command(executable, mcp_config=mcp_file, plan_mode=run["plan_mode"],
                                         resume_id=native_id, flags=flags)
                first = json.dumps({"type": "user", "message": {"role": "user", "content": [
                    {"type": "text", "text": sent}]}}, ensure_ascii=False) + "\n"
            elif agent == "Codex":
                command = codex_command(executable, mcp_spec=spec, plan_mode=run["plan_mode"],
                                        resume_id=native_id, flags=flags)
                first = sent
            elif agent == "Antigravity":
                acp = AgyTurn(run["workspace_dir"], spec, native_id, sent, plan_mode=run["plan_mode"],
                              model=run.get("model") or "")
                command = agy_command(executable, plan_mode=run["plan_mode"])
                first = acp.initialize()
            else:
                mcp_file = directory / "mcp.yml"
                mcp_file.write_text(dsh_mcp_patch(spec), encoding="utf-8")
                command = dsh_command(executable, mcp_file=mcp_file, plan_mode=run["plan_mode"],
                                      resume_id=native_id)
                first = sent
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            stderr_path = directory / "stderr.log"
            with stderr_path.open("wb") as stderr:
                process = self.popen(command, cwd=run["workspace_dir"], env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=stderr, **hidden_window_options())
        except RunError:
            self._revoke(run_id)
            raise
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self._revoke(run_id)
            self._remove_mcp_file(mcp_file)
            raise RunError(f"无法启动助手：{exc}") from exc
        live = _Live(process, EventParser(agent), stderr_path, mcp_file, acp)
        self._live[run_id] = live
        run["turn_index"] += 1
        run.update(state="running", pid=process.pid, error="", exit_code=None, finished_at=None,
                   awaiting_answer=False, process_identity=process_identity(process.pid))
        self._touch(run)
        self.store.save_run(run)
        self._record(run, {"kind": "user_message", "text": text[:20000], "prompt": run["turn_index"] == 1,
                           "resumed": resume})
        close_after = agent in {"Codex", "DeepSeek"}
        workbench_runtime.spawn(f"run-stdin-{run_id}", self._write_stdin, live, first, close_after)
        workbench_runtime.spawn(f"run-reader-{run_id}", self._pump, run_id, live)

    def _touch(self, run: Dict[str, Any]) -> None:
        run["updated_at"] = self.store._now()

    def _record(self, run: Dict[str, Any], event: Dict[str, Any]) -> Dict[str, Any]:
        return self.store.append_agent_event(run["id"], {**event, "turn": run["turn_index"]})

    @staticmethod
    def _write_stdin(live: _Live, data: str, close: bool) -> None:
        with live.stdin_lock:
            try:
                if live.stdin_open:
                    live.process.stdin.write(data.encode("utf-8"))
                    live.process.stdin.flush()
                if close and live.stdin_open:
                    live.process.stdin.close()
                    live.stdin_open = False
            except (OSError, ValueError):
                live.stdin_open = False

    @staticmethod
    def _close_stdin(live: _Live) -> None:
        with live.stdin_lock:
            if live.stdin_open:
                live.stdin_open = False
                try:
                    live.process.stdin.close()
                except (OSError, ValueError):
                    pass

    # ------------------------------------------------------------ 读事件

    def _pump(self, run_id: str, live: _Live) -> None:
        try:
            for raw in iter(live.process.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace")
                if live.acp:
                    reply, events = live.acp.receive(line, live.parser)
                else:
                    reply, events = "", live.parser.feed(line)
                for event in events:
                    self._on_event(run_id, live, event)
                if reply and not live.interrupted:
                    self._write_stdin(live, reply, False)
                if live.acp and live.acp.finished:
                    self._close_stdin(live)
                    break
        except (OSError, ValueError):
            LOGGER.debug("Run %s output closed", run_id)
        finally:
            try:
                code = live.process.wait(timeout=5 if live.acp else None)
            except subprocess.TimeoutExpired:
                # ACP has completed (or lost stdout). Reap servers that stay alive after EOF.
                _stop_process(live.process)
                code = live.process.wait()
            live.process.stdout.close()
            self._close_stdin(live)
            self._after_exit(run_id, live, code)

    def _on_event(self, run_id: str, live: _Live, event: Dict[str, Any]) -> None:
        with self.lock:
            run = self.store.get_run(run_id)
            kind = event["kind"]
            if kind == "session" and event.get("native_id"):
                run["native_session_id"] = event["native_id"]
                self.store.save_run(run)
            if kind == "error":
                live.last_error = event.get("text", "")
            stored = self._record(run, event)
            if kind == "question":
                run["awaiting_answer"] = True
                self._touch(run)
                self.store.save_run(run)
                self.store.publish_run_notice(run, "question")
            elif kind == "turn_ended":
                live.turn_ok = bool(event.get("ok"))
                if not live.turn_ok:
                    live.last_error = event.get("text") or live.last_error
                if run["agent"] == "Claude" and not self._feed_pending(run, live):
                    self._close_stdin(live)
            return stored

    def _feed_pending(self, run: Dict[str, Any], live: _Live) -> bool:
        """Claude 一轮结束时若有排队的话，直接写进同一个进程接着跑下一轮。"""
        if not run["pending"] or not live.stdin_open or live.interrupted:
            return False
        text = "\n\n".join(run["pending"])
        run["pending"] = []
        run["turn_index"] += 1
        live.turn_ok = None
        self.store.save_run(run)
        self._record(run, {"kind": "user_message", "text": text})
        line = json.dumps({"type": "user", "message": {"role": "user", "content": [
            {"type": "text", "text": text}]}}, ensure_ascii=False) + "\n"
        self._write_stdin(live, line, False)
        return True

    # ------------------------------------------------------------ 进程退出

    def _revoke(self, run_id: str) -> None:
        try:
            self.grants.revoke(run_id, "turn_ended")
        except OSError:
            LOGGER.exception("Cannot revoke grant of run %s", run_id)

    @staticmethod
    def _remove_mcp_file(path: Optional[Path]) -> None:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                LOGGER.exception("Cannot remove temporary MCP configuration")

    def _after_exit(self, run_id: str, live: _Live, code: Optional[int]) -> None:
        with self.lock:
            self._live.pop(run_id, None)
            self._revoke(run_id)
            self._remove_mcp_file(live.mcp_file)
            try:
                run = self.store.get_run(run_id)
            except LookupError:
                return
            if live.interrupted:
                self._record(run, {"kind": "turn_ended", "ok": False, "interrupted": True, "text": "已中断"})
                self._finish(run, "interrupted", code=code, error="")
                return
            if live.turn_ok and code == 0:
                if run["pending"] and run.get("native_session_id") and not self._closing:
                    text = "\n\n".join(run["pending"])
                    run["pending"] = []
                    try:
                        self._begin_turn(run, text, resume=True)
                        return
                    except RunError as exc:
                        self._finish(run, "failed", error=str(exc))
                        return
                self._finish(run, "done", code=code)
                return
            error = live.last_error or self._stderr_tail(live) or (
                "助手退出前没有给出结束事件" if live.turn_ok is None else "本轮失败")
            if live.turn_ok is None and code not in (0, None):
                error = live.last_error or self._stderr_tail(live) or f"助手异常退出（退出码 {code}）"
            if not live.last_error:
                self._record(run, {"kind": "error", "text": error})
            self._finish(run, "failed", code=code, error=error)

    @staticmethod
    def _stderr_tail(live: _Live) -> str:
        try:
            data = live.stderr_path.read_bytes()[-_STDERR_TAIL:]
        except OSError:
            return ""
        return redact_grant_tokens(data.decode("utf-8", errors="replace").strip())

    def _finish(self, run: Dict[str, Any], state: str, *, code: Optional[int] = None, error: str = "") -> None:
        run.update(state=state, exit_code=code, error=error, pid=None, process_identity=None,
                   finished_at=self.store._now(), awaiting_answer=False)
        if state == "interrupted":
            run["pending"] = []
        self._touch(run)
        self.store.save_run(run)
        if state in {"done", "failed"}:
            self.store.publish_run_notice(run, "finished")

    # ------------------------------------------------------------ 中断、追加、恢复

    def interrupt(self, run_id: str) -> Dict[str, Any]:
        with self.lock:
            live = self._live.get(run_id)
            run = self.store.get_run(run_id)
            if live is None or run["state"] != "running":
                raise RunError("这次运行没有在进行")
            live.interrupted = True
        try:
            _stop_process(live.process)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RunError(f"无法结束助手进程：{exc}") from exc
        return self.get(run_id)

    def send(self, run_id: str, text: str) -> Dict[str, Any]:
        """追加一句话：Claude 可立即接收，其他助手排到本轮结束；已结束则接着恢复。"""
        if not isinstance(text, str) or not text.strip():
            raise RunError("请输入要追加的话")
        text = text.strip()
        if len(text) > MESSAGE_LIMIT:
            raise RunError("追加的话过长")
        with self.lock:
            self._check_open()
            run = self.store.get_run(run_id)
            live = self._live.get(run_id)
            if run["state"] == "running" and live is not None:
                run["awaiting_answer"] = False
                if run["agent"] == "Claude" and live.stdin_open and live.turn_ok is None:
                    line = json.dumps({"type": "user", "message": {"role": "user", "content": [
                        {"type": "text", "text": text}]}}, ensure_ascii=False) + "\n"
                    self._write_stdin(live, line, False)
                    self._record(run, {"kind": "user_message", "text": text})
                else:
                    run["pending"].append(text)
                    self._record(run, {"kind": "user_message", "text": text, "queued": True})
                self._touch(run)
                self.store.save_run(run)
            elif run["state"] in SETTLED_STATES:
                self._begin_turn(run, text, resume=True)
            else:
                raise RunError("这次运行当前不能追加")
            return self.get(run_id)

    def resume(self, run_id: str, text: str = "") -> Dict[str, Any]:
        with self.lock:
            self._check_open()
            run = self.store.get_run(run_id)
            if run["state"] not in SETTLED_STATES or run_id in self._live:
                raise RunError("只有已结束或被中断的运行可以恢复")
            self._begin_turn(run, (text or "").strip() or RESUME_PROMPT, resume=True)
            return self.get(run_id)

    # ------------------------------------------------------------ 重启与关闭

    def _recover(self) -> None:
        """工作台重启时仍标为运行中的运行：结束残留进程，标为已中断，等用户一键恢复。"""
        for run in self.store.list_runs(states=list(ACTIVE_STATES)):
            if run.get("pid"):
                try:
                    stop_recovered_process(run["pid"], run.get("process_identity"))
                except (OSError, ValueError, subprocess.SubprocessError):
                    LOGGER.warning("Cannot stop leftover process of run %s", run["id"])
            self._record(run, {"kind": "turn_ended", "ok": False, "interrupted": True, "text": "工作台重启，运行被中断"})
            self._finish(run, "interrupted", error="工作台重启")
            self._revoke(run["id"])

    def shutdown(self) -> None:
        with self.lock:
            self._closing = True
            live = list(self._live.values())
            for item in live:
                item.interrupted = True
        for item in live:
            try:
                _stop_process(item.process)
            except (OSError, subprocess.SubprocessError):
                LOGGER.exception("Cannot stop assistant process at shutdown")
        for item in live:
            try:
                item.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                LOGGER.warning("Assistant process did not exit at shutdown")
