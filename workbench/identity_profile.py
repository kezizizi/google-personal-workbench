"""Read and atomically save the confirmed identity text in the Data Dir."""

import threading
from uuid import uuid4

from config import DATA_DIR
from storage import atomic_write_json, load_json

TEXT_LIMIT = 500
TEXT_SCHEMA = {"type": "string", "maxLength": TEXT_LIMIT}
LEGACY_LIST_LABELS = {"names": "称呼与别名", "roles": "角色", "organizations": "单位或组织"}
_LOCK = threading.Lock()


class ProfileConflict(ValueError):
    pass


def normalize(text):
    if not isinstance(text, str):
        raise ValueError("请填写身份档案文字。")
    if len(text) > TEXT_LIMIT:
        raise ValueError(f"身份档案请缩短至 {TEXT_LIMIT} 字以内。")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("身份档案含有无效字符。") from exc
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def _path():
    return DATA_DIR / "00_profile" / "identity_profile.json"


def conversation_line(conversation, role):
    return f"在「{conversation}」中的角色：{role}"


def structured_text(profile):
    """Flatten the previous confirmed format without discarding any values."""
    lines = [f"{label}：{'、'.join(profile[key])}" for key, label in LEGACY_LIST_LABELS.items() if profile[key]]
    lines.extend(conversation_line(row["conversation"], row["role"]) for row in profile["conversations"])
    return "\n".join(lines).replace("\r\n", "\n").replace("\r", "\n")


def proposal_arguments(arguments):
    if "profile" not in arguments or "text" in arguments:
        return arguments
    return {**{key: value for key, value in arguments.items() if key != "profile"},
            "text": structured_text(arguments["profile"])}


def read():
    try:
        state = load_json(_path())
    except FileNotFoundError:
        return {"text": "", "revision": ""}
    text = state["text"] if "text" in state else structured_text(state["profile"])
    return {"text": text, "revision": state["revision"]}


def save(text, expected_revision):
    text = normalize(text)
    if not isinstance(expected_revision, str):
        raise ValueError("请重新读取身份档案后保存。")
    with _LOCK:
        if read()["revision"] != expected_revision:
            raise ProfileConflict("身份档案已更新，请重新读取后再修改。")
        state = {"text": text, "revision": uuid4().hex}
        atomic_write_json(_path(), state)
    return state


def prompt_text(state=None):
    return (read() if state is None else state)["text"] or "尚未填写"
