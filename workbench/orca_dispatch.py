"""CLI contract for launching an assistant in an existing local Orca workspace."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from agent_catalog import resolve_agent_options


AGENT_IDS = {
    "Antigravity": "antigravity", "Codex": "codex", "Claude": "claude",
    "DeepSeek": "dsh",
}


class OrcaError(RuntimeError):
    def __init__(self, message, *, rejected=False):
        super().__init__(message)
        self.rejected = rejected


def _command(args):
    configured = os.environ.get("ORCA_CLI_COMMAND")
    binary = shutil.which(configured or ("orca-ide" if sys.platform.startswith("linux") else "orca"))
    if not binary:
        raise OrcaError("未找到 Orca CLI。", rejected=True)
    if os.name == "nt" and not binary.lower().endswith(".exe"):
        raise OrcaError("请将 ORCA_CLI_COMMAND 指向 Orca 的 .exe。", rejected=True)
    return [binary, *args, "--environment", "local", "--json"]


def _run(command):
    try:
        proc = subprocess.run(
            command, capture_output=True, encoding="utf-8", errors="replace", timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OrcaError(f"Orca CLI 未返回回执（{type(exc).__name__}）。") from exc
    try:
        data = json.loads(proc.stdout or proc.stderr)
    except ValueError:
        raise OrcaError("Orca CLI 未返回有效的 JSON 回执。") from None
    if not isinstance(data, dict):
        raise OrcaError("Orca CLI 回执格式无效。")
    if data.get("ok") is not True or proc.returncode:
        error = data.get("error")
        error = error if isinstance(error, dict) else {"message": error}
        code = error.get("code")
        message = error.get("message") or "Orca CLI 拒绝了请求。"
        details = error.get("details")
        operation = error.get("operationId")
        if not operation and isinstance(details, dict):
            operation = details.get("operationId")
        if operation:
            message = f"{message}（Orca operation ID: {operation}）"
        raise OrcaError(message, rejected=code in {"invalid_argument", "invalid_model", "invalid_effort", "agent_not_installed"} and not operation)
    result = data.get("result")
    if not isinstance(result, dict):
        raise OrcaError("Orca CLI 回执缺少 result。")
    return result


def _list(args, key):
    rows = _run(_command(args)).get(key)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise OrcaError(f"Orca CLI 回执缺少有效的 {key} 列表。")
    return rows


def worktrees():
    rows = _list(["worktree", "list"], "worktrees")
    return [
        {"selector": f"id:{row['id']}", "name": row.get("displayName") or row["path"],
         "path": row["path"], "branch": (row.get("branch") or "").removeprefix("refs/heads/")}
        for row in rows if row.get("id") and row.get("path") and not row.get("isArchived")
        and not row.get("isBare")
    ]


def installed_agents():
    return {row.get("id") for row in _list(["agent", "installed"], "agents")}


def resolve_workspace(selector, workspace_dir):
    rows = worktrees()
    if selector:
        workspace = next((row for row in rows if row["selector"] == selector), None)
        if workspace is None:
            raise ValueError("所选 Orca 工作区不可用，请重新选择。")
        return workspace

    directory = Path(workspace_dir)
    if not directory.is_absolute() or not directory.is_dir():
        raise ValueError("请选择 Orca 工作区，或在卡片上设置已有的本机执行目录。")
    directory = directory.resolve(strict=True)

    def match(candidates):
        return next((row for row in candidates
                     if Path(row["path"]).resolve() == directory), None)

    workspace = match(rows)
    if workspace is not None:
        return workspace
    kind = "git" if (directory / ".git").exists() else "folder"
    try:
        _run(_command(["repo", "add", "--path", str(directory), "--kind", kind]))
    except OrcaError as exc:
        # A dropped reply may follow a successful registration. Check before doing anything else.
        workspace = match(worktrees())
        if workspace is None:
            raise OrcaError(f"Orca 注册执行目录失败：{exc}") from exc
        return workspace
    workspace = match(worktrees())
    if workspace is None:
        raise OrcaError("Orca 未列出对应执行目录，请检查项目是否已归档。")
    return workspace


def choices():
    installed = installed_agents()
    return {"ok": True, "worktrees": worktrees(),
            "agents": [name for name, agent_id in AGENT_IDS.items() if agent_id in installed]}


def validate_options(agent, model, effort, accounts=None):
    if any(value is not None and not isinstance(value, str) for value in (model, effort)):
        raise ValueError("model 和 effort 必须为字符串。")
    model, effort = (model or "").strip(), (effort or "").strip()
    if effort and not model:
        raise ValueError("选择推理强度前必须选择模型。")
    if agent == "Antigravity" and effort:
        raise ValueError("Antigravity 的强度包含在模型标识中，请选择对应的模型。")
    if model and agent in {"Antigravity", "Codex"} and accounts is not None:
        # Orca uses the native login, including when card chat uses a managed Codex account.
        accounts.validate(agent, "", model, effort)
        return model, effort
    return resolve_agent_options(agent, model, effort)


def launch(agent, selector, model, effort, focus, prompt, envelope, *, envelope_instruction=""):
    args = ["agent", "launch", "--agent", AGENT_IDS[agent], "--worktree", selector]
    if model:
        args += ["--model", model]
    if effort:
        args += ["--effort", effort]
    if focus:
        args.append("--focus")
    command = _command([*args, "--prompt", prompt])
    # Windows counts UTF-16 code units, including the command line's quoting.
    # POSIX also limits individual arguments, even when total argv fits.
    if (len(subprocess.list2cmdline(command).encode("utf-16-le")) >= 64000 if os.name == "nt"
            else len(prompt.encode("utf-8")) >= 120000):
        prompt = f"请先完整读取本地任务信封并按其中的指令执行：{envelope}"
        if envelope_instruction:
            prompt += "\n" + envelope_instruction
        command = _command([*args, "--prompt", prompt])
    try:
        result = _run(command)
    except OrcaError as error:
        error.sent_prompt = prompt
        raise
    launch_result = result.get("launch", result)
    outcome = launch_result.get("outcome") if isinstance(launch_result, dict) else None
    if not isinstance(outcome, dict) or not outcome.get("kind") or not outcome.get("handle"):
        error = OrcaError("Orca 回执缺少启动类型或会话标识。")
        error.sent_prompt = prompt
        raise error
    receipt = launch_result.get("receipt")
    return {"outcome": outcome, "receipt": receipt if isinstance(receipt, dict) else {}}, prompt
