"""Create an allowlisted installation ZIP, app-only update ZIP and static manifest."""
import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ("launcher.py", "updater.py", "初始化配置.bat", "检查更新.bat")
TEMPLATES = ("config/agent_routing.example.json", "config/dispatch_prompt.md",
             "config/workbench.example.json",
             "config/wechat.example.json", "config/tools.example.json")
MODULES = ("action_graph", "agent_catalog", "antigravity_credentials", "assistant_accounts",
           "collect_deadline", "config", "config_migration", "runtime_environment", "dispatch_adapters",
           "dispatch_history", "assistant_runtime", "execution_directory", "endpoint_profiles",
           "orca_dispatch",
           "analysis_stream", "llm_protocol", "llm_service", "onboarding", "process_tree", "session_process_identity",
           "dispatch_prompt", "dispatch_brief", "dispatch_copilot", "onboarding_preferences", "wechat_collect_query",
           "ws_protocol", "server", "storage",
           "system_picker", "wechat_collect_runtime", "wechat_diagnostics",
           "wechat_backfill", "wechat_jobs", "wechat_rules", "wechat_scope_board", "workbench_mcp", "workbench_runtime",
           "workbench_tools", "workbench_tool", "workbench_tool_client", "dispatch_tools", "dispatch_grants", "tool_routes", "standing_grants", "assistant_connections", "connection_routes",
           "agent_events", "agy_acp", "builtin_runner", "run_routes", "model_sources", "diagnostics_routes",
           # Domain and route modules split out of server.py.
           "local_schedules", "import_sources", "overview",
           "wechat_archive", "attachments", "daily_brief", "action_cards", "inbox", "inbox_routes", "dispatch_preferences", "learning_suggestions", "candidate_landing", "evidence_lines", "card_verification",
           "wechat_pipeline", "assistant_chat", "assistant_skills", "identity_profile", "dispatch_routes", "schedule_routes",
           "wechat_routes", "assistant_routes", "card_dispatch_routes", "attachment_routes", "settings_routes",
           "store", "store_backup", "store_db", "store_migration", "store_routes", "calendar_recurrence",
           "lunar_calendar")
# The React build under workbench/static/dist/ is added separately after checking it exists.
SOURCE_APP = ("workbench/timezones.zip", *("workbench/" + name + ".py" for name in MODULES),
              "scripts/wechat_collector.py",
              "scripts/install_wechat_collector.ps1")
PRIVATE_FILES = {"google_config.json", "wechat_config.json", "dispatch_history.jsonl",
                 "_watermark.json", "_attachments_ledger.json", ".env"}
TEXT_SUFFIXES = {".py", ".js", ".html", ".css", ".json", ".md", ".txt", ".ps1", ".bat", ".vbs"}
# 发行包守卫只保存个人串的 SHA-256 与长度，源码里不出现任何个人字面量。
# 扫描时对正文窗口做哈希比对，可同时命中直接拼写、\\uXXXX 转义和双反斜杠写法。
SENSITIVE_SHA256 = {
    "0377398d9dad332c37401170400db8d534a4f4a3f3e0be9f2fde6d7a1d86fd22": (9, "个人会话名"),
    "d9e2acc8313fa88202243de2bbdb78a412d0caba8bd5b9d5edf3ea2d3b6803f7": (25, "私有 SOP 文件名"),
    "9d7a434255e13334a1f4a0519a3937912ef91b813185e94b37a0e05115ba7657": (5, "微信 wxid 前缀"),
    "ec2689c645a89704d530112844c44bb7bf214a3042627da543d9d0cfc230bd21": (8, "个人绝对路径"),
    "8409aea93252429074e8d47b47c501021937cdd5ba066ba1a7d8b48361ad5a30": (3, "真实姓名"),
}
SENSITIVE_PATTERNS = (
    (re.compile(r"(?i)\bwxid_[a-z0-9_-]{3,}"), "微信 wxid"),
    (re.compile(r"(?i)\b[a-z]:\\users\\[^\\\s\"'<>|]+"), "个人 Windows 用户路径"),
    (re.compile(r"(?i)\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "邮箱地址"),
)


def _normalized_variants(content):
    """Yield lower-cased views so escaped or double-escaped literals also match."""
    variants = [content]
    def decode_escape(match):
        codepoint = int(next(value for value in match.groups() if value is not None), 16)
        return chr(codepoint) if codepoint <= 0x10FFFF and not 0xD800 <= codepoint <= 0xDFFF else match[0]

    unescaped = re.sub(r"\\(?:u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|x([0-9a-fA-F]{2}))",
                       decode_escape, content)
    if unescaped != content:
        variants.append(unescaped)
    collapsed = content.replace(r"\\", "\\")
    if collapsed != content:
        variants.append(collapsed)
    for variant in variants:
        yield variant.lower()


def _sensitive_hash_hit(text):
    lengths = {length for length, _ in SENSITIVE_SHA256.values()}
    for length in lengths:
        for start in range(len(text) - length + 1):
            digest = hashlib.sha256(text[start:start + length].encode("utf-8")).hexdigest()
            entry = SENSITIVE_SHA256.get(digest)
            if entry:
                return entry[1]
    return ""


def sensitive_text_hit(content):
    """Return the label of the first personal marker found, or an empty string."""
    for variant in _normalized_variants(content):
        hit = _sensitive_hash_hit(variant)
        if hit:
            return hit
        for pattern, label in SENSITIVE_PATTERNS:
            if pattern.search(variant):
                return label
    return ""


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


def scan_public_text(entries):
    for name, path in entries.items():
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        content = path.read_text(encoding="utf-8-sig")
        hit = sensitive_text_hit(content)
        if hit:
            raise ValueError(f"Sensitive text in release member {name}: {hit}")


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
        frontend = ROOT / "workbench" / "static" / "dist"
        index = frontend / "index.html"
        if not index.is_file():
            parser.error("Frontend build missing workbench/static/dist/index.html. Run npm ci and npm run build.")
        assets = [path for path in sorted((frontend / "assets").glob("*"))
                  if re.fullmatch(r"[A-Za-z0-9_-]+\.(?:css|js)", path.name)]
        if not {".css", ".js"}.issubset(path.suffix for path in assets):
            parser.error("Frontend build missing CSS or JavaScript assets. Run npm run build.")
        for path in (index, *assets):
            add_file(app, path, path.relative_to(ROOT).as_posix(), ROOT)
    add_file(app, ROOT / "LICENSE", "licenses/LICENSE", ROOT)
    add_file(app, ROOT / "NOTICE", "licenses/NOTICE", ROOT)
    add_file(app, ROOT / "VERSION", "VERSION", ROOT)
    entries = {"app/" + name: path for name, path in app.items()}
    for name in ("LICENSE", "NOTICE"):
        add_file(entries, ROOT / name, name, ROOT)
    for name in (*BOOTSTRAP, *TEMPLATES, "RELEASE_README.md"):
        add_file(entries, ROOT / name, "README.md" if name == "RELEASE_README.md" else name, ROOT)
    add_file(entries, ROOT / "workbench/register_startup.ps1", "register_startup.ps1", ROOT)
    scan_public_text(entries)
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
