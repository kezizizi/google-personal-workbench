"""Assistant connections end to end over a loopback test instance (ADR 0039).

The instance is pointed at a temporary directory that stands in for the user's home, so the install
buttons write fake assistant configs only. The plaintext token is read back from the fake config, used
for a manual-session call, then revoked; the Data Dir, server log, backups, diagnostics page and every
HTTP response are scanned for it.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from live_server import live_server
from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def call(port, path, body=None, headers=None):
    request_headers = {"Content-Type": "application/json", **(headers or {})}
    if body is not None and "Authorization" not in request_headers:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
            csrf = re.search(rb'name="workbench-csrf" content="([^"]+)"', response.read())
        request_headers["X-CSRF-Token"] = csrf[1].decode("ascii")
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 data=json.dumps(body).encode() if body is not None else None, headers=request_headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.read().decode("utf-8")


def api(port, path, body=None, **kwargs):
    status, text = call(port, path, body, **kwargs)
    return status, json.loads(text), text


def main():
    with temp_directory() as home_dir:
        home = Path(home_dir) / "home"
        (home / ".codex").mkdir(parents=True)
        (home / ".codex" / "config.toml").write_text('[mcp_servers.other]\ncommand = "x"\n', encoding="utf-8")
        os.environ["WORKBENCH_ASSISTANT_CONFIG_ROOT"] = str(home)
        transcript = []
        try:
            with live_server() as (port, data_dir, scratch):
                status, overview, text = api(port, "/api/assistant-connections")
                transcript.append(text)
                assert status == 200 and overview["enabled"], overview
                states = {item["id"]: item["state"] for item in overview["agents"]}
                assert states == {"claude": "unavailable", "codex": "not_installed", "antigravity": "unavailable",
                                  "deepseek": "unavailable"}, states

                status, card, _ = api(port, "/api/projects/upsert", {
                    "action": "create", "id": "C1", "name": "Manual card", "deadline_at": "2031-01-01"})
                assert status == 200, card

                # A write needs an explicit confirmation from the click.
                status, refused, _ = api(port, "/api/assistant-connections", {"agent": "codex", "action": "install"})
                assert status == 400 and "确认" in refused["error"], refused
                assert "workbench_manual" not in (home / ".codex" / "config.toml").read_text(encoding="utf-8")
                # A cross-origin page cannot drive it either.
                status, _, _ = api(port, "/api/assistant-connections", {"agent": "codex", "action": "install", "confirm": True},
                                   headers={"Origin": "http://evil.example"})
                assert status == 403, status

                status, installed, text = api(port, "/api/assistant-connections",
                                              {"agent": "codex", "action": "install", "confirm": True})
                transcript.append(text)
                assert status == 200 and installed["handshake"]["ok"], installed
                assert installed["agent"]["state"] == "current" and installed["agent"]["token"]["state"] == "active"
                config_text = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
                token = re.search(r"pwl_[A-Za-z0-9_-]{43}", config_text)[0]
                assert 'command = \'x\'' not in config_text or "[mcp_servers.other]" in config_text

                # The installed token works without any dispatch, but only into the inbox.
                bearer = {"Authorization": f"Bearer {token}"}
                status, listed, text = api(port, "/api/tools/call", {"name": "list_cards", "arguments": {}}, headers=bearer)
                transcript.append(text)
                assert status == 200 and [item["id"] for item in listed["result"]["cards"]] == ["C1"], listed
                status, written, text = api(port, "/api/tools/call", {
                    "name": "append_progress", "arguments": {"card_id": "C1", "progress": "Drafted"}}, headers=bearer)
                transcript.append(text)
                assert status == 200 and written["result"]["pending_verification"], written
                status, refused, _ = api(port, "/api/tools/call", {
                    "name": "append_progress", "arguments": {"progress": "no card"}}, headers=bearer)
                assert status == 400 and refused["code"] == "invalid_arguments", refused
                status, refused, _ = api(port, "/api/tools/call", {"name": "end_dispatch", "arguments": {}}, headers=bearer)
                assert status == 404, refused
                status, inbox, text = api(port, "/api/inbox")
                transcript.append(text)
                assert "Codex（手动会话）" in text, inbox
                status, rows, _ = api(port, "/api/store/cards")
                cards = rows.get("cards") or rows.get("items") or []
                assert [row["id"] for row in cards] == ["C1"] and not cards[0]["progress"], rows  # card untouched

                status, view, text = api(port, "/api/assistant-connections")
                transcript.append(text)
                codex = next(item for item in view["agents"] if item["id"] == "codex")
                assert codex["state"] == "current" and codex["token"]["last_used_at"] > 0, codex

                status, diag, text = api(port, "/api/diagnostics?kind=dispatch&id=manual-codex")
                transcript.append(text)
                assert status == 200 and "Codex（手动会话）" in text, (status, text[:200])

                # Revoking is immediate.
                status, revoked, text = api(port, "/api/assistant-connections", {"agent": "codex", "action": "revoke"})
                transcript.append(text)
                assert status == 200 and revoked["agent"]["token"]["state"] == "revoked", revoked
                status, dead, text = api(port, "/api/tools/call", {"name": "list_cards", "arguments": {}}, headers=bearer)
                transcript.append(text)
                assert status == 401 and dead["code"] == "grant_revoked", dead

                # Update after revoke issues a fresh token; removing revokes it again and restores the file.
                api(port, "/api/assistant-connections", {"agent": "codex", "action": "install", "confirm": True})
                fresh = re.search(r"pwl_[A-Za-z0-9_-]{43}", (home / ".codex" / "config.toml").read_text(encoding="utf-8"))[0]
                assert fresh != token
                status, removed, text = api(port, "/api/assistant-connections",
                                            {"agent": "codex", "action": "remove", "confirm": True})
                transcript.append(text)
                assert status == 200 and removed["agent"]["state"] == "not_installed", removed
                status, dead, _ = api(port, "/api/tools/call", {"name": "list_cards", "arguments": {}},
                                      headers={"Authorization": f"Bearer {fresh}"})
                assert status == 401, dead
                assert (home / ".codex" / "config.toml").read_text(encoding="utf-8").strip() == \
                    '[mcp_servers.other]\ncommand = "x"'

                # The plaintext lives nowhere but the config it was written into.
                leaks = []
                for secret in (token, fresh):
                    plain = secret[len("pwl_"):]
                    for name, chunk in enumerate(transcript):
                        if secret in chunk or plain in chunk:
                            leaks.append(f"response {name}")
                    for folder in (data_dir, scratch, home):
                        for path in folder.rglob("*"):
                            if path.is_file() and path.stat().st_size < 50_000_000:
                                data = path.read_bytes()
                                if secret.encode() in data or plain.encode() in data:
                                    leaks.append(str(path.relative_to(folder)))
                assert not leaks, leaks
        finally:
            os.environ.pop("WORKBENCH_ASSISTANT_CONFIG_ROOT", None)
    print("ASSISTANT_CONNECTIONS_HTTP_OK")


if __name__ == "__main__":
    main()
