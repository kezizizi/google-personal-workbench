"""Process identity and termination for managed assistant sessions."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time


def terminate_windows_tree(pid):
    """Terminate a process and its descendants by Windows PID."""
    subprocess.run(
        ["taskkill", "/T", "/F", "/PID", str(pid)], check=True,
        capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=10,
    )


def process_identity(pid):
    """Return a creation stamp when the platform exposes one."""
    if pid is None:
        return None
    if os.name == "nt":
        kernel = _process_api()
        process = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if process:
            try:
                return _windows_creation_stamp(kernel, process)
            finally:
                kernel.CloseHandle(process)
    elif sys.platform.startswith("linux"):
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as stat_file:
                return stat_file.read().rsplit(")", 1)[1].split()[19]
        except (OSError, IndexError):
            pass
    return None


def stop_recovered_process(pid, identity=None):
    """Stop a saved process group after verifying its creation stamp."""
    if type(pid) is not int or pid <= 0 or pid == os.getpid():
        raise ValueError("Invalid saved dispatch PID")
    if identity is None:
        raise ValueError(
            f"Refusing to stop saved dispatch PID {pid} without process_identity; "
            "manual cleanup is required"
        )
    if os.name == "nt":
        kernel = _process_api()
        process = kernel.OpenProcess(0x00101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
        if not process:
            if ct.get_last_error() == 87:  # ERROR_INVALID_PARAMETER: PID no longer exists.
                return
            raise ct.WinError(ct.get_last_error())
        try:
            if identity is not None:
                current_identity = _windows_creation_stamp(kernel, process)
                if current_identity is None:
                    raise OSError(f"Cannot verify dispatch PID {pid}")
                if current_identity != identity:
                    return
            if kernel.WaitForSingleObject(process, 0) != 0:
                terminate_windows_tree(pid)
            if kernel.WaitForSingleObject(process, 2000) != 0:
                raise TimeoutError(f"Dispatch PID {pid} did not exit")
        finally:
            kernel.CloseHandle(process)
        return

    current_identity = process_identity(pid)
    if current_identity is None:
        raise ValueError(
            f"Cannot verify saved dispatch PID {pid}; refusing to kill it. "
            "Manual cleanup is required"
        )
    if current_identity != identity:
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.02)
    raise TimeoutError(f"Dispatch PID {pid} did not exit")


if os.name == "nt":
    import ctypes as ct
    from ctypes import wintypes as wt

    def _process_api():
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
        kernel.OpenProcess.restype = wt.HANDLE
        kernel.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
        kernel.WaitForSingleObject.restype = wt.DWORD
        kernel.CloseHandle.argtypes = (wt.HANDLE,)
        kernel.GetProcessTimes.argtypes = (wt.HANDLE, *(ct.POINTER(wt.FILETIME),) * 4)
        kernel.GetProcessTimes.restype = wt.BOOL
        return kernel

    def _windows_creation_stamp(kernel, process):
        created, exited, kernel_time, user_time = (wt.FILETIME() for _ in range(4))
        if not kernel.GetProcessTimes(process, ct.byref(created), ct.byref(exited),
                                      ct.byref(kernel_time), ct.byref(user_time)):
            return None
        return (created.dwHighDateTime << 32) | created.dwLowDateTime
