"""Public Drive destination and retryable uploads for normal WeChat archives."""

import re
import tempfile
import threading
from pathlib import Path
from urllib.parse import quote

import google_oauth
from config import RUNTIME_DIR, WECHAT_DIR
from storage import atomic_write_json, load_json, normal_wechat_archive_bytes, safe_wechat_file

_lock = threading.Lock()

STANDARD_ROOT_NAME = "Personal_Workbench"
STANDARD_ARCHIVE_PATH = ("02_inbox", "wechat")


def archive_folder(document):
    folders = document.get("drive_folders") or document.get("drive_ids") or {}
    return folders.get("wechat_inbox", "") if isinstance(folders, dict) else ""


def owned_by_me(folder):
    if "ownedByMe" in folder:
        return folder.get("ownedByMe") is True
    owners = folder.get("owners") or []
    return any(owner.get("me") is True for owner in owners if isinstance(owner, dict))


def choose_folder(folder_id):
    if not google_oauth.available("drive"):
        raise ValueError("请先在 Google 与同步中连接并启用 Drive。")
    if not folder_id:
        with _lock:
            root = google_oauth.settings()["google"]["drive"]
            folder_id = google_oauth.ensure_drive_folder(root, "微信归档")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", folder_id):
        raise ValueError("请输入有效的 Drive 文件夹 ID。")
    folder = google_oauth.call("drive", "GET", "/files/" + quote(folder_id, safe=""),
                               {"fields": "id,name,mimeType,trashed,ownedByMe,owners(me),"
                                          "capabilities(canAddChildren)",
                                "supportsAllDrives": "true"})
    if (folder.get("mimeType") != "application/vnd.google-apps.folder" or folder.get("trashed")
            or not folder.get("capabilities", {}).get("canAddChildren")):
        raise ValueError("这个 Drive 文件夹不可写，请选择有写入权限的文件夹。")
    # Original chat archives must land in the user's own space; a folder shared
    # by someone else is writable but not the user's to publish into.
    if not owned_by_me(folder):
        raise ValueError("请选择你自己「我的云端硬盘」里的文件夹，共享来的文件夹不能作为归档位置。")
    return {"id": folder_id, "name": folder.get("name", "")}


def resolve_archive_folder(document):
    """Return the standard archive folder, creating the path when it is missing.

    The destination is part of the shared Drive layout, not a user choice:
    ``<root>/02_inbox/wechat`` under the configured workbench root.
    """
    folders = document.get("drive_folders") if isinstance(document.get("drive_folders"), dict) else {}
    root = str(folders.get("root") or "").strip()
    if root:
        root = choose_folder(root)["id"]
    else:
        root = google_oauth.ensure_drive_folder("root", STANDARD_ROOT_NAME)
    folder_id = root
    for part in STANDARD_ARCHIVE_PATH:
        folder_id = google_oauth.ensure_drive_folder(folder_id, part)
    folder = choose_folder(folder_id)
    return {"id": folder["id"], "name": "/".join(STANDARD_ARCHIVE_PATH), "root": root}


def uploaded(path: Path) -> bool:
    try:
        receipt = load_json(RUNTIME_DIR / "wechat-drive" / (path.name + ".json"))
        return isinstance(receipt, dict) and receipt.get("confirmed") is True
    except (OSError, ValueError):
        return False


def upload(path: Path, folder_id: str):
    if not google_oauth.available("drive"):
        raise ValueError("请先在工作台连接并启用 Drive。")
    if not path.name.endswith("_wechat_raw.md") or not safe_wechat_file(path, WECHAT_DIR):
        raise ValueError("只可上传本次采集生成的普通微信归档。")
    receipt_path = RUNTIME_DIR / "wechat-drive" / (path.name + ".json")
    with _lock:
        if receipt_path.is_file():
            receipt = load_json(receipt_path)
        else:
            file_id = google_oauth.call("drive", "GET", "/files/generateIds", {"count": 1})["ids"][0]
            receipt = {"file_id": file_id, "folder_id": folder_id, "confirmed": False}
            atomic_write_json(receipt_path, receipt)
        if receipt["confirmed"]:
            return
        if receipt["folder_id"] != folder_id:
            # Reusing the reserved file ID keeps an uncertain former upload
            # from creating a duplicate while honoring the current destination.
            receipt["folder_id"] = folder_id
            atomic_write_json(receipt_path, receipt)
        payload = {"id": receipt["file_id"], "name": path.name, "parents": [receipt["folder_id"]]}
        fields = "id,name,parents,trashed"
        try:
            with tempfile.TemporaryDirectory(prefix="workbench-wechat-") as directory:
                sanitized = Path(directory) / path.name
                sanitized.write_bytes(normal_wechat_archive_bytes(path))
                remote = google_oauth.call("drive", "POST", "/files",
                                           {"uploadType": "multipart", "fields": fields, "supportsAllDrives": "true"},
                                           payload, media=sanitized)
        except google_oauth.GoogleHTTPError as error:
            if error.code != 409:
                raise
            remote = google_oauth.call("drive", "GET", "/files/" + quote(receipt["file_id"], safe=""),
                                       {"fields": fields, "supportsAllDrives": "true"})
        if (remote.get("id") != receipt["file_id"] or remote.get("name") != path.name
                or receipt["folder_id"] not in remote.get("parents", []) or remote.get("trashed")):
            raise ValueError("Drive 尚未确认此归档的上传结果。")
        atomic_write_json(receipt_path, {**receipt, "confirmed": True})
