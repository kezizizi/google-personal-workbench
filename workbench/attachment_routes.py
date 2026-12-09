"""附件候选、绑定、本地链接与上传的 HTTP 处理。"""

from __future__ import annotations

import base64
import os
import re
import shutil
import threading
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List

from config import LOGGER, MANUAL_UPLOADS_DIR, owner_name, workbench_now
from attachment_binder import apply_manual_binding, list_binding_entries, rollback_run
from storage import StateWriteError, atomic_write_json, compute_att_id, load_json
from attachments import wechat_attachment_candidates
from local_schedules import _write_state_steps
from store import Actor, NotFound
from store_routes import store_runtime

_UPLOAD_INDEX_LOCK = threading.Lock()


MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024


class AttachmentRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_wechat_attachment_candidates(self, parsed) -> None:
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        try:
            limit = int(query.get("limit", ["300"])[0] or 300)
        except ValueError:
            self.send_json(400, {"ok": False, "error": "limit must be an integer"})
            return
        self.send_json(200, wechat_attachment_candidates(query.get("q", [""])[0], max(1, min(limit, 1000))))

    def handle_attachment_bindings(self, parsed) -> None:
        qs = urllib.parse.parse_qs(parsed.query)
        raw_status = (qs.get("status", [""])[0] or "").strip()
        statuses = [s for s in re.split(r"[,\s]+", raw_status) if s]
        try:
            limit = int(qs.get("limit", ["200"])[0] or 200)
        except ValueError:
            limit = 200
        payload = list_binding_entries(statuses=statuses or None, limit=limit)
        payload["ok"] = True
        self.send_json(200, payload)

    def handle_attachment_binding_rollback(self, body: Dict[str, Any]) -> None:
        run_id = (body.get("run_id") or "").strip()
        preview = body.get("preview") is True
        res = rollback_run(
            run_id=run_id,
            preview=preview,
        )
        self.send_json(200 if res.get("ok") else 400, res)

    def handle_attachment_binding_apply(self, body: Dict[str, Any]) -> None:
        pid = (body.get("project_id") or "").strip()
        sha = (body.get("sha256") or "").strip()
        local_path = (body.get("local_path") or "").strip()
        if not pid or not (sha or local_path):
            self.send_json(400, {"error": "project_id 与 sha256/local_path 至少各填一项"})
            return
        res = apply_manual_binding(
            project_id=pid,
            sha256=sha,
            local_path=local_path,
        )
        self.send_json(200 if res.get("ok") else 400, res)

    def handle_attachment_link_local(self, body: Dict[str, Any]) -> None:
        pid = (body.get("project_id") or "COMMON").strip()
        files = body.get("files")
        if not isinstance(files, list) or not files:
            self.send_json(400, {"error": "files list is required"})
            return

        now_str = workbench_now().strftime("%Y-%m-%d %H:%M")
        idx_path = MANUAL_UPLOADS_DIR / "_index.json"
        added: List[Dict[str, Any]] = []
        suggested_workspace = ""

        with _UPLOAD_INDEX_LOCK:
            previous_index = load_json(idx_path) if idx_path.exists() else None
            items = list((previous_index or {}).get("items") or [])
            for fobj in files:
                if not isinstance(fobj, dict):
                    continue
                lp = str(fobj.get("local_path") or "").strip()
                if not lp or not Path(lp).exists():
                    continue
                fname = str(fobj.get("filename") or Path(lp).name)
                if not suggested_workspace:
                    suggested_workspace = str(Path(lp).parent)
                aid = compute_att_id(fname, "本机原路径", now_str, lp)
                entry = {
                    "att_id": aid,
                    "filename": fname,
                    "chat": "本机原路径",
                    "sender": owner_name(),
                    "time": now_str,
                    "local_path": lp,
                    "size_bytes": Path(lp).stat().st_size if Path(lp).is_file() else 0,
                    "project_id": pid,
                    "source": "local_link",
                }
                items = [it for it in items if str(it.get("local_path") or "").strip().lower() != lp.lower()]
                items.insert(0, entry)
                added.append(entry)

            if not added:
                self.send_json(400, {"error": "没有有效存在的本地文件"})
                return

            index_step = (
                "attachment_index",
                idx_path,
                lambda: atomic_write_json(idx_path, {"version": "1.0", "items": items}),
                (lambda: atomic_write_json(idx_path, previous_index))
                if previous_index is not None else (lambda: idx_path.unlink(missing_ok=True)),
            )

        if pid and pid != "COMMON":
            try:
                _, _, suggested_workspace = store_runtime(self.server).bind_card_attachments(
                    pid,
                    [entry["local_path"] for entry in added],
                    actor=Actor(kind="user", source="api"),
                    workspace_dir=suggested_workspace,
                    dedupe_keys={entry["local_path"]: entry["att_id"] for entry in added},
                    extra_steps=[index_step],
                )
            except NotFound:
                suggested_workspace = ""
                _write_state_steps([index_step])
        else:
            suggested_workspace = ""
            _write_state_steps([index_step])

        self.send_json(200, {"ok": True, "added": added, "suggested_workspace_dir": suggested_workspace})

    def handle_attachment_upload(self, body: Dict[str, Any]) -> None:
        raw_name = (body.get("filename") or "").strip()
        b64_data = (body.get("content_base64") or "").strip()
        pid = (body.get("project_id") or "COMMON").strip()
        if not raw_name or not b64_data:
            self.send_json(400, {"error": "filename and content_base64 are required"})
            return
        if "," in b64_data and b64_data.startswith("data:"):
            b64_data = b64_data.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(b64_data)
        except Exception as exc:
            self.send_json(400, {"error": f"Base64 解码失败: {exc}"})
            return
        if len(raw_bytes) > MAX_ATTACHMENT_BYTES:
            self.send_json(413, {"error": "Attachment exceeds the 8 MiB limit."})
            return

        safe_pid = re.sub(r"[^A-Za-z0-9_-]", "", pid) or "COMMON"
        safe_name = Path(raw_name).name.replace("\x00", "")
        if (not safe_name or safe_name in {".", ".."} or safe_name.endswith((".", " "))
                or re.search(r'[<>:"/\\|?*\x00-\x1f]', safe_name)):
            self.send_json(400, {"error": "无效的附件文件名"})
            return
        dest_dir = MANUAL_UPLOADS_DIR / safe_pid
        dest_path = dest_dir / safe_name

        now_str = workbench_now().strftime("%Y-%m-%d %H:%M")
        aid = compute_att_id(safe_name, "手动上传", now_str, str(dest_path))
        entry = {
            "att_id": aid,
            "filename": safe_name,
            "chat": "手动上传",
            "sender": owner_name(),
            "time": now_str,
            "local_path": str(dest_path),
            "size_bytes": len(raw_bytes),
            "project_id": pid,
        }

        MANUAL_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        nonce = uuid.uuid4().hex
        staged = MANUAL_UPLOADS_DIR / f".upload-{nonce}.tmp"
        backup = None
        keep_backup = False

        def replace_upload():
            nonlocal backup
            if dest_path.exists():
                backup = MANUAL_UPLOADS_DIR / f".upload-{nonce}.backup"
                shutil.copyfile(dest_path, backup)
            os.replace(staged, dest_path)

        def restore_upload():
            nonlocal keep_backup
            if backup is None:
                dest_path.unlink(missing_ok=True)
            else:
                try:
                    os.replace(backup, dest_path)
                except OSError as exc:
                    keep_backup = True
                    raise StateWriteError(dest_path, 1, exc, backup) from exc

        try:
            with staged.open("xb") as stream:
                stream.write(raw_bytes)
            with _UPLOAD_INDEX_LOCK:
                idx_path = MANUAL_UPLOADS_DIR / "_index.json"
                previous_index = load_json(idx_path) if idx_path.exists() else None
                items = [
                    it for it in ((previous_index or {}).get("items") or [])
                    if not (it.get("filename") == safe_name and it.get("local_path") == str(dest_path))
                ]
                items.insert(0, entry)

                index_step = (
                    "attachment_index",
                    idx_path,
                    lambda: atomic_write_json(idx_path, {"version": "1.0", "items": items}),
                    (lambda: atomic_write_json(idx_path, previous_index))
                    if previous_index is not None else (lambda: idx_path.unlink(missing_ok=True)),
                )
                steps = [("attachment_file", dest_path, replace_upload, restore_upload), index_step]

                created_dir = not dest_dir.exists()
                dest_dir.mkdir(parents=True, exist_ok=True)
                try:
                    if pid and pid != "COMMON":
                        try:
                            store_runtime(self.server).bind_card_attachments(
                                pid,
                                [str(dest_path)],
                                actor=Actor(kind="user", source="api"),
                                dedupe_keys={str(dest_path): safe_name},
                                extra_steps=steps,
                            )
                        except NotFound:
                            _write_state_steps(steps)
                    else:
                        _write_state_steps(steps)
                except OSError:
                    if created_dir:
                        try:
                            dest_dir.rmdir()
                        except OSError:
                            pass
                    raise
        finally:
            for path in (staged, None if keep_backup else backup):
                if path is not None:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        LOGGER.exception("Could not clean up a staged attachment")

        self.send_json(200, {"ok": True, "attachment": entry})
