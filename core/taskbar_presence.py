# -*- coding: utf-8 -*-
"""core/taskbar_presence.py —— Windows 任务栏按钮：占位窗、点击唤出悬浮窗与关闭。

职责：
    configure_process：设置进程 AppUserModelID，任务栏按应用（而非 python.exe）分组
    TaskbarPresence：1×1 不可见普通 Toplevel 占位窗，拥有任务栏按钮；任务栏点击
        （还原）时唤出悬浮窗或已登记的确认面板并立刻重新最小化；右键「关闭窗口」
        有登记对象时交给它处理，否则走应用自己的 _quit
    claim / release：确认面板等窗口登记期间，任务栏按钮代表该窗口——Windows 下先把登记
        窗口自己暴露成任务栏窗口（core.taskbar_expose：悬停缩略图即该窗口实时画面，
        点击仍只唤出不最小化），占位窗 withdraw 让出按钮；暴露失败沿用占位窗 + 标题；
        释放后延后到 after_idle 恢复占位窗（紧随其后的登记会取消它）
    reveal_floating：把隐身 / 贴边收起的悬浮窗恢复正常显示并聚焦（不做隐藏切换）
依赖 tkinter；不 import work_timer 模块级（ALPHA_NORMAL 在函数内延迟读取，避免循环导入），
不修改悬浮窗、桌宠、贴边与配置逻辑；非 Windows 全部空操作。
"""

from __future__ import annotations

import sys
import tkinter as tk

import core.app_icon as app_icon  # 应用窗口图标
import core.taskbar_expose as taskbar_expose  # 把登记窗口暴露成任务栏窗口（悬停缩略图 / 拦截最小化）
import core.taskbar_progress as taskbar_progress  # 任务栏进度条（ITaskbarList3）与闪烁（FlashWindowEx）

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


class ExposeHandoff:
    """登记窗口的任务栏暴露：把 owner 窗口暴露成任务栏窗口（悬停缩略图即它自己的画面）、
    让占位窗 withdraw 让出按钮、释放或 owner 销毁后延后恢复占位窗。"""

    def __init__(self, presence):
        self._presence = presence
        self.handle = None          # core.taskbar_expose.Exposed 句柄
        self.owner = None           # 被暴露的登记窗口（悬停缩略图由它渲染）
        self._restore_id = None     # 延后恢复占位窗的 after_idle id
        self._closed = False

    @property
    def active(self) -> bool:
        """当前是否有一个登记窗口正持有任务栏按钮。"""
        return self.handle is not None

    def is_owner(self, owner) -> bool:
        """owner 是否就是当前被暴露的窗口。"""
        return owner is not None and self.owner is owner

    def take(self, owner) -> bool:
        """为 owner 建立暴露；成功让占位窗 withdraw，失败恢复可能被 withdraw 的占位窗。"""
        self.cancel_restore()
        self.drop()
        handle = self._open(owner)
        if handle is None:
            self._restore_if_withdrawn()
            return False
        self.handle, self.owner = handle, owner
        self._withdraw()
        try:
            owner.bind("<Destroy>", self._on_owner_destroy, add="+")
        except Exception:
            pass
        return True

    def drop(self) -> bool:
        """释放暴露句柄（还原 owner 的 WndProc 与扩展样式）；返回此前是否在暴露。"""
        handle, self.handle = self.handle, None
        self.owner = None
        if handle is None:
            return False
        try:
            handle.release()
        except Exception as exc:
            _warn(f"还原任务栏窗口失败：{exc}")
        return True

    def schedule_restore(self) -> None:
        """延后到 after_idle 恢复占位窗（紧随其后的 take 会取消它，避免按钮闪一下）。"""
        if self._closed or self._restore_id is not None:
            return
        try:
            self._restore_id = self._presence.app.root.after_idle(self.run_restore)
        except Exception:
            self._restore_id = None
            self._presence._restore_anchor()

    def run_restore(self) -> None:
        """执行延后恢复；若期间又来了新登记 / 暴露还在则不动占位窗。"""
        self._restore_id = None
        presence = self._presence
        if (self._closed or presence._closed
                or presence._claim_owner is not None or self.active):
            return
        presence._restore_anchor()

    def cancel_restore(self) -> None:
        """取消延后恢复占位窗的 after_idle 回调。"""
        aid, self._restore_id = self._restore_id, None
        if aid is not None:
            try:
                self._presence.app.root.after_cancel(aid)
            except Exception:
                pass

    def shutdown(self) -> None:
        """占位窗销毁：停止恢复并把暴露句柄还掉（窗口可能已失效，静默）。"""
        self._closed = True
        self.cancel_restore()
        self.drop()

    def _open(self, owner):
        """把 owner 暴露成任务栏窗口；取不到句柄 / 失败返回 None。"""
        try:
            hwnd = taskbar_expose.frame_hwnd(owner)
            if not hwnd:
                return None
            return taskbar_expose.expose(
                hwnd, on_activate=self._presence._on_exposed_activate)
        except Exception as exc:
            _warn(f"暴露任务栏窗口失败：{exc}")
            return None

    def _withdraw(self) -> None:
        """让占位窗 withdraw，让出唯一的任务栏按钮（避免两个按钮 / 两个缩略图）。"""
        anchor = self._presence.anchor
        if anchor is None:
            return
        try:
            if anchor.winfo_exists() and anchor.state() != "withdrawn":
                anchor.withdraw()
        except (tk.TclError, AttributeError):
            pass

    def _restore_if_withdrawn(self) -> None:
        """占位窗处于 withdraw（此前被暴露让出按钮）时立即恢复它。"""
        anchor = self._presence.anchor
        if anchor is None:
            return
        try:
            withdrawn = anchor.state() == "withdrawn"
        except (tk.TclError, AttributeError):
            return
        if withdrawn:
            self.cancel_restore()
            self._presence._restore_anchor()

    def _on_owner_destroy(self, event=None) -> None:
        """暴露中的 owner 被销毁（未走 release，如随 grab 模态窗一起销毁）：回收并恢复占位窗。"""
        owner = self.owner
        if owner is None:
            return
        if event is not None and getattr(event, "widget", None) is not owner:
            return      # 子控件销毁事件也会冒到 owner 的绑定上
        presence = self._presence
        if presence._claim_owner is owner:
            presence._claim_owner = None
            presence._claim_activate = None
            presence._claim_close = None
            presence._claim_gen += 1
        presence._cancel_close()
        self.drop()
        presence._apply_title()
        presence._apply_progress()
        self.schedule_restore()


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
        self._close_id = None
        self._close_pending = False
        self._claim_owner = None   # 当前占用任务栏按钮的窗口（如确认面板）
        self._claim_gen = 0        # 登记代次：防过期右键关闭误作用到新窗口
        self._claim_title = ANCHOR_TITLE
        self._claim_activate = None
        self._claim_close = None
        self._handoff = ExposeHandoff(self)   # 把登记窗口暴露成任务栏窗口（悬停缩略图）
        self._progress = (False, None)    # (是否显示进度, 0..1 或 None=不确定态)
        self._progress_used = False       # 是否调用过 show_progress / clear_progress
        self._progress_api = taskbar_progress.TaskbarProgress(platform=self._platform)
        self._suffix = ""                 # 无登记窗口时附加到占位窗标题的进度提示后缀
        self._click_hook = None           # 无登记窗口时点击任务栏按钮的优先处理回调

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
        self._apply_title()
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
        self._apply_progress()

    def _minimize_anchor(self) -> None:
        """确保占位窗处于最小化（任务栏按钮保留、屏幕上不可见、不抢焦点）。

        占位窗被 withdraw 让出按钮给暴露窗口时跳过（它已不在任务栏上）。
        """
        if self._handoff.active:
            return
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

    def _on_exposed_activate(self) -> None:
        """暴露中的登记窗口被任务栏点击（WndProc 拦下的最小化 / 还原命令）：合并调度一次唤出。"""
        if self._closed or self._closing or self._pending:
            return
        if self._handoff.owner is None:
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
        activate = self._claim_activate if self._claim_owner is not None else None
        try:
            if callable(activate):
                try:
                    activate()
                except Exception as exc:
                    _warn(f"唤出任务栏登记窗口失败：{exc}")
                    reveal_floating(self.app)
            elif not self._run_click_hook():
                reveal_floating(self.app)
        finally:
            self._minimize_anchor()

    def _run_click_hook(self) -> bool:
        """无登记窗口时调用点击钩子；钩子返回真表示已处理，不再唤出悬浮窗。"""
        hook = self._click_hook
        if not callable(hook):
            return False
        try:
            return bool(hook())
        except Exception as exc:
            _warn(f"任务栏点击钩子失败：{exc}")
            return False

    def _on_close(self) -> None:
        """任务栏右键「关闭窗口」：交给登记窗口处理，否则走应用自己的 _quit。"""
        if self._closing or self._closed:
            return
        if self._claim_owner is not None:
            self._schedule_close()
            return
        self._closing = True
        self._cancel_timers()
        try:
            self.app._quit()
        except Exception as exc:
            self._closing = False
            _warn(f"关闭应用失败：{exc}")

    def _on_destroy(self, event=None) -> None:
        """占位窗随主窗销毁（退出）后停止响应后续事件并释放暴露句柄。"""
        if event is not None and event.widget is not self.anchor:
            return
        self._closed = True
        self._cancel_timers()
        self._handoff.shutdown()
        self._claim_owner = None
        self._claim_activate = None
        self._claim_close = None
        self._claim_gen += 1

    def _cancel_timers(self) -> None:
        self._pending = False
        self._cancel_close()
        self._cancel_ready()
        self._handoff.cancel_restore()
        aid, self._pending_id = self._pending_id, None
        if aid is not None:
            try:
                self.app.root.after_cancel(aid)
            except Exception:
                pass

    def _cancel_ready(self) -> None:
        """取消挂起的预热回调（避免旧的 _mark_ready 乱序执行）。"""
        aid, self._ready_id = self._ready_id, None
        if aid is not None:
            try:
                self.app.root.after_cancel(aid)
            except Exception:
                pass

    # ---- 任务栏进度 / 闪烁 / 标题后缀 / 点击钩子 ----
    def button_hwnd(self) -> int:
        """当前持有任务栏按钮的窗口句柄：暴露中的登记窗口优先，否则占位窗；取不到返回 0。"""
        if self._handoff.active and self._handoff.owner is not None:
            hwnd = taskbar_expose.frame_hwnd(self._handoff.owner,
                                             platform=self._platform)
            if hwnd:
                return hwnd
        anchor = self.anchor
        if anchor is None:
            return 0
        return taskbar_expose.frame_hwnd(anchor, platform=self._platform)

    def show_progress(self, fraction=None) -> None:
        """在任务栏按钮上显示进度：fraction 为 0..1 绿色确定进度，None 为不确定态。"""
        self._progress_used = True
        self._progress = (True, fraction)
        self._apply_progress()

    def clear_progress(self) -> None:
        """清除任务栏按钮上的进度条。"""
        if not self._progress_used:
            return
        self._progress = (False, None)
        self._apply_progress()

    def _apply_progress(self) -> None:
        """把记住的进度目标应用到当前持有任务栏按钮的窗口（窗口切换后重新调用）。"""
        if not self._progress_used or self._closed:
            return
        hwnd = self.button_hwnd()
        if not hwnd:
            return
        shown, fraction = self._progress
        if shown:
            self._progress_api.show(hwnd, fraction)
        else:
            self._progress_api.clear(hwnd)

    def flash(self, count: int = 3) -> bool:
        """闪烁任务栏按钮直到应用回到前台；非 Windows / 取不到窗口返回 False。"""
        hwnd = self.button_hwnd()
        if not hwnd:
            return False
        return taskbar_progress.flash(hwnd, count=count, platform=self._platform)

    def set_status_suffix(self, text) -> None:
        """设置无登记窗口时附加到占位窗标题（悬停提示）的后缀；有登记窗口时不显示。"""
        self._suffix = str(text or "")
        self._apply_title()

    def set_click_hook(self, callback) -> None:
        """设置无登记窗口时任务栏点击的优先回调（返回真 = 已处理，不唤出悬浮窗）；None 取消。"""
        self._click_hook = callback if callable(callback) else None

    # ---- 任务栏按钮登记（确认面板等）----
    def claim(self, owner, *, title: str = ANCHOR_TITLE,
              activate=None, close=None) -> int:
        """登记当前占用任务栏按钮的窗口；返回登记代次（无效时返回 0）。

        同一 owner 重复登记只更新标题与回调；新 owner 会取消旧窗口挂起的关闭并尝试把它
        暴露成任务栏窗口（悬停缩略图显示 owner 画面）；暴露失败沿用占位窗标题方案。
        """
        if self._closed or owner is None:
            return 0
        self._cancel_close()
        changed = self._claim_owner is not owner
        self._claim_owner = owner
        self._claim_gen += 1
        self._claim_title = str(title or ANCHOR_TITLE)
        self._claim_activate = activate
        self._claim_close = close
        if changed:
            self._handoff.take(owner)
        self._apply_title()
        self._apply_progress()
        return self._claim_gen

    def release(self, owner) -> bool:
        """释放登记（仅 owner 匹配时）；恢复默认标题与悬浮窗唤出行为。

        暴露过 owner 时先还原其 WndProc / 扩展样式，并把占位窗恢复延后到 after_idle
        （紧随其后的 claim 会取消它，避免换面板 / 换样式时任务栏按钮闪一下）。
        """
        if owner is None or owner is not self._claim_owner:
            return False
        was_exposed = self._handoff.is_owner(owner)
        self._claim_owner = None
        self._claim_activate = None
        self._claim_close = None
        self._claim_gen += 1
        self._cancel_close()
        if was_exposed:
            self._handoff.drop()
        self._apply_title()
        self._apply_progress()
        if was_exposed:
            self._handoff.schedule_restore()
        return True

    def _restore_anchor(self) -> None:
        """恢复占位窗任务栏按钮：deiconify → iconify → 预热，期间忽略 Map / FocusIn 激活事件。"""
        self._cancel_ready()
        self._ready = False
        anchor = self.anchor
        if anchor is None:
            self._ready = True
            return
        try:
            anchor.deiconify()
            anchor.iconify()
        except (tk.TclError, AttributeError):
            pass
        try:
            self._ready_id = self.app.root.after(READY_DELAY_MS, self._mark_ready)
        except Exception:
            self._ready_id = None
            self._ready = True
        self._apply_progress()

    def _apply_title(self) -> None:
        title = (self._claim_title
                 if self._claim_owner is not None
                 else ANCHOR_TITLE + self._suffix)
        anchor = self.anchor
        if anchor is None:
            return
        try:
            anchor.title(title)
        except (tk.TclError, AttributeError):
            pass

    def _schedule_close(self) -> None:
        """合并一次登记窗口的关闭；捕获 owner/代次，过期则不执行。"""
        if self._close_pending or self._closed:
            return
        self._close_pending = True
        owner, gen = self._claim_owner, self._claim_gen

        def run():
            self._run_close(owner, gen)

        try:
            self._close_id = self.app.root.after_idle(run)
        except Exception:
            self._close_id = None
            self._close_pending = False
            self._run_close(owner, gen)

    def _run_close(self, owner, gen) -> None:
        self._close_id = None
        self._close_pending = False
        if (self._closed or self._closing
                or owner is None or owner is not self._claim_owner
                or gen != self._claim_gen):
            return
        callback = self._claim_close
        if not callable(callback):
            return
        try:
            callback()
        except Exception as exc:
            _warn(f"任务栏关闭登记窗口失败：{exc}")

    def _cancel_close(self) -> None:
        self._close_pending = False
        aid, self._close_id = self._close_id, None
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