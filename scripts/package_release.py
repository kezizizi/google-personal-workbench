"""Create an allowlisted installation ZIP, app-only update ZIP and static manifest."""
import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ("launcher.py", "updater.py", "初始化配置.bat", "检查更新.bat")
TEMPLATES = ("config/agent_routing.example.json", "config/dispatch_prompt.md")
MODULES = ("action_graph", "agent_catalog", "attachment_binder", "google_oauth", "config", "dispatch_adapters",
           "dispatch_history", "artifact_discovery", "google_health", "google_sync", "llm_protocol", "llm_service",
           "onboarding", "pty_backend", "session_manager", "wave_orchestrator", "ws_protocol", "server", "storage",
           "system_picker", "wechat_auto_apply", "wechat_collect_runtime", "workbench_mcp")
STATIC = ("action_canvas.js", "app.js", "icons.js", "index.html", "onboarding.css", "onboarding.js", "styles.css", "time_zone.js")
PUBLIC_APP = ("workbench/timezones.zip",
              *("workbench/static/" + name for name in STATIC))
SOURCE_APP = (*PUBLIC_APP, *("workbench/" + name + ".py" for name in MODULES),
              "scripts/wechat_collector.py", "scripts/gtasks_cli.py",
              "scripts/install_wechat_collector.ps1", "skills/workbench-ops/SKILL.md")
PRIVATE_FILES = {"google_config.json", "google_config.example.json", "wechat_config.json", "dispatch_history.jsonl",
                 "_watermark.json", "_attachments_ledger.json", ".env"}


def add_file(entries, source, name, root):
    parts = Path(name.lower()).parts
    if (PRIVATE_FILES.intersection(parts)
            or {"tests", ".workbench-test", "00_profile", "01_state", "02_inbox",
                "03_daily_briefs", "05_dispatch_logs"}.intersection(parts)):
        raise ValueError(f"Private file in portable archive: {name}")
    if not source.is_file() or not source.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Invalid archive input: {source}")
    for item in (source, *source.parents):
        if item == root:
            break
        if (item.is_symlink() or getattr(item.lstat(), "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise ValueError(f"Archive input is a reparse point: {item}")
    entries[name] = source


def write_zip(destination, entries, empty_dirs=()):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as file:
        temporary = Path(file.name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name in empty_dirs:
                archive.writestr(name + "/", b"")
            for name, path in entries.items():
                archive.write(path, name)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--binary", type=Path)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".zip":
        parser.error("Output path must end in .zip")
    app = {}
    if args.binary:
        binary = args.binary.absolute()
        for path in (binary.rglob("*") if binary.is_dir() else [binary]):
            if path.is_file():
                name = path.relative_to(binary).as_posix() if binary.is_dir() else "workbench.exe"
                if path.suffix in {".py", ".pyc", ".pyo"}:
                    raise ValueError(f"Unexpected Python source in compiled output: {name}")
                add_file(app, path, name, binary if binary.is_dir() else binary.parent)
        if "workbench.exe" not in app:
            raise ValueError("Compiled workbench.exe not found.")
        python_notice = Path(sys.base_prefix) / "LICENSE.txt"
        if python_notice.is_file():
            add_file(app, python_notice, "licenses/Python-LICENSE.txt", python_notice.parent)
    else:
        for name in SOURCE_APP:
            add_file(app, ROOT / name, name, ROOT)
    add_file(app, ROOT / "LICENSE", "licenses/LICENSE", ROOT)
    add_file(app, ROOT / "NOTICE", "licenses/NOTICE", ROOT)
    add_file(app, ROOT / "VERSION", "VERSION", ROOT)
    entries = {"app/" + name: path for name, path in app.items()}
    for name in ("LICENSE", "NOTICE"):
        add_file(entries, ROOT / name, name, ROOT)
    for name in (*BOOTSTRAP, *TEMPLATES, "RELEASE_README.md"):
        add_file(entries, ROOT / name, "README.md" if name == "RELEASE_README.md" else name, ROOT)
    add_file(entries, ROOT / "workbench/register_startup.ps1", "register_startup.ps1", ROOT)
    write_zip(args.output, entries, ("data",))
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    channel = "compiled" if args.binary else "source"
    update = args.output.with_name(f"workbench-app-{version}-{channel}.zip")
    write_zip(update, app)
    manifest = {"version": version, "channel": channel, "url": update.name,
                "sha256": hashlib.sha256(update.read_bytes()).hexdigest()}
    feed = args.output.with_name(f"version-{channel}.json")
    feed.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Release ZIP: {args.output}\nUpdate ZIP: {update}\nUpdate manifest: {feed}")


if __name__ == "__main__":
    main()
