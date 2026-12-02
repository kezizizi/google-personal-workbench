"""Byte-oriented pseudoterminals with an optional pywinpty Windows backend."""

from __future__ import annotations

import errno
import os
import signal
import subprocess
import sys
import threading
import time


def _dimensions(cols, rows):
    if not (1 <= cols <= 32767 and 1 <= rows <= 32767):
        raise ValueError("PTY dimensions must be between 1 and 32767")
    return cols, rows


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


class PtyProcess:
    """One PTY with one blocking reader and serialized input writes."""

    def __init__(self, backend):
        self._backend = backend
        self._write_lock = threading.Lock()
        self._terminate_lock = threading.Lock()

    @classmethod
    def spawn(cls, argv, cwd, env, cols=120, rows=32):
        if isinstance(argv, (str, bytes)) or not argv:
            raise ValueError("PTY requires a non-empty argument vector")
        _dimensions(cols, rows)
        argv = list(argv)
        if os.name != "nt":
            return cls(_PosixPty(argv, cwd, env, cols, rows))
        try:
            import winpty
        except (ImportError, OSError):
            winpty = None
        if winpty is not None:
            try:
                proc = winpty.PtyProcess.spawn(
                    argv, cwd=os.fspath(cwd) if cwd is not None else None,
                    env=env, dimensions=(rows, cols),
                )
            except (OSError, RuntimeError):
                pass
            else:
                return cls(_Winpty(proc))
        return cls(_ConPty(argv, cwd, env, cols, rows))

    @property
    def pid(self):
        return self._backend.pid

    def read(self, size=4096):
        """Read up to size bytes, returning b'' at EOF."""
        if size <= 0:
            raise ValueError("PTY read size must be positive")
        return self._backend.read(size)

    def write(self, data):
        """Write bytes to the terminal and return the number written."""
        if isinstance(data, str):
            data = data.encode("utf-8")
        with self._write_lock:
            return self._backend.write(data)

    def resize(self, cols, rows):
        self._backend.resize(*_dimensions(cols, rows))

    def is_alive(self):
        return self.exit_code() is None

    def exit_code(self):
        return self._backend.exit_code()

    def terminate(self):
        with self._terminate_lock:
            if os.name != "nt":
                self._backend.terminate()
            elif self.pid is not None:
                try:
                    terminate_windows_tree(self.pid)
                except (OSError, subprocess.SubprocessError):
                    if self.is_alive():
                        raise

    def close(self):
        """Release terminal I/O, killing a still-live process tree first."""
        try:
            if self.is_alive() and getattr(self._backend, "pid", None) is not None:
                self.terminate()
        finally:
            close_console = getattr(self._backend, "close_console", None)
            if close_console is not None:
                close_console()
            self._backend.close()


def _write_all(fd, data):
    remaining = memoryview(data)
    while remaining:
        remaining = remaining[os.write(fd, remaining):]
    return len(data)


class _PosixPty:
    def __init__(self, argv, cwd, env, cols, rows):
        import pty

        self._master, slave = pty.openpty()
        try:
            self.resize(cols, rows)
            # A fresh interpreter can safely acquire the controlling terminal.
            # Running the ioctl in a preexec_fn would be unsafe with other threads.
            attach = (
                "import fcntl, os, sys, termios;"
                "fcntl.ioctl(0, termios.TIOCSCTTY, 0);"
                "os.execvp(sys.argv[1], sys.argv[1:])"
            )
            self._proc = subprocess.Popen(
                [sys.executable, "-I", "-S", "-c", attach, *argv], cwd=cwd, env=env,
                stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
            )
        except BaseException:
            self.close()
            raise
        finally:
            os.close(slave)
        self.pid = self._proc.pid

    def read(self, size):
        try:
            return os.read(self._master, size)
        except OSError as exc:
            if exc.errno == errno.EIO:  # Linux reports a closed slave as EIO.
                return b""
            raise

    def write(self, data):
        return _write_all(self._master, data)

    def resize(self, cols, rows):
        import fcntl
        import struct
        import termios

        fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def exit_code(self):
        return self._proc.poll()

    def terminate(self):
        try:
            os.killpg(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def close(self):
        if self._master is not None:
            os.close(self._master)
            self._master = None


class _Winpty:
    def __init__(self, proc):
        self._proc = proc
        self.pid = proc.pid
        self._pending = b""

    def read(self, size):
        while not self._pending:
            try:
                self._pending = self._proc.read(size).encode("utf-8")
            except EOFError:
                return b""
        chunk, self._pending = self._pending[:size], self._pending[size:]
        return chunk

    def write(self, data):
        return self._proc.write(bytes(data).decode("utf-8"))

    def resize(self, cols, rows):
        self._proc.setwinsize(rows, cols)

    def exit_code(self):
        return self._proc.exitstatus

    def close(self):
        self._proc.close()


if os.name == "nt":
    import ctypes as ct
    import msvcrt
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

    class _Coord(ct.Structure):
        _fields_ = [("x", wt.SHORT), ("y", wt.SHORT)]

    class _StartupInfo(ct.Structure):
        _fields_ = [
            ("cb", wt.DWORD), ("reserved", wt.LPWSTR), ("desktop", wt.LPWSTR),
            ("title", wt.LPWSTR), ("x", wt.DWORD), ("y", wt.DWORD),
            ("xsize", wt.DWORD), ("ysize", wt.DWORD), ("xchars", wt.DWORD),
            ("ychars", wt.DWORD), ("fill", wt.DWORD), ("flags", wt.DWORD),
            ("show", wt.WORD), ("reserved_size", wt.WORD), ("reserved_bytes", ct.c_void_p),
            ("stdin", wt.HANDLE), ("stdout", wt.HANDLE), ("stderr", wt.HANDLE),
        ]

    class _StartupInfoEx(ct.Structure):
        _fields_ = [("startup", _StartupInfo), ("attributes", ct.c_void_p)]

    class _ProcessInfo(ct.Structure):
        _fields_ = [
            ("process", wt.HANDLE), ("thread", wt.HANDLE),
            ("pid", wt.DWORD), ("tid", wt.DWORD),
        ]

    def _console_api():
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        pointer = ct.c_void_p
        size = ct.c_size_t
        handle = wt.HANDLE
        dword = wt.DWORD
        boolean = wt.BOOL
        hresult = ct.c_long
        signatures = {
            "CreatePseudoConsole": (hresult, _Coord, handle, handle, dword, ct.POINTER(handle)),
            "ResizePseudoConsole": (hresult, handle, _Coord),
            "ClosePseudoConsole": (None, handle),
            "InitializeProcThreadAttributeList": (boolean, pointer, dword, dword, ct.POINTER(size)),
            "UpdateProcThreadAttribute": (boolean, pointer, dword, size, pointer, size, pointer, pointer),
            "DeleteProcThreadAttributeList": (None, pointer),
            "CreateProcessW": (boolean, wt.LPCWSTR, wt.LPWSTR, pointer, pointer, boolean,
                               dword, pointer, wt.LPCWSTR, ct.POINTER(_StartupInfoEx),
                               ct.POINTER(_ProcessInfo)),
            "CloseHandle": (boolean, handle),
            "WaitForSingleObject": (dword, handle, dword),
            "GetExitCodeProcess": (boolean, handle, ct.POINTER(dword)),
        }
        for name, (result, *args) in signatures.items():
            function = getattr(kernel, name)
            function.restype = result
            function.argtypes = args
        return kernel

    def _check_hresult(result):
        if result < 0:
            raise OSError(f"ConPTY HRESULT 0x{result & 0xFFFFFFFF:08X}")

    class _ConPty:
        def __init__(self, argv, cwd, env, cols, rows):
            from contextlib import ExitStack

            self._kernel = _console_api()
            self._lock = threading.Lock()
            self._console = wt.HANDLE()
            self._code = None
            self._input = self._output = None
            try:
                with ExitStack() as ends:
                    input_read, self._input = os.pipe()
                    ends.callback(os.close, input_read)
                    self._output, output_write = os.pipe()
                    ends.callback(os.close, output_write)
                    _check_hresult(self._kernel.CreatePseudoConsole(
                        _Coord(cols, rows), msvcrt.get_osfhandle(input_read),
                        msvcrt.get_osfhandle(output_write), 0, ct.byref(self._console),
                    ))
                    info = self._spawn(argv, cwd, env)
            except BaseException:
                self.close()
                if self._console:
                    self._kernel.ClosePseudoConsole(self._console)
                raise
            self.pid = info.pid
            self._process = info.process
            self._kernel.CloseHandle(info.thread)
            threading.Thread(target=self._watch_exit, daemon=True).start()

        def _spawn(self, argv, cwd, env):
            kernel = self._kernel
            size = ct.c_size_t()
            kernel.InitializeProcThreadAttributeList(None, 1, 0, ct.byref(size))
            attributes = ct.create_string_buffer(size.value)
            if not kernel.InitializeProcThreadAttributeList(attributes, 1, 0, ct.byref(size)):
                raise ct.WinError(ct.get_last_error())
            try:
                attribute_pseudoconsole = 0x00020016
                if not kernel.UpdateProcThreadAttribute(
                    attributes, 0, attribute_pseudoconsole, self._console,
                    ct.sizeof(self._console), None, None,
                ):
                    raise ct.WinError(ct.get_last_error())
                startup = _StartupInfoEx()
                startup.startup.cb = ct.sizeof(startup)
                # Explicit null standard handles let ConPTY supply its own
                # when the Workbench itself was launched with redirected I/O.
                startup.startup.flags = 0x00000100  # STARTF_USESTDHANDLES
                startup.attributes = ct.cast(attributes, ct.c_void_p)
                command = ct.create_unicode_buffer(subprocess.list2cmdline(argv))
                environment = None
                if env is not None:
                    entries = (f"{key}={env[key]}" for key in sorted(env, key=str.upper))
                    environment = ct.create_unicode_buffer("\0".join(entries) + "\0")
                info = _ProcessInfo()
                flags = 0x00080000 | 0x00000400  # Extended startup info, Unicode environment.
                if not kernel.CreateProcessW(
                    None, command, None, None, False, flags, environment,
                    os.fspath(cwd) if cwd is not None else None,
                    ct.byref(startup), ct.byref(info),
                ):
                    raise ct.WinError(ct.get_last_error())
                return info
            finally:
                kernel.DeleteProcThreadAttributeList(attributes)

        def _watch_exit(self):
            kernel = self._kernel
            kernel.WaitForSingleObject(self._process, 0xFFFFFFFF)
            code = wt.DWORD()
            with self._lock:
                self._code = code.value if kernel.GetExitCodeProcess(self._process, ct.byref(code)) else 1
                kernel.CloseHandle(self._process)
                console, self._console = self._console, None
            # Closing ConPTY can block on earlier Windows versions. The reader
            # drains the pipe on a different thread until ConPTY signals EOF.
            if console:
                kernel.ClosePseudoConsole(console)

        def read(self, size):
            return os.read(self._output, size)

        def write(self, data):
            return _write_all(self._input, data)

        def resize(self, cols, rows):
            with self._lock:
                if self._console is None:
                    raise EOFError("PTY is closed")
                _check_hresult(self._kernel.ResizePseudoConsole(self._console, _Coord(cols, rows)))

        def exit_code(self):
            with self._lock:
                return self._code

        def close_console(self):
            """Close a live PseudoConsole exactly once, without blocking on it."""
            with self._lock:
                console, self._console = self._console, None
            if console:
                self._kernel.ClosePseudoConsole(console)

        def close(self):
            self.close_console()
            for attribute in ("_input", "_output"):
                fd = getattr(self, attribute)
                if fd is not None:
                    os.close(fd)
                    setattr(self, attribute, None)
