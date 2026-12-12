"""Start a private server for acceptance scripts that need live HTTP."""

import json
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
        store_db = sys.modules.get("store_db")
        if store_db is not None:
            store_db.close_all()  # 测试进程里为播种打开过的数据库连接要先放掉，Windows 才删得了文件
        if data_dir.is_dir():
            if data_dir.resolve() != data_dir:
                raise RuntimeError(f"Unsafe test data directory: {data_dir}")
            shutil.rmtree(data_dir)


@contextmanager
def live_server(prepare=None):
    """`prepare(data_dir)` runs before the server starts (seed fixtures, never touches a running instance)."""
    with temp_directory() as scratch, isolated_test_port() as (port, data_dir):
        scratch = Path(scratch)
        if prepare is not None:
            prepare(data_dir)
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
        log = scratch / "server.log"
        with patch.dict(os.environ, env), log.open("wb") as output:
            server = subprocess.Popen(command, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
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


LEGACY_VERSIONS_SCRIPT = (
    "try { if (!localStorage.getItem('workbench.ui.pageVersions')) localStorage.setItem('workbench.ui.pageVersions', "
    "JSON.stringify({shell:'legacy',board:'legacy',card:'legacy',dispatch:'legacy',calendar:'legacy',inbox:'legacy',settings:'legacy'})); } catch (e) {}"
)


PAGE_IDS = ("shell", "board", "card", "dispatch", "calendar", "inbox", "settings")


def versions_script(default="legacy", guard=False, **overrides):
    """Init script pinning all seven switches explicitly (`default` for every page, `overrides` per page)."""
    unknown = set(overrides) - set(PAGE_IDS)
    assert not unknown, unknown
    value = json.dumps({page: overrides.get(page, default) for page in PAGE_IDS})
    body = f"localStorage.setItem('workbench.ui.pageVersions', '{value}');"
    if guard:
        body = f"if (!localStorage.getItem('workbench.ui.pageVersions')) {{ {body} }}"
    return f"try {{ {body} }} catch (e) {{}}"


def versions_context(browser, default="legacy", guard=True, **options):
    """Context with all seven switches written explicitly; page-level overrides go in `versions={...}`."""
    versions = options.pop("versions", {})
    context = browser.new_context(**options)
    context.add_init_script(versions_script(default, guard, **versions))
    return context


def legacy_context(browser, **options):
    """Browser context whose switches start as legacy (the shipped default is `next`).

    Seeds the key only when absent, so tests can still flip switches in the settings page.
    """
    return versions_context(browser, "legacy", True, **options)


def legacy_page(browser, **options):
    """A page in its own legacy context; closing the page closes the context. For a second page in the same legacy context use `page.context.new_page()`."""
    context = legacy_context(browser, **options)
    page = context.new_page()
    page.on("close", lambda _page: _close_quietly(context))
    return page


def _close_quietly(context):
    try:
        context.close()
    except Exception:
        pass
