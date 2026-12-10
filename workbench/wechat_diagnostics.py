"""Redact credentials and local paths in workbench diagnostics."""

import json
import os
import re
from contextvars import ContextVar

private_values = ContextVar("wechat_private_diagnostic_values", default=())
_CREDENTIAL_FIELD = (
    r"(?:[\w-]*(?:api[\s_-]?keys?|[_-]key|tokens?|secrets?|passwords?|credentials?)"
    r"|key|(?:proxy-)?authorization|(?:set-)?cookie)"
)
_ASSIGNMENT = re.compile(
    rf"""(?ix)(["']?\b{_CREDENTIAL_FIELD}\b["']?\s*[:=]\s*)"""
    r"""(?:Bearer\s+)?(?:\[redacted\]|"(?:\\.|[^"\\])*(?:"|$)|'(?:\\.|[^'\\])*(?:'|$)|[^\s,;}\]&]+)"""
)
_SECRET = re.compile(r"(?i)\b(?:Bearer\s+[^\s,;]+|(?:sk-|gh[pousr]_|github_pat_|AIza|pwg_|pwl_|wxid[_]|xox[baprs]-)[\w-]+)")
_COMMAND_SECRET = re.compile(
    rf"""(?ix)(--{_CREDENTIAL_FIELD}["']?\s+)(?:"[^"]*"|'[^']*'|[^\s,;]+)"""
)
_HEADER_SECRET = re.compile(r"(?im)(\b(?:(?:proxy-)?authorization|(?:set-)?cookie)\s*:\s*)[^\r\n]+")
_URL_CREDENTIALS = re.compile(r"(?i)(\b[\w+.-]+://)[^/\s@]+@")
_PATH = re.compile(
    r"""(?i)(?:[a-z]:[\\/]|\\\\|~[\\/]|/(?:Users|home)/|(?<![\w:/])/(?!/)(?=[\w.~]))[^"'\r\n;,)\]，；）]*"""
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


def _private_names(private):
    credentials = (value for key, value in os.environ.items()
                   if len(value) >= 4 and re.fullmatch(_CREDENTIAL_FIELD, key, re.I))
    return sorted(set(filter(None, (*private_values.get(), *private, *credentials))), key=len, reverse=True)


def _redact(text, names):
    for name in names:
        text = re.sub(re.escape(name), "[redacted]", text, flags=re.I)
    text = _HEADER_SECRET.sub(r"\1[redacted]", text)
    text = _ASSIGNMENT.sub(r"\1[redacted]", text)
    text = _COMMAND_SECRET.sub(r"\1[redacted]", text)
    text = _URL_CREDENTIALS.sub(r"\1[redacted]@", text)
    text = _SECRET.sub("[redacted]", text)
    return _PATH.sub("[path]", text)


def redact_log(value, *, private=()):
    """Redact JSON-compatible diagnostics without clipping or folding messages."""
    return _redact_log(value, _private_names(private))


def _redact_log(value, names):
    if isinstance(value, str):
        return _redact(value, names)
    if isinstance(value, dict):
        return {_redact(key, names): ("[redacted]" if re.fullmatch(_CREDENTIAL_FIELD, key, re.I)
                                     else _redact_log(item, names))
                for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_log(item, names) for item in value]
    return value


def redact_error(value, *, private=(), limit=240):
    text = str(value or "").strip()
    if "Traceback (" in text:
        text = next((line.strip() for line in reversed(text.splitlines())
                     if _EXCEPTION.match(line.strip())), "")
    text = _redact(text, _private_names(private))
    return " ".join(text.split())[:limit]
