"""Check that every backtick-quoted repo path in docs/CODEMAP.md exists."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODEMAP = ROOT / "docs" / "CODEMAP.md"
SPAN_RE = re.compile(r"`([^`\n]+)`")
PATH_RE = re.compile(r"^[\w.\-*/]+$")
FILE_EXTENSIONS = (".md", ".py", ".ts", ".tsx", ".css", ".mjs", ".json", ".snapshot", ".cjs")
GLOB_CHARS = "*?["


def candidate_paths(text: str) -> list[str]:
    """Return the backtick spans that look like repo paths, in order, de-duplicated."""
    seen: set[str] = set()
    result: list[str] = []
    for match in SPAN_RE.finditer(text):
        span = match.group(1).strip()
        if span.startswith("/") or not PATH_RE.match(span) or span in seen:
            continue
        if "/" in span or span.endswith(FILE_EXTENSIONS):
            seen.add(span)
            result.append(span)
    return result


def path_exists(root: Path, span: str) -> bool:
    if any(ch in span for ch in GLOB_CHARS):
        return any(root.glob(span))
    return (root / span).exists()


def find_missing(text: str, root: Path = ROOT) -> list[str]:
    return [span for span in candidate_paths(text) if not path_exists(root, span)]


def check_codemap(codemap: Path = CODEMAP, root: Path = ROOT) -> tuple[list[str], int]:
    text = codemap.read_text(encoding="utf-8")
    paths = candidate_paths(text)
    return [span for span in paths if not path_exists(root, span)], len(paths)


def main() -> int:
    missing, total = check_codemap()
    if missing:
        print(f"CODEMAP 有 {len(missing)} 条路径不存在：", file=sys.stderr)
        for span in missing:
            print(f"  {span}", file=sys.stderr)
        return 1
    print(f"CODEMAP 检查通过：{total} 条路径均存在")
    return 0


if __name__ == "__main__":
    sys.exit(main())
