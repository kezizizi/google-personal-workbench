"""Desktop OAuth and Google API translation for the existing sync service."""
import base64
import datetime as dt
import hashlib
import json
import secrets
import threading
import urllib.error
import urllib.parse as url
import urllib.request
import uuid
from contextvars import ContextVar

from collect_deadline import call_transport
from pathlib import Path

from config import (GOOGLE_ENABLED, GOOGLE_KERNEL_CONFIG, GTASKS_CLI, LOGGER,
                    PORT, TEST_MODE, google_service_enabled, update_google_flags, workbench_now)
from onboarding import credential, credential_names, save_credential, settings, update_settings, NoRedirect
import workbench_runtime

SCOPES = {
    "calendar": "https://www.googleapis.com/auth/calendar",
    "tasks": "https://www.googleapis.com/auth/tasks",
    "drive": "https://www.googleapis.com/auth/drive.file",
}
ROOTS = {
    "calendar": "https://www.googleapis.com/calendar/v3",
    "tasks": "https://tasks.googleapis.com/tasks/v1",
    "drive": "https://www.googleapis.com/drive/v3",
}
CALLBACK_PATH = "/api/setup/google-callback"
REDIRECT = f"http://127.0.0.1:{PORT}{CALLBACK_PATH}"
PENDING = {}
TOKENS = {}
CONTAINERS = {}
LOCK = threading.RLock()
AUTH_GENERATION = 0
CALLBACK_AUTH = ContextVar("google_callback_auth", default=None)


class GoogleHTTPError(OSError):
    def __init__(self, error):
        self.code = getattr(error, "code", 0)
        message = f"Google API request failed ({error.code})"
        with error:
            try:
                body = error.read(4096).decode("utf-8", errors="replace").strip()
            except OSError:
                body = ""
        try:
            payload = json.loads(body)
        except ValueError:
            detail = body
        else:
            payload = payload if isinstance(payload, dict) else {}
            code = payload.get("error")
            if isinstance(code, dict):
                fields = (code.get("status"), code.get("message"))
            else:
                fields = (code, payload.get("error_description"))
            detail = ": ".join(field for field in fields if isinstance(field, str) and field)
        super().__init__(f"{message}: {detail}" if detail else message)


def _request_body(request, timeout, *, with_etag=False):
    def read(budget):
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=budget) as response:
                data = response.read()
                return (data, response.headers.get("ETag", "")) if with_etag else data
        except urllib.error.HTTPError as exc:
            raise GoogleHTTPError(exc) from exc

    return call_transport(read, timeout)


def form(data):
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token", data=url.urlencode(data).encode(),
    )
    return json.loads(_request_body(req, 12))


def linked(preferences=None, credentials=None):
    """True when a Google OAuth bundle is stored for this Data Dir.

    Whether a specific service may actually run is decided by
    :func:`available`, which also consults the master and per-service switches.
    """
    keys = credential_names() if credentials is None else credentials
    return "google:bundle" in keys


def saved_bundle():
    try:
        raw = credential("google:bundle")
        if not raw:
            return None
        bundle = json.loads(raw)
        return bundle if isinstance(bundle, dict) else {}
    except (OSError, ValueError):
        return {}


def bundle_token_status():
    saved = saved_bundle()
    bundle = saved or {}
    authorized_at = bundle.get("authorized_at")
    age_days = None
    if isinstance(authorized_at, str):
        try:
            parsed = dt.datetime.fromisoformat(authorized_at.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            age_days = (workbench_now().astimezone(dt.timezone.utc) - parsed).total_seconds() / 86400
        except ValueError:
            pass
    else:
        authorized_at = None
    has_refresh_token = bool(bundle.get("refresh_token"))
    return {
        "present": saved is not None,
        "has_client_creds": bool(bundle.get("client_id") and bundle.get("client_secret")),
        "has_refresh_token": has_refresh_token,
        "authorized_at": authorized_at,
        "age_days": age_days,
        "expiring_soon": age_days is not None and age_days >= 5.0,
        "in_app_reauth": True,
    }


def available(service):
    """Whether outbound calls for one Google service are allowed right now.

    Requires the master switch, that service's own switch, a linked OAuth
    bundle, and a non-local schedule mode. With ``google.enabled=true`` but all
    three service switches off this returns False for every service, so the
    integration makes zero outbound requests while keeping credentials.
    """
    if service not in SCOPES or TEST_MODE or not GOOGLE_ENABLED:
        return False
    if not google_service_enabled(service):
        return False
    config = settings()
    return config.get("schedule_mode") != "local" and linked(config)


def container_rows(service, read, *, refresh=False, cached_only=False):
    with LOCK:
        generation = AUTH_GENERATION
        expires, rows = CONTAINERS.get(service, (0, []))
        if cached_only or (not refresh and expires > workbench_runtime.clock().monotonic()):
            return [dict(row) for row in rows]
    rows = read()
    with LOCK:
        if generation != AUTH_GENERATION:
            raise ValueError("Google authorization changed.")
        CONTAINERS[service] = (workbench_runtime.clock().monotonic() + 60, rows)
    return [dict(row) for row in rows]


def list_calendars(*, refresh=False, cached_only=False):
    def read():
        return [
            {"id": item["id"], "name": item.get("summaryOverride") or item.get("summary") or item["id"],
             "color": item.get("backgroundColor") or "#0284C7",
             "writable": item.get("accessRole") in {"owner", "writer"}}
            for item in list_items("calendar", "/users/me/calendarList")
            if item.get("id") and not item.get("deleted")
        ]
    return container_rows("calendar", read, refresh=refresh, cached_only=cached_only)


def list_tasklists(*, refresh=False, cached_only=False):
    def read():
        return [{"id": item["id"], "title": item["title"]}
                for item in list_items("tasks", "/users/@me/lists")]
    return container_rows("tasks", read, refresh=refresh, cached_only=cached_only)


def disable():
    global AUTH_GENERATION
    with LOCK:
        AUTH_GENERATION += 1
        PENDING.clear()
        TOKENS.clear()
        CONTAINERS.clear()
        update_google_flags(enabled=False)


def _service_switches():
    """Read the raw per-service switches, independent of the master switch.

    OAuth may start while ``google.enabled=false``; the master switch is only
    flipped on by a successful callback. Per-service intent therefore has to be
    read from the stored switches directly, not through the master gate.
    """
    return {name: bool(isinstance(GOOGLE_KERNEL_CONFIG.get(name), dict)
                       and GOOGLE_KERNEL_CONFIG[name].get("enabled"))
            for name in SCOPES}


def _requested_services(body):
    """Preserve stored switches unless the attempt explicitly overrides them."""
    current = _service_switches()
    requested = body.get("services") if isinstance(body.get("services"), dict) else {}
    return {name: requested[name] if type(requested.get(name)) is bool else current[name]
            for name in SCOPES}


def _scope_names(services):
    """Calendar/Tasks are part of every consent; Drive is opt-in."""
    names = ["calendar", "tasks"]
    if services.get("drive"):
        names.append("drive")
    return names


def begin(body):
    global AUTH_GENERATION
    if body.get("enabled") is False:
        disable()
        return {}
    if body.get("enabled") is not True:
        raise ValueError("请选择授权或断开 Google 服务。")
    # Starting OAuth is a local URL build, not an outbound Google request, so it
    # is allowed while the master switch is still off. Only finish() persists
    # enabled=True after the callback and container setup succeed.
    if TEST_MODE:
        raise ValueError("隔离预览禁用 Google 授权。")
    if "client" in body:
        uploaded = body["client"]
        client = uploaded.get("installed") if isinstance(uploaded, dict) else None
    else:
        client = saved_bundle()
    client = client if isinstance(client, dict) else {}
    client_id = client.get("client_id")
    secret = client.get("client_secret")
    if not isinstance(client_id, str) or not client_id.endswith(".apps.googleusercontent.com") \
            or not isinstance(secret, str) or not secret:
        raise ValueError("请选择 Google Cloud 创建的桌面应用 OAuth 客户端 JSON。")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    with LOCK:
        services = _requested_services(body)
        now = workbench_runtime.clock().monotonic()
        AUTH_GENERATION += 1
        PENDING.clear()
        PENDING[state] = {"expires": now + 600, "generation": AUTH_GENERATION, "client_id": client_id,
                          "client_secret": secret, "verifier": verifier, "services": services,
                          "initial_services": _service_switches(),
                          "initial_enabled": GOOGLE_KERNEL_CONFIG["enabled"]}
    return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + url.urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code",
        "scope": " ".join(SCOPES[name] for name in _scope_names(services)),
        "access_type": "offline", "prompt": "consent",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })}


def finish(query):
    global AUTH_GENERATION
    with LOCK:
        attempt = PENDING.pop(query.get("state", [""])[0], None)
    if not attempt or attempt["expires"] <= workbench_runtime.clock().monotonic() or not query.get("code"):
        return False
    requested = attempt["services"]
    creds = {key: attempt[key] for key in ("client_id", "client_secret")}
    try:
        response = form(dict(creds, grant_type="authorization_code", redirect_uri=REDIRECT,
                             code=query["code"][0], code_verifier=attempt["verifier"]))
        creds["refresh_token"] = response["refresh_token"]
        access = response["access_token"]
        with LOCK:
            if attempt["generation"] != AUTH_GENERATION:
                return False
            required_scopes = {SCOPES[name] for name in _scope_names(requested)}
            if "scope" in response and not required_scopes <= set(response["scope"].split()):
                return False
            current = _service_switches()
            if (current != attempt["initial_services"]
                    or GOOGLE_KERNEL_CONFIG["enabled"] != attempt["initial_enabled"]):
                return False
            existing = settings().get("google")
            choices = dict(existing) if isinstance(existing, dict) else {}
            active = {name for name, enabled in requested.items() if enabled}
            callback = CALLBACK_AUTH.set((access, active))
            try:
                if "calendar" in active:
                    choices["calendar"] = ensure_calendar(access)
                if "tasks" in active:
                    preferred_tasks = list_items("tasks", "/users/@me/lists", token=access)
                    if not preferred_tasks:
                        preferred_tasks = [call("tasks", "POST", "/users/@me/lists",
                                                payload={"title": "Personal Workbench"}, token=access)]
                    choices["tasks"] = preferred_tasks[0]["id"]
                if "drive" in active:
                    choices["drive"] = ensure_drive(access)
            finally:
                CALLBACK_AUTH.reset(callback)
            if not all(choices.get(name) for name in active):
                return False
            expires = workbench_runtime.clock().monotonic() + int(response.get("expires_in", 3600)) - 60
            creds["authorized_at"] = workbench_now().astimezone(dt.timezone.utc).isoformat(timespec="seconds")
            save_credential("google:bundle", json.dumps(creds))
            update_settings(google=choices, schedule_mode="google")
            update_google_flags(enabled=True, service_enabled=requested)
            AUTH_GENERATION += 1
            CONTAINERS.clear()
            TOKENS.clear()
            TOKENS.update({service: (access, expires) for service in active})
    except GoogleHTTPError as exc:
        # Surface invalid_grant on one-click reauth instead of collapsing to
        # /?google=failed: record the diagnosis for /api/overview.
        import google_health
        google_health.record_error("calendar", str(exc))
        LOGGER.warning("Google 授权回调失败: %s", str(exc)[:200])
        return False
    except (OSError, ValueError, KeyError):
        return False
    return True


def refresh_saved_token(bundle):
    return form(dict(
        {key: bundle[key] for key in ("client_id", "client_secret", "refresh_token")},
        grant_type="refresh_token",
    ))


def access_token(service):
    with LOCK:
        if not available(service):
            raise ValueError("Google service is disabled.")
        current = TOKENS.get(service)
        if current and current[1] > workbench_runtime.clock().monotonic():
            return current[0]
        creds = json.loads(credential("google:bundle"))
        response = refresh_saved_token(creds)
        token = response["access_token"]
        TOKENS[service] = token, workbench_runtime.clock().monotonic() + int(response.get("expires_in", 3600)) - 60
        return token


def call(service, method, path, params=None, payload=None, token=None, raw=False, media=None, *,
         if_match=None, with_etag=False):
    callback = CALLBACK_AUTH.get()
    if not (callback and token == callback[0] and service in callback[1]) and not available(service):
        raise ValueError("Google service is disabled.")
    host = ROOTS[service]
    headers = {"Authorization": f"Bearer {token or access_token(service)}"}
    if if_match:
        headers["If-Match"] = if_match
    if media is not None:
        host = "https://www.googleapis.com/upload/drive/v3"
        boundary = uuid.uuid4().hex
        headers["Content-Type"] = f"multipart/related; boundary={boundary}"
        data = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode()
                + json.dumps(payload).encode()
                + f"\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n".encode()
                + media.read_bytes() + f"\r\n--{boundary}--\r\n".encode())
    elif payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    else:
        data = None
    address = host + path + ("?" + url.urlencode(params) if params else "")
    request = urllib.request.Request(address, headers=headers, data=data, method=method)
    if with_etag:
        return _request_body(request, 15, with_etag=True)
    result = _request_body(request, 15)
    return result if raw else json.loads(result) if result else {}


def ensure_calendar(token):
    rows = list_items("calendar", "/users/me/calendarList", token=token)
    for item in rows:
        if item.get("summary") == "Personal Workbench":
            return item["id"]
    return call("calendar", "POST", "/calendars", payload={"summary": "Personal Workbench"}, token=token)["id"]


def ensure_drive(token):
    mime = "application/vnd.google-apps.folder"
    folders = list_items("drive", "/files", {"q": f"'root' in parents and trashed = false and mimeType = '{mime}' and name = 'Personal_Workbench'"}, "files", token)
    if folders:
        return folders[0]["id"]
    return call("drive", "POST", "/files", payload={"name": "Personal_Workbench", "mimeType": mime, "parents": ["root"]}, token=token)["id"]


def list_items(service, path, params=None, field="items", token=None):
    rows = []
    params = dict(params or {})
    while True:
        page = call(service, "GET", path, params, token=token)
        rows.extend(page.get(field, []))
        if not page.get("nextPageToken"):
            return rows
        params["pageToken"] = page["nextPageToken"]


def options(args):
    return {key: args[index + 1] for index, key in enumerate(args[:-1])
            if key.startswith("--") and key not in {"--json", "--all-day", "--include-no-due"}}


def calendar(args):
    mode, action, *rest = args
    flags = options(rest)
    if action == "calendars":
        return [{"id": row["id"], "summary": row["name"], "backgroundColor": row["color"]}
                for row in list_calendars(refresh="--refresh" in rest)]
    path = "/calendars/" + url.quote(flags["--cal"], safe="") + "/events"
    if action == "events":
        sync_token = (flags.get("--sync-token") or "").strip()
        params = {"maxResults": flags.get("--max") or "250"}
        if sync_token:
            # Google rejects timeMin/timeMax/singleEvents together with syncToken.
            params["syncToken"] = sync_token
        else:
            params.update(timeMin=flags.get("--start", ""), timeMax=flags.get("--end", ""),
                          singleEvents="true")
        if "--with-sync-token" in rest:
            try:
                return _calendar_event_page(path, params)
            except GoogleHTTPError as exc:
                if exc.code == 410:
                    return {"sync_token_expired": True, "items": []}
                raise
        if not sync_token:
            params.pop("syncToken", None)
        return list_items("calendar", path, params)
    if action == "delete":
        return call("calendar", "DELETE", path + "/" + url.quote(rest[0], safe=""))
    values = {key: flags["--" + key] for key in ("summary", "description", "location") if "--" + key in flags}
    for field in ("start", "end"):
        value = flags.get("--" + field)
        if value:
            values[field] = {"date" if "--all-day" in rest else "dateTime": value}
            if "dateTime" in values[field] and flags.get("--time-zone"):
                values[field]["timeZone"] = flags["--time-zone"]
    return call("calendar", "POST" if action == "create" else "PATCH",
                path if action == "create" else path + "/" + url.quote(rest[0], safe=""), payload=values)


def _calendar_event_page(path, params):
    rows = []
    page_params = dict(params)
    while True:
        page = call("calendar", "GET", path, page_params)
        rows.extend(page.get("items", []))
        if not page.get("nextPageToken"):
            return {"items": rows, "nextSyncToken": page.get("nextSyncToken") or ""}
        page_params["pageToken"] = page["nextPageToken"]


def drive_child(parent, name, *, folder=False, token=None):
    mime = "application/vnd.google-apps.folder"
    quoted = name.replace("\\", "\\\\").replace("'", "\\'")
    query = f"'{parent}' in parents and trashed = false and name = '{quoted}'"
    if folder:
        query += f" and mimeType = '{mime}'"
    rows = list_items("drive", "/files", {
        "q": query, "fields": "files(id,name,mimeType,webViewLink)", "pageSize": "10",
    }, "files", token)
    return rows[0] if rows else None


def ensure_drive_folder(parent, name):
    existing = drive_child(parent, name, folder=True)
    if existing:
        return existing["id"]
    return call("drive", "POST", "/files", payload={
        "name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent],
    })["id"]


def ensure_attachment_folder(card_id):
    root = settings()["google"]["drive"]
    attachments = ensure_drive_folder(root, "06_attachments")
    return ensure_drive_folder(attachments, str(card_id))


def upload_attachment(card_id, local_path, name=None):
    path = Path(local_path)
    if not path.is_file():
        raise ValueError("Attachment file not found.")
    remote_name = (name or "").strip() or path.name
    folder = ensure_attachment_folder(card_id)
    existing = drive_child(folder, remote_name)
    if existing:
        result = call("drive", "PATCH", "/files/" + url.quote(existing["id"], safe=""),
                      {"uploadType": "multipart", "fields": "id,name,webViewLink"}, {}, media=path)
    else:
        result = call("drive", "POST", "/files",
                      {"uploadType": "multipart", "fields": "id,name,webViewLink"},
                      {"name": remote_name, "parents": [folder]}, media=path)
    return {"id": result.get("id", ""), "name": result.get("name", remote_name),
            "webViewLink": result.get("webViewLink", "")}


def drive(args):
    _, action, *rest = args
    flags = options(rest)
    mime = "application/vnd.google-apps.folder"
    if action == "ls":
        if rest[0] == "root":
            return [{"id": settings()["google"]["drive"], "name": "Personal_Workbench", "mimeType": mime}]
        parent = rest[0]
        if not all(c.isalnum() or c in "_-" for c in parent):
            raise ValueError("Invalid Drive folder ID.")
        return list_items("drive", "/files", {"q": f"'{parent}' in parents and trashed = false",
                          "fields": "nextPageToken,files(id,name,mimeType,modifiedTime)"}, "files")
    if action == "mkdir":
        return call("drive", "POST", "/files", payload={"name": rest[0], "mimeType": mime,
                                                          "parents": [flags["--parent"]]})
    if action == "ensure-folder":
        parent, name = rest[0], rest[1]
        return {"id": ensure_drive_folder(parent, name), "name": name}
    if action == "upload-attachment":
        return upload_attachment(rest[0], rest[1], name=flags.get("--name"))
    if action == "upload":
        path = Path(rest[0])
        return call("drive", "POST", "/files", {"uploadType": "multipart"},
                    {"name": path.name, "parents": [flags["--parent"]]}, media=path)
    path = "/files/" + url.quote(rest[0], safe="")
    if action == "update":
        return call("drive", "PATCH", path, {"uploadType": "multipart"}, {}, media=Path(rest[1]))
    if action == "download":
        Path(flags["--out"]).write_bytes(call("drive", "GET", path, {"alt": "media"}, raw=True))
        return {}
    return call("drive", "GET", path, {"fields": "id,name,mimeType,modifiedTime"})


def tasks(args):
    action, *rest = args
    flags = options(rest)
    lists = "/users/@me/lists"
    tasklists = list_tasklists()
    if action == "upcoming":
        buckets = {}
        today = workbench_now().date()
        show_completed = "--show-completed" in rest or "--updated-min" in flags
        task_params = {"showCompleted": "true" if show_completed else "false"}
        if show_completed:
            task_params["showHidden"] = "true"
        if flags.get("--updated-min"):
            task_params["updatedMin"] = flags["--updated-min"]
            task_params["showDeleted"] = "true"
        for item in tasklists:
            for task in list_items("tasks", "/lists/" + url.quote(item["id"], safe="") + "/tasks",
                                   task_params):
                if task.get("deleted"):
                    buckets.setdefault("deleted", []).append(dict(task, list_id=item["id"]))
                    continue
                status = task.get("status") or "needsAction"
                if status == "completed" and not show_completed:
                    continue
                due = task.get("due", "")[:10]
                gap = (dt.date.fromisoformat(due) - today).days if due else None
                if status != "completed" and gap is not None and gap > int(flags["--days"]) and not flags.get("--updated-min"):
                    continue
                bucket = ("completed" if status == "completed" else
                          "no_due" if gap is None else "overdue" if gap < 0 else "today" if gap == 0
                          else "next_48h" if gap <= 2 else "within_14d")
                buckets.setdefault(bucket, []).append(dict(
                    task, list_id=item["id"], list_title=item["title"], due_date=due,
                    status=status, completed=task.get("completed") or "",
                    updated=task.get("updated") or ""))
        return {"buckets": buckets}
    ref = flags["--list"]
    preferred = (settings().get("google") or {}).get("tasks")
    row = next((row for row in tasklists if row["id"] == (preferred if ref == "@preferred" else ref)), None)
    if row is None and ref == "@preferred" and tasklists:
        row = tasklists[0]
    if row is None:
        row = next((row for row in tasklists if ref == row["title"]), None)
    if row is None:
        if action != "add" or "--existing-list" in rest:
            raise ValueError("Google Tasks list unavailable.")
        row = call("tasks", "POST", lists, payload={"title": "Personal Workbench" if ref == "@preferred" else ref})
        with LOCK:
            CONTAINERS.pop("tasks", None)
    path = "/lists/" + url.quote(row["id"], safe="") + "/tasks"
    values = {key: flags["--" + key] for key in ("title", "notes") if "--" + key in flags}
    if "--due" in flags:
        values["due"] = flags["--due"] + "T00:00:00.000Z" if flags["--due"] else None
    if action == "complete":
        values["status"] = "completed"
    elif action == "reopen":
        values["status"] = "needsAction"
    if action != "add":
        path += "/" + url.quote(flags["--task-id"], safe="")
    if action == "delete":
        return call("tasks", "DELETE", path)
    result = call("tasks", "POST" if action == "add" else "PATCH", path, payload=values)
    if isinstance(result, dict):
        return dict(result, list_id=row["id"], list_title=row["title"])
    return result


def run_adapter(cmd):
    handlers = {"workbench-drive": drive, "workbench-calendar": calendar}
    handler, args = handlers.get(cmd[0]), cmd[1:]
    if len(cmd) > 2 and cmd[1] == str(GTASKS_CLI):
        handler, args = tasks, cmd[2:]
    if handler is None:
        return None
    try:
        return 0, json.dumps(handler(args), ensure_ascii=False), ""
    except urllib.error.HTTPError as exc:
        return 1, "", str(GoogleHTTPError(exc))
    except GoogleHTTPError as exc:
        return 1, "", str(exc)
    except (OSError, ValueError, KeyError) as exc:
        if handler is tasks and str(exc) == "Google Tasks list unavailable.":
            return 1, "", "Google Tasks list unavailable."
        return 1, "", f"Google API request failed ({getattr(exc, 'code', type(exc).__name__)})"
