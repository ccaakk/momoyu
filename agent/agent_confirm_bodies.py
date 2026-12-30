# -*- coding: utf-8 -*-
"""确认面板交互内容体（Tk UI，按调色板配色）：计划正文与单选 / 多选问题。

设计目标：
- 只依赖 tkinter、agent_confirm_theme 与 agent_confirm_chrome；不 import settings_theme /
  work_timer，不做 IO / 网络请求；配色与字体取自传入的调色板（缺省 PowerShell 蓝）。
- PlanBody：只读滚动文本框按块级 Markdown 渲染计划正文（MarkupText），
  answers() 恒为 None（决定由面板按钮给出）。
- QuestionBody：每题一块（header 小字 + 问题正文 + 选项 + 「Type something」自定义行），
  单选用 Radiobutton、多选（multi_select=True）用 Checkbutton（复选框），选项文字与下方
  淡色说明按行内 Markdown 渲染（点选项文字等同点控件）；自定义行带输入框，输入即选中该项。
  内容放在限高可滚动画布内，避免 4×4 选项超出屏幕。answers() 返回原始问题 / 选项文本：
  全部问题都已选择时返回 {问题原文: 选项 label（多选按选项顺序用 ", " 连接）或自定义文本
  （多选为选项后追加 ", 自定义文本")}，否则返回 None。
- 单选初始用独立哨兵（RADIO_UNSET）且 Radiobutton 传独立 tristatevalue，避免 Tk 默认
  tristatevalue="" 与初值 "" 相同导致全部单选框画成三态（看起来全选）。
- 只构建控件与读值；Tk 异常由上层面板捕获处理。
"""

from __future__ import annotations

import tkinter as tk

import agent.agent_confirm_chrome as chrome  # 调色板风格滚动条 / 输入框
import agent.agent_confirm_markup as markup  # Markdown 富文本 Text
import agent.agent_confirm_theme as ps  # 三套调色板

# 尺寸常量（像素 / 字符）：按默认字体在 640px 面板内不溢出取值
PLAN_ROWS = 14
PLAN_WIDTH = 72
QUESTION_AREA_MAX_H = 340
QUESTION_AREA_MIN_H = 60
QUESTION_AREA_WIDTH = 586
ANSWER_JOIN = ", "
# 「Type something」自定义选项：显示文案与输入长度上限（= agent_permission.ANSWER_MAX_CHARS）
CUSTOM_LABEL = "Type something"
CUSTOM_TEXT_MAX = 1000
# 单选哨兵（逐题用 _unique_value 去重）：未选初值 / Radiobutton 三态值 / 自定义选项取值
RADIO_UNSET = "__momoyu_unset__"
RADIO_TRISTATE = "__momoyu_tristate__"
CUSTOM_VALUE_BASE = "__momoyu_custom__"


def _palette(palette):
    """取调色板：缺省时回退 PowerShell 蓝。"""
    return palette if palette is not None else ps.POWERSHELL_THEME


def _unique_value(base: str, taken) -> str:
    """生成不与 taken 中任何值重复的哨兵字符串（撞上真实 label 时追加下划线）。"""
    value = base
    while value in taken:
        value += "_"
    return value


class PlanBody:
    """计划正文体：按块级 Markdown 渲染的只读滚动文本框（按调色板配色）。"""

    def __init__(self, parent: tk.Misc, plan: str, palette=None):
        pal = _palette(palette)
        self._pal = pal
        self.frame = tk.Frame(parent, bg=pal.bg)
        self._text = markup.MarkupText(
            self.frame, pal, blocks=True, height=PLAN_ROWS,
            width=PLAN_WIDTH, bg=pal.input_bg, wrap="word",
            padx=10, pady=8, border=pal.border)
        self._bar = chrome.ps_scrollbar(self.frame, self._text.yview, palette=pal)
        self._text.configure(yscrollcommand=self._bar.set)
        self._text.pack(side="left", fill="both", expand=True)
        self._bar.pack(side="right", fill="y")
        self._text.render_blocks(str(plan or ""))

    def answers(self) -> None:
        """计划体不产生 answers（批准 / 拒绝由面板按钮决定）。"""
        return None

    def on_change(self, _callback) -> None:
        """计划体没有选择变化事件（保留与 QuestionBody 一致的接口）。"""
        return None


class QuestionBody:
    """提问选择体：单选 / 多选（复选框）问题列表，限高可滚动。"""

    def __init__(self, parent: tk.Misc, questions: list[dict], palette=None):
        pal = _palette(palette)
        self._pal = pal
        self._callbacks: list = []
        self._states: list[dict] = []
        self.questions = list(questions or [])
        self.frame = tk.Frame(parent, bg=pal.bg)
        self._canvas = tk.Canvas(
            self.frame, bg=pal.bg, highlightthickness=0, bd=0,
            width=QUESTION_AREA_WIDTH, height=QUESTION_AREA_MAX_H)
        self._bar = chrome.ps_scrollbar(
            self.frame, lambda *args: self._canvas.yview(*args), palette=pal)
        self._canvas.configure(yscrollcommand=self._bar.set)
        self._bar.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)
        self._inner = tk.Frame(self._canvas, bg=pal.bg)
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
    def _option_widget(self, multi: bool, label: str, var,
                       parent=None, tristate: str | None = None) -> tk.Widget:
        """单个选项控件：多选 Checkbutton / 单选 Radiobutton（文字由其旁 MarkupText 渲染）。"""
        pal = self._pal
        parent = parent if parent is not None else self._inner
        common = dict(
            text="", bg=pal.bg, fg=pal.fg,
            activebackground=pal.bg, activeforeground=pal.accent,
            selectcolor=pal.select_bg, disabledforeground=pal.disabled,
            highlightthickness=0, bd=0, anchor="w", justify="left",
            font=pal.font_body, takefocus=0)
        if multi:
            return tk.Checkbutton(parent, variable=var,
                                  command=self._notify, **common)
        return tk.Radiobutton(parent, variable=var, value=label,
                              tristatevalue=tristate or RADIO_TRISTATE,
                              command=self._notify, **common)

    def _build_questions(self) -> None:
        """为每个问题构建标题、题干、选项行与自定义行，并记录读值所需变量。"""
        pal = self._pal
        for q in self.questions:
            if not isinstance(q, dict):
                continue
            header = str(q.get("header") or "")
            text = str(q.get("question") or "")
            options = q.get("options") if isinstance(q.get("options"), list) else []
            if header:
                tk.Label(self._inner, text=markup.plain_inline(header), bg=pal.bg,
                         fg=pal.accent, font=pal.font_header, anchor="w").pack(
                             fill="x", padx=4, pady=(6, 0))
            self._pack_markup(text, padx=4, pady=(2, 4))
            multi = q.get("multi_select") is True
            pairs = []
            for opt in options:
                if not isinstance(opt, dict):
                    continue
                label = str(opt.get("label") or "")
                if not label:
                    continue
                pairs.append((label, str(opt.get("description") or "")))
            state = self._new_state(text, multi,
                                    [label for label, _desc in pairs])
            state["header"] = header
            for label, desc in pairs:
                self._add_option_row(state, label, desc)
            self._add_custom_row(state)
            tk.Frame(self._inner, bg=pal.bg, height=4).pack(fill="x")
            self._states.append(state)

    def _new_state(self, question: str, multi: bool,
                   labels: list[str]) -> dict:
        """一题的读值状态；未选 / 三态 / 自定义三个哨兵互不相同且避开真实 label。"""
        custom_value = _unique_value(CUSTOM_VALUE_BASE, labels)
        unset_value = _unique_value(RADIO_UNSET,
                                    list(labels) + [custom_value])
        tristate = _unique_value(
            RADIO_TRISTATE, list(labels) + [custom_value, unset_value])
        state = {
            "question": question, "multi": multi, "labels": [], "items": [],
            "header": "",
            "var": None, "custom_value": custom_value, "tristate": tristate,
            "custom_var": None, "custom_text": tk.StringVar(value=""),
            "custom_entry": None, "custom_widget": None,
        }
        if multi:
            state["custom_var"] = tk.BooleanVar(value=False)
        else:
            state["var"] = tk.StringVar(value=unset_value)
        return state

    def _add_option_row(self, state: dict, label: str, desc: str) -> None:
        """一个普通选项行：单 / 复选框 + 行内 Markdown 选项文字 + 可选淡色说明。"""
        pal = self._pal
        multi = state["multi"]
        var = tk.BooleanVar(value=False) if multi else state["var"]
        row = tk.Frame(self._inner, bg=pal.bg)
        row.pack(fill="x", padx=4, pady=(2, 0))
        widget = self._option_widget(multi, label, var, row,
                                     tristate=state["tristate"])
        widget.pack(side="left", anchor="n")
        label_text = markup.MarkupText(
            row, pal, auto_height=True, bg=pal.bg, cursor="hand2")
        label_text.pack(side="left", fill="x", expand=True)
        label_text.render_inline(label)
        self._bind_invoke(label_text, widget)
        for part in (row, widget, label_text):
            self._bind_wheel(part)
        state["labels"].append(label)
        if multi:
            state["items"].append((label, var))
        if desc:
            desc_text = self._pack_markup(
                desc, fg=pal.muted, font=pal.font_small,
                padx=(26, 4), pady=(0, 2))
            self._bind_wheel(desc_text)

    def _add_custom_row(self, state: dict) -> None:
        """「Type something」自定义行：选项控件 + 文案 + 其下的限长输入框。"""
        pal = self._pal
        multi = state["multi"]
        var = state["custom_var"] if multi else state["var"]
        value = CUSTOM_LABEL if multi else state["custom_value"]
        row = tk.Frame(self._inner, bg=pal.bg)
        row.pack(fill="x", padx=4, pady=(4, 0))
        widget = self._option_widget(multi, value, var, row,
                                     tristate=state["tristate"])
        widget.pack(side="left", anchor="n")
        label_text = markup.MarkupText(
            row, pal, auto_height=True, bg=pal.bg, cursor="hand2")
        label_text.pack(side="left", fill="x", expand=True)
        label_text.render_inline(CUSTOM_LABEL)
        self._bind_invoke(label_text, widget)
        for part in (row, widget, label_text):
            self._bind_wheel(part)
        entry_row = tk.Frame(self._inner, bg=pal.bg)
        entry_row.pack(fill="x", padx=(26, 4), pady=(2, 0))
        entry = chrome.ps_entry(entry_row, state["custom_text"], palette=pal)
        vcmd = (self._inner.register(self._validate_custom_text), "%P")
        entry.configure(validate="key", validatecommand=vcmd)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<FocusIn>", lambda _e, st=state: self._select_custom(st))
        entry.bind("<KeyRelease>", lambda _e, st=state: self._select_custom(st))
        self._bind_wheel(entry)
        state["custom_entry"] = entry
        state["custom_widget"] = widget

    @staticmethod
    def _validate_custom_text(proposed: str) -> bool:
        """输入框 key 校验：自定义文本不超过 CUSTOM_TEXT_MAX 个字符。"""
        try:
            return len(str(proposed)) <= CUSTOM_TEXT_MAX
        except Exception:
            return False

    def _select_custom(self, state: dict) -> None:
        """聚焦 / 输入自定义文本时自动选中「Type something」项并通知变化。"""
        try:
            if state["multi"]:
                state["custom_var"].set(True)
            else:
                state["var"].set(state["custom_value"])
        except tk.TclError:
            return
        self._notify()

    def _pack_markup(self, text: str, *, fg=None, font=None,
                     padx=4, pady=(2, 4)) -> markup.MarkupText:
        """在限高画布里放一段自动高度的行内 Markdown 文本并绑定滚轮。"""
        widget = markup.MarkupText(
            self._inner, self._pal, auto_height=True, bg=self._pal.bg,
            fg=fg, font=font)
        widget.pack(fill="x", padx=padx, pady=pady)
        widget.render_inline(text)
        self._bind_wheel(widget)
        return widget

    def _bind_invoke(self, target: tk.Widget, ctrl: tk.Widget) -> None:
        """点富文本文字等同点单 / 复选框，并阻止 Text 自己的选区处理。"""
        def on_click(_event):
            try:
                ctrl.invoke()
            except tk.TclError:
                pass
            return "break"
        try:
            target.bind("<Button-1>", on_click)
        except tk.TclError:
            pass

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
            if not state["labels"]:
                return None
            value = self._state_answer(state)
            if value is None:
                return None
            out[state["question"]] = value
        return out

    def copy_text(self) -> str:
        """当前问题、选项与作答的纯文本（复制按钮用；已选项标 [x]，含自定义输入）。"""
        blocks: list[str] = []
        for state in self._states:
            lines: list[str] = []
            header = markup.plain_inline(state.get("header") or "")
            question = markup.plain_inline(state.get("question") or "")
            if header:
                lines.append(header)
            if question:
                lines.append(question)
            if not lines and not state["labels"]:
                continue
            picked = self._picked_labels(state)
            for label in state["labels"]:
                mark = "[x]" if label in picked else "[ ]"
                lines.append(f"  {mark} {markup.plain_inline(label)}")
            custom = self._custom_text(state)
            if self._custom_selected(state) and custom:
                lines.append(f"  [x] {CUSTOM_LABEL}：{custom}")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def _picked_labels(self, state: dict) -> set[str]:
        """已选中的普通选项（单选看变量值、多选看各复选框）。"""
        if state["multi"]:
            return {label for label, var in state["items"] if bool(var.get())}
        value = str(state["var"].get())
        return {value} if value in state["labels"] else set()

    def _state_answer(self, state: dict) -> str | None:
        """单题作答：多选按选项顺序拼接（自定义文本追加在后）；未答返回 None。"""
        text = self._custom_text(state)
        if state["multi"]:
            picked = [label for label, var in state["items"]
                      if bool(var.get())]
            if self._custom_selected(state):
                if not text:
                    return None
                picked.append(text)
            return ANSWER_JOIN.join(picked) if picked else None
        value = str(state["var"].get())
        if value == state["custom_value"]:
            return text or None
        return value if value in state["labels"] else None

    def _custom_selected(self, state: dict) -> bool:
        """「Type something」项是否被选中（单选看变量值、多选看复选框）。"""
        try:
            if state["multi"]:
                return bool(state["custom_var"].get())
            return str(state["var"].get()) == state["custom_value"]
        except tk.TclError:
            return False

    def _custom_text(self, state: dict) -> str:
        """自定义输入框的文本（去首尾空白；控件已销毁时按空串）。"""
        try:
            return str(state["custom_text"].get()).strip()
        except tk.TclError:
            return ""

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
            return "break"
        return on_wheel

    def _on_inner_configure(self, _event=None) -> None:
        """内容高度变化时更新滚动区域，并把画布高度贴合内容（限高内）。"""
        try:
            self._canvas.configure(scrollregion=self._canvas.bbox("all"))
            height = int(self._inner.winfo_reqheight())
            wanted = max(QUESTION_AREA_MIN_H, min(QUESTION_AREA_MAX_H, height))
            if int(self._canvas.cget("height")) != wanted:
                self._canvas.configure(height=wanted)
        except (tk.TclError, ValueError):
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
    "CUSTOM_LABEL",
    "CUSTOM_TEXT_MAX",
    "RADIO_UNSET",
    "RADIO_TRISTATE",
    "CUSTOM_VALUE_BASE",
    "PlanBody",
    "QuestionBody",
]