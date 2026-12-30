# -*- coding: utf-8 -*-
"""core/taskbar_presence.py —— Windows 任务栏按钮：占位窗、点击唤出悬浮窗与关闭。

职责：
    configure_process：设置进程 AppUserModelID，任务栏按应用（而非 python.exe）分组
    TaskbarPresence：1×1 不可见普通 Toplevel 占位窗，拥有任务栏按钮；任务栏点击
        （还原）时唤出悬浮窗并立刻重新最小化；右键「关闭窗口」走应用自己的 _quit
    reveal_floating：把隐身 / 贴边收起的悬浮窗恢复正常显示并聚焦（不做隐藏切换）
依赖 tkinter；不 import work_timer 模块级（ALPHA_NORMAL 在函数内延迟读取，避免循环导入），
不修改悬浮窗、桌宠、贴边与配置逻辑；非 Windows 全部空操作。
"""

from __future__ import annotations

import sys
import tkinter as tk

import core.app_icon as app_icon

APP_USER_MODEL_ID = "Momoyu.WorkTimer"   # Windows 任务栏分组标识（exe 升级换路径后仍归同一应用）
ANCHOR_TITLE = "WorkTimer"              # 占位窗标题（任务栏悬停提示）
READY_DELAY_MS = 200                    # 创建后忽略激活事件的时长，避免启动时误唤出
OFFSCREEN_MARGIN = 200                  # 占位窗放到屏幕外时的额外偏移


def _warn(message: str) -> None:
    """打印任务栏降级告警（无控制台时静默）。"""
    try:
        print("warning: " + message, file=sys.stderr)
    except Exception:
        pass


def configure_process(app_id: str = APP_USER_MODEL_ID, *,
                      platform: str | None = None, api=None) -> bool:
    """设置当前进程的 AppUserModelID（仅 Windows 生效，失败不抛异常）。

    app_id 为空 / 非字符串直接返回 False；api 可注入（需提供
    SetCurrentProcessExplicitAppUserModelID）用于离线测试。
    """
    plat = sys.platform if platform is None else platform
    if not str(plat).startswith("win"):
        return False
    if not isinstance(app_id, str) or not app_id.strip():
        return False
    try:
        if api is None:
            import ctypes
            api = ctypes.windll.shell32
        fn = api.SetCurrentProcessExplicitAppUserModelID
        try:
            import ctypes
            fn.argtypes = [ctypes.c_wchar_p]
            fn.restype = ctypes.c_long
        except Exception:
            pass      # 注入的测试桩不需要 argtypes
        return fn(app_id) == 0
    except Exception as exc:
        _warn(f"设置 AppUserModelID 失败：{exc}")
        return False


def _alpha_normal() -> float:
    """悬浮窗正常显示时的 alpha（延迟读取 work_timer，避免循环导入）。"""
    import work_timer
    return work_timer.ALPHA_NORMAL


def _apply_reveal(app) -> bool:
    """展开贴边收缩 / 取消隐身；有实际改动返回 True。"""
    changed = False
    if getattr(app, "dock_edge", None) and not getattr(app, "dock_expanded", False):
        try:
            app._expand_dock()
            changed = True
        except Exception as exc:
            _warn(f"展开贴边悬浮窗失败：{exc}")
    if getattr(app, "hidden", False):
        app.hidden = False
        try:
            app.root.attributes("-alpha", _alpha_normal())
            changed = True
        except Exception as exc:
            _warn(f"恢复悬浮窗透明度失败：{exc}")
    return changed


def reveal_floating(app) -> bool:
    """唤出悬浮窗：贴边收起先展开，隐身恢复不透明，然后抬到最前并聚焦。

    主窗已销毁或当前有模态窗口持 grab（_modal_active）时不动作并返回 False；
    只唤出，不把已显示的悬浮窗隐藏（不调用 _toggle_hide，避免被双击保护吞掉）。
    """
    root = getattr(app, "root", None)
    try:
        if root is None or not root.winfo_exists():
            return False
        if app._modal_active():
            return False
    except Exception:
        return False
    changed = _apply_reveal(app)
    try:
        root.lift()
        root.focus_force()
    except Exception:
        return changed
    return True


class TaskbarPresence:
    """任务栏占位窗：普通 Toplevel 持有任务栏按钮，点击只负责唤出悬浮窗。"""

    def __init__(self, app, *, platform: str | None = None):
        self.app = app
        self._platform = sys.platform if platform is None else platform
        self.anchor: tk.Toplevel | None = None
        self._ready = False        # 启动预热完成前忽略激活事件
        self._pending = False      # 已排队一次 after_idle 唤出
        self._closing = False      # 已从任务栏发起退出，防止重复 _quit
        self._closed = False       # 占位窗已销毁
        self._ready_id = None
        self._pending_id = None

    def start(self) -> bool:
        """创建占位窗并最小化；失败返回 False（应用照常运行）。"""
        if not str(self._platform).startswith("win"):
            return False
        try:
            anchor = tk.Toplevel(self.app.root)
        except Exception as exc:
            _warn(f"创建任务栏占位窗失败：{exc}")
            return False
        self.anchor = anchor
        self._configure_anchor(anchor, self.app.root)
        anchor.protocol("WM_DELETE_WINDOW", self._on_close)
        for sequence, handler in (("<Map>", self._on_activate),
                                  ("<FocusIn>", self._on_activate),
                                  ("<Destroy>", self._on_destroy)):
            try:
                anchor.bind(sequence, handler)
            except tk.TclError:
                pass
        try:
            anchor.update_idletasks()
            anchor.iconify()
            self._ready_id = self.app.root.after(READY_DELAY_MS, self._mark_ready)
        except tk.TclError:
            self._ready = True
        return True

    @staticmethod
    def _configure_anchor(anchor: tk.Toplevel, root) -> None:
        """占位窗外观：1×1、透明、屏幕外、普通窗口、应用图标。"""
        anchor.title(ANCHOR_TITLE)
        anchor.resizable(False, False)
        try:
            anchor.transient("")
            anchor.attributes("-topmost", False)
            anchor.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        x = root.winfo_screenwidth() + OFFSCREEN_MARGIN
        anchor.geometry(f"1x1+{x}+{OFFSCREEN_MARGIN}")
        app_icon.apply_window_icon(anchor)

    def _mark_ready(self) -> None:
        self._ready_id = None
        self._ready = True
        self._minimize_anchor()

    def _minimize_anchor(self) -> None:
        """确保占位窗处于最小化（任务栏按钮保留、屏幕上不可见、不抢焦点）。"""
        anchor = self.anchor
        if anchor is None:
            return
        try:
            if anchor.winfo_exists() and anchor.state() != "iconic":
                anchor.iconify()
        except tk.TclError:
            pass

    def _on_activate(self, _event=None) -> None:
        """任务栏点击 / 还原占位窗：合并调度一次唤出（预热期间与最小化态忽略）。"""
        if self._closed or self._closing or not self._ready or self._pending:
            return
        try:
            if self.anchor is None or self.anchor.state() != "normal":
                return      # 最小化过程中残留的 Map / FocusIn 不算点击
        except tk.TclError:
            return
        self._pending = True
        try:
            self._pending_id = self.app.root.after_idle(self._run_reveal)
        except Exception:
            self._pending = False

    def _run_reveal(self) -> None:
        self._pending_id = None
        self._pending = False
        if self._closed or self._closing:
            return
        reveal_floating(self.app)
        self._minimize_anchor()

    def _on_close(self) -> None:
        """任务栏右键「关闭窗口」：走应用自己的 _quit，退出整个应用。"""
        if self._closing or self._closed:
            return
        self._closing = True
        self._cancel_timers()
        try:
            self.app._quit()
        except Exception as exc:
            self._closing = False
            _warn(f"关闭应用失败：{exc}")

    def _on_destroy(self, event=None) -> None:
        """占位窗随主窗销毁（退出）后停止响应后续事件。"""
        if event is not None and event.widget is not self.anchor:
            return
        self._closed = True
        self._cancel_timers()

    def _cancel_timers(self) -> None:
        self._pending = False
        for attr in ("_ready_id", "_pending_id"):
            aid = getattr(self, attr)
            setattr(self, attr, None)
            if aid is not None:
                try:
                    self.app.root.after_cancel(aid)
                except Exception:
                    pass


def install(app, *, platform: str | None = None):
    """为应用安装任务栏占位窗；非 Windows 返回 None，已安装则返回现有实例。

    同时给主窗设置应用图标（普通对话框由 window_policy.make_normal_window 统一设置）。
    占位窗保存在 app._taskbar_presence 上，避免被垃圾回收。
    """
    plat = sys.platform if platform is None else platform
    if not str(plat).startswith("win"):
        return None
    existing = getattr(app, "_taskbar_presence", None)
    if isinstance(existing, TaskbarPresence):
        return existing
    app_icon.apply_window_icon(app.root)
    presence = TaskbarPresence(app, platform=plat)
    if not presence.start():
        return None
    app._taskbar_presence = presence
    return presence