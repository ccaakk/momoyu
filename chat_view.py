# -*- coding: utf-8 -*-
"""聊天窗口的气泡视图：可滚动的消息列表 + Markdown 渲染。

只依赖标准库和 `markdown_lite`，不导入 `work_timer`，避免循环依赖。
界面层通过 `ChatView` 的少量方法增删消息；流式回复时反复调用
`set_message_text` 即可。
"""

from __future__ import annotations

import math
import tkinter as tk
import tkinter.font as tkfont
import unicodedata
import webbrowser
from dataclasses import dataclass

import markdown_lite


@dataclass
class ChatTheme:
    bg: str = "#20242c"
    card: str = "#191e26"
    border: str = "#2c3442"
    fg: str = "#e8eaed"
    accent: str = "#4fc3f7"
    gray: str = "#8b93a1"
    error: str = "#ff8a80"
    user_bg: str = "#2d4a5b"
    user_fg: str = "#eaf6fb"
    code_bg: str = "#12161c"
    code_fg: str = "#d8e6ee"
    input_bg: str = "#2a2f38"
    body_font: tuple = ("Microsoft YaHei UI", 9)
    small_font: tuple = ("Microsoft YaHei UI", 8)
    code_font: tuple = ("Consolas", 9)


def rr_points(x1, y1, x2, y2, r):
    """圆角矩形多边形点集（与 work_timer.rr_points 同思路）。"""
    return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]


def _display_width(text: str) -> int:
    width = 0
    for ch in text:
        if ch == "\t":
            width += 4
        elif unicodedata.east_asian_width(ch) in ("W", "F"):
            width += 2
        else:
            width += 1
    return width


class MarkdownText(tk.Text):
    """把 Markdown 渲染到 Text 里；流式时可用不完整文本反复重渲染。"""

    def __init__(self, master, theme: ChatTheme, *, role: str = "assistant",
                 max_chars: int = 40, bg: str | None = None, fg: str | None = None,
                 **kwargs):
        self.theme = theme
        self.role = role
        self.max_chars = max(4, int(max_chars))
        foreground = fg or (
            theme.user_fg if role == "user"
            else theme.error if role == "error"
            else theme.gray if role == "hint"
            else theme.fg)
        super().__init__(
            master, wrap="char", state="disabled", relief="flat", bd=0,
            highlightthickness=0, padx=6, pady=4, width=1, height=1,
            bg=bg or theme.card, fg=foreground,
            insertbackground=foreground, font=theme.body_font,
            cursor="arrow", takefocus=0, **kwargs)
        self._link_tags: list[str] = []
        self._raw = ""
        self._markdown = True
        self._final = True
        self._header = ""
        self._configure_tags()

    # ---- tag 配置 ----
    def _configure_tags(self) -> None:
        theme = self.theme
        family = theme.body_font[0]
        size = theme.body_font[1]
        for level, px in ((1, 14), (2, 13), (3, 12), (4, 11), (5, 10), (6, 10)):
            self.tag_configure(
                f"h{level}", font=(family, px, "bold"),
                foreground=theme.fg, spacing1=8, spacing3=5)
        # 注意：Text tag 的 spacing1/3 会作用于每一条逻辑行，代码块/列表
        # 这类多行块不能设，否则每行之间都会出现大空隙。
        self.tag_configure("para")
        self.tag_configure("codeblock", font=theme.code_font,
                           background=theme.code_bg, foreground=theme.code_fg,
                           lmargin1=8, lmargin2=8, rmargin=8)
        self.tag_configure("quote", foreground=theme.gray,
                           lmargin1=10, lmargin2=10)
        for level in range(5):
            self.tag_configure(
                f"list{level}",
                lmargin1=12 + level * 16, lmargin2=28 + level * 16)
        self.tag_configure("rule", foreground=theme.border)
        self.tag_configure("bold", font=(family, size, "bold"))
        self.tag_configure("italic", font=(family, size, "italic"))
        self.tag_configure("code", font=theme.code_font,
                           background=theme.code_bg, foreground=theme.code_fg)
        self.tag_configure("name", font=(family, 8, "bold"),
                           foreground=theme.accent, spacing3=3)
        self.tag_configure("cursor", foreground=theme.accent)

    def _new_link_tag(self, url: str) -> str:
        tag = f"link{len(self._link_tags)}"
        self.tag_configure(tag, foreground=self.theme.accent, underline=True)
        self.tag_bind(tag, "<Button-1>",
                      lambda _event, u=url: self._open_link(u))
        self._link_tags.append(tag)
        return tag

    @staticmethod
    def _open_link(url: str) -> None:
        if url.startswith(("http://", "https://")):
            try:
                webbrowser.open(url)
            except Exception:
                pass

    def _clear_links(self) -> None:
        for tag in self._link_tags:
            try:
                self.tag_delete(tag)
            except tk.TclError:
                pass
        self._link_tags.clear()

    # ---- 渲染 ----
    def render(self, text: str, *, markdown: bool = True,
               final: bool = True, header: str = "") -> None:
        self._raw = str(text or "")
        self._markdown = markdown
        self._final = final
        self._header = header
        self.configure(state="normal")
        self.delete("1.0", "end")
        self._clear_links()
        if header:
            self.insert("end", header + "\n", "name")
        if markdown:
            self._render_blocks(markdown_lite.parse(self._raw))
        elif self._raw:
            self.insert("end", self._raw, "plain")
        if not final and self._raw:
            self.insert("end", "▍", "cursor")
        self.configure(state="disabled")
        self.reflow(measure=final)

    def _render_blocks(self, blocks) -> None:
        for index, block in enumerate(blocks):
            if index:
                self.insert("end", "\n")
            kind = block.kind
            if kind == "heading":
                tag = f"h{min(6, max(1, block.level))}"
                self._insert_spans(block.spans, (tag,))
            elif kind == "code":
                self.insert("end", block.text, "codeblock")
            elif kind == "table":
                self.insert("end", block.text, "codeblock")
            elif kind == "list_item":
                tag = f"list{min(4, max(0, block.level))}"
                self.insert("end", f"{block.marker} ", (tag, "bold"))
                self._insert_spans(block.spans, (tag,))
            elif kind == "quote":
                self.insert("end", "│ ", "quote")
                self._insert_spans(block.spans, ("quote",))
            elif kind == "rule":
                self.insert("end", "─" * 20, "rule")
            else:
                self._insert_spans(block.spans, ("para",))

    def _insert_spans(self, spans, base: tuple[str, ...]) -> None:
        for span in spans:
            tags = list(base)
            if span.bold:
                tags.append("bold")
            if span.italic:
                tags.append("italic")
            if span.code:
                tags.append("code")
            if span.link:
                tags.append(self._new_link_tag(span.link))
            self.insert("end", span.text, tuple(tags))

    def set_max_chars(self, max_chars: int) -> None:
        max_chars = max(4, int(max_chars))
        if max_chars != self.max_chars:
            self.max_chars = max_chars
            self.reflow()

    def reflow(self, measure: bool | None = None) -> None:
        """按内容宽度和换行后的显示行数重新设置控件大小。

        流式过程中（``measure=False``）用估算高度，避免每 40ms 触发布局
        测量；最终渲染时再精确测量一次。
        """
        lines = self._raw.split("\n") if self._raw else [""]
        wanted = max(_display_width(line) for line in lines)
        min_chars = 4 if self.role == "user" else 8
        width = min(self.max_chars, max(min_chars, wanted + 1))
        try:
            self.configure(width=width)
        except tk.TclError:
            return
        if measure is None:
            measure = self._final
        if not measure:
            try:
                self.configure(height=self._estimate_height(width))
            except tk.TclError:
                pass
            return
        self.update_idletasks()
        height = self._measure_height()
        try:
            self.configure(height=height)
            self.update_idletasks()
            # 若仍有内容被挡住，再用可见比例补一次
            view = self.yview()
            span = (view[1] - view[0]) if view else 1.0
            if 0 < span < 0.999:
                need = max(height, int(math.ceil(height / span - 0.01)))
                self.configure(height=need)
        except tk.TclError:
            pass

    def _estimate_height(self, width: int) -> int:
        """按已渲染文本的显示宽度粗估行数（流式用，不触发布局）。"""
        try:
            text = self.get("1.0", "end-1c")
        except tk.TclError:
            return 1
        usable = max(1, width - 2)
        total = 0
        for line in text.split("\n"):
            value = _display_width(line)
            total += max(1, int(math.ceil(value / usable))) if value else 1
        return max(1, total)

    def _measure_height(self) -> int:
        """用「高度 1 行时的可见比例」反推需要多少显示行。

        Text.count(..., "displaylines") 在 Canvas 内嵌、宽度刚变化时
        并不可靠；yview 的比例基于实际排版，更稳。
        """
        try:
            self.configure(height=1)
            self.update_idletasks()
            view = self.yview()
        except tk.TclError:
            return 1
        span = (view[1] - view[0]) if view else 1.0
        if span >= 0.999:
            return 1
        return max(1, int(math.ceil(1.0 / span - 0.01)))


class MessageBubble(tk.Canvas):
    """一条消息的气泡：Canvas 画圆角背景，内嵌 MarkdownText。"""

    RADIUS = 10
    PAD = 8

    def __init__(self, master, theme: ChatTheme, *, role: str,
                 name: str = "", max_chars: int = 40,
                 scroll_cmd=None):
        self.theme = theme
        self.role = role
        self.name = name
        bubble = role in ("user", "assistant")
        bg = theme.bg if not bubble else (
            theme.user_bg if role == "user" else theme.card)
        super().__init__(master, bg=theme.bg, highlightthickness=0, bd=0,
                         width=20, height=20)
        self._bubble = bubble
        self._bg = bg
        self.text = MarkdownText(
            self, theme, role=role, max_chars=max_chars, bg=bg)
        self._window = self.create_window(
            self.PAD, self.PAD, window=self.text, anchor="nw")
        if scroll_cmd is not None:
            for widget in (self, self.text):
                widget.bind("<MouseWheel>", scroll_cmd)
                widget.bind("<Button-4>", scroll_cmd)
                widget.bind("<Button-5>", scroll_cmd)
        self._redraw()

    def set_text(self, text: str, *, final: bool = True) -> None:
        header = self.name if self.role == "assistant" else ""
        self.text.render(text, markdown=self.role == "assistant",
                         final=final, header=header)
        self._redraw()

    def set_max_chars(self, max_chars: int) -> None:
        self.text.set_max_chars(max_chars)
        self._redraw()

    def _redraw(self) -> None:
        self.update_idletasks()
        pad = self.PAD if self._bubble else 0
        width = self.text.winfo_reqwidth() + pad * 2
        height = self.text.winfo_reqheight() + pad * 2
        self.configure(width=max(20, width), height=max(18, height))
        self.delete("bubble_bg")
        if self._bubble:
            outline = self.theme.border if self.role == "assistant" else ""
            self.create_polygon(
                rr_points(1, 1, max(2, width - 1), max(2, height - 1),
                          self.RADIUS),
                smooth=True, fill=self._bg, outline=outline, width=1,
                tags="bubble_bg")
            self.tag_lower("bubble_bg")
        self.coords(self._window, pad, pad)


class ChatView(tk.Frame):
    """可滚动的消息列表，支持自动跟随底部和「正在输入」指示。"""

    def __init__(self, master, theme: ChatTheme, *, name: str):
        super().__init__(master, bg=theme.bg)
        self.theme = theme
        self.name = name
        self._max_chars = 40
        self._resize_id = None
        self._typing_id = None
        self._typing_row = None
        self._typing_dots = 0
        self._rows: list[tk.Frame] = []
        self._bubbles: list[MessageBubble] = []

        self.canvas = tk.Canvas(self, bg=theme.bg, highlightthickness=0, bd=0)
        self.scroll = tk.Scrollbar(self, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.inner = tk.Frame(self.canvas, bg=theme.bg, padx=10, pady=8)
        self._window = self.canvas.create_window(
            (0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._sync_scrollregion)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        for widget in (self.canvas, self.inner):
            widget.bind("<MouseWheel>", self._on_wheel)
            widget.bind("<Button-4>", self._on_wheel)
            widget.bind("<Button-5>", self._on_wheel)

    # ---- 滚动 ----
    def _sync_scrollregion(self, _event=None) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_resize(self, event) -> None:
        self.canvas.itemconfigure(self._window, width=max(1, event.width))
        if self._resize_id is not None:
            try:
                self.after_cancel(self._resize_id)
            except tk.TclError:
                pass
        self._resize_id = self.after(120, self._apply_width)

    def _apply_width(self) -> None:
        self._resize_id = None
        self._update_max_chars()
        for bubble in self._bubbles:
            bubble.set_max_chars(self._max_chars)

    def _update_max_chars(self) -> None:
        try:
            width = self.canvas.winfo_width()
            char_w = max(1, tkfont.Font(font=self.theme.body_font).measure("0"))
        except tk.TclError:
            return
        usable = max(160, width - 60)
        self._max_chars = max(16, int(usable * 0.85 / char_w))

    def _on_wheel(self, event):
        delta = getattr(event, "delta", 0)
        if delta:
            units = -int(delta / 120)
            if units == 0:
                units = -1 if delta > 0 else 1
        elif getattr(event, "num", None) == 4:
            units = -1
        else:
            units = 1
        self.canvas.yview_scroll(units, "units")
        return "break"

    def is_at_bottom(self) -> bool:
        try:
            view = self.canvas.yview()
        except tk.TclError:
            return True
        return bool(view and view[1] >= 0.999)

    def scroll_to_bottom(self, force: bool = False) -> None:
        if not force and not self.is_at_bottom():
            return
        try:
            self.update_idletasks()
            self._sync_scrollregion()
            self.canvas.yview_moveto(1.0)
        except tk.TclError:
            pass

    # ---- 消息 ----
    def add_message(self, role: str, text: str = "", *,
                    markdown: bool | None = None) -> MessageBubble:
        follow = self.is_at_bottom()
        row = tk.Frame(self.inner, bg=self.theme.bg)
        row.pack(fill="x", pady=(0, 8))
        self._rows.append(row)
        bubble = MessageBubble(
            row, self.theme, role=role, name=self.name,
            max_chars=self._max_chars, scroll_cmd=self._on_wheel)
        if role == "user":
            bubble.pack(side="right", padx=(30, 0))
        else:
            bubble.pack(side="left", padx=(0, 30))
        self._bubbles.append(bubble)
        if text:
            bubble.set_text(text, final=True)
        self._sync_scrollregion()
        if follow:
            self.scroll_to_bottom(force=True)
        return bubble

    def set_message_text(self, bubble: MessageBubble, text: str, *,
                         final: bool) -> None:
        follow = self.is_at_bottom()
        bubble.set_text(text, final=final)
        self._sync_scrollregion()
        if follow:
            self.scroll_to_bottom(force=True)

    def remove_message(self, bubble: MessageBubble) -> None:
        try:
            index = self._bubbles.index(bubble)
        except ValueError:
            return
        self._bubbles.pop(index)
        row = self._rows.pop(index)
        try:
            row.destroy()
        except tk.TclError:
            pass
        self._sync_scrollregion()

    # ---- 正在输入 ----
    def show_typing(self) -> None:
        if self._typing_row is not None:
            return
        follow = self.is_at_bottom()
        self._typing_row = tk.Frame(self.inner, bg=self.theme.bg)
        self._typing_row.pack(fill="x", pady=(0, 4))
        self._typing_lbl = tk.Label(
            self._typing_row, text=f"{self.name} 正在输入",
            bg=self.theme.bg, fg=self.theme.gray,
            font=self.theme.small_font)
        self._typing_lbl.pack(side="left")
        self._typing_dots = 0
        self._animate_typing()
        if follow:
            self.scroll_to_bottom(force=True)

    def _animate_typing(self) -> None:
        if self._typing_row is None:
            return
        self._typing_dots = (self._typing_dots + 1) % 4
        dots = "." * self._typing_dots
        try:
            self._typing_lbl.config(text=f"{self.name} 正在输入{dots}")
            self._typing_id = self.after(400, self._animate_typing)
        except tk.TclError:
            self._typing_id = None

    def hide_typing(self) -> None:
        if self._typing_id is not None:
            try:
                self.after_cancel(self._typing_id)
            except tk.TclError:
                pass
            self._typing_id = None
        if self._typing_row is not None:
            try:
                self._typing_row.destroy()
            except tk.TclError:
                pass
            self._typing_row = None

    # ---- 清空 / 销毁 ----
    def clear(self) -> None:
        self.hide_typing()
        for row in self._rows:
            try:
                row.destroy()
            except tk.TclError:
                pass
        self._rows.clear()
        self._bubbles.clear()
        self._sync_scrollregion()
        try:
            self.canvas.yview_moveto(0.0)
        except tk.TclError:
            pass

    def destroy(self) -> None:
        if self._resize_id is not None:
            try:
                self.after_cancel(self._resize_id)
            except tk.TclError:
                pass
            self._resize_id = None
        self.hide_typing()
        super().destroy()
