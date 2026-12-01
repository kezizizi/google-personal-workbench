"""Stage verified releases. Only the launcher applies an update while the app is stopped."""
import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent
RELEASE_REPO = "https://github.com/kezizizi/google-personal-workbench"
MAX_ARCHIVE = 300 * 1024 * 1024
WINDOWS_DEVICES = {"nul", "con", "prn", "aux", "conin$", "conout$",
                   *(f"com{i}" for i in "0123456789¹²³"), *(f"lpt{i}" for i in "0123456789¹²³")}


class HttpsRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise ValueError("Update redirects must use HTTPS.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def atomic_text(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        file.write(value.encode("utf-8"))
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


@contextlib.contextmanager
def installation_lock(root):
    path = root / "data/.launcher.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as file:
        if os.name == "nt":
            import msvcrt
            file.seek(0)
            try:
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("Workbench is already running from this installation.") from exc
        else:
            import fcntl
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError("Workbench is already running from this installation.") from exc
        yield


def update_channel(root):
    return "compiled" if (root / "app/workbench.exe").is_file() else "source"


def feed_urls(root):
    """Use explicit URLs or the installation's GitHub feed and optional mirror."""
    settings = {}
    env_file = root / "data/.env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip() in {"WORKBENCH_UPDATE_URL", "WORKBENCH_UPDATE_MIRROR"}:
                settings.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    configured = os.environ.get("WORKBENCH_UPDATE_URL", "").strip() or settings.get("WORKBENCH_UPDATE_URL", "")
    sources = [part.strip() for part in configured.split(",") if part.strip()]
    if sources:
        return tuple(dict.fromkeys(sources))
    primary = f"{RELEASE_REPO}/releases/latest/download/version-{update_channel(root)}.json"
    mirror = os.environ.get("WORKBENCH_UPDATE_MIRROR", "").strip() or settings.get("WORKBENCH_UPDATE_MIRROR")
    return (primary, f"https://gh-proxy.com/{primary}") if mirror == "1" else (primary,)


def version_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,6}\.\d{1,6}\.\d{1,6}", value):
        raise ValueError("Version must be MAJOR.MINOR.PATCH.")
    return tuple(map(int, value.split(".")))


def resolve_asset(manifest, name):
    """Resolve a manifest asset without collapsing mirrored https:// prefixes."""
    if urllib.parse.urlsplit(name).scheme in {"http", "https", "file"}:
        return name
    return manifest.rsplit("/", 1)[0] + "/" + (name[2:] if name.startswith("./") else name)


def fetch(url, limit, allow_file=False):
    schemes = {"https", "file"} if allow_file else {"https"}
    if urllib.parse.urlsplit(url).scheme not in schemes:
        raise ValueError("Update URLs must use HTTPS.")
    with urllib.request.build_opener(HttpsRedirect()).open(url, timeout=20) as response:
        if urllib.parse.urlsplit(response.geturl()).scheme not in schemes:
            raise ValueError("Unexpected update redirect.")
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Update download exceeds size limit.")
    return data


def check(root, manifest=None, stage=False, daily=False, allow_file=False):
    current = (root / "app/VERSION").read_text(encoding="utf-8").strip()
    marker = root / "data/.update-notified"
    today = dt.date.today().isoformat()
    if daily and marker.exists() and marker.read_text(encoding="utf-8") == today:
        return {"current": current, "available": False}
    channel = update_channel(root)
    sources = (manifest,) if manifest else feed_urls(root)
    release, source, failures = None, "", []
    mismatched_source = None
    for candidate in sources:
        try:
            payload = json.loads(fetch(candidate, 65536, allow_file))
            if not isinstance(payload, dict):
                raise ValueError("Update manifest must be a JSON object.")
            if payload.get("channel") != channel:
                mismatched_source = candidate
                continue
            release = payload
            source = candidate
            break
        except (OSError, ValueError, KeyError, TypeError) as exc:
            failures.append(f"{candidate} ({exc})")
    if release is None:
        if mismatched_source is not None:
            return {"current": current, "available": False, "staged": False, "source": mismatched_source}
        raise ValueError("No update source is reachable: " + "; ".join(failures))
    latest = release["version"]
    available = version_key(latest) > version_key(current)
    result = {"current": current, "latest": latest, "available": available, "staged": False,
              "source": source}
    if available and stage:
        digest = release["sha256"]
        if not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            raise ValueError("Invalid SHA-256 in update manifest.")
        archive = fetch(resolve_asset(source, release["url"]), MAX_ARCHIVE, allow_file)
        if hashlib.sha256(archive).hexdigest() != digest.lower():
            raise ValueError("Update SHA-256 verification failed.")
        # The metadata and archive are published together by one atomic rename.
        import base64
        atomic_text(root / "data/.update-pending", json.dumps({
            "version": latest, "sha256": digest.lower(), "zip": base64.b64encode(archive).decode("ascii")
        }))
        result["staged"] = True
    if daily and available:
        atomic_text(marker, today)
    return result


def recover(root):
    previous = root / ".app-previous"
    if previous.exists():
        app = root / "app"
        if app.exists():
            failed = root / f".app-failed-{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
            app.rename(failed)
        previous.rename(app)


def confirm(root):
    previous = root / ".app-previous"
    if previous.exists():
        shutil.rmtree(previous)


def install_pending(root):
    import base64
    import io
    pending = root / "data/.update-pending"
    if not pending.exists():
        return
    app = root / "app"
    record = json.loads(pending.read_text(encoding="utf-8"))
    pending.unlink()
    archive = base64.b64decode(record["zip"], validate=True)
    if hashlib.sha256(archive).hexdigest() != record["sha256"]:
        raise ValueError("Staged update checksum mismatch.")
    if version_key(record["version"]) <= version_key((app / "VERSION").read_text().strip()):
        raise ValueError("Staged version is no longer newer than the installed version.")
    with tempfile.TemporaryDirectory(prefix=".update-", dir=root) as folder:
        candidate = Path(folder) / "app"
        candidate.mkdir()
        with zipfile.ZipFile(io.BytesIO(archive)) as zip_file:
            names = set()
            if sum(item.file_size for item in zip_file.infolist()) > MAX_ARCHIVE * 3:
                raise ValueError("Extracted update exceeds size limit.")
            for entry in zip_file.infolist():
                path = PurePosixPath(entry.filename)
                unsafe = any(part in {".", ".."} or part.endswith((".", " "))
                             or part.lower().split(".")[0] in WINDOWS_DEVICES for part in path.parts)
                if (path.is_absolute() or unsafe or "\\" in entry.filename or ":" in entry.filename
                        or stat.S_ISLNK(entry.external_attr >> 16) or path.as_posix().lower() in names):
                    raise ValueError("Unsafe update ZIP entry.")
                names.add(path.as_posix().lower())
                zip_file.extract(entry, candidate)
        if (candidate / "VERSION").read_text().strip() != record["version"]:
            raise ValueError("Update archive version mismatch.")
        executable = (candidate / "workbench.exe").is_file()
        if executable != (app / "workbench.exe").is_file():
            raise ValueError("Update package uses a different distribution type.")
        if not executable and not (candidate / "workbench/server.py").is_file():
            raise ValueError("Update archive has no application entry point.")
        backup = root / "backups" / f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
        shutil.copytree(app, backup / "app")
        shutil.copytree(root / "data", backup / "data", ignore=shutil.ignore_patterns(".launcher.lock", ".update-pending"))
        app.rename(root / ".app-previous")
        candidate.rename(app)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest")
    parser.add_argument("--stage", action="store_true")
    args = parser.parse_args()
    print(json.dumps(check(ROOT, args.manifest, args.stage), ensure_ascii=False))
