# -*- coding: utf-8 -*-
"""single_instance.py —— Windows 单实例互斥（命名 Mutex）与重复启动提示。

职责：
    acquire / release：CreateMutexW 创建会话级命名互斥量
    notify_existing：用 user32.MessageBoxW 提示「已在运行」
    ensure_single：组合上面两步，供 main() 一行调用

不依赖 tkinter；非 Windows 平台直接放行（acquire 返回 True），可离线单测。
"""

from __future__ import annotations

import atexit
import ctypes
import sys

MUTEX_NAME = "Local\\WorkTimerSingleInstance"   # 会话级命名互斥量
ERROR_ALREADY_EXISTS = 183                      # CreateMutexW 的「已存在」错误码
MB_OK_ICONINFO = 0x40                           # MessageBoxW 信息图标
NOTICE_TITLE = "WorkTimer"
NOTICE_TEXT = "WorkTimer 已在运行。\n请查看桌面右上角的悬浮窗或已打开的窗口。"

_HANDLES: dict[str, int] = {}   # 互斥名 -> 当前进程持有的句柄


def _is_windows() -> bool:
    return sys.platform.startswith("win")


def _kernel32():
    """按需加载 kernel32 并声明用到的函数签名（import 时无副作用）。"""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateMutexW
    create.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    create.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    return kernel32


def acquire(name: str = MUTEX_NAME) -> bool:
    """创建命名互斥量；同名实例已在运行（或本进程已占用）时返回 False。"""
    if not _is_windows():
        return True
    if name in _HANDLES:
        return False
    kernel32 = _kernel32()
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return True   # 创建失败时不阻止启动
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _HANDLES[name] = handle
    atexit.register(release, name)
    return True


def release(name: str | None = None) -> None:
    """关闭指定（缺省为全部）互斥量句柄；幂等。"""
    names = list(_HANDLES) if name is None else [name]
    for key in names:
        handle = _HANDLES.pop(key, None)
        if handle is None or not _is_windows():
            continue
        try:
            _kernel32().CloseHandle(handle)
        except Exception:
            pass


def notify_existing(title: str = NOTICE_TITLE,
                    text: str = NOTICE_TEXT) -> None:
    """用系统消息框提示已有实例在运行（无 Tk 依赖）。"""
    if not _is_windows():
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        box = user32.MessageBoxW
        box.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                        ctypes.c_wchar_p, ctypes.c_uint]
        box.restype = ctypes.c_int
        box(None, text, title, MB_OK_ICONINFO)
    except Exception:
        pass


def ensure_single(name: str = MUTEX_NAME) -> bool:
    """单实例入口：拿到互斥量返回 True；已有实例则提示并返回 False。"""
    if acquire(name):
        return True
    notify_existing()
    return False


__all__ = [
    "MUTEX_NAME", "NOTICE_TITLE", "NOTICE_TEXT", "acquire", "release",
    "notify_existing", "ensure_single",
]
