# -*- coding: utf-8 -*-
"""core/taskbar_expose.py —— 把 Tk 无边框窗口临时暴露成任务栏窗口（仅 ctypes，不 import tkinter）。

职责：
    appwindow_exstyle：扩展样式改写——加上 WS_EX_APPWINDOW、去掉 WS_EX_TOOLWINDOW（纯逻辑）
    is_taskbar_toggle_command / parse_hwnd：任务栏最小化 / 还原命令判断与 Tk 句柄解析（纯逻辑）
    frame_hwnd：取 Tk 窗口的 wrapper HWND（wm_frame → GetParent(winfo_id) → winfo_id）
    expose：改扩展样式并重新显示一次，让 Explorer 立刻挂上任务栏按钮（悬停缩略图即窗口自己
        的实时画面）；同时子类化 wrapper 的 WndProc，吞掉 SC_MINIMIZE / SC_RESTORE 并回调
        on_activate（点击任务栏按钮 = 唤出，不把面板最小化）
    Exposed.release：还原原 WndProc 与扩展样式并丢弃回调引用（幂等；窗口已销毁时静默）

设计目标：
- 不依赖 tkinter；user32 API 可注入 api 以便离线单测；非 Windows / hwnd 非法 / ctypes 异常
  一律返回 None，由调用方回退到占位窗方案（core.taskbar_presence）。
- 只拦截 SC_MINIMIZE / SC_RESTORE；WM_CLOSE（任务栏右键「关闭窗口」）原样交给 Tk，
  继续走窗口自己的 WM_DELETE_WINDOW 回调。
"""

from __future__ import annotations

import sys

# ---- 常量 ----
GWL_EXSTYLE = -20                # 扩展样式索引（GetWindowLongPtrW / SetWindowLongPtrW）
GWLP_WNDPROC = -4                # 窗口过程索引（SetWindowLongPtrW）
WS_EX_TOOLWINDOW = 0x00000080    # 工具窗：不出现在任务栏 / Alt+Tab
WS_EX_APPWINDOW = 0x00040000     # 强制出现在任务栏
EXSTYLE_MASK = 0xFFFFFFFF        # 扩展样式是 32 位 DWORD
WM_SYSCOMMAND = 0x0112           # 系统命令消息
SC_MINIMIZE = 0xF020             # 最小化（任务栏点击前台窗口的按钮时发出）
SC_RESTORE = 0xF120              # 还原（任务栏点击最小化窗口的按钮时发出）
SC_MASK = 0xFFF0                 # wParam 低 4 位是系统菜单命令的补充位
SW_HIDE = 0                      # ShowWindow：隐藏（让 Explorer 重算任务栏按钮）
SW_SHOWNA = 8                    # ShowWindow：按原样显示且不抢焦点


# ---- 纯逻辑 ----
def appwindow_exstyle(style) -> int:
    """扩展样式改写：加上 WS_EX_APPWINDOW、去掉 WS_EX_TOOLWINDOW，其余位保持不变。

    非法输入按 0 处理（结果只含 WS_EX_APPWINDOW）。
    """
    try:
        value = int(style)
    except (TypeError, ValueError):
        value = 0
    return (value | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW & EXSTYLE_MASK


def is_taskbar_toggle_command(wparam) -> bool:
    """wparam 是否任务栏点击发出的最小化 / 还原命令（SC_MINIMIZE / SC_RESTORE）。"""
    try:
        code = int(wparam) & SC_MASK
    except (TypeError, ValueError):
        return False
    return code in (SC_MINIMIZE, SC_RESTORE)


def parse_hwnd(text) -> int:
    """解析 Tk wm_frame() 的十六进制句柄（如 '0x00120001'）；空 / 非法 / 非正数返回 0。"""
    raw = str(text or "").strip()
    if not raw:
        return 0
    try:
        value = int(raw, 16)
    except ValueError:
        return 0
    return value if value > 0 else 0


# ---- user32 封装（可注入假对象）----
class _User32:
    """expose 用到的 user32 调用集合；默认接真实 DLL，测试可换成同接口的假对象。"""

    def __init__(self, ctypes_mod, *, get_long, set_long, show_window,
                 call_proc, get_parent, proc_type):
        self._ct = ctypes_mod
        self._get_long = get_long
        self._set_long = set_long
        self._show_window = show_window
        self._call_proc = call_proc
        self._get_parent = get_parent
        self._proc_type = proc_type

    def get_long(self, hwnd: int, index: int) -> int:
        """读窗口样式类数值（GetWindowLongPtrW）；失败返回 0。"""
        return int(self._get_long(hwnd, index) or 0)

    def set_long(self, hwnd: int, index: int, value: int) -> int:
        """写窗口样式类数值（SetWindowLongPtrW）；返回旧值（失败为 0）。"""
        return int(self._set_long(hwnd, int(index), int(value)) or 0)

    def show_window(self, hwnd: int, command: int) -> None:
        """ShowWindow(hwnd, command)。"""
        self._show_window(hwnd, command)

    def call_window_proc(self, proc: int, hwnd, msg, wparam, lparam) -> int:
        """CallWindowProcW：把消息转发给原 WndProc 并返回其结果。"""
        return int(self._call_proc(proc, hwnd, msg, wparam, lparam) or 0)

    def parent(self, hwnd: int) -> int:
        """GetParent(hwnd)：取父窗口句柄（wrapper）；无父窗口返回 0。"""
        return int(self._get_parent(hwnd) or 0)

    def wndproc_type(self):
        """返回 WndProc 回调类型（ctypes.WINFUNCTYPE(...)）。"""
        return self._proc_type

    def set_wndproc(self, hwnd: int, proc) -> int:
        """写入窗口过程并返回旧值：proc 为 ctypes 回调（安装）或原过程整数（还原）。"""
        value = proc if isinstance(proc, int) else self._ct.cast(proc, self._ct.c_void_p).value
        return self.set_long(hwnd, GWLP_WNDPROC, int(value or 0))


def _default_api() -> _User32:
    """惰性构造真实 user32 封装；64 位用 SetWindowLongPtrW，32 位回退 SetWindowLongW。"""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    pointer = hasattr(user32, "SetWindowLongPtrW")
    long_type = ctypes.c_ssize_t if pointer else ctypes.c_long
    get_long = user32.GetWindowLongPtrW if pointer else user32.GetWindowLongW
    set_long = user32.SetWindowLongPtrW if pointer else user32.SetWindowLongW
    get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    get_long.restype = long_type
    set_long.argtypes = [wintypes.HWND, ctypes.c_int, long_type]
    set_long.restype = long_type
    show = user32.ShowWindow
    show.argtypes = [wintypes.HWND, ctypes.c_int]
    show.restype = wintypes.BOOL
    call = user32.CallWindowProcW
    call.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                     wintypes.WPARAM, wintypes.LPARAM]
    call.restype = wintypes.LPARAM
    parent = user32.GetParent
    parent.argtypes = [wintypes.HWND]
    parent.restype = wintypes.HWND
    proc_type = ctypes.WINFUNCTYPE(wintypes.LPARAM, wintypes.HWND, wintypes.UINT,
                                   wintypes.WPARAM, wintypes.LPARAM)
    return _User32(ctypes, get_long=get_long, set_long=set_long, show_window=show,
                   call_proc=call, get_parent=parent, proc_type=proc_type)


def frame_hwnd(owner, *, api=None, platform: str | None = None) -> int:
    """取 Tk 窗口的 wrapper HWND：wm_frame() → GetParent(winfo_id()) → winfo_id()。

    仅 Windows 生效；owner 缺方法 / 句柄非法时返回 0（调用方回退占位窗方案）。
    """
    plat = sys.platform if platform is None else platform
    if not str(plat).startswith("win"):
        return 0
    try:
        frame = parse_hwnd(owner.wm_frame())
    except Exception:
        frame = 0
    if frame:
        return frame
    try:
        child = int(owner.winfo_id())
    except Exception:
        child = 0
    if child <= 0:
        return 0
    try:
        win = api if api is not None else _default_api()
        parent = win.parent(child)
    except Exception:
        parent = 0
    return parent if parent > 0 else child


def expose(hwnd, *, on_activate, api=None, platform: str | None = None):
    """把 hwnd 窗口暴露成任务栏窗口；返回 Exposed 句柄，失败 / 非 Windows 返回 None。

    on_activate：任务栏点击发出的 SC_MINIMIZE / SC_RESTORE 被拦截时的回调（在 WndProc 里
    调用，只做轻量调度，不做 Tk 操作）。任一步失败都会还原已做的改动并返回 None。
    """
    plat = sys.platform if platform is None else platform
    if not str(plat).startswith("win") or not callable(on_activate):
        return None
    try:
        handle = int(hwnd or 0)
    except (TypeError, ValueError):
        handle = 0
    if handle <= 0:
        return None
    try:
        win = api if api is not None else _default_api()
        style = win.get_long(handle, GWL_EXSTYLE)
    except Exception:
        return None
    exposed = Exposed(win, handle, on_activate, style=style)
    if not exposed.install():
        return None
    try:
        win.set_long(handle, GWL_EXSTYLE, appwindow_exstyle(style))
        win.show_window(handle, SW_HIDE)
        win.show_window(handle, SW_SHOWNA)
    except Exception:
        exposed.release()
        return None
    return exposed


class Exposed:
    """被暴露成任务栏窗口的 Win32 窗口：持有 WndProc 子类回调，release 时还原。"""

    def __init__(self, win, hwnd: int, on_activate, *, style: int | None = None):
        self._win = win
        self.hwnd = int(hwnd)
        self._on_activate = on_activate
        self._orig_proc = 0
        self._orig_style = style
        self._proc_cb = None
        self._released = False

    def install(self) -> bool:
        """子类化 wrapper 的 WndProc；失败返回 False（此时尚未改动窗口样式）。"""
        try:
            callback = self._win.wndproc_type()(self._wndproc)
            orig = self._win.set_wndproc(self.hwnd, callback)
        except Exception:
            return False
        if not orig:
            return False
        self._proc_cb = callback
        self._orig_proc = int(orig)
        return True

    def release(self) -> None:
        """还原原 WndProc 与扩展样式并丢弃回调引用；幂等，窗口已销毁时静默。"""
        if self._released:
            return
        self._released = True
        orig, self._orig_proc = self._orig_proc, 0
        if orig:
            try:
                self._win.set_wndproc(self.hwnd, orig)
            except Exception:
                pass
        self._proc_cb = None
        style, self._orig_style = self._orig_style, None
        if style is not None:
            try:
                self._win.set_long(self.hwnd, GWL_EXSTYLE, style)
            except Exception:
                pass

    @staticmethod
    def dispatch(msg, wparam) -> str:
        """纯判断：WM_SYSCOMMAND 下的 SC_MINIMIZE / SC_RESTORE 返回 'activate'，其余 'forward'。"""
        try:
            toggle = int(msg) == WM_SYSCOMMAND and is_taskbar_toggle_command(wparam)
        except (TypeError, ValueError):
            toggle = False
        return "activate" if toggle else "forward"

    def _wndproc(self, hwnd, msg, wparam, lparam):
        """WndProc 子类：任务栏最小化 / 还原命令改为 on_activate 并吞掉，其余转发原过程。"""
        if self.dispatch(msg, wparam) == "activate":
            try:
                self._on_activate()
            except Exception:
                pass
            return 0
        try:
            return self._win.call_window_proc(
                self._orig_proc, hwnd, msg, wparam, lparam)
        except Exception:
            return 0