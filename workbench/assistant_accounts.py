"""Local assistant identities and capabilities reported by their installed CLIs."""

import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from config import LOGGER, TEST_MODE
from storage import atomic_write_json, load_json

import antigravity_credentials


MANAGED_FLAGS = ["-c", 'cli_auth_credentials_store="file"', "-c", 'model_provider="openai"']
PROVIDERS = {"Codex", "Antigravity", "DeepSeek"}


def _timestamp(value):
    if type(value) in (int, float) and 0 < value < 253402300800:
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    if isinstance(value, str):
        try:
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if date.tzinfo and date.year > 1970:
                return date.isoformat()
        except ValueError:
            pass
    return None


def _quota(label, remaining, reset):
    if type(remaining) in (int, float) and 0 <= remaining <= 100:
        return {"label": label, "remaining": remaining, "reset_at": _timestamp(reset)}
    return None


def _hidden():
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def _codex_status(command, env, cwd):
    with subprocess.Popen(
        [*command, "app-server"], env=env, cwd=cwd, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
        errors="replace", **_hidden(),
    ) as child:
        messages = queue.Queue()

        def read():
            for line in child.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict) and "id" in message:
                    messages.put(message)
            messages.put(None)

        threading.Thread(target=read, daemon=True).start()
        next_id = 0
        deadline = time.monotonic() + 15

        def send(method, params=None, *, notify=False, reserve=0.0):
            """Call one RPC, waiting at most until the deadline (or `reserve` more).

            A reserve keeps a late but important call such as the quota read from
            being starved by earlier calls that used the whole shared budget.
            """
            nonlocal next_id
            request = {"method": method}
            if params is not None:
                request["params"] = params
            if not notify:
                next_id += 1
                request["id"] = next_id
            child.stdin.write(json.dumps(request) + "\n")
            child.stdin.flush()
            if notify:
                return
            limit = deadline
            if reserve:
                limit = max(limit, time.monotonic() + reserve)
            while True:
                message = messages.get(timeout=max(0, limit - time.monotonic()))
                if message is None:
                    raise OSError("Codex app-server disconnected")
                if message.get("id") == next_id:
                    result = message.get("result")
                    return result if isinstance(result, dict) else {}

        try:
            send("initialize", {"clientInfo": {"name": "personal_workbench", "version": "1.0"}})
            send("initialized", notify=True)
            account = send("account/read", {"refreshToken": False}).get("account") or {}
            identity = account.get("email") if account.get("type") == "chatgpt" else None
            models = {}
            known = False
            cursor = None
            quota = []
            failures = []
            if account:
                for _ in range(20):
                    page = send("model/list", {"limit": 100, "cursor": cursor, "includeHidden": False})
                    if not isinstance(page.get("data"), list):
                        break
                    for row in page["data"]:
                        model = row.get("model")
                        if isinstance(model, str) and model and not row.get("hidden"):
                            models[model] = [level["reasoningEffort"]
                                             for level in row.get("supportedReasoningEfforts", [])
                                             if isinstance(level.get("reasoningEffort"), str)]
                    cursor = page.get("nextCursor")
                    if not cursor:
                        known = True
                        break
                try:
                    limits = send("account/rateLimits/read", reserve=10).get("rateLimits") or {}
                    for key in ("primary", "secondary"):
                        window = limits.get(key) or {}
                        used = window.get("usedPercent")
                        if type(used) in (int, float):
                            quota.append(_quota(f"{window.get('windowDurationMins') or '?'} 分钟",
                                                100 - used, window.get("resetsAt")))
                    if not quota:
                        LOGGER.warning("Codex reported no rate-limit windows for the active account")
                        failures.append("Codex 未返回额度窗口")
                except (OSError, queue.Empty) as exc:
                    LOGGER.warning("Cannot read Codex rate limits", exc_info=True)
                    failures.append(f"读取额度失败（{type(exc).__name__}）")
            result = {"identity": identity, "signed_in": bool(account), "models": models if known else {},
                      "models_known": known, "quota": list(filter(None, quota))}
            if failures:
                result["error"] = "；".join(failures)
            return result
        finally:
            child.kill()


def _agy_status(command, env, cwd):
    def run(*args):
        return subprocess.run([*command, *args], env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                              capture_output=True, encoding="utf-8", errors="replace",
                              timeout=15, check=True, **_hidden()).stdout

    models = {}
    quota = []
    failures = []
    try:
        for line in run("models").splitlines():
            slug, sep, _ = line.partition("\t")
            if sep and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", slug):
                models[slug] = []
    except (OSError, subprocess.SubprocessError) as exc:
        # Never degrade to a silent "unknown": keep the reason for the log and
        # for the surface that has to state the value is unavailable.
        LOGGER.warning("Cannot read Antigravity models", exc_info=True)
        failures.append(f"读取模型列表失败（{type(exc).__name__}）")
    try:
        result = json.loads(run("usage", "--json"))
        if result.get("status") == "SUCCESS":
            for group in result["command"]["data"]["groups"]:
                for bucket in group["buckets"]:
                    remaining = bucket.get("remaining_fraction")
                    if type(remaining) in (int, float):
                        quota.append(_quota(f"{group['name']} · {bucket['name']}",
                                            remaining * 100, bucket.get("reset_time")))
        else:
            LOGGER.warning("Antigravity usage did not report SUCCESS: %s", result.get("status"))
            failures.append(f"额度接口返回 {result.get('status') or '未知状态'}")
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        LOGGER.warning("Cannot read Antigravity quota", exc_info=True)
        failures.append(f"读取额度失败（{type(exc).__name__}）")
    status = {"models": models, "models_known": bool(models), "quota": list(filter(None, quota))}
    if failures:
        status["error"] = "；".join(failures)
    return status


class AssistantAccounts:
    def __init__(self, data_dir, resolve_command):
        self.path = Path(data_dir) / "runtime" / "assistant-accounts.json"
        self.homes = self.path.parent / "assistant-profiles"
        self.resolve_command = resolve_command
        self.lock = threading.RLock()
        # Probing a provider CLI can block for seconds. It must never hold
        # `lock`, which also serializes account switches and turn admission.
        self.probes = threading.Lock()
        self.document = load_json(self.path) if self.path.exists() else {"active": "", "accounts": {}}
        # Codex keeps its section at the top level for compatibility with files
        # written before Antigravity accounts existed.
        self.document.setdefault("antigravity", {"active": "", "accounts": {}})
        self.cache = {}
        self.login_process = None
        self.runs = {}

    def direct_runs(self, agent=None):
        return [key for key, run in self.runs.items()
                if not run.finished.is_set() and (agent is None or getattr(run, "agent", "") == agent)]

    def stop_direct_run(self, key):
        run = self.runs[key]
        with run.lock:
            run.interrupted = True
            if run.process and run.process.poll() is None:
                run.terminate(run.process)
        if not run.finished.wait(5):
            raise TimeoutError("派单进程尚未退出，请重试切换")

    def saved_accounts(self, agent):
        """The saved accounts of one assistant, as ``{id: entry}``."""
        if agent == "Codex":
            return self.document.get("accounts", {})
        if agent == "Antigravity":
            return self.document.get("antigravity", {}).get("accounts", {})
        return {}

    def active(self, agent):
        if agent == "Codex":
            return self.document["active"]
        if agent == "Antigravity":
            return self.document.get("antigravity", {}).get("active", "")
        return ""

    def set_active(self, agent, account):
        with self.lock:
            if agent == "Codex":
                updated = {**self.document, "active": account}
            else:
                section = self.document.get("antigravity", {"active": "", "accounts": {}})
                updated = {**self.document, "antigravity": {**section, "active": account}}
            atomic_write_json(self.path, updated)
            self.document = updated

    def environment(self, agent, account, inherited=None):
        env = dict(os.environ if inherited is None else inherited)
        if agent == "Codex" and account:
            for name in list(env):
                if name.upper() in {"CODEX_HOME", "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN",
                                    "OPENAI_BASE_URL", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "CHATGPT_BASE_URL"}:
                    del env[name]
            env["CODEX_HOME"] = str(self.homes / account)
        if agent == "Antigravity" and os.name == "nt" and env.get("WORKBENCH_AGY_USERPROFILE"):
            env["USERPROFILE"] = env["WORKBENCH_AGY_USERPROFILE"]
        return env

    def _cached(self, key, refresh):
        cached = self.cache.get(key)
        if cached and not refresh and time.monotonic() - cached[0] < 120:
            return cached[1]
        return None

    def warm(self, agent, account=""):
        """Read a provider's status so a later check needs no blocking call.

        Callers hold `lock` while they decide which account a launch uses. That
        decision must not wait on a CLI probe, so they refresh the reading first
        and only consult the cache once they are inside the lock.
        """
        self.status(agent, account)

    def validate_cached(self, agent, account, model, effort):
        """Validate against the reading `warm` already took, never probing here."""
        model, effort = str(model or "").strip(), str(effort or "").strip()
        if not account and not model and not effort:
            return
        if self._cached((agent, account), False) is None:
            raise RuntimeError(f"{agent} 账号状态尚未核实，请重试读取后再操作")
        self.validate(agent, account, model, effort)

    def status(self, agent, account="", *, refresh=False):
        key = agent, account
        status = self._cached(key, refresh)
        if status is not None:
            return status
        if TEST_MODE or agent not in {"Codex", "Antigravity"}:
            return {"models": {}, "models_known": False, "quota": []}
        with self.probes:
            status = self._cached(key, refresh)
            if status is not None:
                return status
            status = {"models": {}, "models_known": False, "quota": []}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                command = self.resolve_command(agent)
                if agent == "Codex":
                    status = _codex_status(command + (MANAGED_FLAGS if account else []),
                                           self.environment(agent, account), self.path.parent)
                else:
                    status = _agy_status(command, self.environment(agent, account), self.path.parent)
            except (OSError, ValueError, TypeError, AttributeError, KeyError, queue.Empty, subprocess.SubprocessError) as exc:
                # Report the reason instead of degrading to a silent "unknown".
                LOGGER.warning("Cannot read %s assistant status", agent, exc_info=True)
                status["error"] = f"无法读取 {agent} 状态（{type(exc).__name__}）"
            if status["quota"]:
                status["observed_at"] = datetime.now(timezone.utc).isoformat()
            self.cache[key] = time.monotonic(), status
            return status

    def snapshot(self, agent, *, refresh=False):
        if agent == "Antigravity":
            return self.antigravity_snapshot(refresh=refresh)
        with self.lock:
            active = self.active(agent)
            labels = list(self.document["accounts"].items()) if agent == "Codex" else []
        return {"active": active, "accounts": [{"id": key, "label": label} for key, label in labels],
                **self.status(agent, active, refresh=refresh)}

    # --- Antigravity: several saved logins for the one native slot agy reads -----

    def _snapshot_secret(self, account):
        from onboarding import credential
        return credential(f"antigravity:{account}")

    def _save_snapshot_secret(self, account, value):
        from onboarding import save_credential
        # Same DPAPI-sealed store as every other local credential; an empty
        # value removes the entry.
        save_credential(f"antigravity:{account}", value)

    def antigravity_slot(self):
        """What agy is signed in as right now, or None when it is not."""
        return antigravity_credentials.read()

    def antigravity_snapshot(self, *, refresh=False):
        with self.lock:
            section = self.document.get("antigravity", {"active": "", "accounts": {}})
            active = section.get("active", "")
            saved = [(key, dict(value)) for key, value in section.get("accounts", {}).items()]
        slot = error = None
        try:
            slot = antigravity_credentials.read()
        except antigravity_credentials.AntigravityCredentialError as exc:
            error = str(exc)
        return {
            "active": active,
            "accounts": [{"id": key, "label": value.get("label", ""), "email": value.get("email", "")}
                         for key, value in saved],
            "supported": antigravity_credentials.supported(),
            "identity": slot["identity"] if slot else None,
            "slot_digest": slot["digest"] if slot else "",
            "slot_source": slot["source"] if slot else "",
            **({"error": error} if error else {}),
            **self.status("Antigravity", "", refresh=refresh),
        }

    def antigravity_save(self, label):
        """Snapshot the login agy is using now, so it can be returned to later."""
        if not antigravity_credentials.supported():
            raise ValueError(antigravity_credentials.unsupported_reason())
        slot = antigravity_credentials.read()
        if slot is None:
            raise ValueError("尚未检测到 agy 登录，请先用 agy 登录一次再保存")
        label = str(label or "").strip()
        if not label or len(label) > 80:
            raise ValueError("请输入 1 至 80 字的账号名称")
        account = uuid.uuid4().hex
        self._save_snapshot_secret(account, slot["contents"])
        entry = {"label": label, "email": slot["identity"] or "", "digest": slot["digest"],
                 "saved_at": datetime.now(timezone.utc).isoformat()}
        with self.lock:
            section = self.document.get("antigravity", {"active": "", "accounts": {}})
            updated = {**self.document, "antigravity": {
                "active": section.get("active", "") or account,
                "accounts": {**section.get("accounts", {}), account: entry},
            }}
            atomic_write_json(self.path, updated)
            self.document = updated
        return account

    def antigravity_activate(self, account, expected_digest):
        """Install a saved login into agy's slot, refusing a slot that moved."""
        if not antigravity_credentials.supported():
            raise ValueError(antigravity_credentials.unsupported_reason())
        with self.lock:
            if account not in self.saved_accounts("Antigravity"):
                raise KeyError(account)
        contents = self._snapshot_secret(account)
        if not contents:
            raise ValueError("本地没有这个账号的凭据快照，请重新用 agy 登录后保存")
        return antigravity_credentials.write(contents, expected_digest)

    def antigravity_remove(self, account):
        """Forget a saved snapshot. agy's current login is never touched."""
        with self.lock:
            section = self.document.get("antigravity", {"active": "", "accounts": {}})
            if account not in section.get("accounts", {}):
                raise KeyError(account)
            remaining = {key: value for key, value in section["accounts"].items() if key != account}
            updated = {**self.document, "antigravity": {
                "active": "" if section.get("active") == account else section.get("active", ""),
                "accounts": remaining,
            }}
            atomic_write_json(self.path, updated)
            self.document = updated
        self._save_snapshot_secret(account, "")
        return {"removed": account}

    def remove_saved(self, agent, account):
        """Forget a saved account. The provider's own sign-in is never touched."""
        if agent == "Antigravity":
            return self.antigravity_remove(account)
        with self.lock:
            if account not in self.document.get("accounts", {}):
                raise KeyError(account)
            if account == self.active("Codex"):
                raise ValueError("不能删除正在生效的 Codex 账号，请先切换到其他账号")
            updated = {**self.document,
                       "accounts": {key: value for key, value in self.document["accounts"].items()
                                    if key != account}}
            atomic_write_json(self.path, updated)
            self.document = updated
        self.cache.pop(("Codex", account), None)
        shutil.rmtree(self.homes / account, ignore_errors=True)
        return {"removed": account}

    def login(self, label, account=""):
        if self.login_process and self.login_process.poll() is None:
            raise RuntimeError("请先完成当前 Codex 登录")
        if account:
            if account not in self.document["accounts"] or account == self.active("Codex"):
                raise ValueError("请选择一个未生效的已保存账号")
        elif not label.strip() or len(label) > 80:
            raise ValueError("请输入 1 至 80 字的账号名称")
        command = self.resolve_command("Codex")
        if not account:
            account = uuid.uuid4().hex
            (self.homes / account).mkdir(parents=True, mode=0o700)
            updated = {**self.document, "accounts": {**self.document["accounts"], account: label.strip()}}
            atomic_write_json(self.path, updated)
            self.document = updated
        self.login_process = subprocess.Popen(
            [*command, "login", *MANAGED_FLAGS], env=self.environment("Codex", account),
            cwd=self.path.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, **_hidden(),
        )
        self.cache.pop(("Codex", account), None)
        return account

    def activate(self, account, identity):
        updated = {**self.document, "active": account, "identity": identity}
        atomic_write_json(self.path, updated)
        self.document = updated

    def validate(self, agent, account, model, effort):
        if not account and not model and not effort:
            return
        status = self.status(agent, account)
        with self.lock:
            expected = self.document.get("identity")
        if account and (not status.get("identity") or status["identity"] != expected):
            raise ValueError("当前 Codex 账号的登录状态无法核实，请到设置检查")
        if model and model not in status["models"]:
            raise ValueError(f"{agent} 当前账号无法确认模型 {model} 可用，请重新选择")
        if effort and effort not in status["models"].get(model, []):
            raise ValueError(f"{agent} 当前模型无法确认推理强度 {effort} 可用，请重新选择")
