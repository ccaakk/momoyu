# -*- coding: utf-8 -*-
"""core/app_icon.py —— 应用窗口图标：定位 assets/icon.ico 并设置到 Tk 窗口。

职责：
    icon_path：经 core.app_paths.resource_dir() 解析图标文件，缺失返回 None
    apply_window_icon：仅 Windows 下用 wm iconbitmap 设置窗口图标，失败降级
依赖 tkinter（调用方为 Tk 窗口），不 import work_timer；图标缺失 / 非 Windows /
窗口已销毁一律返回 False，不抛异常、不阻断启动。
"""

from __future__ import annotations

import os
import sys

import core.app_paths as app_paths

ICON_RELATIVE = ("assets", "icon.ico")   # 相对资源根目录的图标路径（exe 内同样经 _MEIPASS）
_WARNED = False                          # 图标相关告警只打印一次，避免每个窗口刷屏


def _warn_once(message: str) -> None:
    """打印一次图标降级告警（无控制台时静默）。"""
    global _WARNED
    if _WARNED:
        return
    _WARNED = True
    try:
        print("warning: " + message, file=sys.stderr)
    except Exception:
        pass


def icon_path(resource_dir: str | None = None) -> str | None:
    """返回应用图标 assets/icon.ico 的绝对路径；文件不存在返回 None。

    resource_dir 为空时取 core.app_paths.resource_dir()（冻结态 _MEIPASS，脚本态仓库根）。
    """
    root = app_paths.resource_dir() if resource_dir is None else resource_dir
    if not isinstance(root, str) or not root:
        return None
    path = os.path.join(root, *ICON_RELATIVE)
    return path if os.path.isfile(path) else None


def apply_window_icon(win, *, platform: str | None = None,
                      path: str | None = None) -> bool:
    """给 Tk 窗口设置应用图标（仅 Windows 的 .ico 生效）。

    win：任意支持 iconbitmap 的 Tk 窗口；已销毁、非 Windows、图标缺失或 TclError
    时降级返回 False。path 可显式传入用于测试，默认按 icon_path() 解析。
    """
    plat = sys.platform if platform is None else platform
    if not str(plat).startswith("win"):
        return False
    ico = icon_path() if path is None else path
    if not ico or not os.path.isfile(ico):
        _warn_once("应用图标缺失，窗口使用默认图标: " + str(ico))
        return False
    try:
        win.iconbitmap(ico)
        return True
    except Exception as exc:
        _warn_once(f"设置窗口图标失败（{ico}）：{exc}")
        return False