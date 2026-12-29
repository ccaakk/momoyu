# -*- coding: utf-8 -*-
"""权限 / 计划 / 提问确认面板（Tk）：PowerShell 经典蓝底无边框卡片，把用户决定写回协议。

设计目标：
- 只依赖 tkinter 与 agent_confirm_theme / agent_confirm_chrome / agent_confirm_bodies；
  不 import settings_theme / work_timer，不做网络请求。
- 外观：白色标题条（Windows PowerShell + — 最小化 / □ 最大化 / × 关闭，双击标题也切换最大化）+
  深蓝控制台主体、PS> 提示符、Consolas 等宽字、方括号风格按钮（主按钮反选白底）；
  默认 640×≥430（约 PowerShell 经典 80×25 控制台），可最大化铺满屏幕或收成标题条。
- 按请求 kind 切换面板（permission 普通工具权限 / plan 计划批准 / question 提问选择）：
  * permission：允许一次 / 总是允许（仅当 Claude Code 给出可记住的规则建议时显示）/ 拒绝 /
    交给 CC 原生确认框；
  * plan：可滚动计划正文 + 批准并执行 / 拒绝，继续规划 / 交给 CC 原生确认框；
  * question：单选 / 多选（复选框）问题，全部选好才能提交，提交时把 answers 一起写回。
- 安全：不绑 Enter 放行、不 focus_force、不 grab_set；Esc / 关闭按钮 = 交给原生界面；
  写入失败时保留当前条目并显示错误，不会自动放行或提交。
- 队列：(created_ts, id) FIFO；当前展示项不被新请求替换；过期 / 消失自动切下一条并尽力 defer。
- 跟随桌宠：普通状态每 250ms 重新定位到桌宠旁；最大化时不再跟随；桌宠关闭 / 不可见时挂起
  （当前请求 defer）并销毁面板。
- 模态兼容：若 root.grab_current() 存在（如设置窗口 grab_set），面板以该窗口为 master 保证可点击。
"""

from __future__ import annotations

import time
import tkinter as tk

import agent_confirm_bodies  # 计划 / 提问动态内容体（Tk，PowerShell 配色）
import agent_confirm_chrome  # PowerShell 风格按钮 / 滚动条 / 标题条
import agent_confirm_layout as layout  # 面板默认尺寸 / 窗口状态 / 屏幕内定位（纯逻辑）
import agent_confirm_theme as ps  # PowerShell 经典蓝底配色与等宽字体
import agent_permission  # 规则建议校验（总是允许按钮是否显示）
import agent_sessions  # 会话短 id（面板副标题用）

# 面板尺寸与定位常量（来自纯逻辑模块 agent_confirm_layout；保留原名供外部引用/测试）
PANEL_WIDTH = layout.PANEL_WIDTH
PANEL_MIN_HEIGHT = layout.PANEL_MIN_HEIGHT
PANEL_GAP = layout.PANEL_GAP
PANEL_MARGIN = layout.PANEL_MARGIN
PANEL_DETAIL_LINES = layout.PANEL_DETAIL_LINES
# 窗口状态：normal 跟随桌宠 / maximized 铺满屏幕 / minimized 收成标题条
WIN_STATES = layout.WIN_STATES
# 跟随桌宠 / 刷新队列的间隔（毫秒）：有面板时 250ms 跟随，空闲时 1s 慢续约；
# 队列扫描最多每 REFRESH_MS 一次（无面板时完全交给桥的每秒 poll）
TICK_MS = 250
IDLE_TICK_MS = 1000
REFRESH_MS = 1000
# 决定取值（与 agent_permission.DECISIONS 一致）与请求种类
DECISIONS = ("allow", "deny", "defer")
REQUEST_KINDS = ("permission", "question", "plan")
# 文案
TITLE_TEXT = "Claude Code 需要你确认"
TITLE_PLAN_TEXT = "Claude Code 等待你批准计划"
TITLE_QUESTION_TEXT = "Claude Code 需要你的选择"
FOOTER_TEXT = ("「允许一次」只对这一次生效；「总是允许」会按 Claude Code 建议的规则记住"
               "（可能写入会话或设置文件）；关闭或超时将交给 Claude Code 原生确认框。")
FOOTER_PLAN_TEXT = ("批准后 Claude Code 会退出计划模式并开始执行（沿用当前会话）；"
                    "关闭或超时将交给 Claude Code 原生确认框。")
FOOTER_QUESTION_TEXT = ("提交后 Claude Code 会直接采用你的选择；未选完时可关闭或"
                        "交给 Claude Code 原生确认框。")


# 保留旧名 `_panel_position`（等同 layout.panel_position），供定位逻辑与测试直接引用
_panel_position = layout.panel_position


class PermissionConfirmPanel(tk.Toplevel):
    """PowerShell 蓝底无边框置顶确认卡片：按请求种类显示内容与方括号按钮，回调控制器。"""

    WIDTH = PANEL_WIDTH

    def __init__(self, master: tk.Misc, on_decision):
        super().__init__(master)
        self._on_decision = on_decision
        self._closed = False
        self._busy = False
        self._kind = "permission"
        self._action_btns: list[tk.Button] = []
        self._question_body = None
        self._plan_body = None
        self._win_state = "normal"
        self._tool_lbl = self._summary_lbl = self._detail = None
        self._allow_btn = self._always_btn = self._deny_btn = self._defer_btn = None
        self._approve_btn = self._reject_btn = self._submit_btn = None
        self.overrideredirect(True)
        try:
            self.attributes("-topmost", True)
            self.attributes("-alpha", 1.0)
        except tk.TclError:
            pass
        self.configure(bg=ps.BORDER)
        self._build_shell()
        self.bind("<Escape>", lambda _e: self._decide("defer"))
        self.protocol("WM_DELETE_WINDOW", lambda: self._decide("defer"))

    # ---- 构建外壳（PowerShell 蓝底控制台）----
    def _build_shell(self) -> None:
        """白色标题条（含最小化 / 最大化 / 关闭）+ 深蓝控制台主体。"""
        self._titlebar, self._title_btns = agent_confirm_chrome.build_titlebar(
            self, lambda: self._decide("defer"),
            on_minimize=self._toggle_minimize,
            on_maximize=self._toggle_maximize,
            on_double=self._toggle_maximize)
        self._close_lbl = self._title_btns["close"]
        self._titlebar.pack(fill="x")
        body = tk.Frame(self, bg=ps.BG, highlightthickness=1,
                        highlightbackground=ps.BORDER, highlightcolor=ps.BORDER)
        body.pack(fill="both", expand=True)
        self._body = body
        self._build_prompt(body)
        self._content_host = tk.Frame(body, bg=ps.BG)
        self._content_host.pack(fill="both", expand=True)
        self._build_actions(body)

    # ---- 窗口控制（最小化到标题条 / 最大化铺满屏幕 / 关闭 = 交给原生框）----
    def _titlebar_height(self) -> int:
        """标题条高度（像素），最小化时窗口只保留这一条。"""
        try:
            self._titlebar.update_idletasks()
            return max(1, int(self._titlebar.winfo_reqheight()))
        except tk.TclError:
            return 28

    def _set_body_visible(self, visible: bool) -> None:
        """显示 / 隐藏控制台主体（最小化时只留标题条）。"""
        try:
            if visible:
                if not self._body.winfo_manager():
                    self._body.pack(fill="both", expand=True)
            elif self._body.winfo_manager():
                self._body.pack_forget()
        except tk.TclError:
            pass

    def _sync_win_buttons(self) -> None:
        """按窗口状态刷新最大化 / 还原按钮字形。"""
        btn = self._title_btns.get("maximize")
        if btn is None:
            return
        glyph = (agent_confirm_chrome.GLYPH_RESTORE
                 if self._win_state == "maximized"
                 else agent_confirm_chrome.GLYPH_MAXIMIZE)
        try:
            btn.config(text=glyph)
        except tk.TclError:
            pass

    def layout_height(self) -> int:
        """当前状态下的窗口高度：最小化 = 标题条；最大化 = 屏幕；普通 = ≥ PANEL_MIN_HEIGHT。"""
        if self._win_state == "minimized":
            return self._titlebar_height()
        if self._win_state == "maximized":
            try:
                return max(1, int(self.winfo_height()))
            except tk.TclError:
                return PANEL_MIN_HEIGHT
        try:
            self.update_idletasks()
            need = max(1, int(self.winfo_reqheight()))
        except tk.TclError:
            need = PANEL_MIN_HEIGHT
        return max(PANEL_MIN_HEIGHT, need)

    def _reset_geometry(self) -> None:
        """退出最大化 / 最小化后按当前坐标恢复普通窗口尺寸（随后由控制器归位）。"""
        try:
            x, y = int(self.winfo_x()), int(self.winfo_y())
            self.geometry(f"{self.WIDTH}x{self.layout_height()}+{x}+{y}")
        except tk.TclError:
            pass

    def _toggle_maximize(self) -> None:
        """最大化 / 还原：铺满当前屏幕（+0+0），再次点击还原为普通窗口。"""
        if self._closed:
            return
        if self._win_state == "minimized":
            self._win_state = "normal"
            self._set_body_visible(True)
            self._sync_win_buttons()
        if self._win_state == "maximized":
            self._win_state = "normal"
            self._sync_win_buttons()
            self._reset_geometry()
            return
        self._win_state = "maximized"
        self._sync_win_buttons()
        try:
            sw = int(self.winfo_screenwidth())
            sh = int(self.winfo_screenheight())
            self.geometry(f"{sw}x{sh}+0+0")
        except tk.TclError:
            pass

    def _toggle_minimize(self) -> None:
        """最小化 / 还原：收成只有标题条的一行（仍可点 □ 还原），再次点击恢复主体。"""
        if self._closed:
            return
        if self._win_state == "minimized":
            self._win_state = "normal"
            self._set_body_visible(True)
            self._sync_win_buttons()
            self._reset_geometry()
            return
        self._win_state = "minimized"
        self._set_body_visible(False)
        self._sync_win_buttons()
        try:
            x, y = int(self.winfo_x()), int(self.winfo_y())
            self.geometry(f"{self.WIDTH}x{self._titlebar_height()}+{x}+{y}")
        except tk.TclError:
            pass

    def _build_prompt(self, body: tk.Frame) -> None:
        """提示符区：PS> 标题行、队列与项目 · 会话副标题。"""
        row = tk.Frame(body, bg=ps.BG)
        row.pack(fill="x", padx=12, pady=(10, 0))
        self._prompt_lbl = tk.Label(row, text="PS>", bg=ps.BG, fg=ps.ACCENT,
                                    font=ps.FONT_PROMPT, anchor="w")
        self._prompt_lbl.pack(side="left")
        self._title_lbl = tk.Label(row, text=TITLE_TEXT, bg=ps.BG, fg=ps.FG,
                                   font=ps.FONT_TITLE, anchor="w")
        self._title_lbl.pack(side="left", padx=(8, 0))
        self._queue_lbl = tk.Label(body, text="", bg=ps.BG, fg=ps.MUTED,
                                   font=ps.FONT_SMALL, anchor="w")
        self._queue_lbl.pack(fill="x", padx=12, pady=(4, 0))
        self._sub_lbl = tk.Label(body, text="", bg=ps.BG, fg=ps.MUTED,
                                 font=ps.FONT_SMALL, anchor="w")
        self._sub_lbl.pack(fill="x", padx=12, pady=(0, 6))

    def _build_actions(self, body: tk.Frame) -> None:
        """错误提示、两行按钮区（行 1 主操作 / 行 2 交给原生框）与页脚。"""
        self._error_lbl = tk.Label(body, text="", bg=ps.BG, fg=ps.ERROR,
                                   font=ps.FONT_SMALL, anchor="w",
                                   justify="left", wraplength=PANEL_WIDTH - 32)
        self._error_lbl.pack(fill="x", padx=12)
        self._btns = tk.Frame(body, bg=ps.BG)
        self._btns.pack(fill="x", padx=12, pady=(8, 2))
        self._btns2 = tk.Frame(body, bg=ps.BG)
        self._btns2.pack(fill="x", padx=12, pady=(0, 4))
        self._footer_lbl = tk.Label(body, text=FOOTER_TEXT, bg=ps.BG,
                                    fg=ps.MUTED, font=ps.FONT_SMALL,
                                    anchor="w", justify="left",
                                    wraplength=PANEL_WIDTH - 32)
        self._footer_lbl.pack(fill="x", padx=12, pady=(0, 10))

    def _add_btn(self, text: str, command, kind: str = "secondary",
                 side: str = "left", row: int = 0,
                 padx: tuple[int, int] = (0, 0)) -> tk.Button:
        """创建并摆放一个 PowerShell 方括号按钮（不抢焦点），登记到 _action_btns。"""
        host = self._btns2 if row else self._btns
        btn = agent_confirm_chrome.ps_button(host, text, command, kind=kind)
        if side == "right":
            btn.pack(side="right")
        else:
            btn.pack(side="left", padx=padx)
        self._action_btns.append(btn)
        return btn

    def _clear_content(self) -> None:
        """清空并销毁上一次请求的内容体与两行按钮，重置对应属性。"""
        for host in (self._content_host, self._btns, self._btns2):
            for child in list(host.winfo_children()):
                child.destroy()
        self._action_btns = []
        self._question_body = None
        for name in ("_tool_lbl", "_summary_lbl", "_detail", "_allow_btn",
                     "_always_btn", "_deny_btn", "_defer_btn", "_approve_btn",
                     "_reject_btn", "_submit_btn", "_plan_body"):
            setattr(self, name, None)

    # ---- 按种类构建内容 ----
    def _build_permission(self, req: dict) -> None:
        """普通工具权限：工具名 + 摘要 + 只读详情；允许一次 / 总是允许 / 拒绝 / 原生框。"""
        self._title_lbl.config(text=TITLE_TEXT)
        self._footer_lbl.config(text=FOOTER_TEXT)
        content = tk.Frame(self._content_host, bg=ps.BG)
        content.pack(fill="x", padx=12)
        self._tool_lbl = tk.Label(
            content, text="", bg=ps.BG, fg=ps.ACCENT, font=ps.FONT_HEADER,
            anchor="w")
        self._tool_lbl.pack(fill="x")
        self._summary_lbl = tk.Label(
            content, text="", bg=ps.BG, fg=ps.FG, font=ps.FONT_BODY,
            anchor="w", justify="left", wraplength=PANEL_WIDTH - 32)
        self._summary_lbl.pack(fill="x", pady=(2, 6))
        self._detail = tk.Text(
            content, height=PANEL_DETAIL_LINES, width=1, bg=ps.INPUT_BG,
            fg=ps.FG, relief="flat", highlightthickness=1,
            highlightbackground=ps.BORDER, font=ps.FONT_SMALL, wrap="word",
            state="disabled", insertbackground=ps.ACCENT,
            selectbackground=ps.SELECT_BG, selectforeground=ps.FG,
            padx=8, pady=6, takefocus=0)
        self._detail.pack(fill="x", pady=(0, 4))
        self._allow_btn = self._add_btn(
            "允许一次", lambda: self._decide("allow"), kind="primary")
        if agent_permission.validate_suggestions(req.get("suggestions")):
            self._always_btn = self._add_btn(
                "总是允许", lambda: self._decide("allow", None, True),
                padx=(6, 0))
        self._deny_btn = self._add_btn(
            "拒绝", lambda: self._decide("deny"), kind="danger", padx=(6, 0))
        self._defer_btn = self._add_btn(
            "交给 CC 原生确认框", lambda: self._decide("defer"),
            side="right", row=1)

    def _fill_permission(self, req: dict) -> None:
        """填充普通权限请求的文本内容。"""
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

    def _build_plan(self, req: dict) -> None:
        """计划批准：可滚动计划正文 + 批准并执行 / 拒绝，继续规划 / 交给原生框。"""
        self._title_lbl.config(text=TITLE_PLAN_TEXT)
        self._footer_lbl.config(text=FOOTER_PLAN_TEXT)
        content = tk.Frame(self._content_host, bg=ps.BG)
        content.pack(fill="both", expand=True, padx=12, pady=(0, 4))
        self._plan_body = agent_confirm_bodies.PlanBody(
            content, str(req.get("plan") or ""))
        self._plan_body.frame.pack(fill="both", expand=True)
        self._approve_btn = self._add_btn(
            "批准并执行", lambda: self._decide("allow"), kind="primary")
        self._reject_btn = self._add_btn(
            "拒绝，继续规划", lambda: self._decide("deny"),
            kind="danger", padx=(6, 0))
        self._defer_btn = self._add_btn(
            "交给 CC 原生确认框", lambda: self._decide("defer"),
            side="right", row=1)

    def _build_question(self, req: dict) -> None:
        """提问选择：单选 / 多选问题体 + 提交选择（全部答完才可用）/ 交给原生框。"""
        self._title_lbl.config(text=TITLE_QUESTION_TEXT)
        self._footer_lbl.config(text=FOOTER_QUESTION_TEXT)
        content = tk.Frame(self._content_host, bg=ps.BG)
        content.pack(fill="both", expand=True, padx=12, pady=(0, 4))
        self._question_body = agent_confirm_bodies.QuestionBody(
            content, req.get("questions") or [])
        self._question_body.frame.pack(fill="both", expand=True)
        self._question_body.on_change(self._refresh_submit)
        self._submit_btn = self._add_btn(
            "提交选择", self._submit_question, kind="primary")
        self._defer_btn = self._add_btn(
            "交给 CC 原生确认框", lambda: self._decide("defer"),
            side="right", row=1)
        self._refresh_submit()

    def _refresh_submit(self) -> None:
        """按答题是否完整刷新「提交选择」按钮可用性。"""
        btn = getattr(self, "_submit_btn", None)
        body = getattr(self, "_question_body", None)
        if btn is None or body is None:
            return
        try:
            ok = (not self._busy) and body.answers() is not None
            btn.config(state="normal" if ok else "disabled")
        except tk.TclError:
            pass

    def _submit_question(self) -> None:
        """提交当前选择：把 answers 一起交给控制器。"""
        body = getattr(self, "_question_body", None)
        if body is None:
            return
        answers = body.answers()
        if answers is None:
            return
        self._decide("allow", answers)

    def _render(self, req: dict, kind: str) -> None:
        """按请求种类重建内容与按钮。"""
        self._clear_content()
        self._kind = kind
        if kind == "plan":
            self._build_plan(req)
        elif kind == "question":
            self._build_question(req)
        else:
            self._build_permission(req)
            self._fill_permission(req)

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
        """按请求种类重建内容并显示（会清空错误提示、恢复按钮；最小化时自动还原）。"""
        kind = req.get("kind")
        if kind not in REQUEST_KINDS:
            kind = "permission"
        if self._win_state == "minimized":
            self._win_state = "normal"
            self._set_body_visible(True)
            self._sync_win_buttons()
        self._queue_lbl.config(text=f"第 {max(1, index)} / {max(1, total)} 个")
        self._sub_lbl.config(text=self._sub_text(req))
        self._render(req, kind)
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
        """提交决定期间禁用全部按钮，避免重复点击；提问的提交按钮另按答题完整度刷新。"""
        self._busy = bool(busy)
        state = "disabled" if busy else "normal"
        for btn in self._action_btns:
            try:
                btn.config(state=state)
            except tk.TclError:
                pass
        self._refresh_submit()

    def update_position(self, x: int, y: int, height: int) -> None:
        """按给定左上角与高度移动面板（宽度固定 PANEL_WIDTH）；最大化时不跟随。"""
        try:
            if self._win_state == "maximized":
                return
            if self._win_state == "minimized":
                h = self._titlebar_height()
            else:
                h = max(PANEL_MIN_HEIGHT, int(height))
            self.geometry(f"{self.WIDTH}x{max(1, h)}+{int(x)}+{int(y)}")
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

    def _decide(self, decision: str, answers: dict | None = None,
                always: bool = False) -> None:
        """把决定（提问带 answers，总是允许带 always）交给控制器；关闭 / 忙碌时不重复触发。"""
        if self._closed or self._busy:
            return
        self._on_decision(decision, answers, bool(always))


class ConfirmController:
    """确认面板控制器：维护队列与当前请求、写回决定、跟随桌宠与挂起清理。"""

    def __init__(self, root: tk.Misc, pet_getter, pending_getter, respond, *,
                 clock=time.time, tick_ms: int = TICK_MS,
                 refresh_ms: int = REFRESH_MS):
        self._root = root
        self._pet_getter = pet_getter
        self._pending_getter = pending_getter
        self._respond = respond
        self._clock = clock
        self._tick_ms = tick_ms
        self._refresh_ms = max(1, int(refresh_ms))
        self._last_refresh_ts: float | None = None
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
        self._last_refresh_ts = None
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
        try:
            self._last_refresh_ts = float(self._clock())
        except Exception:
            self._last_refresh_ts = None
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
            if hasattr(panel, "layout_height"):
                panel_h = max(int(panel.layout_height()), 1)
            else:
                panel_h = max(int(panel.winfo_reqheight()), 1)
            x, y = _panel_position(pet_x, pet_y, pet_w, pet_h,
                                   panel.WIDTH, panel_h, screen_w, screen_h)
            panel.update_position(x, y, panel_h)
        except Exception:
            pass

    # ---- 决定 ----
    def _on_decision(self, decision: str, answers: dict | None = None,
                     always: bool = False) -> None:
        if self._busy or self._destroyed or self._current is None:
            return
        if decision not in DECISIONS:
            return
        req = self._current
        always = (bool(always) and decision == "allow"
                  and req.get("kind", "permission") == "permission")
        self._busy = True
        if self._panel is not None and self._panel.exists():
            self._panel.set_busy(True)
        try:
            ok = bool(self._respond(req, decision, answers, always))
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
            return bool(self._respond(req, decision, None, False))
        except Exception:
            return False

    # ---- 定时跟随 ----
    def _schedule_tick(self, delay_ms: int | None = None) -> None:
        if self._destroyed or self._suspended:
            return
        delay = self._tick_ms if delay_ms is None else delay_ms
        try:
            self._tick_id = self._root.after(max(1, int(delay)), self._tick)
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

    def _refresh_due(self) -> bool:
        """距上次刷新是否已到 REFRESH_MS（时钟异常时按到期处理）。"""
        if self._last_refresh_ts is None:
            return True
        try:
            elapsed = float(self._clock()) - self._last_refresh_ts
        except Exception:
            return True
        return elapsed < 0.0 or elapsed >= self._refresh_ms

    def _tick(self) -> None:
        self._cancel_tick()
        if self._destroyed or self._suspended:
            return
        if not self._pet_alive(self._pet()):
            self.suspend("pet_closed")
            return
        has_panel = self._panel is not None and self._panel.exists()
        if not has_panel and self._current is None:
            # 无面板时队列由桥的每秒 poll 刷新，这里只慢速续约，避免高频 listdir
            self._schedule_tick(IDLE_TICK_MS)
            return
        try:
            if not has_panel or self._refresh_due():
                self.refresh()
            else:
                self._position_panel()
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
        self._schedule_tick(TICK_MS)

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
    "PANEL_MIN_HEIGHT",
    "WIN_STATES",
    "PANEL_GAP",
    "PANEL_MARGIN",
    "TICK_MS",
    "IDLE_TICK_MS",
    "REFRESH_MS",
    "DECISIONS",
    "REQUEST_KINDS",
    "TITLE_TEXT",
    "TITLE_PLAN_TEXT",
    "TITLE_QUESTION_TEXT",
    "FOOTER_TEXT",
    "PermissionConfirmPanel",
    "ConfirmController",
]
