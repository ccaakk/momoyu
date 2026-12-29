# -*- coding: utf-8 -*-
"""确认面板的 PowerShell 风格控件工厂（Tk UI 小工具）。

设计目标：
- 只依赖 tkinter 与 agent_confirm_theme；不 import settings_theme / work_timer，不做 IO。
- ps_button：方括号风格按钮，主按钮为反选白底，禁用态不变色、悬停前先查 state。
- ps_scrollbar：带 PS 配色的 tk.Scrollbar，不改全局 ttk 主题。
- build_titlebar：白色标题条（Windows PowerShell + 最小化 — / 最大化 □ / 关闭 ×），
  双击标题切换最大化；按钮悬停变色（关闭按钮红底白字）。
"""

from __future__ import annotations

import tkinter as tk

import agent_confirm_theme as ps  # PowerShell 蓝底配色与等宽字体

# 主 / 危险按钮配色（bg, fg, hover_bg, border）；其它 kind 用次级按钮样式
_BUTTON_STYLES = {
    "primary": (ps.PRIMARY_BG, ps.PRIMARY_FG, ps.PRIMARY_HOVER, ps.BORDER),
    "danger": (ps.BTN_BG, ps.DANGER, ps.HOVER, ps.DANGER_BORDER),
}
_SECONDARY = (ps.BTN_BG, ps.FG, ps.HOVER, ps.BORDER)
TITLE_TEXT = "Windows PowerShell"
SCROLLBAR_WIDTH = 12
GLYPH_MAXIMIZE = "□"
GLYPH_RESTORE = "❐"
GLYPH_MINIMIZE = "—"
GLYPH_CLOSE = "×"


def ps_button(parent: tk.Misc, text: str, command, kind: str = "secondary") -> tk.Button:
    """创建 PowerShell 方括号风格按钮：主按钮反选白底，禁用态不变色，不抢焦点。"""
    bg, fg, hover, border = _BUTTON_STYLES.get(kind, _SECONDARY)
    btn = tk.Button(
        parent, text=f"[ {text} ]", command=command, bg=bg, fg=fg,
        activebackground=hover, activeforeground=fg,
        disabledforeground=ps.DISABLED, relief="flat", bd=0,
        highlightthickness=1, highlightbackground=border,
        highlightcolor=border, cursor="hand2",
        font=ps.FONT_BTN_BOLD if kind == "primary" else ps.FONT_BTN,
        padx=10, pady=4, takefocus=0)

    def on_enter(_event) -> None:
        try:
            if str(btn.cget("state")) != "disabled":
                btn.config(bg=hover)
        except tk.TclError:
            pass

    def on_leave(_event) -> None:
        try:
            if str(btn.cget("state")) != "disabled":
                btn.config(bg=bg)
        except tk.TclError:
            pass

    btn.bind("<Enter>", on_enter)
    btn.bind("<Leave>", on_leave)
    return btn


def ps_scrollbar(parent: tk.Misc, command) -> tk.Scrollbar:
    """创建带 PowerShell 配色（深蓝槽 / 亮蓝滑块）的竖向 tk.Scrollbar。"""
    return tk.Scrollbar(
        parent, orient="vertical", command=command, bg=ps.SCROLL_BG,
        troughcolor=ps.SCROLL_TROUGH, activebackground=ps.SCROLL_ACTIVE,
        highlightthickness=0, bd=0, relief="flat", width=SCROLLBAR_WIDTH,
        takefocus=0)


def _title_button(bar: tk.Frame, text: str, callback, close: bool = False) -> tk.Label:
    """标题栏控制按钮：悬停变色（关闭为红底白字），点击触发 callback。"""
    lbl = tk.Label(bar, text=text, bg=ps.TITLE_BG, fg=ps.TITLE_FG,
                   font=ps.FONT_TITLE, cursor="hand2", padx=9, pady=2)
    lbl.pack(side="right", padx=(0, 2), pady=(3, 3))
    hover_bg = ps.TITLE_CLOSE_HOVER if close else ps.TITLE_HOVER
    hover_fg = "#ffffff" if close else ps.TITLE_FG

    def on_enter(_event) -> None:
        try:
            lbl.config(bg=hover_bg, fg=hover_fg)
        except tk.TclError:
            pass

    def on_leave(_event) -> None:
        try:
            lbl.config(bg=ps.TITLE_BG, fg=ps.TITLE_FG)
        except tk.TclError:
            pass

    lbl.bind("<Enter>", on_enter)
    lbl.bind("<Leave>", on_leave)
    lbl.bind("<Button-1>", lambda _e: callback())
    return lbl


def build_titlebar(parent: tk.Misc, on_close, on_minimize=None,
                   on_maximize=None, on_double=None) -> tuple[tk.Frame, dict]:
    """白色标题条：标题 + 右侧 — / □ / × 按钮；返回 (标题条, {"close","minimize","maximize"})。"""
    bar = tk.Frame(parent, bg=ps.TITLE_BG)
    title_lbl = tk.Label(bar, text=TITLE_TEXT, bg=ps.TITLE_BG, fg=ps.TITLE_FG,
                         font=ps.FONT_TITLE, anchor="w")
    title_lbl.pack(side="left", padx=(10, 0), pady=(5, 5))
    buttons = {"close": _title_button(bar, GLYPH_CLOSE, on_close, close=True)}
    if on_maximize is not None:
        buttons["maximize"] = _title_button(bar, GLYPH_MAXIMIZE, on_maximize)
    if on_minimize is not None:
        buttons["minimize"] = _title_button(bar, GLYPH_MINIMIZE, on_minimize)
    if on_double is not None:
        for widget in (bar, title_lbl):
            widget.bind("<Double-Button-1>", lambda _e: on_double())
    return bar, buttons


__all__ = [
    "TITLE_TEXT",
    "SCROLLBAR_WIDTH",
    "GLYPH_MAXIMIZE",
    "GLYPH_RESTORE",
    "GLYPH_MINIMIZE",
    "GLYPH_CLOSE",
    "ps_button",
    "ps_scrollbar",
    "build_titlebar",
]