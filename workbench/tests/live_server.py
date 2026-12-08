"""Start a private server for acceptance scripts that need live HTTP."""

import os
import random
import shutil
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from workspace_temp import temp_directory

ROOT = Path(__file__).resolve().parents[2]
with patch.object(sys, "path", [str(ROOT / "workbench"), *sys.path]):
    from runtime_environment import test_data_root


@contextmanager
def isolated_test_port():
    test_root = test_data_root(ROOT)
    if test_root.resolve() != test_root:
        raise RuntimeError(f"Unsafe test data root: {test_root}")
    for port in random.sample(range(20000, 49000), 30):
        data_dir = test_root / str(port)
        if data_dir.exists():
            continue
        with socket.socket() as candidate:
            if sys.platform == "win32":
                candidate.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                candidate.bind(("127.0.0.1", port))
            except OSError:
                continue
            try:
                data_dir.mkdir(parents=True)
            except FileExistsError:
                continue
            else:
                break
    else:
        raise RuntimeError("Could not reserve a non-production test port")
    try:
        yield port, data_dir
    finally:
        if data_dir.is_dir():
            if data_dir.resolve() != data_dir:
                raise RuntimeError(f"Unsafe test data directory: {data_dir}")
            shutil.rmtree(data_dir)


@contextmanager
def live_server(*, legacy_frontend=False):
    with temp_directory() as scratch, isolated_test_port() as (port, data_dir):
        scratch = Path(scratch)
        python = os.environ.get("WORKBENCH_SERVER_PYTHON") or sys.executable
        command = [python, str(ROOT / "workbench/server.py")]
        env = {
            "WORKBENCH_MODE": "test",
            "WORKBENCH_PORT": str(port),
            "WORKBENCH_DATA_DIR": str(scratch / "unused-production-data"),
            "NO_PROXY": ",".join(filter(None, [os.environ.get("no_proxy") or os.environ.get("NO_PROXY"),
                                                "127.0.0.1", "localhost"])),
            "PYTHONUTF8": "1",
        }
        if os.name != "nt":
            env["no_proxy"] = env["NO_PROXY"]
        if legacy_frontend:
            static = scratch / "static"
            shutil.copytree(ROOT / "workbench/static", static, ignore=shutil.ignore_patterns("dist"))
            command = [python, "-c",
                       "import sys; from pathlib import Path; sys.path.insert(0, 'workbench'); "
                       "import server; server.STATIC_DIR = Path(sys.argv[1]); server.main()", str(static)]
        log = scratch / "server.log"
        with patch.dict(os.environ, env), log.open("wb") as output:
            server = subprocess.Popen(command, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT)
            try:
                ready = f"running at http://127.0.0.1:{port}/".encode("ascii")
                deadline = time.monotonic() + 30
                while ready not in log.read_bytes():
                    if server.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError(log.read_text(encoding="utf-8", errors="replace"))
                    time.sleep(0.05)
                yield port, data_dir, scratch
            finally:
                server.terminate()
                server.wait(timeout=10)
