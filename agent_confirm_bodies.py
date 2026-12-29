# -*- coding: utf-8 -*-
"""确认面板交互内容体（Tk UI，PowerShell 蓝底风格）：计划正文与单选 / 多选问题。

设计目标：
- 只依赖 tkinter、agent_confirm_theme 与 agent_confirm_chrome；不 import settings_theme /
  work_timer，不做 IO / 网络请求；配色与等宽字体统一取自 PowerShell 经典蓝底调色板。
- PlanBody：只读滚动文本框展示计划正文，answers() 恒为 None（决定由面板按钮给出）。
- QuestionBody：每题一块（header 小字 + 问题正文 + 选项），单选用 Radiobutton、
  多选（multi_select=True）用 Checkbutton（复选框），选项下方显示淡色说明；内容放在
  限高可滚动画布内，避免 4×4 选项超出屏幕。
  answers() 仅在全部问题都已选择时返回 {问题原文: 选项 label 或按选项顺序用 ", "
  连接的多个 label}，否则返回 None。
- 只构建控件与读值；Tk 异常由上层面板捕获处理。
"""

from __future__ import annotations

import tkinter as tk

import agent_confirm_chrome as chrome  # PowerShell 风格滚动条
import agent_confirm_theme as ps  # PowerShell 蓝底配色与等宽字体

# 尺寸常量（像素 / 字符）：按 Consolas 10pt 在 640px PowerShell 面板内不溢出取值
PLAN_ROWS = 14
PLAN_WIDTH = 72
QUESTION_AREA_MAX_H = 340
QUESTION_AREA_MIN_H = 60
QUESTION_AREA_WIDTH = 586
QUESTION_WRAP = 574
DESC_WRAP = 548
ANSWER_JOIN = ", "


class PlanBody:
    """计划正文体：深蓝只读滚动文本框。"""

    def __init__(self, parent: tk.Misc, plan: str):
        self.frame = tk.Frame(parent, bg=ps.BG)
        self._text = tk.Text(
            self.frame, height=PLAN_ROWS, width=PLAN_WIDTH, bg=ps.INPUT_BG,
            fg=ps.FG, relief="flat", highlightthickness=1,
            highlightbackground=ps.BORDER, font=ps.FONT_BODY,
            wrap="word", padx=10, pady=8, takefocus=0,
            insertbackground=ps.ACCENT, selectbackground=ps.SELECT_BG,
            selectforeground=ps.FG)
        self._bar = chrome.ps_scrollbar(self.frame, self._text.yview)
        self._text.configure(yscrollcommand=self._bar.set)
        self._text.pack(side="left", fill="both", expand=True)
        self._bar.pack(side="right", fill="y")
        self._text.insert("1.0", str(plan or ""))
        self._text.configure(state="disabled")

    def answers(self) -> None:
        """计划体不产生 answers（批准 / 拒绝由面板按钮决定）。"""
        return None

    def on_change(self, _callback) -> None:
        """计划体没有选择变化事件（保留与 QuestionBody 一致的接口）。"""
        return None


class QuestionBody:
    """提问选择体：单选 / 多选（复选框）问题列表，限高可滚动。"""

    def __init__(self, parent: tk.Misc, questions: list[dict]):
        self._callbacks: list = []
        self._states: list[dict] = []
        self.questions = list(questions or [])
        self.frame = tk.Frame(parent, bg=ps.BG)
        self._canvas = tk.Canvas(
            self.frame, bg=ps.BG, highlightthickness=0, bd=0,
            width=QUESTION_AREA_WIDTH, height=QUESTION_AREA_MAX_H)
        self._bar = chrome.ps_scrollbar(self.frame, lambda *args: self._canvas.yview(*args))
        self._canvas.configure(yscrollcommand=self._bar.set)
        self._bar.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)
        self._inner = tk.Frame(self._canvas, bg=ps.BG)
        self._window = self._canvas.create_window(
            (0, 0), window=self._inner, anchor="nw")
        self._on_wheel = self._bind_wheel_handler()
        self._build_questions()
        self._inner.bind("<Configure>", self._on_inner_configure)
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        for widget in (self._canvas, self._inner):
            widget.bind("<MouseWheel>", self._on_wheel)
        try:
            self._inner.update_idletasks()
            height = int(self._inner.winfo_reqheight())
            self._canvas.configure(height=max(
                QUESTION_AREA_MIN_H, min(QUESTION_AREA_MAX_H, height)))
        except tk.TclError:
            pass
        self._on_inner_configure()

    # ---- 构建 ----
    def _option_widget(self, multi: bool, label: str, var) -> tk.Widget:
        """单个选项控件：多选 Checkbutton / 单选 Radiobutton（PowerShell 配色）。"""
        common = dict(
            text=label, bg=ps.BG, fg=ps.FG,
            activebackground=ps.BG, activeforeground=ps.ACCENT,
            selectcolor=ps.SELECT_BG, disabledforeground=ps.DISABLED,
            highlightthickness=0, bd=0, anchor="w", justify="left",
            wraplength=DESC_WRAP, font=ps.FONT_BODY, takefocus=0)
        if multi:
            return tk.Checkbutton(self._inner, variable=var,
                                  command=self._notify, **common)
        return tk.Radiobutton(self._inner, variable=var, value=label,
                              command=self._notify, **common)

    def _build_questions(self) -> None:
        """为每个问题构建标题、题干与选项控件，并记录读值所需变量。"""
        for q in self.questions:
            if not isinstance(q, dict):
                continue
            header = str(q.get("header") or "")
            text = str(q.get("question") or "")
            options = q.get("options") if isinstance(q.get("options"), list) else []
            if header:
                tk.Label(self._inner, text=header, bg=ps.BG, fg=ps.ACCENT,
                         font=ps.FONT_HEADER, anchor="w").pack(
                             fill="x", padx=4, pady=(6, 0))
            tk.Label(self._inner, text=text, bg=ps.BG, fg=ps.FG,
                     font=ps.FONT_BODY, anchor="w", justify="left",
                     wraplength=QUESTION_WRAP).pack(
                         fill="x", padx=4, pady=(2, 4))
            multi = q.get("multi_select") is True
            state = {"question": text, "multi": multi, "labels": [],
                     "items": [], "var": None}
            if not multi:
                state["var"] = tk.StringVar(value="")
            for opt in options:
                if not isinstance(opt, dict):
                    continue
                label = str(opt.get("label") or "")
                desc = str(opt.get("description") or "")
                if not label:
                    continue
                var = tk.BooleanVar(value=False) if multi else state["var"]
                widget = self._option_widget(multi, label, var)
                widget.pack(fill="x", padx=4, pady=(2, 0))
                self._bind_wheel(widget)
                state["labels"].append(label)
                if multi:
                    state["items"].append((label, var))
                if desc:
                    desc_lbl = tk.Label(
                        self._inner, text=desc, bg=ps.BG, fg=ps.MUTED,
                        font=ps.FONT_SMALL, anchor="w", justify="left",
                        wraplength=DESC_WRAP)
                    desc_lbl.pack(fill="x", padx=(26, 4), pady=(0, 2))
                    self._bind_wheel(desc_lbl)
            tk.Frame(self._inner, bg=ps.BG, height=4).pack(fill="x")
            self._states.append(state)

    def _bind_wheel(self, widget: tk.Widget) -> None:
        """给子控件也绑定滚轮，指针停在选项上时也能滚动。"""
        try:
            widget.bind("<MouseWheel>", self._on_wheel)
        except tk.TclError:
            pass

    # ---- 读值 / 变化通知 ----
    def answers(self) -> dict | None:
        """全部问题都已选择时返回作答映射；任一题未选返回 None。"""
        if not self._states:
            return None
        out: dict = {}
        for state in self._states:
            labels = state["labels"]
            if not labels:
                return None
            if state["multi"]:
                picked = [label for label, var in state["items"]
                          if bool(var.get())]
                if not picked:
                    return None
                out[state["question"]] = ANSWER_JOIN.join(picked)
            else:
                value = str(state["var"].get())
                if value not in labels:
                    return None
                out[state["question"]] = value
        return out

    def on_change(self, callback) -> None:
        """注册勾选 / 单选变化回调（用于父面板刷新提交按钮可用状态）。"""
        if callable(callback):
            self._callbacks.append(callback)

    def _notify(self) -> None:
        for callback in list(self._callbacks):
            callback()

    # ---- 滚动 ----
    def _bind_wheel_handler(self):
        def on_wheel(event):
            try:
                if event.delta:
                    step = -1 if event.delta > 0 else 1
                    self._canvas.yview_scroll(step, "units")
            except tk.TclError:
                pass
        return on_wheel

    def _on_inner_configure(self, _event=None) -> None:
        try:
            self._canvas.configure(scrollregion=self._canvas.bbox("all"))
        except tk.TclError:
            pass

    def _on_canvas_configure(self, event=None) -> None:
        try:
            width = event.width if event is not None else QUESTION_AREA_WIDTH
            self._canvas.itemconfigure(self._window, width=max(60, int(width)))
        except tk.TclError:
            pass


__all__ = [
    "PLAN_ROWS",
    "PLAN_WIDTH",
    "QUESTION_AREA_MAX_H",
    "QUESTION_AREA_WIDTH",
    "ANSWER_JOIN",
    "PlanBody",
    "QuestionBody",
]