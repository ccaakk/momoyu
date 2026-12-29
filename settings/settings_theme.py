# -*- coding: utf-8 -*-
"""设置窗口视觉主题：配色、ttk 扁平暗色样式与控件工厂（卡片 / 输入框 / 按钮 / 提示）。

仅 UI 层使用（依赖 tkinter / ttk）；不 import work_timer，不做任何 IO。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

# 配色（与主界面暗色主题一致，另加面板 / 输入框 / 悬停色）
BG = "#20242c"
PANEL = "#191e26"
BORDER = "#2c3442"
DIVIDER = "#3a4048"
INPUT = "#262c36"
INPUT_DISABLED = "#22272f"
HOVER = "#2b323d"
ACCENT = "#4fc3f7"
ACCENT_HOVER = "#6fd0fb"
ACCENT_TEXT = "#0d1b24"
FG = "#e8eaed"
MUTED = "#8b93a1"
GREEN = "#6ee7a0"
ORANGE = "#ffb74d"
DANGER = "#ff8a80"

FONT_FAMILY = "Microsoft YaHei UI"
FONT_BODY = (FONT_FAMILY, 9)
FONT_SMALL = (FONT_FAMILY, 8)
FONT_CARD = (FONT_FAMILY, 10, "bold")
FONT_BUTTON = (FONT_FAMILY, 9, "bold")

# 说明文字默认换行宽度（窗口 680 - 侧栏 150 - 边距）
WRAP = 420


def setup_styles(widget: tk.Misc) -> None:
    """建立扁平暗色 ttk 样式：单选 / 复选 / 细滚动条（clam 主题）。"""
    st = ttk.Style(widget)
    st.theme_use("clam")
    st.configure("wt.TRadiobutton", background=PANEL, foreground=FG,
                 focuscolor=PANEL, font=FONT_BODY)
    st.map("wt.TRadiobutton", background=[("active", PANEL)],
           foreground=[("active", ACCENT), ("selected", ACCENT),
                       ("disabled", MUTED)])
    st.configure("wt.TCheckbutton", background=PANEL, foreground=FG,
                 focuscolor=PANEL, font=FONT_BODY)
    st.map("wt.TCheckbutton", background=[("active", PANEL)],
           foreground=[("active", ACCENT), ("disabled", MUTED)])
    st.configure("wt.Vertical.TScrollbar", gripcount=0, arrowsize=8,
                 background=DIVIDER, darkcolor=PANEL, lightcolor=PANEL,
                 troughcolor=PANEL, bordercolor=PANEL, arrowcolor=MUTED)
    st.map("wt.Vertical.TScrollbar", background=[("active", HOVER)])


def card(parent: tk.Misc, title: str = "", hint: str = "") -> tk.Frame:
    """建一张卡片（PANEL 底 + 1px BORDER 边框），返回内容区 Frame。

    title / hint 可为空；内容请 pack 到返回的 Frame 里，宽度随窗口自适应。
    """
    outer = tk.Frame(parent, bg=BG)
    outer.pack(fill="x", pady=(0, 10))
    box = tk.Frame(outer, bg=PANEL, highlightthickness=1,
                   highlightbackground=BORDER)
    box.pack(fill="x")
    body = tk.Frame(box, bg=PANEL)
    body.pack(fill="x", padx=14, pady=12)
    if title:
        tk.Label(body, text=title, bg=PANEL, fg=FG, font=FONT_CARD,
                 anchor="w").pack(fill="x", pady=(0, 2))
    if hint:
        tk.Label(body, text=hint, bg=PANEL, fg=MUTED, font=FONT_SMALL,
                 anchor="w", justify="left", wraplength=WRAP).pack(
                     fill="x", pady=(2, 8))
    return body


def card_head(body: tk.Frame, title: str) -> tk.Frame:
    """卡片标题行（左标题，返回整行 Frame，可在右侧追加开关等控件）。"""
    head = tk.Frame(body, bg=PANEL)
    head.pack(fill="x", pady=(0, 4))
    tk.Label(head, text=title, bg=PANEL, fg=FG, font=FONT_CARD,
             anchor="w").pack(side="left")
    return head


def field_row(parent: tk.Frame, label: str, label_width: int = 14) -> tk.Frame:
    """卡片内一行：左侧固定宽标签 + 右侧控件容器（返回容器 Frame）。"""
    row = tk.Frame(parent, bg=PANEL)
    row.pack(fill="x", pady=3)
    tk.Label(row, text=label, bg=PANEL, fg=FG, width=label_width,
             anchor="w", font=FONT_BODY).pack(side="left")
    host = tk.Frame(row, bg=PANEL)
    host.pack(side="left", fill="x", expand=True)
    return host


def _bind_focus(entry: tk.Widget, shell: tk.Frame) -> None:
    """输入框聚焦时外壳边框变 ACCENT，失焦恢复 BORDER。"""
    entry.bind("<FocusIn>", lambda _e: shell.config(bg=ACCENT))
    entry.bind("<FocusOut>", lambda _e: shell.config(bg=BORDER))


def input(parent: tk.Misc, var: tk.Variable, width: int = 10, *,
          show: str | None = None) -> tk.Entry:
    """带 1px 边框的扁平输入框（聚焦边框变亮）；自动摆进 parent 左侧。"""
    shell = tk.Frame(parent, bg=BORDER, padx=1, pady=1)
    shell.pack(side="left")
    entry = tk.Entry(shell, textvariable=var, width=width, bg=INPUT, fg=FG,
                     insertbackground=ACCENT, relief="flat",
                     highlightthickness=0, font=FONT_BODY,
                     readonlybackground=INPUT_DISABLED,
                     disabledbackground=PANEL, disabledforeground=MUTED)
    if show is not None:
        entry.config(show=show)
    entry.pack(ipady=2)
    _bind_focus(entry, shell)
    return entry


def spin(parent: tk.Misc, var: tk.Variable, low: int, high: int,
         width: int = 5) -> tk.Spinbox:
    """带 1px 边框的扁平数字 Spinbox；自动摆进 parent 左侧。"""
    shell = tk.Frame(parent, bg=BORDER, padx=1, pady=1)
    shell.pack(side="left")
    box = tk.Spinbox(shell, from_=low, to=high, textvariable=var,
                     width=width, bg=INPUT, fg=FG, buttonbackground=DIVIDER,
                     insertbackground=ACCENT, relief="flat",
                     highlightthickness=0, font=FONT_BODY,
                     disabledbackground=PANEL, disabledforeground=MUTED)
    box.pack(ipady=2)
    _bind_focus(box, shell)
    return box


def _hover(btn: tk.Button, color: str) -> None:
    """悬停换底色；禁用状态下不变。"""
    try:
        if str(btn.cget("state")) != "disabled":
            btn.config(bg=color)
    except tk.TclError:
        pass


def flat_button(parent: tk.Misc, text: str, command, kind: str = "ghost") -> tk.Button:
    """扁平按钮：primary（ACCENT 底）/ ghost（HOVER 底）/ danger（DANGER 字），悬停提亮。"""
    styles = {
        "primary": (ACCENT, ACCENT_TEXT, ACCENT_HOVER),
        "ghost": (HOVER, FG, "#333c49"),
        "danger": (PANEL, DANGER, "#2b323d"),
    }
    bg, fg, hover_bg = styles.get(kind, styles["ghost"])
    btn = tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                    activebackground=hover_bg, activeforeground=fg,
                    disabledforeground=MUTED, relief="flat", bd=0,
                    highlightthickness=0, cursor="hand2", padx=12, pady=4,
                    font=FONT_BUTTON if kind == "primary" else FONT_BODY)
    btn.bind("<Enter>", lambda _e: _hover(btn, hover_bg))
    btn.bind("<Leave>", lambda _e: _hover(btn, bg))
    return btn


def suffix(parent: tk.Misc, text: str,
           padx: tuple[int, int] = (4, 0)) -> tk.Label:
    """输入框右侧的灰色小字单位 / 说明。"""
    lbl = tk.Label(parent, text=text, bg=PANEL, fg=MUTED, font=FONT_SMALL)
    lbl.pack(side="left", padx=padx)
    return lbl


def hint(parent: tk.Misc, text: str, wraplength: int = WRAP) -> tk.Label:
    """卡片内的灰色说明文字（自动换行）。"""
    lbl = tk.Label(parent, text=text, bg=PANEL, fg=MUTED, font=FONT_SMALL,
                   justify="left", anchor="w", wraplength=wraplength)
    lbl.pack(fill="x", pady=(4, 0))
    return lbl


def divider(parent: tk.Misc, pady: tuple[int, int] = (8, 4)) -> tk.Frame:
    """卡片内分隔线。"""
    line = tk.Frame(parent, bg=DIVIDER, height=1)
    line.pack(fill="x", pady=pady)
    return line


__all__ = [
    "BG", "PANEL", "BORDER", "DIVIDER", "INPUT", "INPUT_DISABLED", "HOVER",
    "ACCENT", "ACCENT_HOVER", "ACCENT_TEXT", "FG", "MUTED", "GREEN", "ORANGE",
    "DANGER", "FONT_FAMILY", "FONT_BODY", "FONT_SMALL", "FONT_CARD",
    "FONT_BUTTON", "WRAP", "setup_styles", "card", "card_head", "field_row",
    "input", "spin", "flat_button", "suffix", "hint", "divider",
]