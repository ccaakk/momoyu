# -*- coding: utf-8 -*-
"""确认面板富文本小模块：把 Markdown 行内 / 块级渲染进只读 Tk Text。

设计目标：
- 只依赖 tkinter、markdown_lite、code_highlight 与 agent_confirm_theme；
  不 import chat_view / settings_theme / work_timer，不做 IO / 网络请求。
- MarkupText：只读、无边框、按调色板配色配置 tag 的 Text。行内模式渲染
  粗体 / 斜体 / 行内代码 / 链接；块级模式渲染标题 / 列表 / 引用 / 分隔线 /
  表格 / 代码块（Pygments 可选，缺失自动降级纯文本）。
- auto_height=True 时按实际宽度与内容像素高度反推 height（参照 chat_view
  的两遍复量），用于提问题干 / 选项 / 说明 / 权限摘要这类随内容变高的文本。
- 链接只做着色下划线，不打开浏览器。
"""

from __future__ import annotations

import math
import tkinter as tk
import tkinter.font as tkfont

import agent.agent_confirm_theme as ps  # 三套调色板
import chat.code_highlight as code_highlight  # 代码块高亮（Pygments 可选）
import chat.markdown_lite as markdown_lite  # 轻量 Markdown 解析（纯逻辑）

_TABLE_FAMILIES: set[str] | None = None
QUOTE_PREFIX = "▎ "
RULE_TEXT = "─" * 20
CODE_FAMILY = "Consolas"


def plain_inline(text: object) -> str:
    """把行内 Markdown 转成纯文本（拼 inline_spans 的文本），供固定标签使用。"""
    return "".join(span.text for span in markdown_lite.inline_spans(str(text or "")))


def count_as_int(value) -> int:
    """Tk ``Text.count`` 的返回值可能是 int / 单元素 tuple / None。"""
    if isinstance(value, tuple):
        value = value[0] if value else 0
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _table_family(widget: tk.Misc) -> str:
    """表格等宽字体：优先 NSimSun（ASCII:CJK=1:2 列对齐），缺失降级 Consolas。"""
    global _TABLE_FAMILIES
    if _TABLE_FAMILIES is None:
        try:
            _TABLE_FAMILIES = set(tkfont.families(widget))
        except tk.TclError:
            _TABLE_FAMILIES = {"NSimSun", CODE_FAMILY}
    return "NSimSun" if "NSimSun" in _TABLE_FAMILIES else CODE_FAMILY




class MarkupText(tk.Text):
    """按调色板渲染 Markdown 的只读 Text（行内或块级）。"""

    def __init__(self, parent: tk.Misc, palette=None, *, blocks: bool = False,
                 auto_height: bool = False, bg: str | None = None,
                 fg: str | None = None, font=None, height: int = 1,
                 width: int = 1, wrap: str = "word", cursor: str = "arrow",
                 padx: int = 0, pady: int = 0, border: str | None = None):
        pal = palette if palette is not None else ps.get_palette(ps.DEFAULT_STYLE)
        self._pal = pal
        self._blocks = bool(blocks)
        self._auto_height = bool(auto_height)
        self._base_bg = bg or pal.bg
        self._base_fg = fg or pal.fg
        self._base_font = font if font is not None else pal.font_body
        super().__init__(
            parent, height=height, width=width, wrap=wrap, bg=self._base_bg,
            fg=self._base_fg, font=self._base_font, relief="flat", bd=0,
            highlightthickness=1 if border else 0,
            highlightbackground=border or self._base_bg,
            padx=padx, pady=pady, cursor=cursor, takefocus=0,
            state="disabled", insertbackground=pal.accent,
            selectbackground=pal.select_bg, selectforeground=pal.fg)
        self._code_tags: set[str] = set()
        self._fitted_width = 0
        self._configure_tags()
        if self._auto_height:
            self.bind("<Configure>", self._on_configure)

    # ---- tag 配置 ----
    def _configure_tags(self) -> None:
        """按调色板配置全部静态 tag；标题 / 粗体等优先级在此定好。"""
        pal = self._pal
        family, size = self._base_font[0], self._base_font[1]
        self.tag_configure("base", font=self._base_font,
                           foreground=self._base_fg)
        for level, delta, color in ((1, 4, pal.accent), (2, 2, pal.fg),
                                    (3, 1, pal.fg), (4, 0, pal.fg)):
            self.tag_configure(
                f"h{level}", font=(family, size + delta, "bold"),
                foreground=color, spacing1=6, spacing3=3)
        self.tag_configure("bold", font=(family, size, "bold"))
        self.tag_configure("italic", font=(family, size, "italic"))
        self.tag_configure("code", font=(CODE_FAMILY, size),
                           foreground=pal.accent, background=pal.select_bg)
        self.tag_configure("codeblock", font=(CODE_FAMILY, size),
                           foreground=pal.fg, background=pal.input_bg,
                           lmargin1=8, lmargin2=8, rmargin=6)
        self.tag_configure("quote", foreground=pal.muted,
                           lmargin1=24, lmargin2=24)
        self.tag_configure("quote_bar", foreground=pal.accent,
                           lmargin1=12, lmargin2=24)
        for level in range(5):
            self.tag_configure(
                f"list{level}",
                lmargin1=8 + level * 14, lmargin2=22 + level * 14)
        self.tag_configure("marker", foreground=pal.accent,
                           font=(family, size, "bold"))
        self.tag_configure("rule", foreground=pal.muted)
        table_font = (_table_family(self), max(8, size - 1))
        self.tag_configure("table", font=table_font, background=pal.input_bg,
                           foreground=pal.fg, lmargin1=8, lmargin2=8, rmargin=6)
        self.tag_configure("table_head", font=table_font + ("bold",),
                           background=pal.input_bg, foreground=pal.accent)
        self.tag_configure("table_rule", font=table_font,
                           background=pal.input_bg, foreground=pal.muted)
        self.tag_configure("link", foreground=pal.accent, underline=True)
        # 优先级：粗体 / 斜体 < 行内代码 / 链接 < 标题 < 表格表头 < 动态高亮
        for name in ("bold", "italic", "code", "link",
                     "h4", "h3", "h2", "h1", "table_head"):
            self.tag_raise(name)

    # ---- 渲染 ----
    def render_inline(self, text: object) -> None:
        """把文本按行内 Markdown 渲染（粗体 / 斜体 / 行内代码 / 链接）。"""
        self._reset()
        spans = markdown_lite.inline_spans(str(text or ""))
        self._insert_spans(spans, ("base",))
        self._finish()

    def render_blocks(self, text: object) -> None:
        """把文本按块级 Markdown 渲染（标题 / 列表 / 代码块 / 表格 / 引用等）。"""
        self._reset()
        blocks = markdown_lite.parse(str(text or ""))
        for index, block in enumerate(blocks):
            if index:
                self.insert("end", "\n")
            self._render_block(block)
        self._finish()

    def render(self, text: object) -> None:
        """按构造时的 blocks 开关选择块级或行内渲染。"""
        if self._blocks:
            self.render_blocks(text)
        else:
            self.render_inline(text)

    def _reset(self) -> None:
        self.configure(state="normal")
        self.delete("1.0", "end")

    def _finish(self) -> None:
        self.configure(state="disabled")
        self._maybe_fit()

    def _render_block(self, block) -> None:
        kind = block.kind
        if kind == "heading":
            tag = f"h{min(4, max(1, block.level))}"
            self._insert_spans(block.spans, (tag,))
        elif kind == "code":
            self._insert_code_block(block)
        elif kind == "table":
            self._render_table(block)
        elif kind == "list_item":
            tag = f"list{min(4, max(0, block.level))}"
            self.insert("end", f"{block.marker} ", (tag, "marker"))
            self._insert_spans(block.spans, (tag,))
        elif kind == "quote":
            self.insert("end", QUOTE_PREFIX, ("quote", "quote_bar"))
            self._insert_spans(block.spans, ("quote",))
        elif kind == "rule":
            self.insert("end", RULE_TEXT, "rule")
        else:
            self._insert_spans(block.spans, ("base",))

    def _insert_code_block(self, block) -> None:
        """代码块：按调色板的代码高亮风格着色（无法高亮时纯文本）。"""
        for run in code_highlight.highlight_code(
                block.text, block.lang, self._pal.code_style):
            self.insert("end", run.text, ("codeblock", self._code_run_tag(run)))

    def _code_run_tag(self, run) -> str:
        """为 (颜色, 粗, 斜) 组合惰性创建 / 复用动态高亮 tag。"""
        if not run.color and not run.bold and not run.italic:
            return "codeblock"
        color = run.color.lstrip("#") or "plain"
        name = (f"code_c{color}{'_b' if run.bold else ''}"
                f"{'_i' if run.italic else ''}")
        if name not in self._code_tags:
            size = self._base_font[1]
            flags = " ".join(part for part in (
                "bold" if run.bold else "", "italic" if run.italic else "")
                if part)
            font = ((CODE_FAMILY, size, flags) if flags
                    else (CODE_FAMILY, size))
            self.tag_configure(name, foreground=run.color or None, font=font)
            self.tag_raise(name)
            self._code_tags.add(name)
        return name

    def _render_table(self, block) -> None:
        """表格：等宽字体按显示宽度（CJK 记 2）对齐成纯文本列。"""
        rows = [markdown_lite.split_table_row(line)
                for line in block.text.split("\n") if line.strip()]
        for index, line in enumerate(markdown_lite.table_layout(rows)):
            if index:
                self.insert("end", "\n")
            if index == 0:
                self.insert("end", line, ("table", "table_head"))
            elif index == 1:
                self.insert("end", line, ("table", "table_rule"))
            else:
                self.insert("end", line, ("table",))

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
                tags.append("link")
            if span.text:
                self.insert("end", span.text, tuple(tags))

    # ---- 自动高度 ----
    def _on_configure(self, event=None) -> None:
        """宽度变化 ≥2px 时重算行数；未布局（≤20px）或高度变化引起的跳过。"""
        if not self._auto_height:
            return
        try:
            width = int(event.width) if event is not None \
                else int(self.winfo_width())
        except (tk.TclError, TypeError, ValueError, AttributeError):
            return
        if width <= 20 or abs(width - self._fitted_width) < 2:
            return
        self._fitted_width = width
        self._fit_height()

    def _maybe_fit(self) -> None:
        """渲染完成后若已布局则立即量高，否则等 <Configure> 回调再量。"""
        if not self._auto_height:
            return
        try:
            if int(self.winfo_width()) <= 20:
                return
        except tk.TclError:
            return
        self._fit_height()

    def _content_pixels(self) -> int:
        try:
            # 必须用 end + update：end-1c 会漏掉最后一个显示行，
            # 不 update 则可能读到尚未重排的旧值。
            value = self.count("1.0", "end", "update", "ypixels")
        except tk.TclError:
            return 0
        return count_as_int(value)

    def _fit_height(self) -> None:
        """按内容像素高度反推行数，并复量补足，保证最后一行完整可见。"""
        pixels = self._content_pixels()
        if pixels <= 0:
            return
        try:
            line = int(tkfont.Font(font=self.cget("font")).metrics("linespace"))
        except tk.TclError:
            line = 0
        line = max(1, line)
        height = max(1, int(math.ceil(pixels / line)))
        try:
            if int(self.cget("height")) != height:
                self.configure(height=height)
                self.update_idletasks()
        except tk.TclError:
            return
        for _ in range(2):
            pixels = self._content_pixels()
            if pixels <= height * line:
                break
            height += max(1, int(math.ceil((pixels - height * line) / line)))
            try:
                self.configure(height=height)
                self.update_idletasks()
            except tk.TclError:
                break


__all__ = [
    "MarkupText",
    "plain_inline",
    "count_as_int",
]