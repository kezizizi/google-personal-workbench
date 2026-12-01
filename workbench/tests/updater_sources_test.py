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


def check_defaults(tmp: Path) -> None:
    base = "https://github.com/kezizizi/google-personal-workbench/releases/latest/download/"
    executable = tmp / "app/workbench.exe"
    with patch.dict(os.environ, {"WORKBENCH_UPDATE_URL": "", "WORKBENCH_UPDATE_MIRROR": "0"}):
        assert updater.feed_urls(tmp) == (base + "version-source.json",)
        executable.touch()
        compiled = base + "version-compiled.json"
        assert updater.feed_urls(tmp) == (compiled,)
        with patch.dict(os.environ, {"WORKBENCH_UPDATE_MIRROR": "1"}):
            assert updater.feed_urls(tmp) == (compiled, "https://gh-proxy.com/" + compiled)
        executable.unlink()


def check_override(tmp: Path) -> None:
    env_file = tmp / "data/.env"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text("WORKBENCH_UPDATE_URL=https://a.invalid/version.json, https://b.invalid/version.json\n",
                        encoding="utf-8")
    with patch.dict(os.environ, {"WORKBENCH_UPDATE_URL": ""}):
        assert updater.feed_urls(tmp) == ("https://a.invalid/version.json", "https://b.invalid/version.json")
    with patch.dict(os.environ, {"WORKBENCH_UPDATE_URL": "https://c.invalid/version.json"}):
        assert updater.feed_urls(tmp) == ("https://c.invalid/version.json",)
    env_file.write_text("WORKBENCH_UPDATE_MIRROR=1\n", encoding="utf-8")
    with patch.dict(os.environ, {"WORKBENCH_UPDATE_URL": "", "WORKBENCH_UPDATE_MIRROR": ""}):
        primary, mirror = updater.feed_urls(tmp)
        assert mirror == "https://gh-proxy.com/" + primary
    with patch.dict(os.environ, {"WORKBENCH_UPDATE_URL": "", "WORKBENCH_UPDATE_MIRROR": "0"}):
        assert updater.feed_urls(tmp) == (primary,)


def check_mismatched_channel(tmp: Path) -> None:
    for release in ({"channel": "compiled"}, {}):
        with patch.object(updater, "fetch", return_value=json.dumps(release).encode()) as fetch:
            result = updater.check(tmp, manifest=PRIMARY, stage=True, daily=True)
        assert result["available"] is False and result["staged"] is False, result
        fetch.assert_called_once()
        assert not (tmp / "data/.update-pending").exists()
        assert not (tmp / "data/.update-notified").exists()


def check_fallback(tmp: Path) -> None:
    archive = b"mock update archive"
    digest = hashlib.sha256(archive).hexdigest()
    release = {"version": "0.3.0", "channel": "source",
               "url": "workbench-app-0.3.0-source.zip", "sha256": digest}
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
    with tempfile.TemporaryDirectory(prefix="wb-updater-sources-") as folder:
        tmp = app_root(Path(folder))
        check_defaults(tmp)
        check_override(tmp)
        check_mismatched_channel(tmp)
        check_fallback(tmp)
    print("UPDATER_SOURCES_OK", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
