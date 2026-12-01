"""
Google 链路健康诊断：把原始错误分级成可操作的中文提示。

只做分类与状态记忆，不发网络请求（token 随新鲜度从本地 token.json 读取）。
/api/overview 的 google_health 与 warnings 共用同一份分级结果，避免
「部分数据源拉取异常」这类无法行动的笼统提示。
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import google_oauth
from config import GTASKS_DATA_DIR, PORTABLE, workbench_now

_LOCK = threading.Lock()
_LAST: Dict[str, Dict[str, Any]] = {}

CHANNEL_LABELS = {
    "tasks": "Google Tasks",
    "calendar": "Google 日历",
    "drive": "Google Drive",
}

_REAUTH_ACTION = "python scripts/gtasks_cli.py auth login"
_IN_APP_REAUTH_ACTION = "/api/setup/google"

# 顺序即优先级：命中越具体的原因越靠前。
_RULES: List[Dict[str, Any]] = [
    {
        "code": "auth_revoked",
        "needles": ("invalid_grant", "expired or revoked", "token has been expired"),
        "label": "{channel} 授权已失效",
        "hint": "请重新授权。若 Google Cloud OAuth 应用仍处于 Testing，请先发布为 In Production，解除新令牌的 7 天限制。",
        "action": _REAUTH_ACTION,
    },
    {
        "code": "auth_required",
        "needles": ("401", "unauthorized", "invalid_token", "not logged in", "login required",
                    "client_secret", "no credentials"),
        "label": "{channel} 未授权或凭据缺失",
        "hint": "先完成一次 Google 授权，再点重试",
        "action": _REAUTH_ACTION,
    },
    {
        "code": "quota",
        "needles": ("quota exceeded", "dailylimitexceeded", "quota"),
        "label": "{channel} 当日配额已用尽",
        "hint": "等配额窗口重置后重试；批量写入更容易触发",
        "action": "",
    },
    {
        "code": "rate_limited",
        "needles": ("rate limit", "ratelimit", "429", "too many requests"),
        "label": "{channel} 请求过于频繁",
        "hint": "稍等片刻再重试即可，不需要改配置",
        "action": "",
    },
    {
        "code": "permission",
        "needles": ("insufficient permission", "forbidden", "403"),
        "label": "{channel} 权限不足",
        "hint": "确认对应日历或任务清单仍在当前账号下且有写权限",
        "action": "",
    },
    {
        "code": "proxy",
        "needles": ("proxy", "7897", "actively refused", "connection refused"),
        "label": "{channel} 代理不可用",
        "hint": "本机代理没开或端口变了，Google 请求走不出去",
        "action": "",
    },
    {
        "code": "network",
        "needles": ("timed out", "timeout", "getaddrinfo", "temporary failure", "network",
                    "ssl", "connection reset", "11001", "10054", "远程主机强迫关闭"),
        "label": "{channel} 网络异常",
        "hint": "网络或 DNS 暂时不通，恢复后重试即可",
        "action": "",
    },
]

_UNKNOWN = {
    "code": "unknown",
    "label": "{channel} 读取失败",
    "hint": "具体原因见服务日志 01_state/workbench.log",
    "action": "",
}


def _channel_label(channel: str) -> str:
    return CHANNEL_LABELS.get(channel, channel or "Google")


def classify_error(channel: str, text: str) -> Dict[str, Any]:
    """把原始错误文本分级；永远返回结构化的可展示结果。"""
    raw = (text or "").strip()
    lowered = raw.lower()
    label_channel = _channel_label(channel)
    for rule in _RULES:
        if any(needle in lowered for needle in rule["needles"]):
            return {
                "channel": channel,
                "code": rule["code"],
                "label": rule["label"].format(channel=label_channel),
                "hint": rule["hint"],
                "action": rule["action"],
                "detail": raw[:200],
            }
    return {
        "channel": channel,
        "code": _UNKNOWN["code"],
        "label": _UNKNOWN["label"].format(channel=label_channel),
        "hint": _UNKNOWN["hint"],
        "action": "",
        "detail": raw[:200],
    }


def record_error(channel: str, text: str) -> Dict[str, Any]:
    result = classify_error(channel, text)
    result["at"] = workbench_now().isoformat(timespec="seconds")
    with _LOCK:
        _LAST[channel] = result
    return result


def record_ok(channel: str) -> None:
    with _LOCK:
        _LAST.pop(channel, None)


def note(channel: str, ok: bool, detail: str = "") -> None:
    """按渠道记录一次链路结果；并发抓取在汇总阶段统一调用，避免互相覆盖。"""
    if ok:
        record_ok(channel)
    elif (detail or "").strip():
        record_error(channel, detail)


def forget_all() -> None:
    with _LOCK:
        _LAST.clear()


def tasks_token_status(data_dir: Optional[Path] = None) -> Dict[str, Any]:
    """读取本地 token.json 的新鲜度，不发网络请求。"""
    directory = Path(data_dir) if data_dir else Path(GTASKS_DATA_DIR)
    token_path = directory / "token.json"
    secret_path = directory / "client_secret.json"
    status: Dict[str, Any] = {
        "present": token_path.is_file(),
        "client_secret_present": secret_path.is_file(),
        "has_refresh_token": False,
        "access_token_valid": False,
        "expires_at_utc": None,
        "updated_at": None,
        "age_days": None,
    }
    if not token_path.is_file():
        return status
    try:
        payload = json.loads(token_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return status
    now = dt.datetime.now(dt.timezone.utc)
    expires_at = float(payload.get("expires_at") or 0)
    status["has_refresh_token"] = bool(payload.get("refresh_token"))
    status["access_token_valid"] = now.timestamp() < expires_at - 60
    if expires_at:
        status["expires_at_utc"] = dt.datetime.fromtimestamp(expires_at, tz=dt.timezone.utc).isoformat(timespec="seconds")
    updated_at = payload.get("updated_at")
    status["updated_at"] = updated_at
    if isinstance(updated_at, str):
        try:
            parsed = dt.datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            status["age_days"] = round((now - parsed).total_seconds() / 86400.0, 1)
        except ValueError:
            pass
    return status


def snapshot() -> Dict[str, Any]:
    """给 /api/overview 用的结构化健康快照。"""
    with _LOCK:
        channels = {name: dict(value) for name, value in _LAST.items()}
    bundle_token = (google_oauth.bundle_token_status()
                    if PORTABLE or "google:bundle" in google_oauth.credential_names() else None)
    if bundle_token and bundle_token["in_app_reauth"]:
        for item in channels.values():
            if item["code"] in {"auth_revoked", "auth_required"}:
                item["action"] = _IN_APP_REAUTH_ACTION
    expiring_soon = None
    if (bundle_token and bundle_token["expiring_soon"]
            and not any(item["code"] == "auth_revoked" for item in channels.values())):
        expiring_soon = {
            "label": "Google 授权已满 5 天",
            "hint": "若 OAuth 应用仍处于 Testing，刷新令牌会在第 7 天过期。请在 Google Cloud 发布为 In Production 后重新授权。",
        }
    actionable = [
        {
            "channel": item["channel"],
            "code": item["code"],
            "label": item["label"],
            "hint": item["hint"],
            "action": item["action"],
        }
        for item in channels.values()
        if item.get("action") or item.get("code") != "unknown"
    ]
    return {
        "channels": channels,
        "actionable": actionable,
        "tasks_token": tasks_token_status(),
        "bundle_token": bundle_token,
        "expiring_soon": expiring_soon,
        "checked_at": workbench_now().isoformat(timespec="seconds"),
    }
