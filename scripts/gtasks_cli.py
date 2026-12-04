#!/usr/bin/env python3
"""
Google Tasks API v1 轻量命令行工具（纯 Python 标准库，零外部依赖）
- 凭据与令牌默认保存在本机独立隐藏目录（不受插件目录清理影响）：
  ~/.gtasks/
- 支持 PKCE OAuth2 授权登录、自动刷新令牌、任务清单查询、跨清单汇总未完成/临近截止任务、新增与完成任务
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import http.server
import json
import os
import re
import secrets
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


DEFAULT_DATA_DIR = Path.home() / ".gtasks"
SCOPE = "https://www.googleapis.com/auth/tasks"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
TASKS_API_BASE = "https://tasks.googleapis.com/tasks/v1"


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def load_client_config(data_dir: Path) -> Dict[str, str]:
    secret_path = data_dir / "client_secret.json"
    if not secret_path.exists():
        raise RuntimeError(
            f"未找到 OAuth 客户端配置文件：{secret_path}\n"
            f"请先按 scripts/GTASKS_SETUP.md 指引在 Google Cloud Console 创建桌面应用 OAuth 客户端并保存为该文件。"
        )
    raw = load_json(secret_path)
    section = raw.get("installed") or raw.get("web") or raw
    client_id = section.get("client_id")
    client_secret = section.get("client_secret", "")
    if not client_id:
        raise RuntimeError(f"{secret_path} 缺少 client_id 字段")
    return {"client_id": client_id, "client_secret": client_secret}


def pkce_pair() -> Tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def ensure_proxy_env() -> None:
    existing_no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    parts = [p.strip() for p in existing_no_proxy.split(",") if p.strip()]
    for item in ("localhost", "127.0.0.1", "::1"):
        if item not in parts:
            parts.append(item)
    merged_no_proxy = ",".join(parts)
    os.environ["NO_PROXY"] = merged_no_proxy
    os.environ["no_proxy"] = merged_no_proxy

    proxy_url = (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("http_proxy")
        or ""
    ).strip()

    if not proxy_url and os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            ) as key:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
                if int(enabled) == 1 and isinstance(server, str) and server.strip():
                    proxy_url = server.strip()
        except Exception:
            pass

    if not proxy_url:
        try:
            with socket.create_connection(("127.0.0.1", 7897), timeout=0.3):
                proxy_url = "http://127.0.0.1:7897"
        except OSError:
            pass

    if proxy_url:
        if "://" not in proxy_url:
            proxy_url = f"http://{proxy_url}"
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            if not os.environ.get(k):
                os.environ[k] = proxy_url


def http_post_form(url: str, form: Dict[str, str]) -> Dict[str, Any]:
    body = urllib.parse.urlencode(form).encode("utf-8")
    last_exc: Optional[Exception] = None
    for attempt in range(2):
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} POST {url}: {detail}") from exc
        except (urllib.error.URLError, ssl.SSLError, OSError) as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(0.5)
                continue
            raise
    raise RuntimeError(f"POST failed {url}: {last_exc}")


def http_api(method: str, url: str, token: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    last_exc: Optional[Exception] = None
    # A lost response to tasks.insert cannot prove that the task was not created.
    retries = 0 if method == "POST" else 2
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                last_exc = exc
                continue
            raise RuntimeError(f"HTTP {exc.code} {method} {url}: {detail}") from exc
        except (urllib.error.URLError, ssl.SSLError, OSError) as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                continue
            raise RuntimeError(f"Network/TLS error {method} {url}: {exc}") from exc
    raise RuntimeError(f"Request failed {method} {url}: {last_exc}")


def get_valid_access_token(data_dir: Path) -> str:
    token_path = data_dir / "token.json"
    if not token_path.exists():
        raise RuntimeError("未找到 Google Tasks 登录令牌，请先运行：gtasks_cli.py auth login")

    tok = load_json(token_path)
    expires_at = float(tok.get("expires_at", 0))
    now_ts = dt.datetime.now(dt.timezone.utc).timestamp()

    if tok.get("access_token") and now_ts < expires_at - 60:
        return tok["access_token"]

    refresh_token = tok.get("refresh_token")
    if not refresh_token:
        raise RuntimeError("令牌已过期且无 refresh_token，请重新运行：gtasks_cli.py auth login")

    client = load_client_config(data_dir)
    form = {
        "client_id": client["client_id"],
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    if client["client_secret"]:
        form["client_secret"] = client["client_secret"]

    refreshed = http_post_form(TOKEN_URL, form)
    tok["access_token"] = refreshed["access_token"]
    tok["expires_at"] = now_ts + int(refreshed.get("expires_in", 3600))
    if refreshed.get("refresh_token"):
        tok["refresh_token"] = refreshed["refresh_token"]
    tok["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    atomic_write_json(token_path, tok)
    return tok["access_token"]


def cmd_auth_login(data_dir: Path, timeout_sec: int) -> int:
    client = load_client_config(data_dir)
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)

    result_box: Dict[str, Any] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("state", [None])[0] != state:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Invalid OAuth state.")
                return
            if "error" in qs:
                result_box["error"] = qs["error"][0]
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Authorization denied.")
                return
            code = qs.get("code", [None])[0]
            result_box["code"] = code
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h3>Google Tasks 授权成功，可以关闭此标签页并返回终端。</h3>".encode("utf-8"))

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/"

    params = {
        "client_id": client["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"
    print("Please open the following URL in your browser to authenticate:\n")
    print(f"  {url}\n", flush=True)
    print(f"Waiting for browser authorization on {redirect_uri} ...", flush=True)

    server.timeout = 1.0
    deadline = dt.datetime.now().timestamp() + timeout_sec
    while "code" not in result_box and "error" not in result_box:
        if dt.datetime.now().timestamp() >= deadline:
            server.server_close()
            print(f"Authentication timed out after {timeout_sec}s.", file=sys.stderr)
            return 1
        server.handle_request()
    server.server_close()

    if "error" in result_box:
        print(f"Authorization error: {result_box['error']}", file=sys.stderr)
        return 1

    form = {
        "client_id": client["client_id"],
        "code": result_box["code"],
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    if client["client_secret"]:
        form["client_secret"] = client["client_secret"]

    tok_resp = http_post_form(TOKEN_URL, form)
    now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
    token_data = {
        "access_token": tok_resp["access_token"],
        "refresh_token": tok_resp.get("refresh_token"),
        "expires_at": now_ts + int(tok_resp.get("expires_in", 3600)),
        "scope": tok_resp.get("scope", SCOPE),
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    token_path = data_dir / "token.json"
    atomic_write_json(token_path, token_data)
    print(f"Authentication successful! Credentials saved to: {token_path}")
    return 0


def cmd_auth_status(data_dir: Path) -> int:
    secret_exists = (data_dir / "client_secret.json").exists()
    token_path = data_dir / "token.json"
    if not token_path.exists():
        print(json.dumps({
            "logged_in": False,
            "client_secret_present": secret_exists,
            "data_dir": str(data_dir),
            "message": "Not logged in. Run auth login after placing client_secret.json.",
        }, ensure_ascii=False, indent=2))
        return 0 if secret_exists else 1

    tok = load_json(token_path)
    expires_at = float(tok.get("expires_at", 0))
    now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
    print(json.dumps({
        "logged_in": True,
        "client_secret_present": secret_exists,
        "has_refresh_token": bool(tok.get("refresh_token")),
        "access_token_valid": now_ts < expires_at - 60,
        "expires_at_utc": dt.datetime.fromtimestamp(expires_at, tz=dt.timezone.utc).isoformat(),
        "scope": tok.get("scope"),
        "token_file": str(token_path),
    }, ensure_ascii=False, indent=2))
    return 0


def fetch_tasklists(token: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    while True:
        qs = {"maxResults": "100"}
        if page_token:
            qs["pageToken"] = page_token
        url = f"{TASKS_API_BASE}/users/@me/lists?{urllib.parse.urlencode(qs)}"
        resp = http_api("GET", url, token)
        items.extend(resp.get("items") or [])
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return items


def resolve_list_id(token: str, list_ref: str) -> Tuple[str, str]:
    lists = fetch_tasklists(token)
    for item in lists:
        if item.get("id") == list_ref or item.get("title") == list_ref:
            return item["id"], item.get("title", list_ref)
    raise RuntimeError(f"未找到任务清单：{list_ref}")


def fetch_tasks(token: str, list_id: str, include_completed: bool) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    while True:
        qs = {
            "maxResults": "100",
            "showCompleted": "true" if include_completed else "false",
            "showHidden": "true" if include_completed else "false",
        }
        if page_token:
            qs["pageToken"] = page_token
        url = f"{TASKS_API_BASE}/lists/{urllib.parse.quote(list_id)}/tasks?{urllib.parse.urlencode(qs)}"
        resp = http_api("GET", url, token)
        items.extend(resp.get("items") or [])
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return items


def classify_due(due_str: Optional[str], today: dt.date, horizon_days: int) -> Tuple[str, Optional[str]]:
    if not due_str:
        return "no_due", None
    due_date = dt.date.fromisoformat(due_str[:10])
    delta = (due_date - today).days
    if delta < 0:
        return "overdue", due_date.isoformat()
    if delta == 0:
        return "today", due_date.isoformat()
    if delta <= 2:
        return "next_48h", due_date.isoformat()
    if delta <= horizon_days:
        return f"within_{horizon_days}d", due_date.isoformat()
    return "later", due_date.isoformat()


def cmd_lists(data_dir: Path, as_json: bool) -> int:
    token = get_valid_access_token(data_dir)
    lists = fetch_tasklists(token)
    if as_json:
        print(json.dumps(lists, ensure_ascii=False, indent=2))
    else:
        for item in lists:
            print(f"{item.get('id')}\t{item.get('title')}")
    return 0


def _looks_like_list_id(ref: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{12,}", (ref or "").strip()))


def _call_with_list_id(token: str, list_ref: str, fn: Callable[[str], Any]) -> Any:
    if _looks_like_list_id(list_ref):
        try:
            return fn(list_ref.strip())
        except RuntimeError as exc:
            msg = str(exc)
            if "HTTP 400" not in msg and "HTTP 404" not in msg:
                raise
    lid, _ = resolve_list_id(token, list_ref)
    return fn(lid)


def _fetch_lists_tasks_parallel(
    token: str,
    lists: List[Dict[str, Any]],
    include_completed: bool,
) -> List[Tuple[Dict[str, Any], List[Dict[str, Any]]]]:
    if not lists:
        return []
    if len(lists) == 1:
        return [(lists[0], fetch_tasks(token, lists[0]["id"], include_completed=include_completed))]
    max_workers = min(6, len(lists))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(fetch_tasks, token, lst["id"], include_completed) for lst in lists]
        return [(lst, fut.result()) for lst, fut in zip(lists, futs)]


def cmd_tasks(data_dir: Path, list_ref: Optional[str], include_completed: bool, as_json: bool) -> int:
    token = get_valid_access_token(data_dir)
    if list_ref:
        lid, title = resolve_list_id(token, list_ref)
        target_lists = [{"id": lid, "title": title}]
    else:
        target_lists = fetch_tasklists(token)

    all_rows: List[Dict[str, Any]] = []
    for lst, tasks in _fetch_lists_tasks_parallel(token, target_lists, include_completed=include_completed):
        for t in tasks:
            all_rows.append({
                "list_id": lst["id"],
                "list_title": lst.get("title"),
                "id": t.get("id"),
                "title": t.get("title"),
                "status": t.get("status"),
                "due": t.get("due"),
                "notes": t.get("notes"),
                "updated": t.get("updated"),
            })

    if as_json:
        print(json.dumps(all_rows, ensure_ascii=False, indent=2))
    else:
        for r in all_rows:
            due = (r["due"] or "无截止日")[:10]
            print(f"[{r['list_title']}] ({r['status']}) {due} | {r['title']}")
    return 0


def _parse_api_time(value: Optional[str]) -> Optional[dt.datetime]:
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        return dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def cmd_upcoming(data_dir: Path, days: int, include_no_due: bool, as_json: bool, list_ids=(),
                 show_completed: bool = False, updated_min: Optional[str] = None) -> int:
    token = get_valid_access_token(data_dir)
    lists = fetch_tasklists(token)
    if list_ids:
        lists = [row for row in lists if row["id"] in list_ids]
    today = dt.date.today()
    updated_after = _parse_api_time(updated_min)

    buckets: Dict[str, List[Dict[str, Any]]] = {
        "overdue": [],
        "today": [],
        "next_48h": [],
        f"within_{days}d": [],
        "no_due": [],
        "completed": [],
    }
    for lst, tasks in _fetch_lists_tasks_parallel(token, lists, include_completed=show_completed):
        for t in tasks:
            status = t.get("status") or "needsAction"
            if status == "completed" and not show_completed:
                continue
            updated = t.get("updated") or ""
            if updated_after is not None:
                changed_at = _parse_api_time(updated)
                if changed_at is None or changed_at < updated_after:
                    continue
            if status == "completed":
                bucket, due_date = "completed", ((t.get("due") or "")[:10] or None)
            else:
                bucket, due_date = classify_due(t.get("due"), today, days)
            if bucket == "later":
                continue
            if bucket == "no_due" and not include_no_due:
                continue
            buckets[bucket].append({
                "list_id": lst["id"],
                "list_title": lst.get("title"),
                "id": t.get("id"),
                "title": t.get("title"),
                "due_date": due_date,
                "notes": t.get("notes"),
                "status": status,
                "completed": t.get("completed") or "",
                "updated": updated,
            })

    for k in buckets:
        buckets[k].sort(key=lambda x: (x["due_date"] or "9999-12-31", x["list_title"] or "", x["title"] or ""))

    output = {
        "today": today.isoformat(),
        "horizon_days": days,
        "counts": {k: len(v) for k, v in buckets.items()},
        "buckets": buckets,
    }
    if as_json:
        print(json.dumps(output, ensure_ascii=False, indent=2))
    else:
        for k, rows in buckets.items():
            if not rows:
                continue
            print(f"=== {k} ({len(rows)}) ===")
            for r in rows:
                print(f"  - [{r['due_date'] or '无日期'}] ({r['list_title']}) {r['title']}")
    return 0


def cmd_add(data_dir: Path, list_ref: str, title: str, due: Optional[str], notes: Optional[str]) -> int:
    token = get_valid_access_token(data_dir)
    body: Dict[str, Any] = {"title": title}
    if due:
        body["due"] = f"{due[:10]}T00:00:00.000Z"
    if notes:
        body["notes"] = notes
    created = _call_with_list_id(
        token,
        list_ref,
        lambda lid: http_api("POST", f"{TASKS_API_BASE}/lists/{urllib.parse.quote(lid)}/tasks", token, body),
    )
    print(json.dumps(created, ensure_ascii=False, indent=2))
    return 0


def cmd_complete(data_dir: Path, list_ref: str, task_id: str) -> int:
    token = get_valid_access_token(data_dir)
    updated = _call_with_list_id(
        token,
        list_ref,
        lambda lid: http_api(
            "PATCH",
            f"{TASKS_API_BASE}/lists/{urllib.parse.quote(lid)}/tasks/{urllib.parse.quote(task_id)}",
            token,
            {"status": "completed"},
        ),
    )
    print(json.dumps(updated, ensure_ascii=False, indent=2))
    return 0


def cmd_update(
    data_dir: Path,
    list_ref: str,
    task_id: str,
    title: Optional[str],
    due: Optional[str],
    notes: Optional[str],
) -> int:
    token = get_valid_access_token(data_dir)
    body: Dict[str, Any] = {}
    if title is not None:
        body["title"] = title
    if due is not None:
        body["due"] = f"{due[:10]}T00:00:00.000Z" if due else None
    if notes is not None:
        body["notes"] = notes
    updated = _call_with_list_id(
        token,
        list_ref,
        lambda lid: http_api(
            "PATCH",
            f"{TASKS_API_BASE}/lists/{urllib.parse.quote(lid)}/tasks/{urllib.parse.quote(task_id)}",
            token,
            body,
        ),
    )
    print(json.dumps(updated, ensure_ascii=False, indent=2))
    return 0


def cmd_delete(data_dir: Path, list_ref: str, task_id: str) -> int:
    token = get_valid_access_token(data_dir)
    resolved_lid = _call_with_list_id(
        token,
        list_ref,
        lambda lid: (
            http_api(
                "DELETE",
                f"{TASKS_API_BASE}/lists/{urllib.parse.quote(lid)}/tasks/{urllib.parse.quote(task_id)}",
                token,
                None,
            ),
            lid,
        )[1],
    )
    print(json.dumps({"deleted": True, "list_id": resolved_lid, "task_id": task_id}, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Google Tasks API v1 CLI")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR), help="OAuth 凭据与令牌目录")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_auth = sub.add_parser("auth", help="OAuth 认证管理")
    auth_sub = p_auth.add_subparsers(dest="auth_cmd", required=True)
    p_login = auth_sub.add_parser("login", help="发起浏览器 OAuth2 授权")
    p_login.add_argument("--timeout", type=int, default=300, help="等待授权超时秒数")
    auth_sub.add_parser("status", help="查看当前认证状态")

    p_lists = sub.add_parser("lists", help="列出全部任务清单")
    p_lists.add_argument("--json", action="store_true")

    p_tasks = sub.add_parser("tasks", help="查看任务列表")
    p_tasks.add_argument("--list", default=None, help="清单名称或 ID（不填则查全部清单）")
    p_tasks.add_argument("--include-completed", action="store_true")
    p_tasks.add_argument("--json", action="store_true")

    p_up = sub.add_parser("upcoming", help="汇总逾期/今日/48h/N天内未完成任务")
    p_up.add_argument("--days", type=int, default=7)
    p_up.add_argument("--include-no-due", action="store_true")
    p_up.add_argument("--show-completed", action="store_true",
                      help="同时返回已完成任务（单独放在 completed 分组）")
    p_up.add_argument("--updated-min", default=None,
                      help="仅返回该 ISO 时间之后更新的任务")
    p_up.add_argument("--list-id", action="append", default=[])
    p_up.add_argument("--json", action="store_true")

    p_add = sub.add_parser("add", help="新建任务")
    p_add.add_argument("--list", required=True, help="目标清单名称或 ID")
    p_add.add_argument("--title", required=True, help="任务标题")
    p_add.add_argument("--due", default=None, help="截止日期 YYYY-MM-DD")
    p_add.add_argument("--notes", default=None, help="备注")

    p_done = sub.add_parser("complete", help="标记任务为已完成")
    p_done.add_argument("--list", required=True, help="清单名称或 ID")
    p_done.add_argument("--task-id", required=True, help="任务 ID")

    p_upd = sub.add_parser("update", help="更新任务标题、截止日期或备注")
    p_upd.add_argument("--list", required=True, help="清单名称或 ID")
    p_upd.add_argument("--task-id", required=True, help="任务 ID")
    p_upd.add_argument("--title", default=None, help="新标题")
    p_upd.add_argument("--due", default=None, help="新截止日期 YYYY-MM-DD（空串清除）")
    p_upd.add_argument("--notes", default=None, help="新备注")

    p_del = sub.add_parser("delete", help="删除任务")
    p_del.add_argument("--list", required=True, help="清单名称或 ID")
    p_del.add_argument("--task-id", required=True, help="任务 ID")

    args = parser.parse_args()
    data_dir = Path(args.data_dir)
    ensure_proxy_env()

    try:
        if args.cmd == "auth":
            if args.auth_cmd == "login":
                return cmd_auth_login(data_dir, args.timeout)
            return cmd_auth_status(data_dir)
        if args.cmd == "lists":
            return cmd_lists(data_dir, args.json)
        if args.cmd == "tasks":
            return cmd_tasks(data_dir, args.list, args.include_completed, args.json)
        if args.cmd == "upcoming":
            return cmd_upcoming(data_dir, args.days, args.include_no_due, args.json, args.list_id,
                                show_completed=args.show_completed, updated_min=args.updated_min)
        if args.cmd == "add":
            return cmd_add(data_dir, args.list, args.title, args.due, args.notes)
        if args.cmd == "complete":
            return cmd_complete(data_dir, args.list, args.task_id)
        if args.cmd == "update":
            return cmd_update(data_dir, args.list, args.task_id, args.title, args.due, args.notes)
        if args.cmd == "delete":
            return cmd_delete(data_dir, args.list, args.task_id)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
