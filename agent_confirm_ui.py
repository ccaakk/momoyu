# -*- coding: utf-8 -*-
"""权限确认面板（Tk）：在桌宠旁弹出无边框确认卡片，把用户的允许 / 拒绝 / 交给原生框写回协议。

设计目标：
- 只依赖 tkinter 与 settings_theme；不 import work_timer，不做任何网络请求。
- 安全：不绑 Enter 允许、不 focus_force、不 grab_set；Esc / 关闭按钮 = 交给 Claude Code 原生确认框；
  写入失败时保留当前条目并显示错误，不会自动放行。
- 队列：(created_ts, id) FIFO；当前展示项不被新请求替换；过期 / 消失自动切下一条并尽力 defer。
- 跟随桌宠：每 250ms 重新定位到桌宠旁；桌宠关闭 / 不可见时挂起（当前请求 defer）并销毁面板。
- 模态兼容：若 root.grab_current() 存在（如设置窗口 grab_set），面板以该窗口为 master 保证可点击。
"""

from __future__ import annotations

import time
import tkinter as tk

import agent_sessions  # 会话短 id（面板副标题用）
import settings_theme as theme  # 设置窗口配色与控件工厂

# 面板尺寸与定位常量
PANEL_WIDTH = 380
PANEL_GAP = 12
PANEL_MARGIN = 8
PANEL_DETAIL_LINES = 5
# 跟随桌宠 / 刷新队列的间隔（毫秒）
TICK_MS = 250
# 决定取值（与 agent_permission.DECISIONS 一致）
DECISIONS = ("allow", "deny", "defer")
# 文案
TITLE_TEXT = "Claude Code 需要你确认"
FOOTER_TEXT = "只对这一次生效；关闭或超时将交给 Claude Code 原生确认框。"


def _clamp(value: int, low: int, high: int) -> int:
    """把 value 夹进 [low, high]；区间非法时返回 low。"""
    if high < low:
        return low
    return max(low, min(high, value))


def _panel_position(pet_x: int, pet_y: int, pet_w: int, pet_h: int,
                    panel_w: int, panel_h: int, screen_w: int,
                    screen_h: int) -> tuple[int, int]:
    """计算面板左上角：优先桌宠右侧 12px，其次左侧 / 上方 / 下方，最后夹进屏幕。"""
    max_x = max(PANEL_MARGIN, screen_w - panel_w - PANEL_MARGIN)
    max_y = max(PANEL_MARGIN, screen_h - panel_h - PANEL_MARGIN)
    mid_x = pet_x + (pet_w - panel_w) // 2
    mid_y = pet_y + (pet_h - panel_h) // 2
    candidates = (
        (pet_x + pet_w + PANEL_GAP, mid_y),
        (pet_x - PANEL_GAP - panel_w, mid_y),
        (mid_x, pet_y - PANEL_GAP - panel_h),
        (mid_x, pet_y + pet_h + PANEL_GAP),
    )
    for x, y in candidates:
        if PANEL_MARGIN <= x <= max_x and PANEL_MARGIN <= y <= max_y:
            return (int(x), int(y))
    x, y = candidates[0]
    return (_clamp(int(x), PANEL_MARGIN, max_x),
            _clamp(int(y), PANEL_MARGIN, max_y))


class PermissionConfirmPanel(tk.Toplevel):
    """无边框置顶确认卡片：显示一条权限请求与三个按钮，点击回调控制器。"""

    WIDTH = PANEL_WIDTH

    def __init__(self, master: tk.Misc, on_decision):
        super().__init__(master)
        self._on_decision = on_decision
        self._closed = False
        self._busy = False
        self.overrideredirect(True)
        try:
            self.attributes("-topmost", True)
            self.attributes("-alpha", 0.98)
        except tk.TclError:
            pass
        self.configure(bg=theme.BORDER)
        self._build()
        self.bind("<Escape>", lambda _e: self._decide("defer"))
        self.protocol("WM_DELETE_WINDOW", lambda: self._decide("defer"))

    # ---- 构建 ----
    def _build(self) -> None:
        body = tk.Frame(self, bg=theme.PANEL)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        head = tk.Frame(body, bg=theme.PANEL)
        head.pack(fill="x", padx=14, pady=(12, 2))
        tk.Label(head, text=TITLE_TEXT, bg=theme.PANEL, fg=theme.FG,
                 font=theme.FONT_CARD, anchor="w").pack(side="left")
        self._close_lbl = tk.Label(head, text="×", bg=theme.PANEL,
                                   fg=theme.MUTED, font=theme.FONT_CARD,
                                   cursor="hand2")
        self._close_lbl.pack(side="right")
        self._close_lbl.bind("<Button-1>", lambda _e: self._decide("defer"))
        self._queue_lbl = tk.Label(body, text="", bg=theme.PANEL,
                                   fg=theme.MUTED, font=theme.FONT_SMALL,
                                   anchor="w")
        self._queue_lbl.pack(fill="x", padx=14)
        self._sub_lbl = tk.Label(body, text="", bg=theme.PANEL,
                                 fg=theme.MUTED, font=theme.FONT_SMALL,
                                 anchor="w")
        self._sub_lbl.pack(fill="x", padx=14, pady=(0, 6))
        self._tool_lbl = tk.Label(body, text="", bg=theme.PANEL,
                                  fg=theme.ACCENT,
                                  font=(theme.FONT_FAMILY, 9, "bold"),
                                  anchor="w")
        self._tool_lbl.pack(fill="x", padx=14)
        self._summary_lbl = tk.Label(body, text="", bg=theme.PANEL,
                                     fg=theme.FG, font=theme.FONT_BODY,
                                     anchor="w", justify="left",
                                     wraplength=PANEL_WIDTH - 32)
        self._summary_lbl.pack(fill="x", padx=14, pady=(2, 6))
        self._detail = tk.Text(
            body, height=PANEL_DETAIL_LINES, width=40, bg=theme.INPUT,
            fg=theme.FG, relief="flat", highlightthickness=1,
            highlightbackground=theme.BORDER, font=theme.FONT_SMALL,
            wrap="word", state="disabled", insertbackground=theme.ACCENT,
            padx=6, pady=4, takefocus=0)
        self._detail.pack(fill="x", padx=14, pady=(0, 6))
        self._error_lbl = tk.Label(body, text="", bg=theme.PANEL,
                                   fg=theme.DANGER, font=theme.FONT_SMALL,
                                   anchor="w", justify="left",
                                   wraplength=PANEL_WIDTH - 32)
        self._error_lbl.pack(fill="x", padx=14)
        btns = tk.Frame(body, bg=theme.PANEL)
        btns.pack(fill="x", padx=14, pady=(6, 4))
        self._allow_btn = theme.flat_button(
            btns, "允许（本次）", lambda: self._decide("allow"), kind="primary")
        self._allow_btn.pack(side="left")
        self._deny_btn = theme.flat_button(
            btns, "拒绝", lambda: self._decide("deny"), kind="danger")
        self._deny_btn.pack(side="left", padx=(8, 0))
        self._defer_btn = theme.flat_button(
            btns, "交给 CC 原生确认框", lambda: self._decide("defer"))
        self._defer_btn.pack(side="right")
        for btn in (self._allow_btn, self._deny_btn, self._defer_btn):
            try:
                btn.config(takefocus=0)
            except tk.TclError:
                pass
        tk.Label(body, text=FOOTER_TEXT, bg=theme.PANEL, fg=theme.MUTED,
                 font=theme.FONT_SMALL, anchor="w", justify="left",
                 wraplength=PANEL_WIDTH - 32).pack(
                     fill="x", padx=14, pady=(0, 10))

    # ---- 展示 ----
    @staticmethod
    def _sub_text(req: dict) -> str:
        """副标题：项目 · 会话前 8 位；都缺失时回退 'Claude Code'。"""
        project = str(req.get("project") or "")
        short = agent_sessions.short_session_id(req.get("session") or "")
        parts = [p for p in (project, short) if p]
        return " · ".join(parts) if parts else "Claude Code"

    @staticmethod
    def _detail_text(req: dict) -> str:
        detail = str(req.get("detail") or "")
        return detail or str(req.get("summary") or "")

    def show(self, req: dict, index: int, total: int) -> None:
        """填充一条请求并显示（会清空错误提示、恢复按钮）。"""
        self._queue_lbl.config(text=f"第 {max(1, index)} / {max(1, total)} 个")
        self._sub_lbl.config(text=self._sub_text(req))
        tool = str(req.get("tool_name") or "")
        self._tool_lbl.config(text=f"工具：{tool}" if tool else "")
        self._summary_lbl.config(text=str(req.get("summary") or ""))
        try:
            self._detail.config(state="normal")
            self._detail.delete("1.0", "end")
            self._detail.insert("1.0", self._detail_text(req))
            self._detail.config(state="disabled")
        except tk.TclError:
            pass
        self._error_lbl.config(text="")
        self.set_busy(False)
        self.deiconify()
        try:
            self.lift()
        except tk.TclError:
            pass

    def set_error(self, text: str) -> None:
        """在按钮上方显示红色错误提示。"""
        try:
            self._error_lbl.config(text=str(text or ""))
        except tk.TclError:
            pass

    def set_busy(self, busy: bool) -> None:
        """提交决定期间禁用三个按钮，避免重复点击。"""
        self._busy = bool(busy)
        state = "disabled" if busy else "normal"
        for btn in (self._allow_btn, self._deny_btn, self._defer_btn):
            try:
                btn.config(state=state)
            except tk.TclError:
                pass

    def update_position(self, x: int, y: int, height: int) -> None:
        """按给定左上角与高度移动面板（宽度固定 PANEL_WIDTH）。"""
        try:
            self.geometry(f"{self.WIDTH}x{max(1, int(height))}+{int(x)}+{int(y)}")
        except tk.TclError:
            pass

    def exists(self) -> bool:
        """面板是否仍存活（未被销毁）。"""
        if self._closed:
            return False
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def close(self) -> None:
        """销毁面板（不触发决定回调）。"""
        if self._closed:
            return
        self._closed = True
        try:
            self.destroy()
        except tk.TclError:
            pass

    def _decide(self, decision: str) -> None:
        if self._closed or self._busy:
            return
        self._on_decision(decision)


class ConfirmController:
    """确认面板控制器：维护队列与当前请求、写回决定、跟随桌宠与挂起清理。"""

    def __init__(self, root: tk.Misc, pet_getter, pending_getter, respond, *,
                 clock=time.time, tick_ms: int = TICK_MS):
        self._root = root
        self._pet_getter = pet_getter
        self._pending_getter = pending_getter
        self._respond = respond
        self._clock = clock
        self._tick_ms = tick_ms
        self._panel: PermissionConfirmPanel | None = None
        self._current: dict | None = None
        self._pending: list[dict] = []
        self._handled: set[str] = set()
        self._shown_key = None
        self._suspended = True
        self._destroyed = False
        self._busy = False
        self._tick_id = None
        self._error = ""

    # ---- 状态 ----
    @property
    def active(self) -> bool:
        """是否处于附着状态（已 resume 且未 suspend）。"""
        return not self._suspended

    @property
    def current(self) -> dict | None:
        """当前展示的请求（没有则为 None）。"""
        return self._current

    @property
    def panel(self) -> PermissionConfirmPanel | None:
        """当前面板（挂起 / 无请求时为 None）。"""
        return self._panel

    @property
    def error(self) -> str:
        """最近一次写入失败 / UI 异常信息。"""
        return self._error

    # ---- 生命周期 ----
    def resume(self) -> None:
        """开始附着（桥接层确认条件满足时调用）；重复调用无副作用。"""
        if self._destroyed or not self._suspended:
            return
        self._suspended = False
        self._schedule_tick()

    def suspend(self, reason: str = "") -> None:
        """挂起：当前请求尽力 defer、销毁面板并停止跟随定时器。"""
        self._cancel_tick()
        if self._current is not None:
            self._defer_current()
        self._pending = []
        self._destroy_panel()
        self._suspended = True

    def destroy(self) -> None:
        """永久销毁控制器（退出程序时调用）。"""
        self.suspend("destroy")
        self._destroyed = True

    def refresh(self, pending: list[dict] | None = None) -> None:
        """刷新待确认队列（不传则从 pending_getter 重新读取）并同步面板。"""
        if self._destroyed or self._suspended:
            return
        if pending is None:
            try:
                pending = self._pending_getter() or []
            except Exception:
                pending = []
        self._pending = [
            r for r in pending
            if isinstance(r, dict) and isinstance(r.get("id"), str)]
        ids = {r["id"] for r in self._pending}
        self._handled &= ids
        self._sync()

    # ---- 队列同步 ----
    def _sync(self) -> None:
        visible = [r for r in self._pending if r["id"] not in self._handled]
        if self._current is not None:
            still = any(
                r["id"] == self._current["id"]
                and r.get("nonce") == self._current.get("nonce")
                for r in visible)
            if not still:
                self._respond_quiet(self._current, "defer")
                self._handled.add(self._current["id"])
                self._current = None
                self._shown_key = None
        if self._current is None:
            if not visible:
                self._destroy_panel()
                return
            self._current = visible[0]
        if not self._ensure_panel():
            return
        index = 1
        for pos, req in enumerate(visible, 1):
            if req["id"] == self._current["id"]:
                index = pos
                break
        total = max(1, len(visible))
        key = (self._current["id"], self._current.get("nonce"), index, total)
        if key != self._shown_key:
            self._shown_key = key
            self._panel.show(self._current, index, total)
        self._position_panel()

    def _ensure_panel(self) -> bool:
        if self._panel is not None and self._panel.exists():
            return True
        self._panel = None
        self._shown_key = None
        try:
            master = self._root.grab_current() or self._root
        except Exception:
            master = self._root
        try:
            self._panel = PermissionConfirmPanel(master, self._on_decision)
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            self._panel = None
            return False
        return True

    def _position_panel(self) -> None:
        panel, pet = self._panel, self._pet()
        if panel is None or not self._pet_alive(pet):
            return
        try:
            pet_x = int(pet.winfo_rootx())
            pet_y = int(pet.winfo_rooty())
            pet_w = int(pet.winfo_width())
            pet_h = int(pet.winfo_height())
            screen_w = int(self._root.winfo_screenwidth())
            screen_h = int(self._root.winfo_screenheight())
            panel.update_idletasks()
            panel_h = max(int(panel.winfo_reqheight()), 1)
            x, y = _panel_position(pet_x, pet_y, pet_w, pet_h,
                                   panel.WIDTH, panel_h, screen_w, screen_h)
            panel.update_position(x, y, panel_h)
        except Exception:
            pass

    # ---- 决定 ----
    def _on_decision(self, decision: str) -> None:
        if self._busy or self._destroyed or self._current is None:
            return
        if decision not in DECISIONS:
            return
        req = self._current
        self._busy = True
        if self._panel is not None and self._panel.exists():
            self._panel.set_busy(True)
        try:
            ok = bool(self._respond(req, decision))
            err = ""
        except Exception as exc:
            ok, err = False, f"{type(exc).__name__}: {exc}"
        finally:
            self._busy = False
        if ok:
            self._error = ""
            self._handled.add(req["id"])
            self._current = None
            self._shown_key = None
            if self._panel is not None and self._panel.exists():
                self._panel.set_busy(False)
            try:
                self.refresh()
            except Exception as exc:
                self._error = f"{type(exc).__name__}: {exc}"
            return
        self._error = err or "写入决定失败，请重试或交给 Claude Code 原生确认框"
        if self._panel is not None and self._panel.exists():
            self._panel.set_busy(False)
            self._panel.set_error(self._error)

    def _defer_current(self) -> None:
        req, self._current = self._current, None
        self._shown_key = None
        if req is not None and self._respond_quiet(req, "defer"):
            self._handled.add(req["id"])

    def _respond_quiet(self, req: dict, decision: str) -> bool:
        try:
            return bool(self._respond(req, decision))
        except Exception:
            return False

    # ---- 定时跟随 ----
    def _schedule_tick(self) -> None:
        if self._destroyed or self._suspended:
            return
        try:
            self._tick_id = self._root.after(self._tick_ms, self._tick)
        except Exception:
            self._tick_id = None

    def _cancel_tick(self) -> None:
        if self._tick_id is None:
            return
        try:
            self._root.after_cancel(self._tick_id)
        except Exception:
            pass
        self._tick_id = None

    def _tick(self) -> None:
        self._cancel_tick()
        if self._destroyed or self._suspended:
            return
        if not self._pet_alive(self._pet()):
            self.suspend("pet_closed")
            return
        try:
            self.refresh()
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
        self._schedule_tick()

    # ---- 工具 ----
    def _pet(self):
        try:
            return self._pet_getter()
        except Exception:
            return None

    @staticmethod
    def _pet_alive(pet) -> bool:
        if pet is None or getattr(pet, "_closed", False):
            return False
        try:
            return bool(pet.winfo_exists()) and bool(pet.winfo_viewable())
        except Exception:
            return False

    def _destroy_panel(self) -> None:
        panel, self._panel = self._panel, None
        self._shown_key = None
        if panel is not None:
            try:
                panel.close()
            except Exception:
                pass


__all__ = [
    "PANEL_WIDTH",
    "PANEL_GAP",
    "PANEL_MARGIN",
    "TICK_MS",
    "DECISIONS",
    "TITLE_TEXT",
    "FOOTER_TEXT",
    "PermissionConfirmPanel",
    "ConfirmController",
]
