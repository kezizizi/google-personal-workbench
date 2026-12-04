"""Sanitize WeChat diagnostics before they leave the collection boundary."""

import json
import os
import re
from contextvars import ContextVar

private_values = ContextVar("wechat_private_diagnostic_values", default=())
_CREDENTIAL_FIELD = r"(?:[\w-]*(?:api[\s_-]?key|token|secret|password|credential)|authorization)"
_ASSIGNMENT = re.compile(
    rf"""(?ix)(["']?\b{_CREDENTIAL_FIELD}\b["']?\s*[:=]\s*)"""
    r"""(?:Bearer\s+)?(?:\[redacted\]|"[^"]*"|'[^']*'|[^\s,;}\]&]+)"""
)
_SECRET = re.compile(r"(?i)\b(?:Bearer\s+[^\s,;]+|(?:sk-|ghp_|AIza|wxid[_])[\w-]+)")
_PATH = re.compile(
    r"""(?i)(?:[a-z]:[\\/]|\\\\|/(?:Users|home)/|(?<![\w:/])/(?!/)(?=[\w.~]))[^"'\r\n;,)\]，；）]*"""
)
_EXCEPTION = re.compile(r"^[\w.]*(?:Error|Exception|Warning|Exit|Interrupt|Failure|Fault)\b")


def configured_private_values(config_path):
    try:
        document = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    if not isinstance(document, dict):
        return ()
    values = []

    def visit(item):
        if isinstance(item, dict):
            for key, value in item.items():
                if isinstance(value, str) and (
                        key in {"chat", "subfolder"} or re.fullmatch(_CREDENTIAL_FIELD, key, re.I)):
                    values.append(value)
                if key in {"sessions", "protected_subtrees", "exclude_group_keywords"} and isinstance(value, list):
                    values.extend(value)
                if key == "session_rules" and isinstance(value, dict):
                    values.extend(value)
                visit(value)
        elif isinstance(item, list):
            for child in item:
                visit(child)

    visit(document)
    return tuple(value.strip() for value in values if isinstance(value, str) and value.strip())


def redact_error(value, *, private=(), limit=240):
    text = str(value or "").strip()
    if "Traceback (" in text:
        text = next((line.strip() for line in reversed(text.splitlines())
                     if _EXCEPTION.match(line.strip())), "")
    credentials = (value for key, value in os.environ.items()
                   if len(value) >= 4 and re.fullmatch(_CREDENTIAL_FIELD, key, re.I))
    for name in sorted(set((*private_values.get(), *private, *credentials)), key=len, reverse=True):
        text = re.sub(re.escape(name), "[redacted]", text, flags=re.I)
    text = _ASSIGNMENT.sub(r"\1[redacted]", text)
    text = _SECRET.sub("[redacted]", text)
    text = _PATH.sub("[path]", text)
    return " ".join(text.split())[:limit]
