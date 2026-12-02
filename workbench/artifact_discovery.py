"""Metadata snapshots of files in an authorized workspace."""

import os
import stat
from pathlib import Path


_IGNORED = {".git", "node_modules", "__pycache__", ".venv", ".agents"}
_PROTECTED = ("02_inbox", "wechat", "zhaoqing")


def _is_protected(path):
    parts = tuple(part.casefold() for part in path.parts)
    return any(parts[index:index + len(_PROTECTED)] == _PROTECTED for index in range(len(parts)))


def validate_workspace(workspace_dir):
    """Resolve an existing directory and reject direct and aliased protected paths."""
    path = Path(workspace_dir)
    if _is_protected(Path(os.path.abspath(path))):
        raise ValueError("Workspace is inside the protected WeChat subtree")
    root = path.resolve(strict=True)
    if _is_protected(root):
        raise ValueError("Workspace is inside the protected WeChat subtree")
    if not root.is_dir():
        raise NotADirectoryError(root)
    return root


def take_workspace_snapshot(workspace_dir):
    """Map relative POSIX paths to size, modified time and change time."""
    root = validate_workspace(workspace_dir)
    snapshot = {}
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            if directory.resolve(strict=True) != directory:
                continue
            children = list(directory.iterdir())
        except (OSError, RuntimeError):
            if directory == root:
                raise
            continue
        for path in children:
            if path.name.casefold() in _IGNORED or _is_protected(path):
                continue
            try:
                resolved = path.resolve(strict=True)
                if not resolved.is_relative_to(root) or resolved != path:
                    continue
                info = path.lstat()
                if getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                elif stat.S_ISREG(info.st_mode):
                    snapshot[path.relative_to(root).as_posix()] = (
                        info.st_size, info.st_mtime_ns, info.st_ctime_ns
                    )
            except (OSError, RuntimeError):
                continue
    return snapshot


def diff_workspace_artifacts(workspace_dir, before_snapshot):
    """Return created and modified artifacts, sorted by relative path."""
    after = take_workspace_snapshot(workspace_dir)
    return [
        {"path": path, "change": "modified" if path in before_snapshot else "created",
         "size": info[0], "mtime_ns": info[1]}
        for path, info in sorted(after.items())
        if info != before_snapshot.get(path)
    ]
