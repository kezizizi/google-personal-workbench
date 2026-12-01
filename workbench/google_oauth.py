"""Desktop OAuth and Google API translation for the existing sync service."""
import base64
import datetime as dt
import hashlib
import json
import secrets
import threading
import time
import urllib.parse as url
import urllib.request
import uuid
from pathlib import Path

from config import GTASKS_CLI, PORT, TEST_MODE, workbench_now
from onboarding import credential, credential_names, save_credential, settings, update_settings, NoRedirect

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
REDIRECT = f"http://127.0.0.1:{PORT}/api/setup/google-callback"
PENDING = {}
TOKENS = {}
LOCK = threading.RLock()
AUTH_GENERATION = 0


def form(data):
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token", data=url.urlencode(data).encode(),
    )
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=12) as response:
        return json.load(response)


def linked(preferences=None, credentials=None):
    config = settings() if preferences is None else preferences
    choices = config.get("google", {})
    keys = credential_names() if credentials is None else credentials
    return "google:bundle" in keys and all(choices.get(service) for service in SCOPES)


def available(service):
    config = settings()
    return (not TEST_MODE and service in SCOPES
            and config.get("schedule_mode") != "local" and linked(config))


def disable():
    global AUTH_GENERATION
    with LOCK:
        AUTH_GENERATION += 1
        PENDING.clear()
        TOKENS.clear()
        update_settings(google={}, schedule_mode="local")
        save_credential("google:bundle", "")
        for service in SCOPES:
            save_credential(f"google:{service}", "")


def begin(body):
    global AUTH_GENERATION
    if body.get("enabled") is False:
        disable()
        return {}
    if body.get("enabled") is not True:
        raise ValueError("请选择授权或断开 Google 服务。")
    if TEST_MODE:
        raise ValueError("隔离预览禁用 Google 授权。")
    client = body.get("client", {}).get("installed", {})
    client_id = str(client.get("client_id", ""))
    secret = str(client.get("client_secret", ""))
    if not client_id.endswith(".apps.googleusercontent.com") or not secret:
        raise ValueError("请选择 Google Cloud 创建的桌面应用 OAuth 客户端 JSON。")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    with LOCK:
        now = time.monotonic()
        AUTH_GENERATION += 1
        PENDING.clear()
        PENDING[state] = {"expires": now + 600, "generation": AUTH_GENERATION, "client_id": client_id,
                          "client_secret": secret, "verifier": verifier}
    return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + url.urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code",
        "scope": " ".join(SCOPES.values()),
        "access_type": "offline", "prompt": "consent",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })}


def finish(query):
    with LOCK:
        attempt = PENDING.pop(query.get("state", [""])[0], None)
    if not attempt or attempt["expires"] <= time.monotonic() or not query.get("code"):
        return False
    creds = {key: attempt[key] for key in ("client_id", "client_secret")}
    try:
        response = form(dict(creds, grant_type="authorization_code", redirect_uri=REDIRECT,
                             code=query["code"][0], code_verifier=attempt["verifier"]))
        creds["refresh_token"] = response["refresh_token"]
        access = response["access_token"]
        with LOCK:
            if attempt["generation"] != AUTH_GENERATION:
                return False
            if "scope" in response and not set(SCOPES.values()) <= set(response["scope"].split()):
                return False
            preferred_tasks = list_items("tasks", "/users/@me/lists", token=access)
            if not preferred_tasks:
                preferred_tasks = [call("tasks", "POST", "/users/@me/lists",
                                        payload={"title": "Personal Workbench"}, token=access)]
            choices = {"calendar": ensure_calendar(access), "tasks": preferred_tasks[0]["id"],
                       "drive": ensure_drive(access)}
            if not all(choices.values()):
                return False
            expires = time.monotonic() + int(response.get("expires_in", 3600)) - 60
            save_credential("google:bundle", json.dumps(creds))
            update_settings(google=choices, schedule_mode="google")
            TOKENS.update({service: (access, expires) for service in SCOPES})
    except (OSError, ValueError, KeyError):
        return False
    return True


def access_token(service):
    with LOCK:
        if not available(service):
            raise ValueError("Google service is disabled.")
        current = TOKENS.get(service)
        if current and current[1] > time.monotonic():
            return current[0]
        creds = json.loads(credential("google:bundle"))
        response = form(dict(creds, grant_type="refresh_token"))
        token = response["access_token"]
        TOKENS[service] = token, time.monotonic() + int(response.get("expires_in", 3600)) - 60
        return token


def call(service, method, path, params=None, payload=None, token=None, raw=False, media=None):
    host = ROOTS[service]
    headers = {"Authorization": f"Bearer {token or access_token(service)}"}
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
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=15) as response:
        result = response.read()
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
        return [{"id": settings()["google"]["calendar"], "summary": "Personal Workbench"}]
    path = "/calendars/" + url.quote(flags["--cal"], safe="") + "/events"
    if action == "events":
        return list_items("calendar", path, {"timeMin": flags["--start"], "timeMax": flags["--end"],
                                              "singleEvents": "true", "maxResults": flags["--max"]})
    values = {key: flags["--" + key] for key in ("summary", "description", "location") if "--" + key in flags}
    for field in ("start", "end"):
        value = flags.get("--" + field)
        if value:
            values[field] = {"date" if "--all-day" in rest else "dateTime": value}
            if "dateTime" in values[field] and flags.get("--time-zone"):
                values[field]["timeZone"] = flags["--time-zone"]
    return call("calendar", "POST" if action == "create" else "PATCH",
                path if action == "create" else path + "/" + url.quote(rest[0], safe=""), payload=values)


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
    tasklists = list_items("tasks", lists)
    if action == "upcoming":
        buckets = {}
        today = workbench_now().date()
        for item in tasklists:
            for task in list_items("tasks", "/lists/" + url.quote(item["id"], safe="") + "/tasks",
                                   {"showCompleted": "false"}):
                due = task.get("due", "")[:10]
                gap = (dt.date.fromisoformat(due) - today).days if due else None
                if gap is not None and gap > int(flags["--days"]):
                    continue
                bucket = ("no_due" if gap is None else "overdue" if gap < 0 else "today" if gap == 0
                          else "next_48h" if gap <= 2 else "within_14d")
                buckets.setdefault(bucket, []).append(dict(task, list_id=item["id"], list_title=item["title"], due_date=due))
        return {"buckets": buckets}
    ref = flags["--list"]
    row = (tasklists[0] if ref == "@preferred" and tasklists else None)
    if row is None:
        row = next((row for row in tasklists if ref in (row["title"], row["id"])), None)
    if row is None:
        if action != "add" or "--existing-list" in rest:
            raise ValueError("Google Tasks list unavailable.")
        row = call("tasks", "POST", lists, payload={"title": "Personal Workbench" if ref == "@preferred" else ref})
    path = "/lists/" + url.quote(row["id"], safe="") + "/tasks"
    values = {key: flags["--" + key] for key in ("title", "notes") if "--" + key in flags}
    if "--due" in flags:
        values["due"] = flags["--due"] + "T00:00:00.000Z" if flags["--due"] else None
    if action == "complete":
        values["status"] = "completed"
    if action != "add":
        path += "/" + url.quote(flags["--task-id"], safe="")
    result = call("tasks", "POST" if action == "add" else "PATCH", path, payload=values)
    return dict(result, list_id=row["id"], list_title=row["title"])


def run_adapter(cmd):
    handlers = {"workbench-drive": drive, "workbench-calendar": calendar}
    handler, args = handlers.get(cmd[0]), cmd[1:]
    if len(cmd) > 2 and cmd[1] == str(GTASKS_CLI):
        handler, args = tasks, cmd[2:]
    if handler is None:
        return None
    try:
        return 0, json.dumps(handler(args), ensure_ascii=False), ""
    except (OSError, ValueError, KeyError) as exc:
        if handler is tasks and str(exc) == "Google Tasks list unavailable.":
            return 1, "", "Google Tasks list unavailable."
        return 1, "", f"Google API request failed ({getattr(exc, 'code', type(exc).__name__)})"
