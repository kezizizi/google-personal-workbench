"""
Windows 原生现代横窗文件/文件夹选择器与资源管理器打开辅助。
使用 Win32 COM IFileOpenDialog（专用 STA 线程），毫秒级弹窗并置顶，避免 PowerShell 启动卡顿与竖型旧树弹窗。
"""

from __future__ import annotations

import ctypes
import subprocess
import threading
import uuid
from ctypes import wintypes
from pathlib import Path
from typing import Any, Dict, List

_COINIT_APARTMENTTHREADED = 0x2
_CLSCTX_INPROC_SERVER = 0x1
_FOS_PICKFOLDERS = 0x00000020
_FOS_FORCEFILESYSTEM = 0x00000040
_FOS_ALLOWMULTISELECT = 0x00000200
_FOS_PATHMUSTEXIST = 0x00000800
_SIGDN_FILESYSPATH = 0x80058000


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _make_guid(guid_str: str) -> _GUID:
    return _GUID.from_buffer_copy(uuid.UUID(guid_str).bytes_le)


_CLSID_FILE_OPEN_DIALOG = _make_guid("{DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7}")
_IID_IFILE_OPEN_DIALOG = _make_guid("{d57c7288-d4ad-4768-be02-9d969532d960}")


def _vtbl(ptr: ctypes.c_void_p) -> ctypes.POINTER(ctypes.c_void_p):
    return ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))


def _release(ptr: ctypes.c_void_p) -> None:
    if ptr and ptr.value:
        vt = _vtbl(ptr)
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])(ptr)


def _shell_item_path(item_ptr: ctypes.c_void_p, ole32: Any) -> str:
    vt = _vtbl(item_ptr)
    get_display_name = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_wchar_p)
    )(vt[5])
    psz = ctypes.c_wchar_p()
    hr = get_display_name(item_ptr, _SIGDN_FILESYSPATH, ctypes.byref(psz))
    if hr != 0 or not psz.value:
        return ""
    try:
        return str(psz.value).strip()
    finally:
        ole32.CoTaskMemFree(psz)


def _is_hidden_sandbox_desktop() -> bool:
    class _STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
            ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE),
        ]

    try:
        si = _STARTUPINFOW()
        si.cb = ctypes.sizeof(si)
        ctypes.windll.kernel32.GetStartupInfoW(ctypes.byref(si))
        desk = (si.lpDesktop or "").lower()
        return "exebox" in desk
    except Exception:
        return False


def _run_file_dialog(title: str, pick_folders: bool, multiselect: bool) -> Dict[str, Any]:
    if _is_hidden_sandbox_desktop():
        return {
            "ok": False,
            "cancelled": False,
            "paths": [],
            "error": "当前工作台由后台沙箱进程重启，无法在桌面弹窗；请双击「启动工作台.bat」或在桌面终端重启 server.py 后再试。",
        }
    result: Dict[str, Any] = {"ok": False, "cancelled": True, "paths": [], "error": ""}

    def _sta_worker() -> None:
        ole32 = ctypes.windll.ole32
        user32 = ctypes.windll.user32
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        hr_init = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
        com_inited = hr_init in (0, 1)  # S_OK or S_FALSE
        p_dlg = ctypes.c_void_p()
        try:
            hr = ole32.CoCreateInstance(
                ctypes.byref(_CLSID_FILE_OPEN_DIALOG),
                None,
                _CLSCTX_INPROC_SERVER,
                ctypes.byref(_IID_IFILE_OPEN_DIALOG),
                ctypes.byref(p_dlg),
            )
            if hr != 0 or not p_dlg.value:
                result["error"] = f"CoCreateInstance failed: 0x{hr & 0xFFFFFFFF:08X}"
                return

            vt = _vtbl(p_dlg)
            show_fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.HWND)(vt[3])
            set_opts = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.DWORD)(vt[9])
            get_opts = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD))(vt[10])
            set_title = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)(vt[17])
            get_result = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(vt[20])
            get_results = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(vt[27])

            opts = wintypes.DWORD()
            get_opts(p_dlg, ctypes.byref(opts))
            new_opts = opts.value | _FOS_FORCEFILESYSTEM | _FOS_PATHMUSTEXIST
            if pick_folders:
                new_opts |= _FOS_PICKFOLDERS
            if multiselect and not pick_folders:
                new_opts |= _FOS_ALLOWMULTISELECT
            set_opts(p_dlg, new_opts)
            set_title(p_dlg, title)

            hwnd_owner = user32.GetForegroundWindow()
            hr_show = show_fn(p_dlg, hwnd_owner)
            if hr_show != 0:
                if (hr_show & 0xFFFFFFFF) == 0x800704C7:
                    return  # 用户取消或关闭窗口
                hr_show = show_fn(p_dlg, None)
                if hr_show != 0:
                    if (hr_show & 0xFFFFFFFF) == 0x800704C7:
                        return
                    result["cancelled"] = False
                    result["error"] = f"无法打开系统文件夹选择器 (0x{hr_show & 0xFFFFFFFF:08X})"
                    return

            paths: List[str] = []
            if multiselect and not pick_folders:
                p_arr = ctypes.c_void_p()
                if get_results(p_dlg, ctypes.byref(p_arr)) == 0 and p_arr.value:
                    try:
                        arr_vt = _vtbl(p_arr)
                        get_count = ctypes.WINFUNCTYPE(
                            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)
                        )(arr_vt[7])
                        get_item = ctypes.WINFUNCTYPE(
                            ctypes.c_long, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)
                        )(arr_vt[8])
                        cnt = wintypes.DWORD()
                        if get_count(p_arr, ctypes.byref(cnt)) == 0:
                            for idx in range(cnt.value):
                                p_item = ctypes.c_void_p()
                                if get_item(p_arr, idx, ctypes.byref(p_item)) == 0 and p_item.value:
                                    try:
                                        p = _shell_item_path(p_item, ole32)
                                        if p:
                                            paths.append(p)
                                    finally:
                                        _release(p_item)
                    finally:
                        _release(p_arr)
            else:
                p_item = ctypes.c_void_p()
                if get_result(p_dlg, ctypes.byref(p_item)) == 0 and p_item.value:
                    try:
                        p = _shell_item_path(p_item, ole32)
                        if p:
                            paths.append(p)
                    finally:
                        _release(p_item)

            if paths:
                result["ok"] = True
                result["cancelled"] = False
                result["paths"] = paths
        except Exception as exc:
            result["error"] = str(exc)[:160]
        finally:
            _release(p_dlg)
            if com_inited:
                ole32.CoUninitialize()

    t = threading.Thread(target=_sta_worker, daemon=True)
    t.start()
    t.join(timeout=180)
    return result


def pick_folder_dialog() -> Dict[str, Any]:
    res = _run_file_dialog("选择卡片工作区母文件夹", pick_folders=True, multiselect=False)
    if res["ok"] and res["paths"]:
        return {"ok": True, "path": res["paths"][0]}
    return {"ok": False, "cancelled": bool(res.get("cancelled", True)), "error": res.get("error", "")}


def pick_files_dialog() -> Dict[str, Any]:
    res = _run_file_dialog("选择参考原件（零拷贝关联原路径）", pick_folders=False, multiselect=True)
    if res["ok"] and res["paths"]:
        files: List[Dict[str, str]] = [
            {
                "filename": Path(p).name,
                "local_path": p,
                "parent_dir": str(Path(p).parent),
            }
            for p in res["paths"]
        ]
        return {"ok": True, "files": files}
    return {"ok": False, "cancelled": bool(res.get("cancelled", True)), "error": res.get("error", "")}


def open_in_explorer(raw_path: str) -> Dict[str, Any]:
    target = Path(raw_path)
    if not target.exists():
        return {"ok": False, "status": 404, "error": f"路径不存在：{raw_path}"}
    if target.is_file():
        subprocess.Popen(["explorer.exe", "/select,", str(target)])
    else:
        subprocess.Popen(["explorer.exe", str(target)])
    return {"ok": True, "status": 200}
