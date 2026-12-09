"""The standard Personal_Workbench folder layout on the user's own Drive.

Connecting Drive is enough: the workbench creates the whole tree under
``<root>/Personal_Workbench`` and keeps writing into it. No folder is ever
chosen by the user, so every installation gets the same experience.

Kept separate from ``google_sync`` (which pushes cards and dispatch logs) and
from ``wechat_drive`` (which pushes archives) so there is one list of names to
change instead of three.
"""

import logging
from pathlib import Path
from typing import Dict, Optional

import config
import google_oauth
import workbench_runtime

LOGGER = logging.getLogger(__name__)

ROOT_NAME = "Personal_Workbench"

# key -> path under the root. Order matters: parents come before children.
LAYOUT = {
    "profile": "00_profile",
    "state": "01_state",
    "inbox": "02_inbox",
    "wechat_inbox": "02_inbox/wechat",
    "attachments_inbox": "02_inbox/attachments",
    "briefs": "03_daily_briefs",
    "handoff": "04_handoff",
    "dispatch_logs": "05_dispatch_logs",
    "attachments": "06_attachments",
}

WECHAT_KEYS = ("wechat_inbox", "attachments_inbox")


def _drive_ids() -> Dict[str, str]:
    document = config.GOOGLE_KERNEL_CONFIG or {}
    rows = document.get("drive_ids")
    return dict(rows) if isinstance(rows, dict) else {}


def _folder_alive(folder_id: str) -> bool:
    if not folder_id:
        return False
    try:
        folder = google_oauth.call("drive", "GET", "/files/" + folder_id,
                                   {"fields": "id,mimeType,trashed", "supportsAllDrives": "true"})
    except Exception:  # noqa: BLE001 - an unreachable id is only a reason to re-resolve
        return False
    return (folder.get("mimeType") == "application/vnd.google-apps.folder"
            and not folder.get("trashed"))


def resolve_root(*, create: bool = True) -> str:
    """Return the workbench root folder, re-resolving a stale configured id.

    A configured root that no longer resolves (moved, deleted, or belonging to
    another account) must not silently strand every later upload, so it is
    dropped and looked up by name in the user's own Drive.
    """
    configured = str((config.GOOGLE_KERNEL_CONFIG or {}).get("drive", {}).get("id") or "").strip()
    if _folder_alive(configured):
        return configured
    root = google_oauth.drive_child("root", ROOT_NAME, folder=True)
    if not root and create:
        root = google_oauth.ensure_drive_folder("root", ROOT_NAME)
    return root.get("id", "") if isinstance(root, dict) else str(root or "")


def ensure_layout(*, create: bool = True) -> Dict[str, object]:
    """Create every folder of the layout and remember the ids in ``drive_ids``."""
    if not google_oauth.available("drive"):
        return {"ok": False, "reason": "drive_unavailable", "folders": {}}
    ids = _drive_ids()
    root = resolve_root(create=create)
    if not root:
        return {"ok": False, "reason": "root_unresolved", "folders": {}}
    ids["workbench_root"] = root

    folders: Dict[str, str] = {}
    parents = {"": root}
    for key, path in LAYOUT.items():
        parent_path, _, name = path.rpartition("/")
        parent = parents.get(parent_path) or ids.get(
            next((k for k, v in LAYOUT.items() if v == parent_path), ""), "")
        if not parent:
            LOGGER.warning("Drive layout: missing parent for %s", path)
            continue
        folder = ids.get(key) if _folder_alive(ids.get(key, "")) else ""
        if not folder and create:
            folder = google_oauth.ensure_drive_folder(parent, name)
        if folder:
            ids[key] = folder
            parents[path] = folder
            folders[key] = folder

    _persist(ids, folders)
    return {"ok": len(folders) == len(LAYOUT), "root": root, "folders": folders}


def folder_for(key: str, *, create: bool = True) -> str:
    """Return the folder id for a layout key, creating it when it is missing."""
    path = LAYOUT.get(key)
    if not path:
        raise ValueError(f"Unknown Drive layout key: {key}")
    ids = _drive_ids()
    if _folder_alive(ids.get(key, "")):
        return ids[key]
    result = ensure_layout(create=create)
    folder = str(result["folders"].get(key) or "") if isinstance(result, dict) else ""
    if not folder:
        raise ValueError("Drive 目录尚未就绪，请先在设置里连接并启用 Drive。")
    return folder


def _persist(ids: Dict[str, str], folders: Dict[str, str]) -> None:
    from config import save_config

    if ids.get("workbench_root"):
        document = dict(config.GOOGLE_KERNEL_CONFIG or {})
        drive = dict(document.get("drive") or {})
        # The resolved root wins: a stale configured id is exactly what
        # resolve_root() just recovered from, and every other module reads it here.
        drive["id"] = ids["workbench_root"]
        document["drive"] = drive
        document["drive_ids"] = {**{k: v for k, v in (document.get("drive_ids") or {}).items()}, **ids}
        try:
            save_config(config.DATA_DIR, "google.json", document)
        except Exception as exc:  # noqa: BLE001 - caching ids must not break a request
            LOGGER.warning("Could not cache Drive ids: %s", exc)
    if not any(folders.get(key) for key in WECHAT_KEYS):
        return
    import onboarding

    path = onboarding.wechat_config_path()
    try:
        document = onboarding.load_json(path) if path.is_file() else {}
        drive_folders = dict(document.get("drive_folders") or {})
        drive_folders["root"] = ids.get("workbench_root", drive_folders.get("root", ""))
        for key in WECHAT_KEYS:
            if folders.get(key):
                drive_folders[key] = folders[key]
        from storage import atomic_write_json

        atomic_write_json(path, {**document, "drive_folders": drive_folders})
    except Exception as exc:  # noqa: BLE001 - see above
        LOGGER.warning("Could not cache WeChat Drive folders: %s", exc)


def upload(local_path, key: str, *, name: Optional[str] = None) -> Dict[str, str]:
    """Upload one file into the layout folder for ``key`` (overwriting by name)."""
    return upload_to(folder_for(key), local_path, name=name)


def upload_to(folder_id: str, local_path, *, name: Optional[str] = None) -> Dict[str, str]:
    """Upload one file into a Drive folder, replacing a same-name file."""
    path = Path(local_path)
    if not path.is_file():
        raise ValueError("找不到要上传的文件。")
    remote_name = (name or path.name).strip()
    existing = google_oauth.drive_child(folder_id, remote_name)
    if existing:
        result = google_oauth.call("drive", "PATCH", "/files/" + existing["id"],
                                   {"uploadType": "multipart", "fields": "id,name,webViewLink"},
                                   {}, media=path)
    else:
        result = google_oauth.call("drive", "POST", "/files",
                                   {"uploadType": "multipart", "fields": "id,name,webViewLink"},
                                   {"name": remote_name, "parents": [folder_id]}, media=path)
    return {"id": result.get("id", ""), "name": result.get("name", remote_name),
            "webViewLink": result.get("webViewLink", "")}


def push_tree(source, *, folder_id: Optional[str] = None, progress=None) -> Dict[str, object]:
    """Mirror a local folder tree into the workbench root.

    Files are created by this application, which is what keeps them visible
    afterwards under the ``drive.file`` scope: Drive only returns files the app
    itself created, so anything restored by hand stays invisible to it.
    """
    root = Path(source)
    if not root.is_dir():
        raise ValueError("找不到要上传的目录。")
    if not google_oauth.available("drive"):
        raise ValueError("请先连接并启用 Drive。")
    target = folder_id or resolve_root()
    if not target:
        raise ValueError("Drive 根目录不可用。")

    uploaded = 0
    folders = 0
    failures = []

    def retry(operation, *, attempts: int = 3, delay: float = 2.0):
        """Ride out a dropped connection instead of abandoning the whole tree."""
        last = None
        for index in range(attempts):
            try:
                return operation()
            except Exception as exc:  # noqa: BLE001 - 只在这里决定要不要重试
                last = exc
                if index + 1 < attempts:
                    workbench_runtime.clock().sleep(delay * (index + 1))
        raise last

    def walk(local_dir: Path, remote_id: str) -> None:
        nonlocal uploaded, folders
        for entry in sorted(local_dir.iterdir(), key=lambda item: (item.is_file(), item.name)):
            relative = entry.relative_to(root).as_posix()
            try:
                if entry.is_dir():
                    child = retry(lambda: google_oauth.drive_child(remote_id, entry.name, folder=True))
                    child_id = child["id"] if child else retry(
                        lambda: google_oauth.ensure_drive_folder(remote_id, entry.name))
                    folders += 1
                    if progress:
                        progress(relative, "folder")
                    walk(entry, child_id)
                elif entry.is_file():
                    retry(lambda: upload_to(remote_id, entry))
                    uploaded += 1
                    if progress:
                        progress(relative, "file")
            except Exception as exc:  # noqa: BLE001 - 单项失败不放弃整棵树
                failures.append({"path": relative, "error": f"{type(exc).__name__}: {str(exc)[:180]}"})

    walk(root, str(target))
    return {"ok": not failures, "root": target, "folders": folders, "uploaded": uploaded,
            "failures": failures}
