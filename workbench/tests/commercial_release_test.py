"""Run installed applications and update fixtures in a fresh temporary directory."""
import hashlib
import datetime as dt
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def request(port, path, body=None, origin=None):
    headers = {"Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers=headers)
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.load(response)


def wait_ready(process, port):
    for _ in range(120):
        assert process.poll() is None, f"Server exited with {process.returncode}"
        try:
            if request(port, "/api/health")["port"] == port:
                return
        except OSError:
            time.sleep(0.15)
    raise AssertionError("Timed out waiting for health")


def stop(process):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        os.killpg(process.pid, 15)
    process.wait(timeout=10)


def fixture(app, destination, version, crash=False):
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in app.rglob("*"):
            name = path.relative_to(app).as_posix()
            if path.is_file() and name != "VERSION" and "__pycache__" not in name:
                if crash and name == "workbench/server.py":
                    archive.writestr(name, "raise SystemExit(29)\n")
                else:
                    archive.write(path, name)
        archive.writestr("VERSION", version + "\n")
    return {"version": version, "url": destination.name,
            "sha256": hashlib.sha256(destination.read_bytes()).hexdigest()}


def verify_optional_integrations(root):
    if os.name != "nt" or not (root / "app/workbench/server.py").exists():
        return
    sys.path.insert(0, str(root / "app/workbench"))
    import commercial_google as google
    import onboarding

    with patch.object(onboarding, "probe_provider", return_value=True):
        assert onboarding.save_step("credential", {"provider": "Gemini", "key": "fixture-only"})["saved"]
    assert onboarding.credential("Gemini") == "fixture-only"
    assert b"fixture-only" not in (root / "data/config/credentials.dpapi.json").read_bytes()
    assert "fixture-only" not in json.dumps(onboarding.status())
    client = {"installed": {"client_id": "fixture.apps.googleusercontent.com", "client_secret": "fixture-only"}}
    for service in google.SCOPES:
        opened = google.begin({"service": service, "enabled": True, "client": client})
        from urllib.parse import parse_qs, urlsplit
        params = parse_qs(urlsplit(opened["url"]).query)
        assert params["code_challenge_method"] == ["S256"] and params["scope"] == [google.SCOPES[service]]
        assert not google.finish({"state": ["invalid"], "code": ["code"]})
        with (
            patch.object(google, "form", return_value={"refresh_token": "fixture-refresh", "access_token": "fixture-access"}),
            patch.object(google, "ensure_calendar", return_value="fixture-calendar"),
            patch.object(google, "ensure_drive", return_value="fixture-drive"),
            patch.object(google, "call", return_value={}),
        ):
            assert google.finish({"state": params["state"], "code": ["code"]})
            assert google.available(service)
            assert google.access_token(service) == "fixture-access"
        google.disable(service)
        assert not google.available(service)
    batch = google.begin({"services": list(google.SCOPES), "enabled": True, "client": client})
    params = parse_qs(urlsplit(batch["url"]).query)
    assert params["scope"] == [" ".join(google.SCOPES[service] for service in google.SCOPES)], params
    with (
        patch.object(google, "form", return_value={"refresh_token": "batch-refresh", "access_token": "batch-access"}),
        patch.object(google, "ensure_calendar", return_value="batch-calendar"),
        patch.object(google, "ensure_drive", return_value="batch-drive"),
        patch.object(google, "call", return_value={}),
    ):
        assert google.finish({"state": params["state"], "code": ["code"]})
    for service in google.SCOPES:
        assert google.available(service), service
    print("COMMERCIAL_DPAPI_AND_MOCK_OAUTH_OK", flush=True)

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/v1/chat/completions" and data["model"] == "fixture-model"
            content = data["messages"][0]["content"]
            answer = (json.dumps({"proposals": [{"summary": "Fixture task", "kind": "task", "due_at": "2030-01-02"}]})
                      if "proposals" in content else "Fixture daily briefing")
            payload = json.dumps({"choices": [{"message": {"content": answer}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(payload)

    import server
    fixture_log = root / "data/inbox/wechat/fixture_wechat_raw.md"
    fixture_log.write_text("Synthetic inbox: schedule a fixture task on Jan 2.", encoding="utf-8")
    onboarding.update_settings(wechat=True, wechat_automation=True, frequency="morning_evening")
    scope = dt.datetime(2030, 1, 1, 9)
    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as model:
        thread = threading.Thread(target=model.serve_forever, daemon=True)
        thread.start()
        try:
            with (
                patch.dict(os.environ, {"OPENAI_BASE_URL": f"http://127.0.0.1:{model.server_port}/v1",
                                        "OPENAI_MODEL": "fixture-model", "OPENAI_API_KEY": ""}),
                patch.object(onboarding, "collect_wechat", return_value=(
                    0, json.dumps({"total_messages": 1, "md_path": str(fixture_log)}), "",
                )) as collector,
            ):
                assert onboarding.run_scheduled_wechat(scope, server.run_wechat_follow_up) == 0
                assert onboarding.run_scheduled_wechat(scope, server.run_wechat_follow_up) is None
                assert collector.call_count == 1
        finally:
            model.shutdown()
            thread.join()
    candidates = json.loads(server.wechat_proposals_path(fixture_log).read_text(encoding="utf-8"))
    assert candidates["proposals"][0]["summary"] == "Fixture task"
    assert any("Fixture daily briefing" in path.read_text(encoding="utf-8")
               for path in (root / "data/briefs").glob("*_human.md"))
    onboarding.update_settings(wechat=False, wechat_automation=False)
    print("COMMERCIAL_SCHEDULER_AND_OPENAI_PROTOCOL_OK", flush=True)


def run(artifact):
    with tempfile.TemporaryDirectory(prefix="workbench-commercial-acceptance-") as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(artifact) as archive:
            assert "data/" in archive.namelist()
            assert not any(name.startswith("data/") and name != "data/" for name in archive.namelist())
            archive.extractall(root)
        sys.path.insert(0, str(root))
        import updater

        mock_installer = root / "mock_install.ps1"
        mock_installer.write_text(
            "param([switch]$DryRun,[switch]$Json,[string]$InstallDir='')\n"
            "$tool = Join-Path $env:TEMP 'wb-mock-wechat-cli.exe'\n"
            "Set-Content -LiteralPath $tool -Value 'mock' -NoNewline\n"
            "@{ state='ready'; message='ok'; tool=$tool } | ConvertTo-Json -Compress\n",
            encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("WORKBENCH_")}
        env["WORKBENCH_INSTALL_SCRIPT"] = str(mock_installer)
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            taken = occupied.getsockname()[1]
            subprocess.run([sys.executable, "setup.py", "--initialize-only", "--port", str(taken)],
                           cwd=root, env=env, check=True)
        selected = int((root / "data/.env").read_text().split("=")[1])
        assert selected != taken and selected != 18765
        args = [sys.executable, "setup.py", "--no-browser", "--port", str(selected)]

        def start():
            return subprocess.Popen(args, cwd=root, env=env, start_new_session=os.name != "nt")

        process = start()
        try:
            wait_ready(process, selected)
            status = request(selected, "/api/setup")
            assert not status["settings"].get("complete")
            assert Path(status["data"]) == root / "data"
            categories = request(selected, "/api/overview?local_only=1")["categories"]
            assert [item["name"] for item in categories] == ["学习", "工作", "个人生活"], categories
            detected = request(selected, "/api/setup/detect-agents", {})
            assert isinstance(detected.get("installed"), list), detected
            installed = request(selected, "/api/setup/install-wechat-collector", {})
            assert installed.get("state") == "ready" and installed.get("tool"), installed
            assert request(selected, "/api/setup")["wechat_available"]
            try:
                request(selected, "/api/setup/complete", {}, origin="https://example.invalid")
            except urllib.error.HTTPError as exc:
                assert exc.code == 403
            else:
                raise AssertionError("Foreign Origin was accepted")
            request(selected, "/api/setup/messages", {"wechat": False, "frequency": "manual"})
            assert request(selected, "/api/setup")["settings"]["message_source"] == "manual"
            request(selected, "/api/setup/messages", {
                "wechat": False, "frequency": "custom", "custom_mode": "times",
                "custom_times": ["09", "18"],
            })
            custom = request(selected, "/api/setup")["settings"]
            assert custom["custom_mode"] == "times" and custom["custom_times"] == [9, 18], custom
            request(selected, "/api/setup/messages", {"wechat": False, "frequency": "manual"})
            request(selected, "/api/setup/schedule", {"mode": "local"})
            assert request(selected, "/api/setup")["settings"]["schedule_mode"] == "local"
            event = request(selected, "/api/projects/upsert", {"action": "create", "id": "LOCAL-EVENT",
                    "name": "Local schedule fixture", "local_schedule": True,
                    "deadline_at": "2030-01-03", "start_at": "2030-01-03T09:30"})
            assert event["project"]["local_schedule"]["start_at"] == "2030-01-03T09:30", event
            try:
                request(selected, "/api/projects/upsert", {"action": "create", "id": "LOCAL-BAD",
                        "name": "Bad local schedule", "local_schedule": True,
                        "deadline_at": "2030-01-03", "start_at": "09:30"})
            except urllib.error.HTTPError as exc:
                assert exc.code == 400
            else:
                raise AssertionError("Invalid local schedule start time was accepted")
            overview = request(selected, "/api/overview?local_only=1")
            assert any(item.get("id") == "local:LOCAL-EVENT" and item.get("date") == "2030-01-03"
                       for item in overview["calendar_events"]), overview["calendar_events"]
            skill_root = root / "skill-target"
            installed_skill = request(selected, "/api/setup/install-skill", {"target_root": str(skill_root)})
            assert installed_skill["state"] == "ready", installed_skill
            skill_text = (skill_root / "workbench-ops/SKILL.md").read_text(encoding="utf-8")
            for forbidden in ("zhaoqing", "18765", "E:\\Kezi", "高梓凯"):
                assert forbidden not in skill_text, forbidden
            assert "127.0.0.1:PORT" in skill_text
            again = request(selected, "/api/setup/install-skill", {"target_root": str(skill_root)})
            assert again["state"] == "exists", again
            request(selected, "/api/projects/upsert", {"action": "delete", "id": "LOCAL-EVENT"})
            request(selected, "/api/setup/ai", {"selected": ["DeepSeek"],
                    "routing": {"organize": {"agent": "DeepSeek", "model": "local-fixture"}}})
            for service in ("calendar", "tasks", "drive"):
                request(selected, "/api/setup/google", {"service": service, "enabled": False})
            request(selected, "/api/projects/upsert", {"action": "create", "id": "ONBOARDING-SAMPLE",
                    "name": "Commercial fixture", "deadline_at": "2030-01-01"})
            prompt = request(selected, "/api/llm/generate-prompt", {
                "project_id": "ONBOARDING-SAMPLE", "agents": ["Codex"], "local": True,
            })["prompt"]
            assert "local-fixture" in prompt
            request(selected, "/api/setup/ai", {
                "selected": ["DeepSeek", "Codex CLI"], "provider": "DeepSeek",
                "routing": {"code": {"agents": ["Codex CLI", "DeepSeek"], "model": ""}},
                "roles": {"custom_demo": "演示任务"}, "preserve_routes": True,
                "disabled_tasks": ["organize"],
            })
            saved = request(selected, "/api/setup")["routing"]
            assert saved["code"]["agents"] == ["Codex CLI", "DeepSeek"], saved
            assert saved["code"]["agent"] == "Codex CLI", saved
            assert saved["_roles"]["custom_demo"] == "演示任务", saved
            assert saved["organize"]["model"] == "local-fixture", saved
            assert saved["_disabled_tasks"] == ["organize"], saved
            assistants = request(selected, "/api/overview?local_only=1")["assistant_agents"]
            assert assistants == ["DeepSeek", "Codex"], assistants
            request(selected, "/api/dispatch/log", {"project_id": "ONBOARDING-SAMPLE",
                    "final_prompt": prompt, "sync_drive": False})
            request(selected, "/api/projects/upsert", {"action": "update", "id": "ONBOARDING-SAMPLE",
                    "status": "done", "completed": ["Fixture output"]})
            adopted = request(selected, "/api/wechat/adopt-proposals", {"proposals": [
                {"summary": "Offline event", "kind": "event", "start_at": "2030-01-02T09:00:00+08:00",
                 "source_key": "fixture:1"},
            ]})
            assert adopted["adopted"][0]["local"] and adopted["created_projects"][0]["deadline_at"] == "2030-01-02"
            request(selected, "/api/setup/complete", {})
        finally:
            stop(process)
        verify_optional_integrations(root)
        protected = ["01_state/ACTIVE_PROJECTS.json", "config/onboarding.json",
                     "config/agent_routing.json", "05_dispatch_logs/dispatch_history.jsonl", ".env"]
        if (root / "data/config/credentials.dpapi.json").is_file():
            protected.append("config/credentials.dpapi.json")
        original = {name: (root / "data" / name).read_bytes() for name in protected}
        manifest = root / "version.json"
        release = fixture(root / "app", root / "fixture.zip", "99.0.0")
        manifest.write_text(json.dumps(dict(release, sha256="0" * 64)), encoding="utf-8")
        try:
            updater.check(root, manifest.as_uri(), stage=True, allow_file=True)
        except ValueError as exc:
            assert "SHA-256" in str(exc)
        else:
            raise AssertionError("Invalid checksum was accepted")
        manifest.write_text(json.dumps(release), encoding="utf-8")
        assert updater.check(root, manifest.as_uri(), stage=True, allow_file=True)["staged"]
        process = start()
        try:
            wait_ready(process, selected)
            assert (root / "app/VERSION").read_text().strip() == "99.0.0"
            assert request(selected, "/api/setup")["settings"]["complete"]
            overview = request(selected, "/api/overview?local_only=1")
            assert any(p["id"] == "ONBOARDING-SAMPLE" and p["status"] == "done" for p in overview["projects"])
        finally:
            stop(process)
        backup = next((root / "backups").iterdir())
        for name, content in original.items():
            assert (root / "data" / name).read_bytes() == content, name
            assert (backup / "data" / name).read_bytes() == content, name
        if (root / "app/workbench/server.py").exists():
            release = fixture(root / "app", root / "crash.zip", "99.1.0", crash=True)
            manifest.write_text(json.dumps(release), encoding="utf-8")
            assert updater.check(root, manifest.as_uri(), stage=True, allow_file=True)["staged"]
            failure = subprocess.run(args, cwd=root, env=env, capture_output=True, timeout=40)
            assert failure.returncode != 0
            assert (root / "app/VERSION").read_text().strip() == "99.0.0"
            assert (root / "data/config/onboarding.json").read_bytes() == original["config/onboarding.json"]
        print("COMMERCIAL_INSTALL_SETUP_SAMPLE_UPDATE_OK", artifact.name, flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
