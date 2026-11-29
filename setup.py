"""Initialize and launch a Windows installation from its own directory."""
import argparse
import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

import updater

ROOT = Path(__file__).resolve().parent
RESERVED_PORT = 18765


def initialize(root, requested=0):
    if sys.version_info < (3, 10):
        raise RuntimeError("Python 3.10 or later is required.")
    if not (root / "app").is_dir():
        raise RuntimeError("Extract the release ZIP before running setup.")
    data = root / "data"
    for name in ("config", "inbox/wechat", "briefs", "01_state", "logs"):
        (data / name).mkdir(parents=True, exist_ok=True)
    env_file = data / ".env"
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    configured = next((line.partition("=")[2] for line in lines if line.startswith("WORKBENCH_PORT=")), "0")
    with socket.socket() as probe:
        if os.name == "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            candidate = requested or int(configured)
            if candidate == RESERVED_PORT:
                candidate = 0
            probe.bind(("127.0.0.1", candidate))
        except (OSError, ValueError, OverflowError):
            probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    lines = [line for line in lines if not line.startswith("WORKBENCH_PORT=")]
    updater.atomic_text(env_file, "\n".join(lines + [f"WORKBENCH_PORT={port}"]) + "\n")
    print(f"Python {sys.version.split()[0]} | port {port} | data {data}", flush=True)
    return port


def launch(root, args):
    updater.recover(root)
    port = initialize(root, args.port)
    try:
        updater.install_pending(root)
    except Exception as exc:
        print(f"Update rejected: {exc}", file=sys.stderr)
        updater.recover(root)
    app = root / "app"
    exe = app / "workbench.exe"
    command = [str(exe)] if exe.exists() else [sys.executable, str(app / "workbench/server.py")]
    env = dict(os.environ, WORKBENCH_PORT=str(port), WORKBENCH_MODE="production")
    url = f"http://127.0.0.1:{port}"
    with (root / "data/logs/launcher.log").open("ab") as log:
        for attempt in range(5):
            try:
                process = subprocess.Popen(command, cwd=app, env=env, stdout=log, stderr=log)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.4 * (attempt + 1))
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Workbench crashed during startup.")
                try:
                    # This URL is built only from a bound loopback port.
                    with urllib.request.urlopen(url + "/api/health", timeout=0.3) as response:  # nosec B310
                        ready = response.status == 200 and json.load(response).get("port") == port
                    if ready:
                        break
                except OSError:
                    time.sleep(0.15)
            else:
                raise RuntimeError("Workbench did not become ready.")
            updater.confirm(root)
            if not args.no_browser:
                webbrowser.open(url)
            if process.wait():
                raise RuntimeError("Workbench exited unexpectedly.")
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait()


def safe_mode(root):
    message = ("工作台启动失败。用户数据保存在 data 目录，可在 backups 中找到更新前备份。"
               "\n可查看 data/logs/launcher.log，或重新解压发行包并保留原 data 目录。")
    if os.name == "nt":
        choice = ctypes.windll.user32.MessageBoxW(None, message + "\n打开安装目录？", "工作台安全模式", 0x14)
        if choice == 6:
            os.startfile(root)
    print(message, file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--initialize-only", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        with updater.installation_lock(ROOT):
            if args.initialize_only:
                initialize(ROOT, args.port)
            else:
                try:
                    launch(ROOT, args)
                except Exception:
                    updater.recover(ROOT)
                    if args.no_browser:
                        raise
                    safe_mode(ROOT)
                    return 1
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
