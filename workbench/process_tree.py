"""Run external helpers with bounded waits and process-tree cleanup."""

import math
import os
import signal
import subprocess
import tempfile
from contextlib import ExitStack

from collect_deadline import checkpoint, remaining, wait_bounded


def run_process_tree(args, *, timeout, env=None, stdin_text=None):
    checkpoint()
    try:
        if os.name == "nt":
            return _run_windows(args, timeout, env, stdin_text)
        return _run_posix(args, timeout, env, stdin_text)
    finally:
        checkpoint()


def _run_posix(args, timeout, env, stdin_text):
    with (tempfile.TemporaryFile(mode="w+b") as stdin,
          tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as stdout,
          tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as stderr):
        if stdin_text is not None:
            stdin.write(stdin_text.encode("utf-8"))
            stdin.seek(0)
        with subprocess.Popen(args, stdin=stdin, stdout=stdout, stderr=stderr,
                              start_new_session=True, env=env) as proc:
            def wait_once(seconds):
                try:
                    proc.wait(timeout=seconds)
                    return True
                except subprocess.TimeoutExpired:
                    return False

            try:
                if not wait_bounded(wait_once, timeout):
                    raise subprocess.TimeoutExpired(args, timeout)
                code = proc.returncode
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            stdout.seek(0)
            stderr.seek(0)
            return subprocess.CompletedProcess(args, code, stdout.read(), stderr.read())


def _run_windows(args, timeout, env, stdin_text) -> subprocess.CompletedProcess:
    import _winapi
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.ResumeThread.argtypes = [wintypes.HANDLE]
    kernel.ResumeThread.restype = wintypes.DWORD

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("per_process_time", ctypes.c_int64), ("per_job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
            ("max_working_set", ctypes.c_size_t), ("active_process_limit", wintypes.DWORD),
            ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
            ("scheduling_class", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("basic", BasicLimits), ("io_counters", ctypes.c_uint64 * 6),
            ("process_memory_limit", ctypes.c_size_t), ("job_memory_limit", ctypes.c_size_t),
            ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
        ]

    kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]

    # Assign the suspended wrapper before it can spawn children. Redirect to
    # files so a terminated descendant can never delay a pipe drain.
    create_suspended = 0x00000004
    with (tempfile.TemporaryFile(mode="w+b") as stdin,
          tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as stdout,
          tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as stderr,
          ExitStack() as handles):
        if stdin_text is not None:
            stdin.write(stdin_text.encode("utf-8"))
            stdin.seek(0)
        job = kernel.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        handles.callback(_winapi.CloseHandle, job)
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        parent = _winapi.GetCurrentProcess()
        inherited = []
        for stream in (stdin, stdout, stderr):
            handle = _winapi.DuplicateHandle(
                parent, msvcrt.get_osfhandle(stream.fileno()), parent, 0,
                True, _winapi.DUPLICATE_SAME_ACCESS,
            )
            handles.callback(_winapi.CloseHandle, handle)
            inherited.append(handle)
        startup = subprocess.STARTUPINFO(
            dwFlags=subprocess.STARTF_USESTDHANDLES,
            hStdInput=inherited[0], hStdOutput=inherited[1], hStdError=inherited[2],
            lpAttributeList={"handle_list": inherited},
        )
        process, thread, _, _ = _winapi.CreateProcess(
            None, subprocess.list2cmdline(args), None, None, True,
            create_suspended | _winapi.CREATE_NO_WINDOW, env, None, startup,
        )
        handles.callback(_winapi.CloseHandle, process)
        handles.callback(_winapi.CloseHandle, thread)
        if not kernel.AssignProcessToJobObject(job, process):
            error = ctypes.WinError(ctypes.get_last_error())
            _winapi.TerminateProcess(process, 1)
            raise error
        try:
            remaining(timeout)
            if kernel.ResumeThread(thread) == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
            done = wait_bounded(lambda seconds: _winapi.WaitForSingleObject(
                process, math.ceil(seconds * 1000)) != _winapi.WAIT_TIMEOUT, timeout)
            if not done:
                raise subprocess.TimeoutExpired(args, timeout)
            code = _winapi.GetExitCodeProcess(process)
        finally:
            kernel.TerminateJobObject(job, 124)
        stdout.seek(0)
        stderr.seek(0)
        return subprocess.CompletedProcess(args, code, stdout.read(), stderr.read())


