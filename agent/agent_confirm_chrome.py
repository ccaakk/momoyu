# -*- coding: utf-8 -*-
"""确认面板的按钮 / 滚动条 / 输入框 / 标题条控件工厂（Tk UI 小工具，按调色板渲染）。

设计目标：
- 只依赖 tkinter 与 agent_confirm_theme；不 import settings_theme / work_timer，不做 IO。
- palette 参数缺省为 PowerShell 调色板，旧调用方不传也能用；传入其它调色板即切换样式。
- ps_button：方括号风格按钮，主按钮为反选底色，禁用态不变色、悬停前先查 state。
- ps_scrollbar：带调色板配色的 tk.Scrollbar，不改全局 ttk 主题。
- copy_text：把文本写入剪贴板（确认面板「复制」按钮用），Tk 异常不抛出。
- ps_entry：调色板风格的单行输入框（自定义答案用），扁平无凸起、边框取 pal.border。
- build_titlebar：标题条（标题文字取 pal.title_text + 最小化 — / 最大化 □ / 关闭 ×），
  双击标题切换最大化；按钮悬停变色（关闭按钮红底白字）；可选绑定标题条拖动回调
  （空白处与标题文字可拖，控制按钮不触发）。
"""

from __future__ import annotations

import tkinter as tk

import agent.agent_confirm_theme as ps  # 三套调色板与样式名

TITLE_TEXT = ps.POWERSHELL_THEME.title_text  # 旧常量（PowerShell 标题条文字）
SCROLLBAR_WIDTH = 12
GLYPH_MAXIMIZE = "□"
GLYPH_RESTORE = "❐"
GLYPH_MINIMIZE = "—"
GLYPH_CLOSE = "×"


def _palette(palette):
    """取调色板：缺省时回退 PowerShell 蓝。"""
    return palette if palette is not None else ps.POWERSHELL_THEME


def _button_style(pal, kind: str) -> tuple:
    """按按钮种类取 (bg, fg, hover_bg, border)；未知 kind 用次级按钮样式。"""
    if kind == "primary":
        return (pal.primary_bg, pal.primary_fg, pal.primary_hover, pal.border)
    if kind == "danger":
        return (pal.btn_bg, pal.danger, pal.hover, pal.danger_border)
    return (pal.btn_bg, pal.fg, pal.hover, pal.border)


def ps_button(parent: tk.Misc, text: str, command, kind: str = "secondary",
              palette=None) -> tk.Button:
    """创建方括号风格按钮：主按钮反选底色，禁用态不变色，不抢焦点。"""
    pal = _palette(palette)
    bg, fg, hover, border = _button_style(pal, kind)
    btn = tk.Button(
        parent, text=f"[ {text} ]", command=command, bg=bg, fg=fg,
        activebackground=hover, activeforeground=fg,
        disabledforeground=pal.disabled, relief="flat", bd=0,
        highlightthickness=1, highlightbackground=border,
        highlightcolor=border, cursor="hand2",
        font=pal.font_btn_bold if kind == "primary" else pal.font_btn,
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


def copy_text(widget: tk.Misc, text: str) -> bool:
    """把文本写入剪贴板（复制按钮用）；空文本或 Tk 异常返回 False。"""
    data = str(text or "")
    if not data:
        return False
    try:
        widget.clipboard_clear()
        widget.clipboard_append(data)
        widget.update_idletasks()
        return True
    except tk.TclError:
        return False


def ps_scrollbar(parent: tk.Misc, command, palette=None) -> tk.Scrollbar:
    """创建带调色板配色的竖向 tk.Scrollbar。"""
    pal = _palette(palette)
    return tk.Scrollbar(
        parent, orient="vertical", command=command, bg=pal.scroll_bg,
        troughcolor=pal.scroll_trough, activebackground=pal.scroll_active,
        highlightthickness=0, bd=0, relief="flat", width=SCROLLBAR_WIDTH,
        takefocus=0)


def ps_entry(parent: tk.Misc, var, palette=None, width: int = 40) -> tk.Entry:
    """调色板风格的单行输入框：背景 pal.input_bg、文字 pal.fg、边框 pal.border。"""
    pal = _palette(palette)
    return tk.Entry(
        parent, textvariable=var, width=width, bg=pal.input_bg, fg=pal.fg,
        insertbackground=pal.accent, selectbackground=pal.select_bg,
        selectforeground=pal.fg, relief="flat", bd=0, highlightthickness=1,
        highlightbackground=pal.border, highlightcolor=pal.accent,
        disabledbackground=pal.input_bg, disabledforeground=pal.disabled,
        font=pal.font_body)


def _title_button(bar: tk.Frame, text: str, callback, close: bool = False,
                  palette=None) -> tk.Label:
    """标题栏控制按钮：悬停变色（关闭为红底白字），点击触发 callback。"""
    pal = _palette(palette)
    lbl = tk.Label(bar, text=text, bg=pal.title_bg, fg=pal.title_fg,
                   font=pal.font_title, cursor="hand2", padx=9, pady=2)
    lbl.pack(side="right", padx=(0, 2), pady=(3, 3))
    hover_bg = pal.title_close_hover if close else pal.title_hover
    hover_fg = "#ffffff" if close else pal.title_fg

    def on_enter(_event) -> None:
        try:
            lbl.config(bg=hover_bg, fg=hover_fg)
        except tk.TclError:
            pass

    def on_leave(_event) -> None:
        try:
            lbl.config(bg=pal.title_bg, fg=pal.title_fg)
        except tk.TclError:
            pass

    lbl.bind("<Enter>", on_enter)
    lbl.bind("<Leave>", on_leave)
    lbl.bind("<Button-1>", lambda _e: callback())
    return lbl


def build_titlebar(parent: tk.Misc, on_close, on_minimize=None,
                   on_maximize=None, on_double=None, palette=None,
                   on_drag_press=None, on_drag_motion=None,
                   on_drag_release=None) -> tuple[tk.Frame, dict]:
    """标题条：标题（pal.title_text）+ 右侧 — / □ / × 按钮；返回 (标题条, {"close","minimize","maximize"})。

    传入 on_drag_press / on_drag_motion / on_drag_release 时，标题条空白处与标题文字绑定
    <ButtonPress-1> / <B1-Motion> / <ButtonRelease-1>（add="+" 保留双击最大化绑定）；
    控制按钮是独立子 Label，不会触发拖动。
    """
    pal = _palette(palette)
    bar = tk.Frame(parent, bg=pal.title_bg)
    title_lbl = tk.Label(bar, text=pal.title_text, bg=pal.title_bg,
                         fg=pal.title_fg, font=pal.font_title, anchor="w")
    title_lbl.pack(side="left", padx=(10, 0), pady=(5, 5))
    buttons = {"close": _title_button(bar, GLYPH_CLOSE, on_close, close=True,
                                      palette=pal)}
    if on_maximize is not None:
        buttons["maximize"] = _title_button(bar, GLYPH_MAXIMIZE, on_maximize,
                                            palette=pal)
    if on_minimize is not None:
        buttons["minimize"] = _title_button(bar, GLYPH_MINIMIZE, on_minimize,
                                            palette=pal)
    if on_double is not None:
        for widget in (bar, title_lbl):
            widget.bind("<Double-Button-1>", lambda _e: on_double())
    drag_binds = (
        ("<ButtonPress-1>", on_drag_press),
        ("<B1-Motion>", on_drag_motion),
        ("<ButtonRelease-1>", on_drag_release),
    )
    for sequence, callback in drag_binds:
        if callback is None:
            continue
        for widget in (bar, title_lbl):
            widget.bind(sequence, callback, add="+")
    return bar, buttons


__all__ = [
    "TITLE_TEXT",
    "SCROLLBAR_WIDTH",
    "GLYPH_MAXIMIZE",
    "GLYPH_RESTORE",
    "GLYPH_MINIMIZE",
    "GLYPH_CLOSE",
    "ps_button",
    "copy_text",
    "ps_scrollbar",
    "ps_entry",
    "build_titlebar",
]