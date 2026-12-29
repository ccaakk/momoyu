# -*- coding: utf-8 -*-
"""聊天窗口的气泡视图：可滚动的消息列表 + Markdown 渲染。

只依赖标准库、`markdown_lite` 和 `code_highlight`，不导入 `work_timer`，
避免循环依赖。界面层通过 `ChatView` 的少量方法增删消息；流式回复时
反复调用 `set_message_text` 即可。切换主题用 `ChatView.set_theme`。
"""

from __future__ import annotations

import math
import tkinter as tk
import tkinter.font as tkfont
import webbrowser

import chat.code_highlight as code_highlight
import chat.markdown_lite as markdown_lite
from chat.markdown_lite import display_width as _display_width
from chat.chat_theme import ChatTheme  # noqa: F401  (re-export 保持旧构造法可用)

# 「复制」点击后的反馈色（两主题通用）
_COPY_FLASH_FG = "#6ee7a0"

# 流式期间超过这个字符数的代码块不做 token 级高亮（重插数千个 run 会
# 超过 40ms 打字机预算），final 渲染时再一次性全量高亮
_STREAM_HIGHLIGHT_MAX = 1200

# 消息列表滚动到底部时额外留出的像素余量，避免最后一行贴着边
_SCROLL_BOTTOM_PAD = 4

# 流式估算高度按多少行一档增长：行数不变就不重排气泡，显著减少
# 触发全量重布局的次数；多出的空白在无气泡的 assistant 布局下不可见
_STREAM_HEIGHT_CHUNK = 3

_TABLE_FAMILIES: set[str] | None = None


def at_bottom(viewport_bottom: float, content_bottom: float,
              slack: int = 2) -> bool:
    """视口底边是否已经到达（或越过）内容底边。"""
    return viewport_bottom >= content_bottom - slack


def common_block_prefix(old_blocks, new_blocks) -> int:
    """两个 block 列表从头开始完全相同的块数。

    ``Block`` / ``Span`` 都是 frozen dataclass，可直接按值比较。
    """
    limit = min(len(old_blocks), len(new_blocks))
    index = 0
    while index < limit and old_blocks[index] == new_blocks[index]:
        index += 1
    return index


def render_start_index(old_blocks, new_blocks, *, final: bool,
                       same_header: bool, was_markdown: bool,
                       extends: bool) -> int:
    """增量渲染从第几块开始；返回 0 表示需要全量重渲染。

    即使前缀没变也至少重渲染旧尾块：尾部光标 ``▍`` 和「代码块刚闭合
    需要上色」都发生在最后一块，重渲染它才能保证与全量结果逐字符一致。
    """
    if (final or not same_header or not was_markdown or not extends
            or not old_blocks or not new_blocks):
        return 0
    prefix = common_block_prefix(old_blocks, new_blocks)
    if prefix <= 0:
        return 0
    return min(prefix, len(old_blocks) - 1)



def _table_family(preferred: str) -> str:
    """表格等宽字体：优先 NSimSun（ASCII:CJK=1:2 列对齐），缺失降级 Consolas。

    tkfont.families() 只枚举一次并缓存；没有可用 root 时用首选名。
    """
    global _TABLE_FAMILIES
    if _TABLE_FAMILIES is None:
        try:
            _TABLE_FAMILIES = set(tkfont.families())
        except tk.TclError:
            _TABLE_FAMILIES = {preferred, "Consolas"}
    if preferred in _TABLE_FAMILIES:
        return preferred
    return "Consolas"


def rr_points(x1, y1, x2, y2, r):
    """圆角矩形多边形点集（与 work_timer.rr_points 同思路）。"""
    return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]


def count_as_int(value) -> int:
    """Tk ``Text.count`` 的返回值可能是 int / 单元素 tuple / None。"""
    if isinstance(value, tuple):
        value = value[0] if value else 0
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


class MarkdownText(tk.Text):
    """把 Markdown 渲染到 Text 里；流式时可用不完整文本反复重渲染。"""

    def __init__(self, master, theme: ChatTheme, *, role: str = "assistant",
                 max_chars: int = 40, bg: str | None = None, fg: str | None = None,
                 **kwargs):
        self.theme = theme
        self.role = role
        self.max_chars = max(4, int(max_chars))
        self._bg = bg or theme.card
        foreground = fg or self._role_fg()
        super().__init__(
            master, wrap="char", state="disabled", relief="flat", bd=0,
            highlightthickness=0, padx=6, pady=4, width=1, height=1,
            bg=self._bg, fg=foreground,
            insertbackground=foreground, font=theme.body_font,
            cursor="arrow", takefocus=0, **kwargs)
        self._code_tags: set[str] = set()
        # 增量渲染状态：上一轮 block 列表、每块的 Tk mark 与动态 tag
        self._blocks: list = []
        self._block_marks: list[str] = []
        self._block_tags: list[list[str]] = []
        self._active_tags: list[str] | None = None
        self._tag_seq = 0
        self._raw = ""
        self._markdown = True
        self._final = True
        self._header = ""
        # 尺寸（width/height 配置）自上次 _redraw 后是否变化；
        # 流式时多数 tick 只在行尾加字、尺寸不变，可跳过整次重排
        self.size_dirty = True
        self._configure_tags()

    def _role_fg(self) -> str:
        theme = self.theme
        if self.role == "user":
            return theme.user_fg
        if self.role == "error":
            return theme.error
        if self.role == "hint":
            return theme.gray
        return theme.fg

    # ---- tag 配置 ----
    def _configure_tags(self) -> None:
        theme = self.theme
        family = theme.body_font[0]
        size = theme.body_font[1]
        for level, px, color in ((1, 14, theme.h1_fg), (2, 13, theme.h2_fg),
                                 (3, 12, theme.fg), (4, 11, theme.fg),
                                 (5, 10, theme.fg), (6, 10, theme.fg)):
            self.tag_configure(
                f"h{level}", font=(family, px, "bold"),
                foreground=color, spacing1=8, spacing3=5)
        # 注意：Text tag 的 spacing1/3 会作用于每一条逻辑行，代码块/列表
        # 这类多行块不能设，否则每行之间都会出现大空隙。
        self.tag_configure("para")
        self.tag_configure("codeblock", font=theme.code_font,
                           background=theme.code_bg, foreground=theme.code_fg,
                           lmargin1=8, lmargin2=8, rmargin=8)
        self.tag_configure("quote", foreground=theme.gray,
                           background=theme.quote_bg,
                           lmargin1=12, lmargin2=12)
        self.tag_configure("quote_bar", foreground=theme.quote_bar,
                           background=theme.quote_bg)
        for level in range(5):
            self.tag_configure(
                f"list{level}",
                lmargin1=12 + level * 16, lmargin2=28 + level * 16)
        self.tag_configure("marker", foreground=theme.marker_fg,
                           font=(family, size, "bold"))
        self.tag_configure("rule", foreground=theme.border)
        self.tag_configure("bold", font=(family, size, "bold"))
        self.tag_configure("italic", font=(family, size, "italic"))
        self.tag_configure("code", font=theme.code_font,
                           background=theme.inline_code_bg,
                           foreground=theme.inline_code_fg)
        table_size = theme.table_font[1] if len(theme.table_font) > 1 else 9
        table_font = (_table_family(theme.table_font[0] or "NSimSun"),
                      table_size)
        self.tag_configure("table", font=table_font,
                           background=theme.code_bg, foreground=theme.fg,
                           lmargin1=8, lmargin2=8, rmargin=8)
        self.tag_configure("table_head", font=table_font + ("bold",),
                           foreground=theme.table_head_fg,
                           background=theme.code_bg)
        self.tag_configure("table_rule", foreground=theme.table_rule_fg,
                           background=theme.code_bg)
        self.tag_configure("name", font=(family, 8, "bold"),
                           foreground=theme.name_fg, spacing3=3)
        self.tag_configure("cursor", foreground=theme.accent)
        self.tag_configure("codebar", background=theme.codebar_bg)
        self.tag_configure("codebar_lang", font=(family, 8),
                           foreground=theme.gray, background=theme.codebar_bg)
        self.tag_configure("codebar_copy", font=(family, 8),
                           foreground=theme.accent, background=theme.codebar_bg)

    def _next_tag_name(self, prefix: str) -> str:
        """单调递增的 tag 名：不复用，避免延迟回调误染新块。"""
        self._tag_seq += 1
        return f"{prefix}{self._tag_seq}"

    def _register_tag(self, tag: str) -> None:
        if self._active_tags is not None:
            self._active_tags.append(tag)

    def _new_link_tag(self, url: str) -> str:
        tag = self._next_tag_name("link")
        self.tag_configure(tag, foreground=self.theme.link_fg, underline=True)
        self.tag_bind(tag, "<Button-1>",
                      lambda _event, u=url: self._open_link(u))
        self._register_tag(tag)
        return tag

    @staticmethod
    def _open_link(url: str) -> None:
        if url.startswith(("http://", "https://")):
            try:
                webbrowser.open(url)
            except Exception:
                pass

    def _new_copy_tag(self, code: str) -> str:
        """代码块工具栏的「复制」可点击 tag（真实 Button 会破坏 reflow）。"""
        tag = self._next_tag_name("copy")
        self.tag_configure(tag, foreground=self.theme.accent,
                           background=self.theme.codebar_bg)
        self.tag_bind(tag, "<Button-1>",
                      lambda _event, t=tag, c=code: self._copy_code(t, c))
        self.tag_bind(tag, "<Enter>",
                      lambda _event, t=tag: self._copy_hover(t, True))
        self.tag_bind(tag, "<Leave>",
                      lambda _event, t=tag: self._copy_hover(t, False))
        self._register_tag(tag)
        return tag

    def _copy_hover(self, tag: str, on: bool) -> None:
        try:
            self.tag_configure(tag, underline=on)
        except tk.TclError:
            pass

    def _copy_code(self, tag: str, code: str) -> None:
        try:
            self.clipboard_clear()
            self.clipboard_append(code)
            self.tag_configure(tag, foreground=_COPY_FLASH_FG)
            self.after(800, lambda: self._copy_restore(tag))
        except tk.TclError:
            pass

    def _copy_restore(self, tag: str) -> None:
        try:
            self.tag_configure(tag, foreground=self.theme.accent)
        except tk.TclError:
            pass

    def _clear_tail_tags(self, start: int) -> None:
        for tags in self._block_tags[start:]:
            for tag in tags:
                try:
                    self.tag_delete(tag)
                except tk.TclError:
                    pass
        del self._block_tags[start:]

    def _clear_links(self) -> None:
        """删除全部块内动态 tag（链接 / 复制）。"""
        self._clear_tail_tags(0)
        self._active_tags = None

    def _clear_marks(self, start: int = 0) -> None:
        for name in self._block_marks[start:]:
            try:
                self.mark_unset(name)
            except tk.TclError:
                pass
        del self._block_marks[start:]

    # ---- 渲染 ----
    def render(self, text: str, *, markdown: bool = True,
               final: bool = True, header: str = "",
               force_full: bool = False) -> None:
        raw = str(text or "")
        blocks = markdown_lite.parse_stream(raw, self._raw, self._blocks) if markdown else []
        start = 0
        if not force_full:
            start = render_start_index(
                self._blocks, blocks,
                final=final,
                same_header=header == self._header,
                was_markdown=self._markdown and bool(self._raw),
                extends=raw.startswith(self._raw))
        self._raw = raw
        self._markdown = markdown
        self._final = final
        self._header = header
        self.configure(state="normal")
        if start > 0:
            try:
                self._render_incremental(blocks, start)
            except tk.TclError:
                # mark 丢失等异常一律退回全量，保证结果正确
                self._render_full(raw, blocks, header, markdown)
        else:
            self._render_full(raw, blocks, header, markdown)
        if not final and self._raw:
            self.insert("end", "▍", "cursor")
        self._blocks = blocks
        self.configure(state="disabled")
        self.reflow(measure=final)

    def _render_full(self, raw: str, blocks, header: str,
                     markdown: bool) -> None:
        self.delete("1.0", "end")
        self._clear_links()
        self._clear_marks()
        if header:
            self.insert("end", "● " + header + "\n", "name")
        if markdown:
            self._render_blocks(blocks, 0)
        elif raw:
            self.insert("end", raw, "plain")

    def _render_incremental(self, blocks, start: int) -> None:
        """只重渲染尾部：保留已稳定的前缀块，避免重复插入高亮 run。"""
        mark = self._block_marks[start]
        index = self.index(mark)
        self._clear_tail_tags(start)
        self._clear_marks(start)
        self.delete(index, "end-1c")
        self._render_blocks(blocks, start)

    def _begin_block(self, index: int) -> None:
        mark = f"_blk{index}"
        try:
            self.mark_set(mark, "end-1c")
            # 默认 right gravity 会让 mark 随插入内容漂到块尾
            self.mark_gravity(mark, "left")
        except tk.TclError:
            pass
        self._block_marks.append(mark)
        self._active_tags = []

    def _end_block(self) -> None:
        self._block_tags.append(self._active_tags or [])
        self._active_tags = None

    def _render_blocks(self, blocks, start: int = 0) -> None:
        last = len(blocks) - 1
        for index in range(start, len(blocks)):
            block = blocks[index]
            if index > start:
                self.insert("end", "\n")
            self._begin_block(index)
            kind = block.kind
            if kind == "heading":
                tag = f"h{min(6, max(1, block.level))}"
                self._insert_spans(block.spans, (tag,))
            elif kind == "code":
                # 流式时只高亮「已闭合」的代码块，尾部未闭合的保持纯色；
                # 闭合块的文本不会再变，highlight_code 的缓存使其零成本。
                # 超大块流式期间也保持纯色（见 _STREAM_HIGHLIGHT_MAX）。
                closed = (self._final or index < last
                          or self._raw.rstrip().endswith(("```", "~~~")))
                highlight = closed and (self._final
                                        or len(block.text) <= _STREAM_HIGHLIGHT_MAX)
                self._insert_code_block(block, highlight=highlight)
            elif kind == "table":
                self._render_table(block)
            elif kind == "list_item":
                tag = f"list{min(4, max(0, block.level))}"
                self.insert("end", f"{block.marker} ", (tag, "marker"))
                self._insert_spans(block.spans, (tag,))
            elif kind == "quote":
                self.insert("end", "▎ ", ("quote", "quote_bar"))
                self._insert_spans(block.spans, ("quote",))
            elif kind == "rule":
                self.insert("end", "─" * 20, "rule")
            else:
                self._insert_spans(block.spans, ("para",))
            self._end_block()

    def _insert_code_block(self, block, *, highlight: bool = False) -> None:
        """代码块：首行「语言名 + 复制」工具栏，正文走 codeblock tag。"""
        lang = code_highlight.lang_display(block.lang)
        self.insert("end", " ", "codebar")
        if lang:
            self.insert("end", lang + "  ", "codebar_lang")
        self.insert("end", "复制", self._new_copy_tag(block.text))
        self.insert("end", "\n", "codebar")
        if highlight:
            for run in code_highlight.highlight_code(
                    block.text, block.lang, self.theme.code_style):
                self.insert("end", run.text,
                            ("codeblock", self._code_run_tag(run)))
        else:
            self.insert("end", block.text, "codeblock")

    def _code_run_tag(self, run) -> str:
        """为 (颜色, 粗, 斜) 组合惰性创建/复用动态高亮 tag。

        颜色为空串的 run 直接用基础 codeblock tag（继承默认前景）。
        """
        if not run.color and not run.bold and not run.italic:
            return "codeblock"
        color = run.color.lstrip("#") or "plain"
        name = f"code_c{color}{'_b' if run.bold else ''}{'_i' if run.italic else ''}"
        if name not in self._code_tags:
            family, size = self.theme.code_font[0], self.theme.code_font[1]
            flags = ""
            if run.bold:
                flags += "bold "
            if run.italic:
                flags += "italic"
            font = ((family, size, flags.strip())
                    if flags else (family, size))
            self.tag_configure(name, foreground=run.color or None, font=font)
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
                tags.append(self._new_link_tag(span.link))
            self.insert("end", span.text, tuple(tags))

    def set_max_chars(self, max_chars: int) -> None:
        max_chars = max(4, int(max_chars))
        if max_chars != self.max_chars:
            self.max_chars = max_chars
            self.reflow()

    def set_theme(self, theme: ChatTheme, *, bg: str | None = None) -> None:
        """换肤：更新 tag 配色后按保存的状态整体重渲染。"""
        self.theme = theme
        if bg is not None:
            self._bg = bg
        foreground = self._role_fg()
        self.configure(bg=self._bg, fg=foreground,
                       insertbackground=foreground)
        self._configure_tags()
        self._delete_code_tags()
        self.render(self._raw, markdown=self._markdown,
                    final=self._final, header=self._header,
                    force_full=True)

    def _delete_code_tags(self) -> None:
        """删除动态生成的代码高亮色 tag（重渲染时按需重建）。"""
        for tag in self._code_tags:
            try:
                self.tag_delete(tag)
            except tk.TclError:
                pass
        self._code_tags.clear()

    def reflow(self, measure: bool | None = None) -> None:
        """按内容宽度和换行后的显示行数重新设置控件大小。

        流式过程中（``measure=False``）用估算高度，避免每 40ms 触发布局
        测量；最终渲染时再精确测量一次。
        """
        try:
            text = self.get("1.0", "end-1c")
        except tk.TclError:
            text = ""
        if not text:
            text = self._raw
        lines = text.split("\n") if text else [""]
        # 一次算好每行显示宽度，宽度与高度估算共用，避免重复扫描
        widths = [_display_width(line) for line in lines]
        wanted = max(widths) if widths else 0
        min_chars = 4 if self.role == "user" else 8
        width = min(self.max_chars, max(min_chars, wanted + 1))
        try:
            if int(self.cget("width")) != width:
                self.configure(width=width)
                self.size_dirty = True
        except (tk.TclError, TypeError, ValueError):
            return
        if measure is None:
            measure = self._final
        if not measure:
            try:
                height = self._estimate_height(width, widths)
                height = ((height + _STREAM_HEIGHT_CHUNK - 1)
                          // _STREAM_HEIGHT_CHUNK) * _STREAM_HEIGHT_CHUNK
                if int(self.cget("height")) != height:
                    self.configure(height=height)
                    self.size_dirty = True
            except (tk.TclError, TypeError, ValueError):
                pass
            return
        self.update_idletasks()
        try:
            self.configure(height=self._fit_height())
            self.update_idletasks()
            self.size_dirty = True
        except tk.TclError:
            pass

    def _estimate_height(self, width: int, widths=None) -> int:
        """按已渲染文本的显示宽度粗估行数（流式用，不触发布局）。

        输出末尾固定留 2 行余量：标题/代码字体比正文高、tag 还有
        spacing，纯比例估算偏小会把最后一行裁掉。
        """
        if widths is None:
            try:
                text = self.get("1.0", "end-1c")
            except tk.TclError:
                return 1
            widths = [_display_width(line) for line in text.split("\n")]
        usable = max(1, width - 2)
        total = 0
        for value in widths:
            total += max(1, int(math.ceil(value / usable))) if value else 1
        return max(1, total + 2)

    def _content_pixels(self) -> int:
        """当前排版内容的像素高度（含全部显示行，不含控件 pady）。"""
        try:
            # 必须用 end + update：end-1c 会漏掉最后一个显示行，
            # 不 update 则可能读到尚未重排的旧值。
            value = self.count("1.0", "end", "update", "ypixels")
        except tk.TclError:
            return 0
        return count_as_int(value)

    def _fit_height(self) -> int:
        """按内容像素高度反推行数，保证最后一行完整可见。

        旧的 yview 比例法按「行数」设 height，而 Text 的 height 以基准
        字体行高计；标题/代码行更高时内容会超出并被裁掉。这里直接量
        像素高度再换算行数，并复量补足。
        """
        pixels = self._content_pixels()
        if pixels <= 0:
            return self._measure_height()
        try:
            line = int(tkfont.Font(
                font=self.cget("font")).metrics("linespace"))
        except tk.TclError:
            line = 0
        line = max(1, line)
        height = max(1, int(math.ceil(pixels / line)))
        try:
            self.configure(height=height)
            self.update_idletasks()
        except tk.TclError:
            return height
        for _ in range(2):
            pixels = self._content_pixels()
            if pixels <= height * line:
                break
            height += max(
                1, int(math.ceil((pixels - height * line) / line)))
            try:
                self.configure(height=height)
                self.update_idletasks()
            except tk.TclError:
                break
        return height

    def _measure_height(self) -> int:
        """兜底：用「高度 1 行时的可见比例」反推显示行数。"""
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
    """一条消息的视图：仅用户消息画圆角气泡，其余为无气泡全宽布局。"""

    RADIUS = 10
    PAD = 8

    def __init__(self, master, theme: ChatTheme, *, role: str,
                 name: str = "", max_chars: int = 40,
                 scroll_cmd=None):
        self.theme = theme
        self.role = role
        self.name = name
        self._bubble = role == "user"
        self._bg = self._bg_for(role, theme)
        super().__init__(master, bg=theme.bg, highlightthickness=0, bd=0,
                         width=20, height=20)
        self.text = MarkdownText(
            self, theme, role=role, max_chars=max_chars, bg=self._bg)
        self._window = self.create_window(
            self.PAD, self.PAD, window=self.text, anchor="nw")
        if scroll_cmd is not None:
            for widget in (self, self.text):
                widget.bind("<MouseWheel>", scroll_cmd)
                widget.bind("<Button-4>", scroll_cmd)
                widget.bind("<Button-5>", scroll_cmd)
        self._redraw()

    @staticmethod
    def _bg_for(role: str, theme: ChatTheme) -> str:
        return theme.user_bg if role == "user" else theme.bg

    def set_text(self, text: str, *, final: bool = True) -> bool:
        """渲染消息；返回几何尺寸是否变化（决定外层是否需要滚底）。"""
        header = self.name if self.role == "assistant" else ""
        self.text.render(text, markdown=self.role == "assistant",
                         final=final, header=header)
        if self.text.size_dirty:
            self._redraw()
            return True
        return False

    def set_max_chars(self, max_chars: int) -> None:
        self.text.set_max_chars(max_chars)
        self._redraw()

    def set_theme(self, theme: ChatTheme) -> None:
        self.theme = theme
        self._bg = self._bg_for(self.role, theme)
        self.configure(bg=theme.bg)
        self.text.set_theme(theme, bg=self._bg)
        self._redraw()

    def _redraw(self) -> None:
        self.update_idletasks()
        pad = self.PAD if self._bubble else 0
        width = max(20, self.text.winfo_reqwidth() + pad * 2)
        height = max(18, self.text.winfo_reqheight() + pad * 2)
        try:
            # 尺寸没变就别 configure：避免无谓的几何传播
            if (int(self.cget("width")) != width
                    or int(self.cget("height")) != height):
                self.configure(width=width, height=height)
        except (tk.TclError, TypeError, ValueError):
            return
        self.delete("bubble_bg")
        if self._bubble:
            self.create_polygon(
                rr_points(1, 1, max(2, width - 1), max(2, height - 1),
                          self.RADIUS),
                smooth=True, fill=self._bg, outline="", width=1,
                tags="bubble_bg")
            self.tag_lower("bubble_bg")
        self.coords(self._window, pad, pad)
        self.text.size_dirty = False


class ChatView(tk.Frame):
    """可滚动的消息列表，支持自动跟随底部和「正在输入」指示。

    扩展点（MCP / skill 预留）：消息渲染按 kind 注册在
    ``MESSAGE_RENDERERS``，新增卡片类控件（如工具调用卡片）注册即可，
    滚动 / resize / typing 逻辑零改动。卡片契约：构造签名与
    ``MessageBubble`` 一致（master, theme, role=..., name=...,
    max_chars=..., scroll_cmd=...），并实现 ``set_text(text, final=)``、
    ``set_theme(theme)``、``set_max_chars(n)`` 三个方法；``set_text``
    可以返回几何尺寸是否变化的 bool（外层据此决定是否需要滚底）。
    """

    MESSAGE_RENDERERS = {"text": MessageBubble}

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
        # 是否贴底跟随：用户上滚后关闭，滚回底部后恢复
        self._follow_bottom = True
        self._realign_id = None

        self.canvas = tk.Canvas(self, bg=theme.bg, highlightthickness=0, bd=0)
        self.scroll = tk.Scrollbar(self, command=self._on_scrollbar)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.inner = tk.Frame(self.canvas, bg=theme.bg, padx=12, pady=8)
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
        bbox = self.canvas.bbox("all")
        if bbox:
            self.canvas.configure(
                scrollregion=(bbox[0], bbox[1], bbox[2],
                              bbox[3] + _SCROLL_BOTTOM_PAD))
        else:
            self.canvas.configure(scrollregion=None)
        if self._follow_bottom:
            self._schedule_realign()

    def _cancel_realign(self) -> None:
        if self._realign_id is None:
            return
        try:
            self.after_cancel(self._realign_id)
        except tk.TclError:
            pass
        self._realign_id = None

    def _schedule_realign(self) -> None:
        """几何变化后延迟贴底一次（合并多次请求）。"""
        if self._realign_id is not None or not self._follow_bottom:
            return
        try:
            self._realign_id = self.after_idle(self._realign_bottom)
        except tk.TclError:
            self._realign_id = None

    def _realign_bottom(self) -> None:
        self._realign_id = None
        if not self._follow_bottom:
            return
        try:
            self.update_idletasks()
            self.canvas.yview_moveto(1.0)
        except tk.TclError:
            pass

    def _on_scrollbar(self, *args):
        """滚动条拖动同样要维护贴底跟随状态。"""
        self._cancel_realign()
        try:
            self.canvas.yview(*args)
        except tk.TclError:
            return
        self._follow_bottom = self.is_at_bottom()
        if self._follow_bottom:
            self._schedule_realign()

    def _on_canvas_resize(self, event) -> None:
        self.canvas.itemconfigure(self._window, width=max(1, event.width))
        if self._resize_id is not None:
            try:
                self.after_cancel(self._resize_id)
            except tk.TclError:
                pass
        self._resize_id = self.after(120, self._apply_width)
        if self._follow_bottom:
            self._schedule_realign()

    def _apply_width(self) -> None:
        self._resize_id = None
        self._update_max_chars()
        for bubble in self._bubbles:
            bubble.set_max_chars(self._max_chars)
        if self._follow_bottom:
            self._sync_scrollregion()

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
        self._cancel_realign()
        self.canvas.yview_scroll(units, "units")
        self._follow_bottom = self.is_at_bottom()
        return "break"

    def is_at_bottom(self) -> bool:
        """像素级判断，避免比例阈值把「差一行」误判成不在底部。"""
        try:
            bbox = self.canvas.bbox("all")
            if not bbox:
                return True
            bottom = self.canvas.canvasy(self.canvas.winfo_height())
        except tk.TclError:
            return True
        return at_bottom(bottom, bbox[3])

    def scroll_to_bottom(self, force: bool = False) -> None:
        if force:
            self._follow_bottom = True
        if not self._follow_bottom:
            return
        try:
            self.update_idletasks()
            self._sync_scrollregion()
            self.canvas.yview_moveto(1.0)
        except tk.TclError:
            return
        # scrollregion 可能在本轮 idle 后还会长高，再校准一次
        self._schedule_realign()

    # ---- 消息 ----
    def add_message(self, role: str, text: str = "", *,
                    markdown: bool | None = None,
                    kind: str = "text") -> MessageBubble:
        follow = self._follow_bottom or self.is_at_bottom()
        row = tk.Frame(self.inner, bg=self.theme.bg)
        row.pack(fill="x", pady=(0, 10))
        self._rows.append(row)
        renderer = self.MESSAGE_RENDERERS.get(kind, MessageBubble)
        bubble = renderer(
            row, self.theme, role=role, name=self.name,
            max_chars=self._max_chars, scroll_cmd=self._on_wheel)
        if role == "user":
            bubble.pack(side="right", padx=(30, 0))
        else:
            bubble.pack(side="left", padx=(2, 24))
        self._bubbles.append(bubble)
        if text:
            bubble.set_text(text, final=True)
        self._sync_scrollregion()
        if follow:
            self.scroll_to_bottom(force=True)
        return bubble

    def set_message_text(self, bubble: MessageBubble, text: str, *,
                         final: bool) -> None:
        follow = self._follow_bottom
        resized = bubble.set_text(text, final=final)
        # 尺寸没变时内容只会在最后一行内增长，无需重算滚动区域
        if follow and (resized or final):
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

    def set_theme(self, theme: ChatTheme) -> None:
        """整体换肤：容器底色 + 「正在输入」指示 + 所有已渲染消息。"""
        self.theme = theme
        self.configure(bg=theme.bg)
        self.canvas.configure(bg=theme.bg)
        self.inner.configure(bg=theme.bg)
        for row in self._rows:
            try:
                row.configure(bg=theme.bg)
            except tk.TclError:
                pass
        if self._typing_row is not None:
            try:
                self._typing_row.configure(bg=theme.bg)
                self._typing_lbl.configure(bg=theme.bg, fg=theme.gray)
            except tk.TclError:
                pass
        for bubble in self._bubbles:
            bubble.set_theme(theme)

    # ---- 正在输入 ----
    def show_typing(self) -> None:
        if self._typing_row is not None:
            return
        follow = self._follow_bottom or self.is_at_bottom()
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
        self._sync_scrollregion()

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
        self._follow_bottom = True
        self._sync_scrollregion()
        try:
            self.canvas.yview_moveto(0.0)
        except tk.TclError:
            pass

    def destroy(self) -> None:
        self._cancel_realign()
        if self._resize_id is not None:
            try:
                self.after_cancel(self._resize_id)
            except tk.TclError:
                pass
            self._resize_id = None
        self.hide_typing()
        super().destroy()
