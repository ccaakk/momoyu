# -*- coding: utf-8 -*-
"""权限 / 计划 / 提问确认面板（Tk）：无边框卡片，按调色板渲染并把用户决定回调给控制器。

设计目标：
- 只依赖 tkinter 与 agent_confirm_theme / agent_confirm_chrome / agent_confirm_bodies；
  不 import settings_theme / work_timer，不做网络请求；队列 / 定位 / 写回等编排逻辑在
  agent_confirm_controller.ConfirmController。
- 外观：标题条（标题文字取调色板 pal.title_text + — 最小化 / □ 最大化 / × 关闭，双击标题
  也切换最大化；按住标题条空白处 / 标题文字可拖动面板，拖动后当前面板不再自动跟随桌宠）+
  主体、提示符（pal.prompt_text）、方括号风格按钮（主按钮反选底色）；
  三套样式（PowerShell 蓝默认 / 深色 / 浅色）由构造参数 style 选择，配色与字体取自调色板。
  默认 640×≥430（约 PowerShell 经典 80×25 控制台），可最大化铺满屏幕或收成标题条。
- 按请求 kind 切换面板（permission 普通工具权限 / plan 计划批准 / question 提问选择）：
  * permission：允许一次 / 总是允许（仅当 Claude Code 给出可记住的规则建议时显示）/ 拒绝 /
    交给 CC 原生确认框；
  * plan：可滚动计划正文 + 批准并执行 / 拒绝，继续规划 / 交给 CC 原生确认框；
  * question：单选 / 多选（复选框）问题，全部选好才能提交，提交时把 answers 一起写回；
  * 三种面板都提供「复制」按钮：复制当前内容纯文本（权限=工具/摘要/详情原文，计划=原始
    Markdown，提问=问题、选项与已选项）到剪贴板。
- 安全：不绑 Enter 放行、不 focus_force、不 grab_set；Esc / 关闭按钮 = 交给原生界面；
  写入失败时保留当前条目并显示错误，不会自动放行或提交。
- 层级：等待作答期间与桌宠一样置顶（-topmost，不抢键盘焦点），其它应用盖不住；应用内有
  模态窗口持 grab（如设置窗）时让到其下并把它抬回最前（判断见 core.window_policy.modal_toplevel）。
"""
from __future__ import annotations

import tkinter as tk

import agent.agent_confirm_bodies as agent_confirm_bodies  # 计划 / 提问动态内容体（Tk，按调色板配色）
import agent.agent_confirm_chrome as agent_confirm_chrome  # 方括号按钮 / 滚动条 / 标题条
import agent.agent_confirm_layout as layout  # 面板默认尺寸 / 窗口状态 / 屏幕内定位（纯逻辑）
import agent.agent_confirm_markup as markup  # 行内 Markdown 富文本（摘要用）
import agent.agent_confirm_theme as ps  # 三套调色板（PowerShell 蓝 / 深色 / 浅色）
import agent.agent_permission as agent_permission  # 规则建议校验（总是允许按钮是否显示）
import agent.agent_sessions as agent_sessions  # 会话短 id（面板副标题用）
import core.window_policy as window_policy  # 窗口策略：清 transient / 图标、模态判断（置顶由面板自己管）

# 面板尺寸与定位常量（来自纯逻辑模块 agent_confirm_layout；保留原名供外部引用/测试）
PANEL_WIDTH = layout.PANEL_WIDTH
PANEL_MIN_HEIGHT = layout.PANEL_MIN_HEIGHT
PANEL_GAP = layout.PANEL_GAP
PANEL_MARGIN = layout.PANEL_MARGIN
PANEL_DETAIL_LINES = layout.PANEL_DETAIL_LINES
# 窗口状态：normal 跟随桌宠 / maximized 铺满屏幕 / minimized 收成标题条
WIN_STATES = layout.WIN_STATES
# 请求种类（决定面板内容）
REQUEST_KINDS = ("permission", "question", "plan")
# 文案
TITLE_TEXT = "Claude Code 需要你确认"
TITLE_PLAN_TEXT = "Claude Code 等待你批准计划"
TITLE_QUESTION_TEXT = "Claude Code 需要你的选择"
TASKBAR_TITLES = {
    "permission": "WorkTimer - Claude Code 权限确认",
    "plan": "WorkTimer - Claude Code 计划批准",
    "question": "WorkTimer - Claude Code 提问",
}
FOOTER_TEXT = ("「允许一次」只对这一次生效；「总是允许」会按 Claude Code 建议的规则记住"
               "（可能写入会话或设置文件）；关闭或超时将交给 Claude Code 原生确认框。")
FOOTER_PLAN_TEXT = ("批准后 Claude Code 会退出计划模式、切到 auto 模式并开始执行（沿用当前会话）；"
                    "想选其它模式或 auto 不可用时点「交给 CC 原生确认框」；"
                    "关闭或超时将交给 Claude Code 原生确认框。")
FOOTER_QUESTION_TEXT = ("提交后 Claude Code 会直接采用你的选择；未选完时可关闭或"
                        "交给 Claude Code 原生确认框。")


# 保留旧名 `_panel_position`（等同 layout.panel_position），供定位逻辑与测试直接引用
_panel_position = layout.panel_position


class PermissionConfirmPanel(tk.Toplevel):
    """无边框确认卡片（等待作答期间置顶、不抢焦点，可按标题条拖动）：按请求种类显示内容与方括号按钮，回调控制器。"""

    WIDTH = PANEL_WIDTH

    def __init__(self, master: tk.Misc, on_decision, style: str | None = None):
        super().__init__(master)
        self._on_decision = on_decision
        self._style = ps.normalize_style_name(style)
        self._pal = ps.get_palette(self._style)
        self._closed = False
        self._busy = False
        self._kind = "permission"
        self._req: dict | None = None
        self._action_btns: list[tk.Button] = []
        self._question_body = None
        self._plan_body = None
        self._win_state = "normal"
        # 拖动状态：_drag_origin=(按下时指针 root 坐标, 窗口左上角)；_user_moved=用户拖过后
        # 保持自选位置不再跟随桌宠；_restore_xy=进入最大化前的左上角（还原用）
        self._drag_origin = None
        self._user_moved = False
        self._restore_xy = None
        self._tool_lbl = self._summary_lbl = self._detail = None
        self._allow_btn = self._always_btn = self._deny_btn = self._defer_btn = None
        self._approve_btn = self._reject_btn = self._submit_btn = None
        self._copy_btn = None
        self.overrideredirect(True)
        window_policy.make_normal_window(self)
        self._sync_topmost()
        try:
            self.attributes("-alpha", 1.0)
        except tk.TclError:
            pass
        self.configure(bg=self._pal.border)
        self._build_shell()
        self.bind("<Escape>", lambda _e: self._decide("defer"))
        self.protocol("WM_DELETE_WINDOW", lambda: self._decide("defer"))

    # ---- 构建外壳 ----
    def _build_shell(self) -> None:
        """标题条（含最小化 / 最大化 / 关闭，可按住拖动）+ 主体。"""
        pal = self._pal
        self._titlebar, self._title_btns = agent_confirm_chrome.build_titlebar(
            self, lambda: self._decide("defer"),
            on_minimize=self._toggle_minimize,
            on_maximize=self._toggle_maximize,
            on_double=self._toggle_maximize, palette=pal,
            on_drag_press=self._drag_press,
            on_drag_motion=self._drag_motion,
            on_drag_release=self._drag_release)
        self._close_lbl = self._title_btns["close"]
        self._titlebar.pack(fill="x")
        body = tk.Frame(self, bg=pal.bg, highlightthickness=1,
                        highlightbackground=pal.border, highlightcolor=pal.border)
        body.pack(fill="both", expand=True)
        self._body = body
        self._build_prompt(body)
        self._content_host = tk.Frame(body, bg=pal.bg)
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
        """显示 / 隐藏主体（最小化时只留标题条）。"""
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
        """退出最大化 / 最小化后恢复普通窗口尺寸：优先用进入最大化前的左上角，否则沿用当前位置。"""
        try:
            xy, self._restore_xy = self._restore_xy, None
            if xy is None:
                x, y = int(self.winfo_x()), int(self.winfo_y())
            else:
                x, y = int(xy[0]), int(xy[1])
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
        self._drag_origin = None
        try:
            self._restore_xy = (int(self.winfo_x()), int(self.winfo_y()))
        except tk.TclError:
            self._restore_xy = None
        self._win_state = "maximized"
        self._sync_win_buttons()
        try:
            sw = int(self.winfo_screenwidth())
            sh = int(self.winfo_screenheight())
            self.geometry(f"{sw}x{sh}+0+0")
        except tk.TclError:
            pass

    # ---- 标题条拖动（拖动后当前面板保持自选位置，不再跟随桌宠）----
    @property
    def user_moved(self) -> bool:
        """用户是否拖动过本面板（拖过后 update_position 不再改变左上角）。"""
        return bool(self._user_moved)

    def _drag_press(self, event) -> None:
        """按下标题条：记录指针 root 坐标与窗口左上角；最大化时不拖动。"""
        if self._closed or self._win_state == "maximized":
            self._drag_origin = None
            return
        try:
            self._drag_origin = (
                int(event.x_root), int(event.y_root),
                int(self.winfo_x()), int(self.winfo_y()))
        except (tk.TclError, AttributeError, TypeError, ValueError):
            self._drag_origin = None

    def _drag_motion(self, event) -> None:
        """拖动标题条：按指针位移移动面板，夹进屏幕内（只移不改尺寸）。"""
        origin = self._drag_origin
        if origin is None or self._closed:
            return
        try:
            sx, sy, wx, wy = origin
            nx = wx + int(event.x_root) - sx
            ny = wy + int(event.y_root) - sy
            nx, ny = layout.drag_position(
                nx, ny, self.WIDTH, self._titlebar_height(),
                int(self.winfo_screenwidth()), int(self.winfo_screenheight()))
            self.geometry(f"+{nx}+{ny}")
            self._user_moved = True
        except (tk.TclError, AttributeError, TypeError, ValueError):
            pass

    def _drag_release(self, _event) -> None:
        """松开标题条：结束本次拖动。"""
        self._drag_origin = None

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
        """提示符区：提示符（pal.prompt_text）、标题行、队列与项目 · 会话副标题。"""
        pal = self._pal
        row = tk.Frame(body, bg=pal.bg)
        row.pack(fill="x", padx=12, pady=(10, 0))
        self._prompt_lbl = tk.Label(row, text=pal.prompt_text, bg=pal.bg,
                                    fg=pal.accent, font=pal.font_prompt,
                                    anchor="w")
        self._prompt_lbl.pack(side="left")
        self._title_lbl = tk.Label(row, text=TITLE_TEXT, bg=pal.bg, fg=pal.fg,
                                   font=pal.font_title, anchor="w")
        self._title_lbl.pack(side="left", padx=(8, 0))
        self._queue_lbl = tk.Label(body, text="", bg=pal.bg, fg=pal.muted,
                                   font=pal.font_small, anchor="w")
        self._queue_lbl.pack(fill="x", padx=12, pady=(4, 0))
        self._sub_lbl = tk.Label(body, text="", bg=pal.bg, fg=pal.muted,
                                 font=pal.font_small, anchor="w")
        self._sub_lbl.pack(fill="x", padx=12, pady=(0, 6))

    def _build_actions(self, body: tk.Frame) -> None:
        """错误提示、两行按钮区（行 1 主操作 / 行 2 交给原生框）与页脚。"""
        pal = self._pal
        self._error_lbl = tk.Label(body, text="", bg=pal.bg, fg=pal.error,
                                   font=pal.font_small, anchor="w",
                                   justify="left", wraplength=PANEL_WIDTH - 32)
        self._error_lbl.pack(fill="x", padx=12)
        self._btns = tk.Frame(body, bg=pal.bg)
        self._btns.pack(fill="x", padx=12, pady=(8, 2))
        self._btns2 = tk.Frame(body, bg=pal.bg)
        self._btns2.pack(fill="x", padx=12, pady=(0, 4))
        self._footer_lbl = tk.Label(body, text=FOOTER_TEXT, bg=pal.bg,
                                    fg=pal.muted, font=pal.font_small,
                                    anchor="w", justify="left",
                                    wraplength=PANEL_WIDTH - 32)
        self._footer_lbl.pack(fill="x", padx=12, pady=(0, 10))

    def _add_btn(self, text: str, command, kind: str = "secondary",
                 side: str = "left", row: int = 0,
                 padx: tuple[int, int] = (0, 0)) -> tk.Button:
        """创建并摆放一个方括号按钮（不抢焦点），登记到 _action_btns。"""
        host = self._btns2 if row else self._btns
        btn = agent_confirm_chrome.ps_button(
            host, text, command, kind=kind, palette=self._pal)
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
        self._req = None
        for name in ("_tool_lbl", "_summary_lbl", "_detail", "_allow_btn",
                     "_always_btn", "_deny_btn", "_defer_btn", "_approve_btn",
                     "_reject_btn", "_submit_btn", "_plan_body", "_copy_btn"):
            setattr(self, name, None)

    # ---- 复制 ----
    def copy_text(self) -> str:
        """当前面板内容的纯文本：权限=工具/摘要/详情原文，计划=原始 Markdown，提问=问题与已选项。"""
        req = self._req or {}
        if self._kind == "plan":
            return str(req.get("plan") or "")
        if self._kind == "question":
            body = getattr(self, "_question_body", None)
            return body.copy_text() if body is not None else ""
        parts: list[str] = []
        tool = str(req.get("tool_name") or "")
        summary = markup.plain_inline(str(req.get("summary") or ""))
        detail = self._detail_text(req)
        if tool:
            parts.append(f"工具：{tool}")
        if summary:
            parts.append(f"摘要：{summary}")
        if detail:
            parts.append(detail)
        return "\n\n".join(parts)

    def _copy_current(self) -> None:
        """复制当前内容到剪贴板；按钮短暂显示「已复制」，空内容提示错误。"""
        if not agent_confirm_chrome.copy_text(self, self.copy_text()):
            self.set_error("没有可复制的内容")
            return
        btn = self._copy_btn
        if btn is None:
            return
        try:
            btn.config(text="[ 已复制 ]")
            self.after(1200, lambda: self._restore_copy_btn(btn))
        except tk.TclError:
            pass

    @staticmethod
    def _restore_copy_btn(btn) -> None:
        """复制反馈消失：按钮文字恢复「复制」（按钮已销毁时忽略）。"""
        try:
            btn.config(text="[ 复制 ]")
        except tk.TclError:
            pass

    # ---- 按种类构建内容 ----
    def _build_permission(self, req: dict) -> None:
        """普通工具权限：工具名 + 摘要 + 只读详情；允许一次 / 总是允许 / 拒绝 / 原生框。"""
        pal = self._pal
        self._title_lbl.config(text=TITLE_TEXT)
        self._footer_lbl.config(text=FOOTER_TEXT)
        content = tk.Frame(self._content_host, bg=pal.bg)
        content.pack(fill="x", padx=12)
        self._tool_lbl = tk.Label(
            content, text="", bg=pal.bg, fg=pal.accent, font=pal.font_header,
            anchor="w")
        self._tool_lbl.pack(fill="x")
        self._summary_lbl = markup.MarkupText(
            content, pal, auto_height=True, bg=pal.bg)
        self._summary_lbl.pack(fill="x", pady=(2, 6))
        self._detail = tk.Text(
            content, height=PANEL_DETAIL_LINES, width=1, bg=pal.input_bg,
            fg=pal.fg, relief="flat", highlightthickness=1,
            highlightbackground=pal.border, font=pal.font_small, wrap="word",
            state="disabled", insertbackground=pal.accent,
            selectbackground=pal.select_bg, selectforeground=pal.fg,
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
        self._copy_btn = self._add_btn(
            "复制", self._copy_current, side="right", row=1, padx=(0, 6))

    def _fill_permission(self, req: dict) -> None:
        """填充普通权限请求的文本内容。"""
        tool = str(req.get("tool_name") or "")
        self._tool_lbl.config(text=f"工具：{tool}" if tool else "")
        self._summary_lbl.render_inline(str(req.get("summary") or ""))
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
        content = tk.Frame(self._content_host, bg=self._pal.bg)
        content.pack(fill="both", expand=True, padx=12, pady=(0, 4))
        self._plan_body = agent_confirm_bodies.PlanBody(
            content, str(req.get("plan") or ""), palette=self._pal)
        self._plan_body.frame.pack(fill="both", expand=True)
        self._approve_btn = self._add_btn(
            "批准并执行", lambda: self._decide("allow"), kind="primary")
        self._reject_btn = self._add_btn(
            "拒绝，继续规划", lambda: self._decide("deny"),
            kind="danger", padx=(6, 0))
        self._defer_btn = self._add_btn(
            "交给 CC 原生确认框", lambda: self._decide("defer"),
            side="right", row=1)
        self._copy_btn = self._add_btn(
            "复制", self._copy_current, side="right", row=1, padx=(0, 6))

    def _build_question(self, req: dict) -> None:
        """提问选择：单选 / 多选问题体 + 提交选择（全部答完才可用）/ 交给原生框。"""
        self._title_lbl.config(text=TITLE_QUESTION_TEXT)
        self._footer_lbl.config(text=FOOTER_QUESTION_TEXT)
        content = tk.Frame(self._content_host, bg=self._pal.bg)
        content.pack(fill="both", expand=True, padx=12, pady=(0, 4))
        self._question_body = agent_confirm_bodies.QuestionBody(
            content, req.get("questions") or [], palette=self._pal)
        self._question_body.frame.pack(fill="both", expand=True)
        self._question_body.on_change(self._refresh_submit)
        self._submit_btn = self._add_btn(
            "提交选择", self._submit_question, kind="primary")
        self._defer_btn = self._add_btn(
            "交给 CC 原生确认框", lambda: self._decide("defer"),
            side="right", row=1)
        self._copy_btn = self._add_btn(
            "复制", self._copy_current, side="right", row=1, padx=(0, 6))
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
        self._req = dict(req) if isinstance(req, dict) else None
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
        try:
            self.title(self.taskbar_title())
        except tk.TclError:
            pass
        self._error_lbl.config(text="")
        self.set_busy(False)
        self.deiconify()
        self._sync_topmost()

    def taskbar_title(self) -> str:
        """任务栏按钮 / 悬停缩略图标题：只含请求种类，不含项目、路径或请求详情。

        面板被暴露成任务栏窗口时（core.taskbar_expose），这就是面板自己的窗口标题。
        """
        return TASKBAR_TITLES.get(self._kind, TASKBAR_TITLES["permission"])

    def reveal_from_taskbar(self) -> None:
        """用户从任务栏唤出（暴露窗口拦下最小化命令，或占位窗回退路径）：抬到最前并聚焦，
        保持自定义最小化（标题条）状态。"""
        if self._closed:
            return
        try:
            self.deiconify()
            self._sync_topmost()
            self.focus_force()
        except tk.TclError:
            return

    def defer_from_taskbar(self) -> None:
        """任务栏右键关闭：交给现有决定流程（交回 CC 原生确认框，遵守忙碌保护）。"""
        self._decide("defer")

    def _sync_topmost(self) -> None:
        """同步窗口层级：等待作答期间置顶（不抢焦点）；应用内有模态 Toplevel 持 grab
        （如设置窗）时退回普通层并把它抬回最前，面板可见部分仍可点。"""
        modal = window_policy.modal_toplevel(self, exclude=self)
        try:
            self.attributes("-topmost", modal is None)
        except tk.TclError:
            pass
        try:
            (self if modal is None else modal).lift()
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
        """按给定左上角与高度移动面板（宽度固定 PANEL_WIDTH）；最大化时不跟随。

        用户拖动过（user_moved）时忽略传入的 x / y，保持当前左上角（仍夹在屏幕内），
        高度照常按传入值更新（切换请求种类时自适应）。
        """
        try:
            if self._win_state == "maximized":
                return
            if self._win_state == "minimized":
                h = self._titlebar_height()
            else:
                h = max(PANEL_MIN_HEIGHT, int(height))
            if self._user_moved:
                x, y = layout.drag_position(
                    int(self.winfo_x()), int(self.winfo_y()), self.WIDTH,
                    self._titlebar_height(), int(self.winfo_screenwidth()),
                    int(self.winfo_screenheight()))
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


__all__ = [
    "PANEL_WIDTH",
    "PANEL_MIN_HEIGHT",
    "WIN_STATES",
    "PANEL_GAP",
    "PANEL_MARGIN",
    "REQUEST_KINDS",
    "TITLE_TEXT",
    "TITLE_PLAN_TEXT",
    "TITLE_QUESTION_TEXT",
    "TASKBAR_TITLES",
    "FOOTER_TEXT",
    "FOOTER_PLAN_TEXT",
    "FOOTER_QUESTION_TEXT",
    "PermissionConfirmPanel",
]