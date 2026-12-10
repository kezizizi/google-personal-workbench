"""内置执行器（Built-in Runner，ADR 0022）：在后台以结构化输出模式启动助手。

- 不显示窗口：Windows 上带 CREATE_NO_WINDOW；助手状态只来自结构化事件，不解析终端文字。
- 每次启动临时注入 MCP 配置，
  绝不改写助手自己的配置文件；授权令牌随每一轮签发、该轮进程退出即撤销，也不写进运行记录。
- 逐行事件经 agent_events 转成统一事件，写入 Store 并经变更推送送到浏览器。
- 支持中断、追加一句话、恢复。追加：Claude 进程还在时直接写入输入流；其余情况排队，进程退出后用
  助手自己的会话恢复接口接着跑。Codex 没有运行中追加入口，同样排队等本轮结束再恢复。
- 计划模式用助手原生参数（Claude --permission-mode plan、Codex 只读沙箱）；默认完整权限。
- 输入是已经渲染好的派单提示词；本模块不生成简报。
- 多助手派单（ADR 0022）：必须指定主导助手；主导经工作台工具 start_assignment 启动分工、read_assignments 查询结果。
  分工是同一派单里的另一次运行（Run.role == "assignment"，dispatch_id 同主导），没有启动分工的授权，所以不能嵌套；
  同一派单同时运行的分工至多 3 个。派单编号（dispatch_id）就是主导运行的编号，目录占用按它整体持有（见 _on_dispatch_*）。
- 同目录排队（#56）：执行目录被另一个派单占用（它有运行中的运行）时，新的派单（或恢复）进入 queued 状态并带位次，
  占用方整体结束后按先后顺序自动开始；可选隔离工作区（git worktree，仅用户在派单时选择，默认原目录）。
  排队状态写在运行记录里（SQLite），重启后排队仍在，运行中的会话标为已中断并可一键恢复原生会话。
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

import time

import workbench_runtime
from agent_catalog import agent_option_args, canonical_agent_name
from agent_events import EventParser, SUPPORTED_AGENTS
from agy_acp import AgyTurn
from config import LOGGER, TEST_MODE
from dispatch_grants import GRANT_PLACEHOLDER, default_grants
from wechat_diagnostics import redact_log
from workbench_tools import DISPATCH_SCOPES, SCOPE_LEAD, SCOPE_READ, SCOPE_WRITE
from execution_directory import validate_workspace
from session_process_identity import process_identity, stop_recovered_process, terminate_windows_tree
import workbench_tool_client as tool_client

PROMPT_LIMIT = 200_000
MESSAGE_LIMIT = 8_000
RESUME_PROMPT = "请从中断的地方继续。"
ACTIVE_STATES = ("running",)
STATE_QUEUED = "queued"
SETTLED_STATES = ("done", "failed", "interrupted")
MAX_ASSIGNMENTS = 3          # 同一派单同时运行的分工上限
MAX_WAIT_SECONDS = 20        # read_assignments 单次最长等待，低于工具客户端的 30 秒超时
INSTRUCTION_LIMIT = 4000
CONCLUSION_LIMIT = 4000
ROLE_SOLO, ROLE_LEAD, ROLE_ASSIGNMENT = "solo", "lead", "assignment"
_STDERR_TAIL = 2000
_CODEX_FULL_ACCESS = ["--dangerously-bypass-approvals-and-sandbox"]


class RunError(ValueError):
    """请求本身有问题（助手不可用、状态不对）；消息是给用户看的原因。"""


def directory_key(path: Any) -> str:
    """目录占用的比较键：同一个目录的不同写法（大小写、分隔符）得到同一个键。"""
    return os.path.normcase(os.path.normpath(str(path)))


def _git(args: Sequence[str], cwd: Path) -> str:
    git = shutil.which("git")
    if not git:
        raise RunError("没有找到 git，不能使用隔离工作区")
    try:
        done = subprocess.run([git, *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=60, **({"creationflags": subprocess.CREATE_NO_WINDOW}
                                                              if os.name == "nt" else {}))
    except (OSError, subprocess.SubprocessError) as exc:
        raise RunError(f"git 无法运行：{exc}") from exc
    if done.returncode:
        raise RunError("隔离工作区创建失败：" + ((done.stderr or done.stdout).strip()[:300] or "git 报错"))
    return done.stdout.strip()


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


def claude_command(executable: Sequence[str], *, mcp_config: Path | str, plan_mode: bool, resume_id: str = "",
                   flags: Sequence[str] = (), permission_mode: str = "") -> List[str]:
    command = [*executable, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--mcp-config", str(mcp_config), "--strict-mcp-config"]
    if permission_mode or plan_mode:
        command += ["--permission-mode", permission_mode or "plan"]
    else:
        command += ["--dangerously-skip-permissions"]
    if resume_id:
        command += ["--resume", resume_id]
    return [*command, *flags]


def codex_command(executable: Sequence[str], *, mcp_spec: Dict[str, Any], plan_mode: bool, resume_id: str = "",
                  flags: Sequence[str] = ()) -> List[str]:
    command = [*executable, "exec", *(["resume"] if resume_id else []), "--skip-git-repo-check", "--json", *flags,
               *(codex_mcp_overrides(mcp_spec) if mcp_spec else [])]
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
    from assistant_runtime import native_argv as _native_argv

    _, path = _resolve_cli_binary(agent, structured=True)
    if not path:
        raise RunError(f"没有找到 {agent} 的命令行程序，请先安装并登录。")
    try:
        return _native_argv([path])
    except (OSError, ValueError) as exc:
        raise RunError(str(exc)) from exc


def launch_model_process(agent, cwd, env, mcp_spec, *, conversation=False, resume_id="", account=""):
    """Launch a model-only session through the structured runner's CLI adapters."""
    executable = default_resolver(agent)
    if agent == "Claude":
        config = json.dumps(claude_mcp_config(mcp_spec) if mcp_spec else {"mcpServers": {}})
        flags = ["--tools=", "--setting-sources=", "--no-session-persistence"]
        if mcp_spec:
            flags.extend(("--allowedTools", "mcp__workbench__*"))
        command = claude_command(executable, mcp_config=config, plan_mode=not mcp_spec,
                                 permission_mode="dontAsk" if mcp_spec else "", flags=flags)
    elif agent == "Codex":
        from assistant_accounts import MANAGED_FLAGS
        flags = ["--ignore-user-config", "--ignore-rules", "-c", 'web_search="disabled"',
                 "-c", "mcp_servers={}", *(MANAGED_FLAGS if account else ["-c", 'model_provider="openai"'])]
        for feature in ("shell_tool", "apps", "browser_use", "computer_use"):
            flags.extend(("--disable", feature))
        if not conversation:
            flags.append("--ephemeral")
        command = codex_command(executable, mcp_spec=mcp_spec, plan_mode=True, resume_id=resume_id, flags=flags)
    else:
        raise RunError(f"{agent} 暂未提供能禁用自带工具的模型来源")
    return subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, **hidden_window_options())


_ACTIVE: Optional["BuiltinRunner"] = None


def active_runner() -> Optional["BuiltinRunner"]:
    """当前进程里的内置执行器；工作台工具（start_assignment 等）经它找到主导运行。"""
    return _ACTIVE


def assignment_prompt(card_name: str, lead_agent: str, instruction: str, step_ids: Sequence[str]) -> str:
    """分工助手收到的提示词：来源、分工指令、范围与回报要求。工具授权由 MCP 配置带入，这里不含令牌。"""
    steps = "、".join(step_ids) if step_ids else "（沿用本次派单的范围）"
    return "\n".join([
        f"【分工｜{card_name}】",
        f"你是主导助手 {lead_agent} 在同一次派单里启动的分工助手。只做下面分工指令范围内的事，不要越界。",
        f"分工指令：\n{instruction}",
        f"相关步骤：{steps}",
        "要求：用工作台工具登记进展、卡点和产物（都成为待核验条目）；你没有启动其他分工或结束派单的权限。"
        "完成后在最终消息里写明结论、产物与卡点，主导助手会读取并核验。",
    ])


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
    mcp_file: Optional[Path] = None
    acp: Optional[AgyTurn] = None
    interrupted: bool = False
    stop_reason: str = ""  # 非用户中断的原因（例如主导结束），写进时间线
    shutting_down: bool = False
    stdin_open: bool = True
    turn_ok: Optional[bool] = None
    last_error: str = ""
    stderr_tail: str = ""
    stderr_ready: threading.Event = field(default_factory=threading.Event)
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
        self._changed = threading.Condition(self.lock)  # 运行状态变化（read_assignments 的等待）
        self._live: Dict[str, _Live] = {}
        self._closing = False
        self._recovering = False
        self._recover()
        global _ACTIVE
        _ACTIVE = self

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
              plan_mode: bool = False, model: str = "", effort: str = "", team: Sequence[str] = (),
              lead_agent: str = "", isolate: bool = False,
              record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """启动一次派单。team 多于一位助手时是多助手派单：必须指定主导助手，启动的就是主导。

        执行目录被别的派单占用时进入排队（返回的运行 state 为 queued、带 queue_position）；isolate 为真时
        在 git worktree 里隔离运行（默认原目录运行），隔离目录是新建的，不与任何派单争用。"""
        members = list(dict.fromkeys(canonical_agent_name(name) for name in team))
        if len(members) > 1:
            lead = canonical_agent_name(lead_agent) if lead_agent else ""
            if not lead:
                raise RunError("多助手派单必须指定主导助手")
            if lead not in members:
                raise RunError("主导助手必须是本次派单的成员")
            if agent and canonical_agent_name(agent) != lead:
                raise RunError("多助手派单启动的是主导助手")
            agent, role = lead, ROLE_LEAD
            for name in members:
                if name not in SUPPORTED_AGENTS:
                    raise RunError(f"内置执行器目前支持 {'、'.join(SUPPORTED_AGENTS)}")
        else:
            agent, role = canonical_agent_name(agent), ROLE_SOLO
            members = [agent]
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
        run = self._new_run(agent, card_id, str(workspace), prompt, step_ids, plan_mode, model, effort)
        run.update(role=role, team=members, dispatch_id=run["id"])
        # 派单回顾要比较的生成稿、建议助手，以及本次用到的派单偏好（发出时计数）。
        run.update({key: value for key, value in (record or {}).items()
                    if key in ("generated_prompt", "recommended_agents", "preference_ids")})
        with self.lock:
            self._check_open()
            if isolate:
                self._isolate(run, workspace)
            self.store.save_run(run)
            self._admit(run, prompt, resume=False)
            return self.get(run["id"])

    def _isolate(self, run: Dict[str, Any], workspace: Path) -> None:
        """为这次派单建一个 git worktree（分离头，不动任何分支），运行目录换成它里面对应的子目录。"""
        top = Path(_git(["rev-parse", "--show-toplevel"], workspace))
        try:
            relative = workspace.relative_to(top.resolve())
        except ValueError:
            relative = Path(".")
        target = self.data_dir / "runtime" / "worktrees" / run["id"]
        target.parent.mkdir(parents=True, exist_ok=True)
        _git(["worktree", "add", "--detach", str(target)], top)
        run.update(isolated=True, origin_dir=str(workspace), workspace_dir=str((target / relative).resolve()))

    def _new_run(self, agent: str, card_id: str, workspace: str, prompt: str, step_ids: Sequence[str],
                 plan_mode: bool, model: str, effort: str) -> Dict[str, Any]:
        now = self.store._now()
        return {"id": "run-" + uuid.uuid4().hex[:12], "agent": agent, "card_id": card_id,
                "step_ids": [str(item) for item in step_ids], "workspace_dir": workspace,
                "plan_mode": bool(plan_mode), "model": model, "effort": effort, "state": "running",
                "native_session_id": "", "turn_index": 0, "pending": [], "awaiting_answer": False, "pid": None,
                "prompt": prompt, "error": "", "exit_code": None, "created_at": now, "updated_at": now,
                "finished_at": None, "role": ROLE_SOLO, "team": [agent], "dispatch_id": "", "parent_run_id": "",
                "instruction": "", "conclusion": "", "queue_position": 0, "isolated": False}

    # ------------------------------------------------------------ 主导分工

    def dispatch_runs(self, dispatch_id: str, card_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """一次派单里的全部运行（主导 + 分工），主导在前。"""
        if card_id is None:
            try:
                card_id = self.store.get_run(dispatch_id)["card_id"]
            except LookupError:
                return []
        rows = [run for run in self.store.list_runs(card_id=card_id)
                if (run.get("dispatch_id") or run["id"]) == dispatch_id]
        return sorted(rows, key=lambda run: (run["id"] != dispatch_id, run["created_at"], run["id"]))

    def _running_assignments(self, dispatch_id: str, card_id: str) -> List[Dict[str, Any]]:
        return [run for run in self.dispatch_runs(dispatch_id, card_id)
                if run.get("role") == ROLE_ASSIGNMENT and run["state"] == "running"]

    def _lead_of(self, run_id: str) -> Dict[str, Any]:
        lead = self.store.get_run(run_id)
        if lead.get("role") != ROLE_LEAD:
            # 分工（或单助手派单）不能启动分工；工具授权里本来就没有这个范围，这里是第二道防线。
            raise RunError("只有多助手派单的主导助手可以启动或查询分工；分工不能再启动分工")
        return lead

    def start_assignment(self, lead_run_id: str, agent: str, instruction: str,
                         step_ids: Sequence[str] = ()) -> Dict[str, Any]:
        """主导助手启动一个分工：同一派单、同一执行目录，同时至多 MAX_ASSIGNMENTS 个。"""
        instruction = (instruction or "").strip() if isinstance(instruction, str) else ""
        if not instruction:
            raise RunError("分工必须有分工指令")
        if len(instruction) > INSTRUCTION_LIMIT:
            raise RunError("分工指令过长")
        agent = canonical_agent_name(agent)
        with self.lock:
            self._check_open()
            lead = self._lead_of(lead_run_id)
            if lead["state"] != "running":
                raise RunError("主导助手当前没有在运行，不能启动分工")
            if lead["plan_mode"]:
                raise RunError("先出方案的派单在用户批准方案前不能启动分工")
            if agent not in lead["team"]:
                raise RunError(f"分工助手必须是本次派单的成员：{'、'.join(lead['team'])}")
            if agent not in SUPPORTED_AGENTS:
                raise RunError(f"内置执行器目前支持 {'、'.join(SUPPORTED_AGENTS)}")
            steps = [str(item) for item in step_ids] or list(lead["step_ids"])
            if lead["step_ids"] and set(steps) - set(lead["step_ids"]):
                raise RunError("分工的相关步骤必须在本次派单范围内")
            running = self._running_assignments(lead["dispatch_id"], lead["card_id"])
            if len(running) >= MAX_ASSIGNMENTS:
                raise RunError(f"同一派单同时运行的分工最多 {MAX_ASSIGNMENTS} 个，请等其中一个结束（用 read_assignments 查询）")
            card = self.store.get_card(lead["card_id"])
            run = self._new_run(agent, lead["card_id"], lead["workspace_dir"],
                                assignment_prompt(str(card.get("name") or ""), lead["agent"], instruction, steps),
                                steps, False, "", "")
            run.update(role=ROLE_ASSIGNMENT, team=list(lead["team"]), dispatch_id=lead["dispatch_id"],
                       parent_run_id=lead["id"], instruction=instruction)
            self.store.save_run(run)
            try:
                self._begin_turn(run, run["prompt"], resume=False)
            except RunError as exc:
                self._finish(run, "failed", error=str(exc))
                raise
            self._record(lead, {"kind": "assignment_started", "run_id": run["id"], "agent": agent,
                                "instruction": instruction[:20000], "step_ids": steps})
            run["announced"] = True
            self.store.save_run(run)
            self._card_activity(lead, "assignment_started", {"assignment_id": run["id"], "agent": agent,
                                                            "instruction": instruction[:2000], "step_ids": steps})
            return {"ok": True, "assignment_id": run["id"], "agent": agent, "state": "running",
                    "running_assignments": len(running) + 1, "limit": MAX_ASSIGNMENTS}

    @staticmethod
    def _assignment_view(run: Dict[str, Any]) -> Dict[str, Any]:
        state = run["state"]
        return {"assignment_id": run["id"], "agent": run["agent"], "state": state,
                "instruction": run.get("instruction", ""), "step_ids": run["step_ids"],
                "result": run.get("conclusion", "") if state == "done" else "",
                "error": run.get("error", "") if state in ("failed", "interrupted") else "",
                "finished_at": run.get("finished_at")}

    def read_assignments(self, lead_run_id: str, assignment_id: str = "", wait_seconds: float = 0) -> Dict[str, Any]:
        """主导助手查询分工状态与结果；wait_seconds > 0 时等相关分工都结束（或超时）再返回。"""
        deadline = time.monotonic() + max(0.0, min(float(wait_seconds or 0), MAX_WAIT_SECONDS))
        with self.lock:
            lead = self._lead_of(lead_run_id)
            while True:
                rows = [run for run in self.dispatch_runs(lead["dispatch_id"], lead["card_id"])
                        if run.get("role") == ROLE_ASSIGNMENT and (not assignment_id or run["id"] == assignment_id)]
                if assignment_id and not rows:
                    raise RunError("本次派单里没有这个分工")
                pending = [run for run in rows if run["state"] == "running"]
                remaining = deadline - time.monotonic()
                if not pending or remaining <= 0 or self._closing:
                    break
                self._changed.wait(remaining)
            return {"assignments": [self._assignment_view(run) for run in rows], "running": len(pending),
                    "limit": MAX_ASSIGNMENTS}

    def end_assignments(self, dispatch_id: str, reason: str = "") -> List[str]:
        """主导结束派单时，停下这次派单里还在运行的分工；返回被停下的分工运行号。"""
        with self.lock:
            targets = [run["id"] for run in self.dispatch_runs(dispatch_id) if run.get("role") == ROLE_ASSIGNMENT
                       and run["state"] == "running"]
        stopped = []
        for run_id in targets:
            try:
                self.interrupt(run_id, reason=reason)
                stopped.append(run_id)
            except RunError:
                pass  # 恰好自己结束了
        return stopped

    def _stop_assignments_of(self, lead: Dict[str, Any]) -> None:
        """主导进程退出（完成、失败或被中断）后，同一派单里还没结束的分工自动停止，并在主导时间线记下原因。"""
        if self._closing:
            return
        cause = {"done": "主导助手已结束", "failed": "主导助手已失败", "interrupted": "主导助手被中断"}.get(lead["state"], "主导助手已结束")
        stopped = self.end_assignments(self._dispatch_of(lead), reason=f"{cause}，未结束的分工自动停止")
        if stopped:
            self._record(lead, {"kind": "assignments_stopped", "run_ids": stopped, "state": lead["state"],
                                "text": f"{cause}，{len(stopped)} 个未结束的分工已自动停止"})

    def _card_activity(self, run: Dict[str, Any], action: str, extra: Dict[str, Any]) -> None:
        from store import Actor

        try:
            self.store.record_dispatch_event(run["card_id"], run["dispatch_id"] or run["id"], action,
                                             Actor(kind="assistant", name=run["agent"], dispatch_id=run["dispatch_id"] or run["id"],
                                                   source="tools"), extra)
        except LookupError:
            LOGGER.debug("Card of run %s is gone", run["id"])

    # 目录占用（#56）：属于整个派单（主导 + 它启动的全部分工），不是单个运行。占用不另存一份状态，
    # 由运行记录推出：某目录上有 state == running 的运行，它所属的派单就占用着该目录。

    def _running_on(self, key: str) -> List[Dict[str, Any]]:
        return [run for run in self.store.list_runs(states=["running"]) if directory_key(run["workspace_dir"]) == key]

    def _queued_on(self, key: str) -> List[Dict[str, Any]]:
        rows = [run for run in self.store.list_runs(states=[STATE_QUEUED]) if directory_key(run["workspace_dir"]) == key]
        return sorted(rows, key=lambda run: (run.get("queued_at") or 0, run["id"]))

    def _admit(self, run: Dict[str, Any], text: str, *, resume: bool) -> None:
        """开始一轮前先过目录这一关（调用方持有 self.lock，运行已保存）：可以开始就开始，否则排队。"""
        key = directory_key(run["workspace_dir"])
        mine = self._dispatch_of(run)
        owners = {self._dispatch_of(item) for item in self._running_on(key) if item["id"] != run["id"]}
        waiting = [item for item in self._queued_on(key) if item["id"] != run["id"]]
        if mine in owners or not (owners or waiting):
            self._start_now(run, text, resume=resume)
            return
        run.update(state=STATE_QUEUED, queued_at=time.time_ns(), queued_text=text, queued_resume=resume,
                   error="", exit_code=None, finished_at=None, pid=None, awaiting_answer=False)
        self._touch(run)
        self.store.save_run(run)
        self._renumber(key)
        position = self.store.get_run(run["id"]).get("queue_position", 0)
        self._record(run, {"kind": "queued", "position": position,
                           "text": f"执行目录正被另一个派单占用，排在第 {position} 位，前面的结束后自动开始"})

    def _start_now(self, run: Dict[str, Any], text: str, *, resume: bool) -> None:
        for name in ("queued_at", "queued_text", "queued_resume"):
            run.pop(name, None)
        run["queue_position"] = 0
        if not resume:
            self._on_dispatch_started(run)
        try:
            self._begin_turn(run, text, resume=resume)
        except RunError as exc:
            if not resume:
                self._finish(run, "failed", error=str(exc))
            else:
                run["state"] = "interrupted" if run.get("state") == STATE_QUEUED else run["state"]
                self.store.save_run(run)
            raise

    def _renumber(self, key: str) -> None:
        """重排该目录队列的位次并把变化推给浏览器。"""
        holders = sorted({self._dispatch_of(item) for item in self._running_on(key)})
        for index, run in enumerate(self._queued_on(key), start=1):
            holder = holders[0] if holders else ""
            if run.get("queue_position") != index or run.get("queue_holder") != holder:
                run.update(queue_position=index, queue_holder=holder)
                self._touch(run)
                self.store.save_run(run)

    def _on_dispatch_started(self, lead_run: Dict[str, Any]) -> None:
        """派单开始（拿到目录、尚未启动助手进程）。占用由运行记录推出，这里只确保它不带排队痕迹。"""
        lead_run["queue_position"] = 0
        lead_run.pop("queue_holder", None)

    def _on_dispatch_idle(self, dispatch_id: str, card_id: str) -> None:
        """派单里已经没有运行中的运行：目录释放，放行队列里排第一的派单。"""
        if self._recovering:
            return
        try:
            key = directory_key(self.store.get_run(dispatch_id)["workspace_dir"])
        except LookupError:
            return
        self._dispatch_next(key)

    def _dispatch_next(self, key: str) -> None:
        """目录空闲则启动队首（若有）；队首启动失败就继续下一个。"""
        while not self._closing and not self._running_on(key):
            queue = self._queued_on(key)
            if not queue:
                break
            head = queue[0]
            text, resume = head.get("queued_text") or head["prompt"], bool(head.get("queued_resume"))
            try:
                self._start_now(head, text, resume=resume)
            except RunError as exc:
                LOGGER.warning("Queued dispatch %s cannot start: %s", self._dispatch_of(head), redact_log(str(exc)))
                if head["state"] == STATE_QUEUED:  # 恢复型排队启动失败：不再留在队里
                    self._finish(head, "interrupted", error=str(exc))
        self._renumber(key)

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
            scopes = self._scopes_of(run)
            token = self.grants.mint(self._dispatch_of(run), run["card_id"], run["step_ids"], agent=agent,
                                     scopes=scopes, run_id=run_id, role=run.get("role") or ROLE_SOLO)
            spec = tool_client.mcp_server_spec(token, self.port, scopes)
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
            process = self.popen(command, cwd=run["workspace_dir"], env=env, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, **hidden_window_options())
        except RunError:
            self._revoke(run)
            raise
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self._revoke(run)
            self._remove_mcp_file(mcp_file)
            raise RunError(f"无法启动助手：{exc}") from exc
        live = _Live(process, EventParser(agent), mcp_file, acp)
        self._live[run_id] = live
        run["turn_index"] += 1
        run.pop("restart_interrupted", None)
        run.pop("open_question", None)
        run.update(state="running", pid=process.pid, error="", exit_code=None, finished_at=None,
                   awaiting_answer=False, process_identity=process_identity(process.pid))
        self._touch(run)
        self.store.save_run(run)
        self._record(run, {"kind": "user_message", "text": text[:20000], "prompt": run["turn_index"] == 1,
                           "resumed": resume})
        close_after = agent in {"Codex", "DeepSeek"}
        workbench_runtime.spawn(f"run-stderr-{run_id}", self._read_stderr, live)
        workbench_runtime.spawn(f"run-stdin-{run_id}", self._write_stdin, live, first, close_after)
        workbench_runtime.spawn(f"run-reader-{run_id}", self._pump, run_id, live)

    @staticmethod
    def _dispatch_of(run: Dict[str, Any]) -> str:
        return run.get("dispatch_id") or run["id"]

    @staticmethod
    def _scopes_of(run: Dict[str, Any]):
        """主导多一个分工范围；分工只读写选定步骤，没有分工范围，也不能提问或结束派单。"""
        role = run.get("role")
        if role == ROLE_LEAD:
            return (*DISPATCH_SCOPES, SCOPE_LEAD)
        if role == ROLE_ASSIGNMENT:
            return (SCOPE_READ, SCOPE_WRITE)
        return DISPATCH_SCOPES

    def _touch(self, run: Dict[str, Any]) -> None:
        run["updated_at"] = self.store._now()

    def _record(self, run: Dict[str, Any], event: Dict[str, Any]) -> Dict[str, Any]:
        return self.store.append_agent_event(run["id"], {
            **event, "turn": run["turn_index"], "dispatch_id": self._dispatch_of(run),
        })

    @staticmethod
    def _read_stderr(live: _Live) -> None:
        tail = bytearray()
        clipped = False
        try:
            with live.process.stderr as stream:
                for chunk in iter(lambda: stream.read1(_STDERR_TAIL), b""):
                    tail.extend(chunk)
                    if len(tail) > _STDERR_TAIL:
                        del tail[:-_STDERR_TAIL]
                        clipped = True
                    # A descendant may keep the pipe open. Keep the tail available before EOF.
                    complete = tail.partition(b"\n")[2] if clipped else tail
                    live.stderr_tail = redact_log(complete.decode("utf-8", errors="replace").strip())
        except (OSError, ValueError):
            pass
        finally:
            live.stderr_ready.set()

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
            # Descendants can hold the inherited pipe open after the assistant exits.
            live.stderr_ready.wait(timeout=1)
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
                run["open_question"] = str(event.get("text") or "")
                self._touch(run)
                self.store.save_run(run)
                self.store.publish_run_notice(run, "question")
            elif kind == "turn_ended":
                live.turn_ok = bool(event.get("ok"))
                if not live.turn_ok:
                    live.last_error = event.get("text") or live.last_error
                else:
                    run["conclusion"] = str(event.get("text") or "")[:CONCLUSION_LIMIT]
                    self.store.save_run(run)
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
        run.pop("open_question", None)
        self.store.save_run(run)
        self._record(run, {"kind": "user_message", "text": text})
        line = json.dumps({"type": "user", "message": {"role": "user", "content": [
            {"type": "text", "text": text}]}}, ensure_ascii=False) + "\n"
        self._write_stdin(live, line, False)
        return True

    # ------------------------------------------------------------ 进程退出

    def _revoke(self, run: Dict[str, Any]) -> None:
        """撤销这次运行的授权（只这一次运行；同派单里别的运行不受影响）。"""
        try:
            self.grants.revoke(self._dispatch_of(run), "turn_ended", run_id=run["id"])
        except OSError:
            LOGGER.warning("Cannot revoke grant of dispatch %s", self._dispatch_of(run))

    @staticmethod
    def _remove_mcp_file(path: Optional[Path]) -> None:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                LOGGER.warning("Cannot remove temporary MCP configuration")

    def _after_exit(self, run_id: str, live: _Live, code: Optional[int]) -> None:
        with self.lock:
            self._live.pop(run_id, None)
            self._remove_mcp_file(live.mcp_file)
            try:
                run = self.store.get_run(run_id)
            except LookupError:
                self.grants.revoke(run_id, "turn_ended")
                return
            self._revoke(run)
            if live.interrupted:
                self._record(run, {"kind": "turn_ended", "ok": False, "interrupted": True, "text": live.stop_reason or "已中断"})
                if live.shutting_down:  # 工作台正常关闭：和崩溃重启一样标为“重启中断”，下次启动后可一键恢复
                    run["restart_interrupted"] = True
                    self._record(run, {"kind": "turn_ended", "ok": False, "interrupted": True,
                                       "text": "工作台关闭，运行被中断"})
                    self._finish(run, "interrupted", code=code, error="工作台重启")
                    return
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
            error = live.last_error or live.stderr_tail or (
                "助手退出前没有给出结束事件" if live.turn_ok is None else "本轮失败")
            if live.turn_ok is None and code not in (0, None):
                error = live.last_error or live.stderr_tail or f"助手异常退出（退出码 {code}）"
            if not live.last_error:
                self._record(run, {"kind": "error", "text": error})
            self._finish(run, "failed", code=code, error=error)

    def _finish(self, run: Dict[str, Any], state: str, *, code: Optional[int] = None, error: str = "") -> None:
        run.update(state=state, exit_code=code, error=redact_log(error), pid=None, process_identity=None,
                   finished_at=self.store._now(), awaiting_answer=False)
        if state == "interrupted":
            run["pending"] = []
        self._touch(run)
        self.store.save_run(run)
        if state in {"done", "failed"}:
            self.store.publish_run_notice(run, "finished")
        if run.get("role") == ROLE_ASSIGNMENT and run.get("announced"):
            self._announce_assignment_end(run)
        if run.get("role") == ROLE_LEAD:
            self._stop_assignments_of(run)
        dispatch_id = self._dispatch_of(run)
        if not any(item["state"] == "running" for item in self.dispatch_runs(dispatch_id, run["card_id"])):
            self._on_dispatch_idle(dispatch_id, run["card_id"])
        with self._changed:
            self._changed.notify_all()

    def _announce_assignment_end(self, run: Dict[str, Any]) -> None:
        """分工结束（完成、失败或中断）：在主导的时间线与卡片动态里记一笔，主导据此知道可以去查结果。"""
        try:
            lead = self.store.get_run(run["parent_run_id"])
        except LookupError:
            return
        text = run.get("conclusion", "") if run["state"] == "done" else run.get("error", "")
        self._record(lead, {"kind": "assignment_ended", "run_id": run["id"], "agent": run["agent"],
                            "state": run["state"], "text": text[:CONCLUSION_LIMIT]})
        self._card_activity(lead, "assignment_ended", {"assignment_id": run["id"], "agent": run["agent"],
                                                      "state": run["state"], "summary": text[:500]})

    # ------------------------------------------------------------ 中断、追加、恢复

    def interrupt(self, run_id: str, reason: str = "") -> Dict[str, Any]:
        with self.lock:
            live = self._live.get(run_id)
            run = self.store.get_run(run_id)
            if run["state"] == STATE_QUEUED:  # 取消排队：还没启动过助手，只需离开队伍
                for name in ("queued_at", "queued_text", "queued_resume"):
                    run.pop(name, None)
                run["queue_position"] = 0
                self._record(run, {"kind": "turn_ended", "ok": False, "interrupted": True, "text": "已取消排队"})
                self._finish(run, "interrupted", error="已取消排队")
                self._renumber(directory_key(run["workspace_dir"]))
                return self.get(run_id)
            if live is None or run["state"] != "running":
                raise RunError("这次运行没有在进行")
            live.interrupted = True
            live.stop_reason = reason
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
                run.pop("open_question", None)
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
                self._admit(run, text, resume=True)
            elif run["state"] == STATE_QUEUED:
                raise RunError("这次运行还在排队，开始后再追加，或先取消排队")
            else:
                raise RunError("这次运行当前不能追加")
            return self.get(run_id)

    def resume(self, run_id: str, text: str = "") -> Dict[str, Any]:
        with self.lock:
            self._check_open()
            run = self.store.get_run(run_id)
            if run["state"] not in SETTLED_STATES or run_id in self._live:
                raise RunError("只有已结束或被中断的运行可以恢复")
            if not run.get("native_session_id") and not run["turn_index"]:
                self._admit(run, run["prompt"], resume=False)  # 排队时被取消、从没启动过：按原提示词重新开始
            else:
                self._admit(run, (text or "").strip() or RESUME_PROMPT, resume=True)
            return self.get(run_id)

    # ------------------------------------------------------------ 重启与关闭

    def _recover(self) -> None:
        """工作台重启时仍标为运行中的运行：结束残留进程，标为已中断，等用户一键恢复。"""
        self._recovering = True  # 先把运行中的全部标好，再统一放行队列，避免边标边启动
        for run in self.store.list_runs(states=list(ACTIVE_STATES)):
            if run.get("pid"):
                try:
                    stop_recovered_process(run["pid"], run.get("process_identity"))
                except (OSError, ValueError, subprocess.SubprocessError):
                    LOGGER.warning("Cannot stop leftover process of run %s", run["id"])
            self._record(run, {"kind": "turn_ended", "ok": False, "interrupted": True, "text": "工作台重启，运行被中断"})
            run["restart_interrupted"] = True
            self._finish(run, "interrupted", error="工作台重启")
            self._revoke(run)
        self._recovering = False
        with self.lock:
            keys = {directory_key(run["workspace_dir"]) for run in self.store.list_runs(states=[STATE_QUEUED])}
            for key in sorted(keys):
                self._dispatch_next(key)

    def shutdown(self) -> None:
        with self.lock:
            self._closing = True
            global _ACTIVE
            if _ACTIVE is self:
                _ACTIVE = None
            live = list(self._live.values())
            for item in live:
                item.interrupted = item.shutting_down = True
                self._close_stdin(item)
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
