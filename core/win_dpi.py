# -*- coding: utf-8 -*-
"""win_dpi.py —— Windows 进程 DPI 感知（环境变量 opt-in，不依赖 tkinter）。

职责：
    resolve_mode(env)：WORKTIMER_DPI_AWARE -> off / system / per_monitor（默认 off）
    enable(mode)：创建任何窗口前调用一次，调用 WinAPI 启用进程 DPI 感知并返回实际模式
    pin_tk_scaling(root, mode)：启用时把 Tk 全局 scaling 固定为 96/72，
        让按像素写死的布局/字号在物理像素下保持一致
    非 Windows、模式为 off 或 WinAPI 不可用时一律不做事并返回 off，可离线单测。
"""

from __future__ import annotations

import os
import sys
from typing import Any

DPI_ENV = "WORKTIMER_DPI_AWARE"     # 环境变量名：0/off | 1/system | per_monitor
MODE_OFF = "off"
MODE_SYSTEM = "system"
MODE_PER_MONITOR = "per_monitor"
_MODE_MAP = {
    "": MODE_OFF, "0": MODE_OFF, "off": MODE_OFF,
    "1": MODE_SYSTEM, "system": MODE_SYSTEM, "on": MODE_SYSTEM,
    "2": MODE_PER_MONITOR, "per_monitor": MODE_PER_MONITOR,
    "per-monitor": MODE_PER_MONITOR,
}
TARGET_SCALING = 96.0 / 72.0        # 96 DPI 下的 Tk scaling（像素布局的基准）
_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4   # Win10 1703+ 的上下文句柄常量


def _normalize_mode(value: Any) -> str:
    """任意值 -> off/system/per_monitor；非法值回退 off。"""
    if value is None:
        return MODE_OFF
    return _MODE_MAP.get(str(value).strip().lower(), MODE_OFF)


def resolve_mode(env: Any = None) -> str:
    """读取环境变量得到 DPI 模式；未设置或非法值回退 off。"""
    source = os.environ if env is None else env
    try:
        raw = source.get(DPI_ENV, "")
    except Exception:
        raw = ""
    return _normalize_mode(raw)


class WinDpiApi:
    """WinAPI 适配：shcore.SetProcessDpiAwareness / SetProcessDpiAwarenessContext /
    user32.SetProcessDPIAware；任一不可用即抛异常，由 enable 决定回退。"""

    def __init__(self) -> None:
        import ctypes
        self._ctypes = ctypes
        self._shcore = self._load("shcore")
        self._user32 = self._load("user32")

    def _load(self, name: str):
        try:
            return self._ctypes.WinDLL(name, use_last_error=True)
        except Exception:
            return None

    def set_process_dpi_awareness(self, value: int) -> None:
        """shcore.SetProcessDpiAwareness(0/1/2)；已设置过（E_ACCESSDENIED）视为成功。"""
        if self._shcore is None:
            raise OSError("shcore 不可用")
        hr = self._shcore.SetProcessDpiAwareness(int(value))
        if hr not in (0, -2147024891):    # S_OK / E_ACCESSDENIED
            raise OSError(f"SetProcessDpiAwareness 失败: {hr}")

    def set_dpi_awareness_context(self, value: int) -> None:
        """user32.SetProcessDpiAwarenessContext(句柄)；返回 0 抛错。"""
        if self._user32 is None or not hasattr(
                self._user32, "SetProcessDpiAwarenessContext"):
            raise OSError("SetProcessDpiAwarenessContext 不可用")
        fn = self._user32.SetProcessDpiAwarenessContext
        fn.argtypes = [self._ctypes.c_void_p]
        fn.restype = self._ctypes.c_int
        if not fn(self._ctypes.c_void_p(int(value))):
            raise OSError("SetProcessDpiAwarenessContext 失败")

    def set_process_dpi_aware(self) -> None:
        """user32.SetProcessDPIAware()（Vista+ 系统级，兜底）。"""
        if self._user32 is None:
            raise OSError("user32 不可用")
        if not self._user32.SetProcessDPIAware():
            raise OSError("SetProcessDPIAware 失败")


def _try_call(api: Any, name: str, *args) -> bool:
    """调用 api 上的某个方法；缺失或抛异常返回 False。"""
    fn = getattr(api, name, None)
    if fn is None:
        return False
    try:
        fn(*args)
    except Exception:
        return False
    return True


def enable(mode: Any = None, *, platform: str | None = None,
           api: Any = None) -> str:
    """在创建任何窗口前启用进程 DPI 感知；返回实际生效模式。

    mode 为 None 时读环境变量；platform 默认 sys.platform；api 仅供测试注入。
    """
    target = resolve_mode() if mode is None else _normalize_mode(mode)
    plat = sys.platform if platform is None else platform
    if target == MODE_OFF or plat != "win32":
        return MODE_OFF
    if api is None:
        try:
            api = WinDpiApi()
        except Exception:
            return MODE_OFF
    if target == MODE_PER_MONITOR:
        if _try_call(api, "set_dpi_awareness_context",
                     _DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
            return MODE_PER_MONITOR
        if _try_call(api, "set_process_dpi_awareness", 2):
            return MODE_PER_MONITOR
        if _try_call(api, "set_process_dpi_aware"):
            return MODE_SYSTEM
        return MODE_OFF
    if _try_call(api, "set_process_dpi_awareness", 1):
        return MODE_SYSTEM
    if _try_call(api, "set_process_dpi_aware"):
        return MODE_SYSTEM
    return MODE_OFF


def pin_tk_scaling(root: Any, mode: str) -> bool:
    """启用 DPI 感知时把 Tk 全局 scaling 固定为 96/72；返回是否已固定。"""
    if mode not in (MODE_SYSTEM, MODE_PER_MONITOR):
        return False
    try:
        root.tk.call("tk", "scaling", TARGET_SCALING)
    except Exception:
        return False
    return True


__all__ = [
    "DPI_ENV", "MODE_OFF", "MODE_SYSTEM", "MODE_PER_MONITOR", "TARGET_SCALING",
    "WinDpiApi", "resolve_mode", "enable", "pin_tk_scaling",
]