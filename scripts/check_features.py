"""Check that all non-deleted atomic features in enabled pages have data-feature markers in the build."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PAGES = ("BOARD", "CARD", "DISPATCH", "CAL", "INBOX", "SHELL", "SETTINGS")
FEATURE_RE = re.compile(r"^- \*\*([A-Z]+-\d+\.\d+)\b", re.MULTILINE)
ID_RE = re.compile(r"\b([A-Z]+-\d+\.\d+)\b")
BUNDLE_MARKER_RE = re.compile(r"""["'`]data-feature["'`]\s*:\s*["'`]([^"'`]+)["'`]""")
HTML_MARKER_RE = re.compile(r"""data-feature\s*=\s*["']([^"']+)["']""")


def parse_features(features_md: Path, enabled_pages: tuple[str, ...]) -> list[str]:
    """Return sorted-by-appearance atomic feature IDs for enabled pages from FEATURES.md."""
    text = features_md.read_text(encoding="utf-8")
    enabled = set(enabled_pages)
    seen: set[str] = set()
    ordered: list[str] = []
    for match in FEATURE_RE.finditer(text):
        fid = match.group(1)
        prefix = fid.split("-", 1)[0]
        if prefix in enabled and fid not in seen:
            seen.add(fid)
            ordered.append(fid)
    return ordered


def parse_deleted_features(pages_dir: Path) -> set[str]:
    """Return feature IDs marked as approved deletions ('删除') in docs/ux/pages/*.md."""
    deleted: set[str] = set()
    if not pages_dir.is_dir():
        return deleted
    for md_file in sorted(pages_dir.glob("*.md")):
        for raw_line in md_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            ids = ID_RE.findall(line)
            if not ids:
                continue
            if line.startswith("|"):
                cells = [cell.strip().strip("*` ") for cell in line.strip("|").split("|")]
                if any(cell == "删除" or cell.startswith("删除：") or cell.startswith("删除:") for cell in cells):
                    deleted.update(ids)
            elif re.search(r"(?:\*\*删除\*\*|[：:]\s*删除\b|·\s*删除\b)", line):
                deleted.update(ids)
    return deleted


def parse_headless_features(pages_dir: Path) -> set[str]:
    """Return feature IDs recorded as kept without any UI ('保留（无界面）') in docs/ux/pages/*.md.

    These are background features (for example the realtime sync notifications) that have no element to carry a
    data-feature marker; they are kept, not deleted, so the check only skips the marker requirement.
    """
    headless: set[str] = set()
    if not pages_dir.is_dir():
        return headless
    for md_file in sorted(pages_dir.glob("*.md")):
        for raw_line in md_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line.startswith("|"):
                continue
            cells = [cell.strip().strip("*` ") for cell in line.strip("|").split("|")]
            ids = ID_RE.findall(cells[0]) if cells else []  # only the row's own ID (first column)
            if ids and any(cell.startswith("保留（无界面") or cell.startswith("保留(无界面") for cell in cells[1:]):
                headless.update(ids[:1])
    return headless


def collect_dist_markers(dist_dir: Path) -> set[str]:
    """Collect all data-feature IDs present in built JS/HTML files under dist_dir."""
    if not dist_dir.is_dir():
        raise FileNotFoundError(f"Build directory not found: {dist_dir}")
    js_files = list(dist_dir.rglob("*.js"))
    if not js_files:
        raise FileNotFoundError(f"No built JS bundles found in: {dist_dir}")

    found: set[str] = set()
    for js_file in js_files:
        text = js_file.read_text(encoding="utf-8")
        for match in BUNDLE_MARKER_RE.finditer(text):
            found.update(match.group(1).split())
    for html_file in dist_dir.rglob("*.html"):
        text = html_file.read_text(encoding="utf-8")
        for match in HTML_MARKER_RE.finditer(text):
            found.update(match.group(1).split())
    return found


def check_features(
    features_md: Path = ROOT / "docs/ux/FEATURES.md",
    pages_dir: Path = ROOT / "docs/ux/pages",
    dist_dir: Path = ROOT / "workbench/static/dist",
    enabled_pages: tuple[str, ...] = DEFAULT_PAGES,
) -> tuple[list[str], list[str], set[str]]:
    """Return (missing_ids, required_ids, deleted_ids)."""
    required = parse_features(features_md, enabled_pages)
    deleted = parse_deleted_features(pages_dir)
    headless = parse_headless_features(pages_dir)
    active_required = [fid for fid in required if fid not in deleted and fid not in headless]
    present = collect_dist_markers(dist_dir)
    missing = [fid for fid in active_required if fid not in present]
    return missing, active_required, deleted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check data-feature contract markers against FEATURES.md.")
    parser.add_argument("--features", type=Path, default=ROOT / "docs/ux/FEATURES.md")
    parser.add_argument("--pages-dir", type=Path, default=ROOT / "docs/ux/pages")
    parser.add_argument("--dist", type=Path, default=ROOT / "workbench/static/dist")
    parser.add_argument("--pages", nargs="+", default=list(DEFAULT_PAGES))
    args = parser.parse_args(argv)

    try:
        missing, required, deleted = check_features(
            features_md=args.features,
            pages_dir=args.pages_dir,
            dist_dir=args.dist,
            enabled_pages=tuple(args.pages),
        )
    except FileNotFoundError as exc:
        print(f"FEATURE_CHECK_ERROR: {exc}", file=sys.stderr)
        return 2

    if missing:
        print(
            f"FEATURE_CHECK_FAILED: {len(missing)}/{len(required)} required features missing data-feature markers "
            f"(deleted={len(deleted)}):",
            file=sys.stderr,
        )
        for fid in missing:
            print(f"  - {fid}", file=sys.stderr)
        return 1

    print(
        f"FEATURE_CHECK_OK: {len(required)}/{len(required)} required features present "
        f"(pages={','.join(args.pages)}, deleted={len(deleted)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
