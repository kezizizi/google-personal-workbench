#!/usr/bin/env python3
"""Offline checks for GitHub Releases plus domestic mirror update fallback.

No network access: fetch() is replaced with a local mock so the source order,
fallback and staged-archive base URL can be verified deterministically.
"""
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import updater  # noqa: E402

PRIMARY = "https://primary.invalid/version.json"
MIRROR = "https://gh-proxy.com/https://primary.invalid/version.json"


def app_root(tmp: Path) -> Path:
    (tmp / "app").mkdir()
    (tmp / "app/VERSION").write_text("0.2.1\n", encoding="utf-8")
    return tmp


def check_defaults() -> None:
    assert len(updater.DEFAULT_SOURCES) >= 2, updater.DEFAULT_SOURCES
    first, second = updater.DEFAULT_SOURCES[:2]
    assert "github.com" in first and first.endswith("/releases/latest/download/version.json"), first
    assert "gh-proxy.com" in second and second.endswith("/releases/latest/download/version.json"), second


def check_override(tmp: Path) -> None:
    env_file = tmp / "data/.env"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text("WORKBENCH_UPDATE_URL=https://a.invalid/version.json, https://b.invalid/version.json\n",
                        encoding="utf-8")
    with patch.dict(os.environ, {"WORKBENCH_UPDATE_URL": ""}):
        assert updater.feed_urls(tmp) == ("https://a.invalid/version.json", "https://b.invalid/version.json")
    with patch.dict(os.environ, {"WORKBENCH_UPDATE_URL": "https://c.invalid/version.json"}):
        assert updater.feed_urls(tmp) == ("https://c.invalid/version.json",)


def check_fallback(tmp: Path) -> None:
    archive = b"mock update archive"
    digest = hashlib.sha256(archive).hexdigest()
    release = {"version": "0.3.0", "url": "workbench-app-0.3.0-source.zip", "sha256": digest}
    calls = []

    def fake_fetch(url, limit, allow_file=False):
        calls.append(url)
        if url == PRIMARY:
            raise OSError("primary offline")
        if url == MIRROR:
            return json.dumps(release).encode("utf-8")
        if url.endswith("workbench-app-0.3.0-source.zip"):
            return archive
        raise AssertionError(f"unexpected fetch: {url}")

    with patch.dict(os.environ, {"WORKBENCH_UPDATE_URL": f"{PRIMARY},{MIRROR}"}):
        with patch.object(updater, "fetch", side_effect=fake_fetch):
            result = updater.check(tmp, stage=True)
    assert result["available"] and result["staged"], result
    assert result["source"] == MIRROR, result
    assert calls[0] == PRIMARY and calls[1] == MIRROR, calls
    assert calls[2] == MIRROR.rsplit("/", 1)[0] + "/workbench-app-0.3.0-source.zip", calls
    pending = json.loads((tmp / "data/.update-pending").read_text(encoding="utf-8"))
    assert pending["version"] == "0.3.0" and pending["sha256"] == digest, pending

    with patch.dict(os.environ, {"WORKBENCH_UPDATE_URL": f"{PRIMARY},{MIRROR}"}):
        with patch.object(updater, "fetch", side_effect=OSError("all offline")):
            try:
                updater.check(tmp)
            except ValueError as exc:
                assert "No update source is reachable" in str(exc), exc
            else:
                raise AssertionError("unreachable sources must fail")


def main() -> int:
    check_defaults()
    with tempfile.TemporaryDirectory(prefix="wb-updater-sources-") as folder:
        tmp = app_root(Path(folder))
        check_override(tmp)
        check_fallback(tmp)
    print("UPDATER_SOURCES_OK", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
