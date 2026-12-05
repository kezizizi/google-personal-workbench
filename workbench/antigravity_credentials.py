"""The single native credential slot the Antigravity CLI signs in through.

``agy`` keeps exactly one login, and it is not a profile directory: on Windows
the token is a generic credential in the Credential Manager named
``gemini:antigravity``, and the CLI also accepts a file at
``~/.gemini/antigravity-cli/antigravity-oauth-token``. Holding several accounts
therefore means snapshotting that one slot and swapping what is installed in it,
which is what this module reads, digests and writes.

Only Windows is supported for writing. macOS keeps the token in the Keychain and
Linux in the Secret Service; both stay explicitly unsupported instead of being
guessed at, because guessing the store is how a switch silently clobbers the
login the user is actually using.

Every write is a compare-and-swap on the digest taken when the account was read,
so a login that changed underneath (a fresh ``agy`` sign-in, another tool) makes
the switch fail loudly rather than overwrite it.
"""

import ctypes
import hashlib
import json
import os
from ctypes import wintypes
from pathlib import Path

# What agy names its Windows credential, and the attribute shape it writes.
WINDOWS_TARGET = "gemini:antigravity"
WINDOWS_USER = "antigravity"
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168
# Windows refuses a generic credential blob larger than this.
MAX_CREDENTIAL_BYTES = 2560

TOKEN_FILENAME = "antigravity-oauth-token"


class AntigravityCredentialError(RuntimeError):
    """The native slot could not be read or written safely."""


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)), ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]


def supported():
    return os.name == "nt"


def unsupported_reason():
    return "Antigravity 换账号目前只支持 Windows（macOS 走 Keychain、Linux 走 Secret Service，尚未接入）"


def token_path(env=None):
    home = (env or os.environ).get("USERPROFILE") or Path.home()
    return Path(home) / ".gemini" / "antigravity-cli" / TOKEN_FILENAME


def digest(contents):
    return hashlib.sha256(contents.encode("utf-8")).hexdigest()


def identity(contents):
    """The signed-in email agy records beside the token, never decoded from it."""
    try:
        document = json.loads(contents)
    except ValueError:
        return None
    email = document.get("id_token_email")
    return email.strip() if isinstance(email, str) and email.strip() else None


def readable(contents):
    """A slot we could not hand back to agy is worse than none, so validate first."""
    try:
        document = json.loads(contents)
    except ValueError:
        return False
    return isinstance(document, dict) and isinstance(document.get("token"), dict)


class _WindowsStore:
    name = "windows-credential"

    def __init__(self):
        if not supported():
            raise AntigravityCredentialError(unsupported_reason())
        self.advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self.advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                          ctypes.POINTER(ctypes.POINTER(_CREDENTIALW))]
        self.advapi.CredReadW.restype = wintypes.BOOL
        self.advapi.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
        self.advapi.CredWriteW.restype = wintypes.BOOL
        self.advapi.CredFree.argtypes = [ctypes.c_void_p]

    def read(self):
        pointer = ctypes.POINTER(_CREDENTIALW)()
        ok = self.advapi.CredReadW(WINDOWS_TARGET, _CRED_TYPE_GENERIC, 0, ctypes.byref(pointer))
        if not ok:
            code = ctypes.get_last_error()
            if code == _ERROR_NOT_FOUND:
                return None
            raise AntigravityCredentialError(f"无法读取 Antigravity 凭据（win32 {code}）")
        try:
            credential = pointer.contents
            size = credential.CredentialBlobSize
            if size > MAX_CREDENTIAL_BYTES:
                raise AntigravityCredentialError("Antigravity 凭据超出 Windows 凭据大小上限")
            return ctypes.string_at(credential.CredentialBlob, size).decode("utf-8")
        finally:
            self.advapi.CredFree(pointer)

    def write(self, contents):
        blob = contents.encode("utf-8")
        if len(blob) > MAX_CREDENTIAL_BYTES:
            # Refuse rather than truncate: a shortened token is a broken login.
            raise AntigravityCredentialError("Antigravity 凭据超出 Windows 凭据大小上限，未写入")
        buffer = ctypes.create_string_buffer(blob, len(blob))
        credential = _CREDENTIALW(
            Flags=0, Type=_CRED_TYPE_GENERIC,
            TargetName=WINDOWS_TARGET, Comment=None,
            CredentialBlobSize=len(blob),
            CredentialBlob=ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)),
            Persist=_CRED_PERSIST_LOCAL_MACHINE,
            AttributeCount=0, Attributes=None, TargetAlias=None, UserName=WINDOWS_USER,
        )
        if not self.advapi.CredWriteW(ctypes.byref(credential), 0):
            raise AntigravityCredentialError(
                f"无法写入 Antigravity 凭据（win32 {ctypes.get_last_error()}）")
        return digest(contents)


class _FileStore:
    name = "file"

    def __init__(self, env=None):
        self.path = token_path(env)

    def read(self):
        path = self.path
        if path.is_symlink():
            raise AntigravityCredentialError("Antigravity 凭据文件是符号链接，拒绝读写")
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise AntigravityCredentialError(f"无法读取 Antigravity 凭据文件（{type(exc).__name__}）") from exc

    def write(self, contents):
        path = self.path
        if path.is_symlink():
            raise AntigravityCredentialError("Antigravity 凭据文件是符号链接，拒绝写入")
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{TOKEN_FILENAME}.{os.getpid()}.tmp")
        try:
            with open(temporary, "w", encoding="utf-8", newline="") as handle:
                handle.write(contents)
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink(missing_ok=True)
        return digest(contents)


def stores(env=None):
    """Both plausible slots, present-or-not, without deciding which one counts."""
    found = []
    if supported():
        windows = _WindowsStore()
        if windows.read() is not None:
            found.append(windows)
    else:
        windows = None
    file_store = _FileStore(env)
    if file_store.read() is not None:
        found.append(file_store)
    return found


def read(env=None):
    """The slot agy is using, or None when it is not signed in.

    Two populated stores are refused rather than picked between: which one the
    CLI reads is exactly the thing we cannot verify, and writing the wrong one
    would leave the user signed in as somebody else.
    """
    if not supported():
        raise AntigravityCredentialError(unsupported_reason())
    found = stores(env)
    if not found:
        return None
    if len(found) > 1:
        raise AntigravityCredentialError(
            "检测到 Windows 凭据和令牌文件同时存在，无法确认 agy 使用哪一个，请先清理其一")
    contents = found[0].read()
    if contents is None or not readable(contents):
        raise AntigravityCredentialError("Antigravity 凭据无法解析，请先用 agy 重新登录")
    return {"contents": contents, "digest": digest(contents), "source": found[0].name,
            "identity": identity(contents)}


def write(contents, expected_digest, env=None):
    """Install a snapshot, but only if the slot still holds what we read.

    A mismatch means something signed in or out since the reading, so the saved
    account was chosen against a state that no longer exists.
    """
    if not supported():
        raise AntigravityCredentialError(unsupported_reason())
    if not readable(contents):
        raise AntigravityCredentialError("保存的 Antigravity 凭据已损坏，拒绝写入")
    found = stores(env)
    if len(found) > 1:
        raise AntigravityCredentialError(
            "检测到 Windows 凭据和令牌文件同时存在，无法确认 agy 使用哪一个，请先清理其一")
    current = found[0].read() if found else None
    # An empty slot hashes to "" everywhere it is compared, so a caller that read
    # "not signed in" can still cut in a saved login.
    current_digest = digest(current) if current is not None else ""
    if current_digest != expected_digest:
        raise AntigravityCredentialError("Antigravity 凭据在切换过程中被改动，请重新读取后再试")
    store = found[0] if found else (_WindowsStore() if supported() else _FileStore(env))
    return store.write(contents)
