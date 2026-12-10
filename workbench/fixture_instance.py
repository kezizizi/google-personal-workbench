#!/usr/bin/env python3
"""Start, reset, or stop an isolated synthetic fixture instance (default port 19066).

Usage:
    py -3.15 workbench/fixture_instance.py
    py -3.15 workbench/fixture_instance.py --port 19066 --data-dir <empty_dir>
    py -3.15 workbench/fixture_instance.py --background
    py -3.15 workbench/fixture_instance.py --stop
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Optional

WORKBENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = WORKBENCH_DIR.parent
if str(WORKBENCH_DIR) not in sys.path:
    sys.path.insert(0, str(WORKBENCH_DIR))

from runtime_environment import test_data_root  # noqa: E402

DEFAULT_FIXTURE_PORT = 19066
RESERVED_PORTS = {18765, 19065}
MIN_TEST_PORT = 18766
FIXTURE_MARKER = ".fixture_instance.json"
PID_FILE = ".fixture_instance.pid"


def _real_data_dir() -> Path:
    return (Path.home() / ".personal-workbench").resolve()


def _has_reparse_point(path: Path) -> bool:
    probe = path
    while True:
        if probe.exists() or probe.is_symlink():
            info = probe.lstat()
            if probe.is_symlink() or (
                getattr(info, "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            ):
                return True
        if probe.parent == probe:
            return False
        probe = probe.parent


def validate_fixture_port(port: int) -> int:
    if not isinstance(port, int) or isinstance(port, bool):
        raise ValueError("端口必须是整数")
    if port in RESERVED_PORTS or port < MIN_TEST_PORT or port > 65535:
        raise ValueError(f"拒绝启动：端口 {port} 不可用于合成数据实例（生产端口 19065 受保护，可用范围 {MIN_TEST_PORT}-65535）")
    return port


def validate_fixture_data_dir(raw_path: Path | str) -> Path:
    candidate = Path(os.path.expandvars(os.path.expanduser(str(raw_path))))
    if _has_reparse_point(candidate):
        raise ValueError(f"拒绝启动：数据目录不能包含符号链接或重解析点：{candidate}")
    resolved = candidate.resolve()
    real_dir = _real_data_dir()
    if resolved == real_dir or real_dir in resolved.parents or resolved in real_dir.parents:
        raise ValueError(f"拒绝启动：数据目录不能指向真实数据目录 {real_dir}")
    test_root = test_data_root(REPO_ROOT).resolve()
    repo_resolved = REPO_ROOT.resolve()
    is_repo_temp = (
        resolved == test_root
        or test_root in resolved.parents
        or (resolved.parent == repo_resolved and resolved.name.startswith(".workbench-test"))
        or (any(p.parent == repo_resolved and p.name.startswith(".workbench-test") for p in resolved.parents))
    )
    if (resolved == repo_resolved or repo_resolved in resolved.parents) and not is_repo_temp:
        raise ValueError(f"拒绝启动：数据目录不能放在源码目录内：{resolved}")
    if resolved.exists():
        if not resolved.is_dir():
            raise ValueError(f"拒绝启动：数据路径不是目录：{resolved}")
        entries = list(resolved.iterdir())
        if entries and not (resolved / FIXTURE_MARKER).is_file():
            raise ValueError(
                f"拒绝启动：目标目录非空且不是合成数据实例目录（缺少 {FIXTURE_MARKER}）：{resolved}"
            )
    return resolved


def default_fixture_dir(port: int) -> Path:
    return (test_data_root(REPO_ROOT) / f"fixture-{port}").resolve()


def _pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return f'"{pid}"' in proc.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def stop_fixture_instance(data_dir: Path) -> bool:
    pid_path = data_dir / PID_FILE
    if not pid_path.is_file():
        return False
    try:
        info = json.loads(pid_path.read_text(encoding="utf-8"))
        pid = int(info.get("pid", 0))
    except (OSError, ValueError, TypeError):
        pid_path.unlink(missing_ok=True)
        return False
    if not _pid_running(pid):
        pid_path.unlink(missing_ok=True)
        return False
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + 5
    while _pid_running(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    pid_path.unlink(missing_ok=True)
    return True


def prepare_fixture_dir(data_dir: Path, *, today: Optional[dt.date] = None) -> Path:
    resolved = validate_fixture_data_dir(data_dir)
    stop_fixture_instance(resolved)
    store_db = sys.modules.get("store_db")
    if store_db is not None:
        store_db.close_all()
    if resolved.exists():
        for child in list(resolved.iterdir()):
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    else:
        resolved.mkdir(parents=True, exist_ok=True)

    # Ensure config/store point at this fixture dir if imported in-process.
    os.environ["WORKBENCH_MODE"] = "test"
    os.environ["WORKBENCH_FIXTURE_MODE"] = "1"
    os.environ["WORKBENCH_FIXTURE_DATA_DIR"] = str(resolved)

    import fixture_data

    fixture_data.seed_fixture_data(resolved, today=today)
    return resolved


def _server_env(port: int, data_dir: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("WORKBENCH_")}
    no_proxy = ",".join(filter(None, [env.get("no_proxy") or env.get("NO_PROXY"), "127.0.0.1", "localhost"]))
    env.update({
        "WORKBENCH_MODE": "test",
        "WORKBENCH_FIXTURE_MODE": "1",
        "WORKBENCH_FIXTURE_DATA_DIR": str(data_dir),
        "WORKBENCH_PORT": str(port),
        "WORKBENCH_TEST_FAKE_ASSISTANT": "1",
        "WORKBENCH_ASSISTANT_CONFIG_ROOT": str(data_dir / "assistant_configs"),
        "PYTHONUTF8": "1",
        "NO_PROXY": no_proxy,
    })
    if os.name != "nt":
        env["no_proxy"] = no_proxy
    return env


def _wait_for_health(port: int, proc: subprocess.Popen[bytes], log_path: Path, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/api/health"
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
            raise RuntimeError(f"合成数据实例启动失败（退出码 {proc.returncode}）：\n{log_text}")
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("ok"):
                    return
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(0.1)
    raise RuntimeError(f"合成数据实例在 {timeout} 秒内未就绪：{url}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="启动、重置或关闭个人工作台合成数据实例（默认端口 19066）")
    parser.add_argument("--port", type=int, default=int(os.environ.get("WORKBENCH_PORT") or DEFAULT_FIXTURE_PORT),
                        help="监听端口（默认 19066）")
    parser.add_argument("--data-dir", type=str, default="",
                        help="数据目录（必须为空目录或已有合成实例目录，禁止指向 ~/.personal-workbench）")
    parser.add_argument("--today", type=str, default="",
                        help="指定合成数据的基准日期（YYYY-MM-DD，默认当天）")
    parser.add_argument("--reset", action="store_true",
                        help="重置合成数据后启动（默认每次启动都会重建合成数据）")
    parser.add_argument("--seed-only", action="store_true",
                        help="仅生成/重置合成数据，不启动 HTTP 服务")
    parser.add_argument("--background", action="store_true",
                        help="在后台启动并等待就绪后退出")
    parser.add_argument("--stop", action="store_true",
                        help="停止指定数据目录对应的后台合成数据实例")
    args = parser.parse_args(argv)

    try:
        port = validate_fixture_port(args.port)
        raw_dir = Path(args.data_dir) if args.data_dir.strip() else default_fixture_dir(port)
        data_dir = validate_fixture_data_dir(raw_dir)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.stop:
        stopped = stop_fixture_instance(data_dir)
        print(f"已停止合成数据实例：{data_dir}" if stopped else f"未发现运行中的合成数据实例：{data_dir}")
        return 0

    env = _server_env(port, data_dir)
    for key, value in env.items():
        os.environ[key] = value
    anchor = dt.date.fromisoformat(args.today) if args.today.strip() else None
    prepare_fixture_dir(data_dir, today=anchor)
    if args.seed_only:
        print(f"合成数据已重置：{data_dir}")
        return 0

    cmd = [sys.executable, str(WORKBENCH_DIR / "server.py")]
    if args.background:
        log_path = data_dir / "01_state" / "fixture_server.log"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        with log_path.open("wb") as log_file:
            proc = subprocess.Popen(cmd, cwd=REPO_ROOT, env=env, stdout=log_file,
                                    stderr=subprocess.STDOUT, creationflags=creationflags)
        (data_dir / PID_FILE).write_text(json.dumps({"pid": proc.pid, "port": port}), encoding="utf-8")
        try:
            _wait_for_health(port, proc, log_path)
        except Exception:
            stop_fixture_instance(data_dir)
            raise
        print(f"合成数据实例已后台启动：http://127.0.0.1:{port}/ (PID={proc.pid}, 数据目录={data_dir})")
        return 0

    print(f"正在启动合成数据实例：http://127.0.0.1:{port}/ (数据目录={data_dir})", flush=True)
    for key, value in env.items():
        os.environ[key] = value
    sys.argv = [str(WORKBENCH_DIR / "server.py")]
    (data_dir / PID_FILE).write_text(json.dumps({"pid": os.getpid(), "port": port}), encoding="utf-8")
    try:
        import server

        server.main()
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        (data_dir / PID_FILE).unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
