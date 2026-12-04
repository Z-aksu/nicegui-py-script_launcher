"""项目使用的少量 Win32 系统接口。"""

import ctypes
import os
from contextlib import contextmanager
from ctypes import wintypes
from hashlib import sha256
from pathlib import Path

from . import TITLE

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_create_mutex = _kernel32.CreateMutexW
_create_mutex.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
_create_mutex.restype = wintypes.HANDLE
_close_handle = _kernel32.CloseHandle
_close_handle.argtypes = (wintypes.HANDLE,)
_close_handle.restype = wintypes.BOOL

_message_box = ctypes.WinDLL("user32").MessageBoxW
_message_box.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
_message_box.restype = ctypes.c_int

ERROR_ALREADY_EXISTS = 183
MB_ICONINFORMATION = 0x40
MB_ICONERROR = 0x10
MB_SETFOREGROUND = 0x10000


@contextmanager
def single_instance(config: Path):
    # 每份配置只能由一个进程写入。默认配置目录按 Windows 用户区分。
    path = os.path.normcase(str(config.resolve()))
    key = sha256(path.encode("utf-8")).hexdigest()
    ctypes.set_last_error(0)
    handle = _create_mutex(None, False, f"Local\\NiceGuiScriptLauncher-{key}")
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        yield error != ERROR_ALREADY_EXISTS
    finally:
        _close_handle(handle)


def message_box(text: str, *, error: bool = False) -> None:
    icon = MB_ICONERROR if error else MB_ICONINFORMATION
    _message_box(None, text, TITLE, icon | MB_SETFOREGROUND)
