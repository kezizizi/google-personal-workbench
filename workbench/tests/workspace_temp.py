"""Temporary test directories with the worktree's inherited Windows ACL."""

import os
import shutil
import stat
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def temp_directory(prefix=".workbench-test-"):
    root = Path(__file__).resolve().parents[2]
    directory = root / (prefix + uuid.uuid4().hex)
    directory.mkdir()
    try:
        yield directory
    finally:
        store_db = sys.modules.get("store_db")
        if store_db is not None:
            store_db.close_all()  # 数据库文件还被进程内连接占着时，Windows 删不掉目录
        def retry_readonly(operation, path, exc_info):
            error = exc_info[1]
            if not isinstance(error, PermissionError):
                raise error
            os.chmod(path, stat.S_IWRITE)
            operation(path)
        shutil.rmtree(directory, onerror=retry_readonly)
