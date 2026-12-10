"""Which platform an execution assistant's requests are billed to.

This is deliberately not an Assistant Account. An account is a login identity the
provider's own CLI manages; an endpoint profile is the platform the assistant
talks to, chosen with a base URL and an API key the user supplies. DeepSeek has
no account interface at all -- its adapter reports neither credential status nor
a model list -- so this is the only way to move between the official API,
Bohrium and any other OpenAI-compatible platform.

Only the platforms the installed DeepSeek adapter can actually execute are
executable here: it routes to `deepseek-official` and `bohrium`, and exposes no
generic provider, so a SiliconFlow profile can hold a key and be inspected but
cannot drive a dispatch. The Workbench says so instead of pretending.

Balance readings are per platform and are never invented. DeepSeek's and
Bohrium's contracts were exercised against the live services; SiliconFlow's
follows its published `GET /v1/user/info`. A platform with no reading says so.
"""

import json
import os
import shutil
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from config import FIXTURE_MODE, LOGGER
from storage import atomic_write_json, load_json
import workbench_runtime

# `key_env` is the variable the DeepSeek adapter reads for that route, and
# `executable` says whether the adapter has a provider for it at all.
PLATFORMS = {
    "deepseek": {"label": "DeepSeek 官方", "base_url": "https://api.deepseek.com/v1",
                 "key_env": "DEEPSEEK_API_KEY", "executable": True, "balance": "deepseek"},
    "bohrium": {"label": "玻尔", "base_url": "https://openapi.dp.tech/openapi/v1",
                "key_env": "BOHRIUM_API_KEY", "executable": True, "balance": "bohrium"},
    "siliconflow": {"label": "硅基流动", "base_url": "https://api.siliconflow.cn/v1",
                    "key_env": "", "executable": False, "balance": "siliconflow"},
}

_BALANCE_TTL = 120
_HTTP_TIMEOUT = 20
_CLI_TIMEOUT = 40


def _hidden():
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def _now():
    return workbench_runtime.clock().now(timezone.utc).isoformat()


def _money(value):
    """Platforms answer with strings; keep the number and the unit apart."""
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return None


class _Reading:
    def __init__(self, available, lines=(), error=""):
        self.available = available
        self.lines = list(lines)
        self.error = error

    def payload(self):
        result = {"available": self.available, "lines": self.lines, "observed_at": _now()}
        if self.error:
            result["error"] = self.error
        return result


def _read_deepseek(api_key, base_url):
    if not api_key:
        return _Reading(False, error="没有保存 API 密钥")
    url = (base_url or PLATFORMS["deepseek"]["base_url"]).rstrip("/") + "/user/balance"
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}",
                                                   "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT) as response:
            document = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return _Reading(False, error=f"HTTP {exc.code}")
    except (urllib.error.URLError, ValueError, OSError) as exc:
        return _Reading(False, error=f"无法连接（{type(exc).__name__}）")
    infos = document.get("balance_infos")
    if not isinstance(infos, list):
        return _Reading(False, error="平台返回了无法识别的余额结构")
    lines = []
    for info in infos:
        if not isinstance(info, dict):
            continue
        amount = _money(info.get("total_balance"))
        if amount is None:
            continue
        lines.append({"label": "账户余额", "amount": amount,
                      "unit": str(info.get("currency") or "")})
    if not lines:
        return _Reading(False, error="平台没有返回余额明细")
    return _Reading(True, lines)


def _bohr_command():
    """Bohrium ships an npm shim, which CreateProcess cannot run directly."""
    executable = shutil.which("bohr")
    if not executable:
        return None
    try:
        from assistant_runtime import native_argv as _native_argv
        return _native_argv([executable])
    except (ValueError, OSError, FileNotFoundError):
        return [executable]


def _read_bohrium(base_url):
    """Bohrium reports through its own CLI login, which also carries the photons."""
    command = _bohr_command()
    if command is None:
        return _Reading(False, error="未安装 bohr CLI")
    try:
        completed = subprocess.run([*command, "billing", "balance", "-o", "json"],
                                   capture_output=True, encoding="utf-8", errors="replace",
                                   timeout=_CLI_TIMEOUT, **_hidden())
    except (OSError, subprocess.SubprocessError) as exc:
        return _Reading(False, error=f"无法运行 bohr（{type(exc).__name__}）")
    if completed.returncode != 0:
        return _Reading(False, error=f"bohr 退出码 {completed.returncode}")
    try:
        document = json.loads(completed.stdout)
    except ValueError:
        return _Reading(False, error="bohr 没有返回可解析的 JSON")
    if not document.get("ok"):
        error = (document.get("error") or {}).get("code") or "未知错误"
        return _Reading(False, error=f"bohr 报告 {error}")
    data = document.get("data") or {}
    lines = []
    balance = data.get("balance") or {}
    amount = _money(balance.get("amount"))
    if amount is not None:
        lines.append({"label": "现金余额", "amount": amount,
                      "unit": str(balance.get("currency") or "")})
    photons = data.get("photon")
    if type(photons) in (int, float):
        lines.append({"label": "光子", "amount": photons, "unit": ""})
    if not lines:
        return _Reading(False, error="bohr 没有返回余额明细")
    return _Reading(True, lines)


def _read_siliconflow(api_key, base_url):
    if not api_key:
        return _Reading(False, error="没有保存 API 密钥")
    url = (base_url or PLATFORMS["siliconflow"]["base_url"]).rstrip("/") + "/user/info"
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}",
                                                   "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT) as response:
            document = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return _Reading(False, error=f"HTTP {exc.code}")
    except (urllib.error.URLError, ValueError, OSError) as exc:
        return _Reading(False, error=f"无法连接（{type(exc).__name__}）")
    data = document.get("data")
    if not isinstance(data, dict):
        return _Reading(False, error="平台返回了无法识别的余额结构")
    amount = _money(data.get("totalBalance"))
    if amount is None:
        return _Reading(False, error="平台没有返回 totalBalance")
    return _Reading(True, [{"label": "账户余额", "amount": amount, "unit": "CNY"}])


_READERS = {"deepseek": _read_deepseek, "bohrium": _read_bohrium, "siliconflow": _read_siliconflow}


class EndpointProfiles:
    """Saved platform choices for one assistant, exactly one of them active."""

    def __init__(self, data_dir):
        self.path = Path(data_dir) / "runtime" / "endpoint-profiles.json"
        self.lock = threading.RLock()
        # Balance readings go out to the network, so they never hold `lock`.
        self.readings = threading.Lock()
        self.document = load_json(self.path) if self.path.exists() else {"active": "", "profiles": {}}
        self.cache = {}

    # --- secret handling -------------------------------------------------------

    def _key(self, profile):
        from onboarding import credential
        return credential(f"endpoint:{profile}")

    def _save_key(self, profile, value):
        from onboarding import save_credential
        save_credential(f"endpoint:{profile}", value)

    # --- reading ---------------------------------------------------------------

    def profiles(self):
        with self.lock:
            return {key: dict(value) for key, value in self.document.get("profiles", {}).items()}

    def active(self):
        with self.lock:
            return self.document.get("active", "")

    def get(self, profile):
        with self.lock:
            entry = self.document.get("profiles", {}).get(profile)
            if entry is None:
                raise KeyError(profile)
            return dict(entry)

    def executable(self, profile):
        """Whether the installed adapter has a route for this profile's platform."""
        entry = self.get(profile)
        platform = PLATFORMS.get(entry.get("platform", ""))
        return bool(platform and platform.get("executable"))

    def environment(self, inherited=None):
        """The variables the DeepSeek adapter reads, for the active platform.

        An empty result means the assistant's own configuration is left alone.
        """
        profile = self.active()
        if not profile:
            return dict(os.environ if inherited is None else inherited)
        entry = self.get(profile)
        platform = PLATFORMS.get(entry.get("platform", ""))
        env = dict(os.environ if inherited is None else inherited)
        if not platform or not platform.get("key_env"):
            return env
        key = self._key(profile)
        if key:
            env[platform["key_env"]] = key
        return env

    def balance(self, profile, *, refresh=False):
        with self.lock:
            entry = self.document.get("profiles", {}).get(profile)
            if entry is None:
                raise KeyError(profile)
            entry = dict(entry)
        cached = self.cache.get(profile)
        if cached and not refresh and workbench_runtime.clock().monotonic() - cached[0] < _BALANCE_TTL:
            return cached[1]
        with self.readings:
            cached = self.cache.get(profile)
            if cached and not refresh and workbench_runtime.clock().monotonic() - cached[0] < _BALANCE_TTL:
                return cached[1]
            platform = PLATFORMS.get(entry.get("platform", ""))
            reader = _READERS.get((platform or {}).get("balance", "")) if platform else None
            if reader is None:
                reading = _Reading(False, error="该平台未接入余额查询")
            elif FIXTURE_MODE:
                reading = _Reading(True, [{"label": "账户余额（合成）", "amount": 42.5, "unit": "CNY"}])
            else:
                try:
                    key = self._key(profile)
                    if reader is _read_bohrium:
                        reading = reader(entry.get("base_url", ""))
                    else:
                        reading = reader(key, entry.get("base_url", ""))
                except Exception as exc:  # a broken reading must never break the surface
                    LOGGER.warning("Cannot read balance for endpoint %s", profile, exc_info=True)
                    reading = _Reading(False, error=f"读取失败（{type(exc).__name__}）")
            payload = reading.payload()
            self.cache[profile] = workbench_runtime.clock().monotonic(), payload
            return payload

    def snapshot(self, *, refresh=False):
        with self.lock:
            active = self.document.get("active", "")
            saved = [(key, dict(value)) for key, value in self.document.get("profiles", {}).items()]
        profiles = []
        for key, entry in saved:
            platform = PLATFORMS.get(entry.get("platform", ""), {})
            profiles.append({
                "id": key, "label": entry.get("label", ""),
                "platform": entry.get("platform", ""),
                "platform_label": platform.get("label", entry.get("platform", "")),
                "base_url": entry.get("base_url", ""), "model": entry.get("model", ""),
                "has_key": bool(self._key(key)),
                "executable": bool(platform.get("executable")),
                "active": key == active,
                "balance": self.balance(key, refresh=refresh),
            })
        return {"active": active, "profiles": profiles,
                "platforms": [{"id": key, "label": value["label"], "base_url": value["base_url"],
                               "executable": value["executable"]}
                              for key, value in PLATFORMS.items()]}

    # --- writing ---------------------------------------------------------------

    def save(self, label, platform, base_url="", model="", key=""):
        if platform not in PLATFORMS:
            raise ValueError(f"未知平台：{platform}")
        label = str(label or "").strip()
        if not label or len(label) > 80:
            raise ValueError("请输入 1 至 80 字的档案名称")
        base_url = str(base_url or "").strip() or PLATFORMS[platform]["base_url"]
        # Compare the parsed host, not a prefix: "http://localhost.evil.com"
        # starts with the allowed prefix but is a different machine.
        parsed = urllib.parse.urlparse(base_url)
        loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        if not (parsed.scheme == "https" or (parsed.scheme == "http" and loopback)) or not parsed.hostname:
            raise ValueError("接口地址必须使用 HTTPS 或本机回环地址")
        profile = uuid.uuid4().hex
        with self.lock:
            updated = {**self.document, "profiles": {
                **self.document.get("profiles", {}),
                profile: {"label": label, "platform": platform, "base_url": base_url,
                          "model": str(model or "").strip(),
                          "saved_at": _now()},
            }}
            # Saving does not choose. Making the first profile active would also
            # make a platform that cannot execute the silent default.
            atomic_write_json(self.path, updated)
            self.document = updated
        if key:
            self._save_key(profile, key)
        return profile

    def remove(self, profile):
        with self.lock:
            if profile not in self.document.get("profiles", {}):
                raise KeyError(profile)
            remaining = {key: value for key, value in self.document["profiles"].items()
                         if key != profile}
            updated = {**self.document, "profiles": remaining,
                       "active": "" if self.document.get("active") == profile else self.document.get("active", "")}
            atomic_write_json(self.path, updated)
            self.document = updated
            self.cache.pop(profile, None)
        self._save_key(profile, "")
        return {"removed": profile}

    def set_active(self, profile):
        with self.lock:
            if profile not in self.document.get("profiles", {}):
                raise KeyError(profile)
        if not self.executable(profile):
            raise ValueError("该平台未接入本机执行，不能设为生效平台")
        with self.lock:
            updated = {**self.document, "active": profile}
            atomic_write_json(self.path, updated)
            self.document = updated
        self.cache.pop(profile, None)
        return {"active": profile}
