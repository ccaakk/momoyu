# -*- coding: utf-8 -*-
"""pet_zoom.py —— 桌宠缩放纯函数与 Windows 低层滚轮钩子。

职责：
    缩放百分比归一化 / 步进
    滚轮 delta 折算档位
    锚点保持与屏幕工作区 clamp
    桌宠矩形内的 Ctrl+滚轮全局检测（WH_MOUSE_LL）

不依赖 tkinter / Pillow，可在无 GUI 环境下单测。
"""

from __future__ import annotations

import math
import sys
from typing import Callable

PET_SCALE_MIN = 50
PET_SCALE_MAX = 400
PET_SCALE_STEP = 10
PET_SCALE_DEFAULT = 100
WHEEL_DELTA = 120
PET_MIN_WINDOW = 40          # 与 pet_skin.load_skin 的窗口最小尺寸保护一致


def normalize_percent(value) -> int:
    """把配置/外部值整理成合法缩放百分比（50~400，10 的倍数）。"""
    if value is None or isinstance(value, bool):
        return PET_SCALE_DEFAULT
    try:
        num = float(value)
    except (TypeError, ValueError):
        return PET_SCALE_DEFAULT
    if not math.isfinite(num):
        return PET_SCALE_DEFAULT
    pct = int(round(num))
    pct = max(PET_SCALE_MIN, min(PET_SCALE_MAX, pct))
    snapped = ((pct + PET_SCALE_STEP // 2) // PET_SCALE_STEP) * PET_SCALE_STEP
    return max(PET_SCALE_MIN, min(PET_SCALE_MAX, snapped))


def step_percent(current, notches: int) -> int:
    """按滚轮档位步进并 clamp 到边界（档位为 10% 的倍数）。"""
    pct = normalize_percent(current)
    try:
        count = int(notches)
    except (TypeError, ValueError):
        count = 0
    if not count:
        return pct
    return normalize_percent(pct + count * PET_SCALE_STEP)


def clamp_zoom(zoom) -> float:
    """把缩放倍率 clamp 到 [0.5, 4.0]；非法值回退 1.0。"""
    try:
        value = float(zoom)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(value):
        return 1.0
    return max(PET_SCALE_MIN / 100.0, min(PET_SCALE_MAX / 100.0, value))


def percent_to_zoom(percent) -> float:
    return normalize_percent(percent) / 100.0


def zoom_to_percent(zoom) -> int:
    try:
        value = float(zoom)
    except (TypeError, ValueError):
        return PET_SCALE_DEFAULT
    if not math.isfinite(value):
        return PET_SCALE_DEFAULT
    return normalize_percent(value * 100.0)


def scaled_window(base: tuple[int, int], zoom: float) -> tuple[int, int]:
    """按缩放倍率换算窗口像素尺寸（至少 1px）。"""
    z = clamp_zoom(zoom)
    return (max(1, int(round(float(base[0]) * z))),
            max(1, int(round(float(base[1]) * z))))


def wheel_notches(delta, residual: int = 0) -> tuple[int, int]:
    """把滚轮 delta 折算成档位数与余数；不足一档的 delta 累加保留。"""
    try:
        value = int(delta)
    except (TypeError, ValueError):
        return (0, residual)
    if not value:
        return (0, residual)
    total = residual + value
    notches = int(total / WHEEL_DELTA)          # 向零取整
    return (notches, total - notches * WHEEL_DELTA)


def point_in_rect(x: int, y: int, rect) -> bool:
    """点是否落在 (left, top, right, bottom) 矩形内（右/下边界不含）。"""
    if not rect or len(rect) != 4:
        return False
    left, top, right, bottom = rect
    return left <= x < right and top <= y < bottom


def clamp_window_rect(x, y, w, h, bounds) -> tuple[int, int]:
    """把窗口左上角 clamp 进工作区；窗口比工作区大时贴左上。"""
    cx, cy = int(x), int(y)
    if not bounds or len(bounds) != 4:
        return (cx, cy)
    left, top, right, bottom = bounds
    return (max(left, min(cx, right - w)), max(top, min(cy, bottom - h)))


def anchored_position(old_x, old_y, old_w, old_h,
                      new_w, new_h, bounds=None) -> tuple[int, int]:
    """保持下边中点（脚底锚点）不变缩放窗口，再 clamp 到工作区。"""
    anchor_x = old_x + old_w / 2.0
    anchor_y = old_y + old_h
    new_x = int(round(anchor_x - new_w / 2.0))
    new_y = int(round(anchor_y - new_h))
    return clamp_window_rect(new_x, new_y, new_w, new_h, bounds)


def min_percent_for_window(base_w, base_h,
                           minimum: int = PET_MIN_WINDOW) -> int:
    """该 100% 窗口尺寸下允许的最小缩放档位（缩放后两边都 >= minimum）。"""
    try:
        w, h = int(base_w), int(base_h)
    except (TypeError, ValueError):
        return PET_SCALE_MIN
    if w <= 0 or h <= 0:
        return PET_SCALE_MIN
    for pct in range(PET_SCALE_MIN, PET_SCALE_MAX + 1, PET_SCALE_STEP):
        win = scaled_window((w, h), pct / 100.0)
        if win[0] >= minimum and win[1] >= minimum:
            return pct
    return PET_SCALE_MAX


def zoom_result_status(pct, target_pct, final_pct, *, failed: bool) -> str:
    """缩放后台加载结果的处理：'accept' | 'revert' | 'discard'。

    失败结果只在仍是当前目标时回退；成功结果必须同时等于当前目标与
    最后一次防抖档位才替换，否则视为过期丢弃。
    """
    if failed:
        return "revert" if pct == target_pct else "discard"
    if pct == target_pct and pct == final_pct:
        return "accept"
    return "discard"


GESTURE_LATCH_MS = 800


class WheelGesture:
    """一次 Ctrl+滚轮缩放手势的矩形锁存。

    桌宠以脚底为锚点缩小，指针常在桌宠上半部；缩小后指针会落到新窗口
    之外。首次命中桌宠矩形后锁存起始矩形，超时前指针仍落在起始矩形内
    的后续滚轮继续消费，避免事件漏给下面的应用（如浏览器缩放）。
    """

    def __init__(self, timeout_ms: int = GESTURE_LATCH_MS):
        self.timeout_ms = int(timeout_ms)
        self._rect = None
        self._last_ms = None

    def reset(self) -> None:
        self._rect = None
        self._last_ms = None

    def hit(self, x: int, y: int, rect, now_ms: int) -> bool:
        now = int(now_ms)
        in_current = bool(rect) and point_in_rect(x, y, rect)
        latched = (self._rect is not None and self._last_ms is not None
                   and 0 <= now - self._last_ms <= self.timeout_ms)
        if latched:
            if in_current:
                # 手势进行中：保留起始（较大）矩形，只续期，避免换小后再次丢指针
                self._last_ms = now
                return True
            if point_in_rect(x, y, self._rect):
                self._last_ms = now
                return True
            return False
        if in_current:
            self._rect = tuple(rect)
            self._last_ms = now
            return True
        if self._rect is not None and self._last_ms is not None:
            self.reset()
        return False


def monitor_workarea(x: int, y: int) -> tuple[int, int, int, int] | None:
    """返回包含 (x, y) 的显示器工作区；非 Windows / 失败返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD),
                        ("rcMonitor", RECT),
                        ("rcWork", RECT),
                        ("dwFlags", wintypes.DWORD)]

        user32 = ctypes.windll.user32
        user32.MonitorFromPoint.argtypes = [POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p,
                                           ctypes.POINTER(MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        # MONITOR_DEFAULTTONEAREST = 2
        hmon = user32.MonitorFromPoint(POINT(int(x), int(y)), 2)
        if not hmon:
            return None
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            return None
        work = info.rcWork
        return (int(work.left), int(work.top),
                int(work.right), int(work.bottom))
    except Exception:
        return None


class WheelZoomHook:
    """Windows 低层鼠标钩子：桌宠矩形内 Ctrl+滚轮写入 pending 并消费该事件。

    回调只做消息过滤与坐标判断，不调用 Tk；主线程轮询 pending 处理。
    """

    WM_MOUSEWHEEL = 0x020A
    WH_MOUSE_LL = 14
    HC_ACTION = 0
    VK_CONTROL = 0x11

    def __init__(self, rect_getter: Callable[[], tuple[int, int, int, int] | None],
                 pending: list[int]):
        self._rect_getter = rect_getter
        self._pending = pending
        self._hook = None
        self._proc = None
        self._gesture = WheelGesture()

    @property
    def installed(self) -> bool:
        return self._hook is not None

    def install(self) -> bool:
        """安装钩子；成功返回 True。重复调用保持幂等。"""
        if sys.platform != "win32":
            return False
        if self._hook is not None:
            return True
        try:
            import ctypes
            from ctypes import wintypes

            class MSLLHOOKSTRUCT(ctypes.Structure):
                _fields_ = [("pt", wintypes.POINT),
                            ("mouseData", wintypes.DWORD),
                            ("flags", wintypes.DWORD),
                            ("time", wintypes.DWORD),
                            ("dwExtraInfo", ctypes.c_size_t)]

            LRESULT = ctypes.c_ssize_t
            HOOKPROC = ctypes.WINFUNCTYPE(
                LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.SetWindowsHookExW.argtypes = [
                ctypes.c_int, HOOKPROC, ctypes.c_void_p, wintypes.DWORD]
            user32.SetWindowsHookExW.restype = ctypes.c_void_p
            user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
            user32.UnhookWindowsHookEx.restype = wintypes.BOOL
            user32.CallNextHookEx.argtypes = [
                ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
            user32.CallNextHookEx.restype = LRESULT
            user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
            user32.GetAsyncKeyState.restype = ctypes.c_short
            user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            user32.GetCursorPos.restype = wintypes.BOOL

            def proc(ncode, wparam, lparam):
                if ncode == self.HC_ACTION and wparam == self.WM_MOUSEWHEEL:
                    try:
                        info = ctypes.cast(
                            lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                        if user32.GetAsyncKeyState(self.VK_CONTROL) & 0x8000:
                            rect = self._rect_getter()
                            pt = wintypes.POINT()
                            if (rect and user32.GetCursorPos(ctypes.byref(pt))
                                    and self._gesture.hit(
                                        pt.x, pt.y, rect, int(info.time))):
                                delta = ctypes.c_short(
                                    (info.mouseData >> 16) & 0xFFFF).value
                                if delta:
                                    self._pending.append(int(delta))
                                return 1
                        else:
                            self._gesture.reset()
                    except Exception:
                        pass
                return user32.CallNextHookEx(None, ncode, wparam, lparam)

            self._proc = HOOKPROC(proc)
            hook = user32.SetWindowsHookExW(
                self.WH_MOUSE_LL, self._proc, None, 0)
            if not hook:
                self._proc = None
                return False
            self._hook = hook
            return True
        except Exception:
            self._hook = None
            self._proc = None
            return False

    def close(self) -> None:
        hook, self._hook = self._hook, None
        if hook is not None and sys.platform == "win32":
            try:
                import ctypes
                user32 = ctypes.WinDLL("user32")
                user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
                user32.UnhookWindowsHookEx(hook)
            except Exception:
                pass
        self._proc = None
        self._gesture.reset()


__all__ = [
    "PET_SCALE_MIN", "PET_SCALE_MAX", "PET_SCALE_STEP", "PET_SCALE_DEFAULT",
    "WHEEL_DELTA", "PET_MIN_WINDOW", "GESTURE_LATCH_MS", "normalize_percent",
    "step_percent", "clamp_zoom", "percent_to_zoom", "zoom_to_percent",
    "scaled_window", "wheel_notches", "point_in_rect", "clamp_window_rect",
    "anchored_position", "min_percent_for_window", "zoom_result_status",
    "monitor_workarea", "WheelGesture", "WheelZoomHook",
]