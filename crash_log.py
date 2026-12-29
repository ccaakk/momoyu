# -*- coding: utf-8 -*-
"""crash_log.py —— 未捕获异常日志：写本地 worktimer_error.log。

职责：
    write_exception：把一条异常追加到日志，超过上限先轮转为 .old
    install：接管 sys.excepthook / threading.excepthook
    hook_tk：给 Tk root 设置 report_callback_exception（鸭子类型，不 import tkinter）

纯标准库，不依赖 tkinter / Pillow，可离线单测；所有写日志失败静默忽略。
"""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from typing import Any

LOG_NAME = "worktimer_error.log"       # 日志文件名
MAX_BYTES = 256 * 1024                 # 单文件上限，超过轮转为 .old


def _default_dir() -> str:
    """缺省日志目录：exe 所在目录（脚本模式为脚本目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def log_path(data_dir: str = "") -> str:
    """日志文件完整路径：<data_dir>/worktimer_error.log。"""
    base = data_dir or _default_dir()
    return os.path.join(base, LOG_NAME)


def write_exception(exc_type: Any, exc: BaseException | None,
                    tb: Any, *, data_dir: str = "") -> str:
    """把一条异常追加写入日志，返回日志路径；写失败返回空串。"""
    try:
        path = log_path(data_dir)
        if os.path.exists(path) and os.path.getsize(path) >= MAX_BYTES:
            os.replace(path, path + ".old")
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] {text}\n")
        return path
    except Exception:
        return ""


def install(data_dir: str = "") -> None:
    """接管 sys.excepthook 与 threading.excepthook，记录后仍交给原 hook 输出。"""

    def _sys_hook(exc_type, exc, tb):
        write_exception(exc_type, exc, tb, data_dir=data_dir)
        sys.__excepthook__(exc_type, exc, tb)

    def _thread_hook(args):
        write_exception(args.exc_type, args.exc_value, args.exc_traceback,
                        data_dir=data_dir)
        threading.__excepthook__(args)

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook


def hook_tk(root: Any, data_dir: str = "") -> None:
    """接管 Tk 回调异常：只写日志，不弹默认错误提示。"""

    def _tk_hook(exc_type, exc, tb):
        write_exception(exc_type, exc, tb, data_dir=data_dir)

    root.report_callback_exception = _tk_hook


__all__ = [
    "LOG_NAME", "MAX_BYTES", "log_path", "write_exception", "install",
    "hook_tk",
]
