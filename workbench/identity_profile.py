"""Confirmed identity and the read-only legacy migration draft."""

import json
import threading
from uuid import uuid4

from config import USER_PROFILE_MD
from storage import atomic_write_json, load_json, safe_wechat_file
from workbench_tools import ToolError, validate

LIST_FIELDS = ("names", "roles", "organizations")
_TEXT = {"type": "string", "maxLength": 300}
_CONVERSATION = {
    "type": "object", "additionalProperties": False, "required": ["conversation", "role"],
    "properties": {"conversation": _TEXT, "role": {"type": "string", "maxLength": 1000}},
}
PROFILE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": [*LIST_FIELDS, "conversations"],
    "properties": {
        **{key: {"type": "array", "maxItems": 40, "items": _TEXT} for key in LIST_FIELDS},
        "conversations": {"type": "array", "maxItems": 40, "items": _CONVERSATION},
    },
}
_LOCK = threading.Lock()


class ProfileConflict(ValueError):
    pass


def normalize(profile):
    validate(PROFILE_SCHEMA, profile)
    result = {key: list(dict.fromkeys(text.strip() for text in profile[key] if text.strip())) for key in LIST_FIELDS}
    conversations = []
    names = set()
    for row in profile["conversations"]:
        conversation, role = row["conversation"].strip(), row["role"].strip()
        if not (conversation or role):
            continue
        if not (conversation and role):
            raise ValueError("请填写会话名称和你在其中的角色。")
        if conversation in names:
            raise ValueError("每个会话只能填写一条角色说明。")
        names.add(conversation)
        conversations.append({"conversation": conversation, "role": role})
    return {**result, "conversations": conversations}


def _path():
    return USER_PROFILE_MD.with_name("identity_profile.json")


def confirmed():
    path = _path()
    if not path.exists():
        return {"profile": {key: [] for key in (*LIST_FIELDS, "conversations")}, "revision": ""}
    return load_json(path)


def read():
    state = confirmed()
    legacy_draft = ""
    if not state["revision"] and safe_wechat_file(USER_PROFILE_MD, USER_PROFILE_MD.parent):
        legacy_draft = USER_PROFILE_MD.read_text(encoding="utf-8-sig", errors="replace")
    return {**state, "legacy_draft": legacy_draft}


def save(profile, expected_revision):
    profile = normalize(profile)
    if not isinstance(expected_revision, str):
        raise ValueError("请重新读取身份档案后保存。")
    with _LOCK:
        if confirmed()["revision"] != expected_revision:
            raise ProfileConflict("身份档案已更新，请重新读取后再修改。")
        state = {"profile": profile, "revision": uuid4().hex}
        atomic_write_json(_path(), state)
    return {**state, "legacy_draft": ""}


def prompt_text(state=None):
    profile = (confirmed() if state is None else state)["profile"]
    return json.dumps(profile, ensure_ascii=False) if any(profile.values()) else "尚未填写"
