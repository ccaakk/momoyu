# -*- coding: utf-8 -*-
"""core/taskbar_progress.py —— 任务栏按钮进度条与闪烁（仅 ctypes，不 import tkinter）。

职责：
    normalize_progress：把 0..1 进度归一化为千分比 (done, total)；非法 / 非有限值返回 None
    TaskbarProgress：封装 ITaskbarList3 的 SetProgressState / SetProgressValue；
        show(hwnd, fraction) 显示进度（fraction 为 None 显示绿色不确定态），clear(hwnd) 清除；
        COM 惰性初始化，非 Windows / hwnd 非法 / COM 失败一律静默 no-op；api 可注入假对象离线单测
    flash：user32.FlashWindowEx 闪烁任务栏按钮（FLASHW_TRAY | FLASHW_TIMERNOFG），
        同样支持注入 api
设计目标：
- 只操作调用方传入的 hwnd，不查找窗口、不依赖 taskbar_presence；所有调用都在拥有窗口的
  UI 线程（Tk 主线程）进行，COM 在该线程上按单线程套间初始化（已初始化时忽略返回值）。
- 不进导入时副作用：ctypes / COM 只在第一次真正使用时惰性创建。
"""

from __future__ import annotations

import math
import sys

# ---- 常量 ----
CLSID_TASKBAR_LIST = "{56FDF344-FD6D-11d0-958A-006097C9A090}"   # CLSID_TaskbarList
IID_ITASKBAR_LIST3 = "{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}"   # IID_ITaskbarList3
COINIT_APARTMENTTHREADED = 0x2      # CoInitializeEx 套间模型
CLSCTX_INPROC_SERVER = 0x1          # CoCreateInstance 上下文
VTABLE_HR_INIT = 3                  # ITaskbarList::HrInit
VTABLE_SET_PROGRESS_VALUE = 9        # ITaskbarList3::SetProgressValue
VTABLE_SET_PROGRESS_STATE = 10       # ITaskbarList3::SetProgressState
TBPF_NOPROGRESS = 0x0                # 清除进度
TBPF_INDETERMINATE = 0x1             # 绿色不确定态
TBPF_NORMAL = 0x2                    # 绿色确定进度
TBPF_ERROR = 0x4                     # 红色
TBPF_PAUSED = 0x8                    # 黄色
FLASHW_TRAY = 0x00000002             # 只闪烁任务栏按钮
FLASHW_TIMERNOFG = 0x0000000C        # 持续闪烁直到窗口回到前台
PROGRESS_SCALE = 1000                # 进度条千分比刻度


def _valid_hwnd(hwnd) -> int:
    """窗口句柄容错转换：非整数 / 非正数 / 布尔一律返回 0。"""
    if isinstance(hwnd, bool):
        return 0
    try:
        value = int(hwnd)
    except (TypeError, ValueError):
        return 0
    return value if value > 0 else 0


def normalize_progress(fraction) -> tuple[int, int] | None:
    """把 0..1 进度转成千分比 (done, total)；None / 非数值 / NaN / inf 返回 None。

    超出 [0, 1] 的值夹到边界；布尔值按非法处理（返回 None）。
    """
    if fraction is None or isinstance(fraction, bool):
        return None
    try:
        value = float(fraction)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    value = min(1.0, max(0.0, value))
    return (int(round(value * PROGRESS_SCALE)), PROGRESS_SCALE)


def _guid_struct(ct, text: str):
    """'{XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX}' -> ctypes GUID 结构实例。"""
    from ctypes import wintypes
    raw = str(text or "").strip("{}").replace("-", "")
    data1 = int(raw[0:8], 16)
    data2 = int(raw[8:12], 16)
    data3 = int(raw[12:16], 16)
    tail = bytes.fromhex(raw[16:32])

    class _GUID(ct.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ct.c_ubyte * 8)]

    guid = _GUID()
    guid.Data1 = data1
    guid.Data2 = data2
    guid.Data3 = data3
    for index, byte in enumerate(tail):
        guid.Data4[index] = byte
    return guid


class _ComApi:
    """真实 ITaskbarList3 封装：CoInitializeEx + CoCreateInstance + vtable 调用。"""

    def __init__(self):
        import ctypes
        self._ct = ctypes
        self._ptr = None
        self._vtable = None
        self._create()

    def _create(self) -> None:
        ct = self._ct
        ole32 = ct.windll.ole32
        try:
            ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
        except Exception:
            pass      # Tk 线程可能已初始化过 COM（同套间 / 其它套间都尝试兼容）
        clsid = _guid_struct(ct, CLSID_TASKBAR_LIST)
        iid = _guid_struct(ct, IID_ITASKBAR_LIST3)
        ptr = ct.c_void_p()
        hr = ole32.CoCreateInstance(ct.byref(clsid), None, CLSCTX_INPROC_SERVER,
                                    ct.byref(iid), ct.byref(ptr))
        if hr != 0 or not ptr.value:
            raise OSError(f"CoCreateInstance(ITaskbarList3) 失败：0x{hr & 0xFFFFFFFF:08X}")
        self._ptr = ptr
        self._vtable = ct.cast(ptr, ct.POINTER(ct.POINTER(ct.c_void_p)))[0]
        hr = self._invoke(VTABLE_HR_INIT, [ct.c_void_p])
        if hr != 0:
            raise OSError(f"ITaskbarList3::HrInit 失败：0x{hr & 0xFFFFFFFF:08X}")

    def _invoke(self, index: int, argtypes, *args) -> int:
        """按 vtable 下标调用 COM 方法；返回 HRESULT（有符号 32 位）。"""
        ct = self._ct
        address = self._vtable[index]
        if isinstance(address, ct.c_void_p):
            address = address.value
        if not address:
            raise OSError("ITaskbarList3 vtable 槽为空")
        proto = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *argtypes)
        return int(proto(int(address))(self._ptr, *args))

    def set_state(self, hwnd: int, state: int) -> int:
        """SetProgressState(hwnd, TBPFLAG)。"""
        ct = self._ct
        return self._invoke(VTABLE_SET_PROGRESS_STATE,
                            [ct.c_void_p, ct.c_int], hwnd, int(state))

    def set_value(self, hwnd: int, done: int, total: int) -> int:
        """SetProgressValue(hwnd, completed, total)。"""
        ct = self._ct
        return self._invoke(VTABLE_SET_PROGRESS_VALUE,
                            [ct.c_void_p, ct.c_ulonglong, ct.c_ulonglong],
                            hwnd, int(done), int(total))


class TaskbarProgress:
    """任务栏按钮进度条：show / clear；失败静默降级为 no-op。"""

    def __init__(self, *, api=None, platform: str | None = None):
        self._platform = sys.platform if platform is None else platform
        self._api = api
        self._failed = False

    def _ensure_api(self):
        """取注入 api 或惰性创建 COM 封装；非 Windows / 创建失败返回 None。"""
        if self._api is not None:
            return self._api
        if self._failed or not str(self._platform).startswith("win"):
            return None
        try:
            self._api = _ComApi()
        except Exception:
            self._failed = True
            return None
        return self._api

    def show(self, hwnd, fraction=None) -> bool:
        """显示进度：fraction 为 None 显示不确定态，否则显示绿色确定进度。"""
        handle = _valid_hwnd(hwnd)
        if handle <= 0:
            return False
        api = self._ensure_api()
        if api is None:
            return False
        scaled = normalize_progress(fraction)
        try:
            if scaled is None:
                api.set_state(handle, TBPF_INDETERMINATE)
                return True
            api.set_state(handle, TBPF_NORMAL)
            api.set_value(handle, scaled[0], scaled[1])
            return True
        except Exception:
            return False

    def clear(self, hwnd) -> bool:
        """清除进度条（TBPF_NOPROGRESS）。"""
        handle = _valid_hwnd(hwnd)
        if handle <= 0:
            return False
        api = self._ensure_api()
        if api is None:
            return False
        try:
            api.set_state(handle, TBPF_NOPROGRESS)
            return True
        except Exception:
            return False


def _default_flash_api():
    """真实 user32.FlashWindowEx 封装：返回 flash(hwnd, count, timeout_ms) -> bool。"""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    class _FLASHWINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND),
                    ("dwFlags", wintypes.DWORD), ("uCount", wintypes.UINT),
                    ("dwTimeout", wintypes.UINT)]

    user32.FlashWindowEx.argtypes = [ctypes.POINTER(_FLASHWINFO)]
    user32.FlashWindowEx.restype = wintypes.BOOL

    def flash(hwnd: int, count: int, timeout_ms: int) -> bool:
        info = _FLASHWINFO(cbSize=ctypes.sizeof(_FLASHWINFO), hwnd=hwnd,
                           dwFlags=FLASHW_TRAY | FLASHW_TIMERNOFG,
                           uCount=max(1, int(count)), dwTimeout=max(0, int(timeout_ms)))
        return bool(user32.FlashWindowEx(ctypes.byref(info)))
    return flash


def flash(hwnd, *, api=None, platform: str | None = None,
          count: int = 3, timeout_ms: int = 0) -> bool:
    """闪烁任务栏按钮直到窗口回到前台；api 为可调用 flash(hwnd, count, timeout_ms)。

    非 Windows / hwnd 非法 / 调用异常返回 False（静默降级）。
    """
    plat = sys.platform if platform is None else platform
    if not str(plat).startswith("win"):
        return False
    handle = _valid_hwnd(hwnd)
    if handle <= 0:
        return False
    try:
        call = api if api is not None else _default_flash_api()
        return bool(call(handle, int(count), int(timeout_ms)))
    except Exception:
        return False


__all__ = [
    "CLSID_TASKBAR_LIST", "IID_ITASKBAR_LIST3", "TBPF_NOPROGRESS",
    "TBPF_INDETERMINATE", "TBPF_NORMAL", "TBPF_ERROR", "TBPF_PAUSED",
    "FLASHW_TRAY", "FLASHW_TIMERNOFG", "PROGRESS_SCALE",
    "normalize_progress", "TaskbarProgress", "flash",
]