"""Validation of assistant execution directories."""

import os
from pathlib import Path
from config import is_protected_subtree


def validate_workspace(workspace_dir):
    """Resolve an existing directory and reject direct and aliased protected paths."""
    path = Path(workspace_dir)
    if is_protected_subtree(Path(os.path.abspath(path))):
        raise ValueError("Workspace is inside the protected WeChat subtree")
    root = path.resolve(strict=True)
    if is_protected_subtree(root):
        raise ValueError("Workspace is inside the protected WeChat subtree")
    if not root.is_dir():
        raise NotADirectoryError(root)
    return root
