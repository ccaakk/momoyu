# -*- coding: utf-8 -*-
"""轻量 Markdown 解析：只做聊天窗口需要的子集。

纯 Python，不依赖 Tk / 网络，便于单元测试。设计目标之一是
**流式安全**：对任意文本前缀都不能抛异常，未闭合的标记一律
按普通字符显示，不能产生“半开”的粗体/斜体/代码/链接。
"""

from __future__ import annotations

import html
import re
import unicodedata
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache


@dataclass(frozen=True)
class Span:
    """一段带行内样式的文本。"""

    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    link: str | None = None          # 只保留 http/https 链接


@dataclass(frozen=True)
class Block:
    """一个块级元素。"""

    kind: str                        # paragraph|heading|code|list_item|quote|rule|table
    spans: tuple[Span, ...] = ()
    level: int = 0                   # 标题级别 / 列表缩进
    marker: str = ""                 # 列表符号："•" 或 "1."
    lang: str = ""                   # 代码块语言
    text: str = ""                   # code / table 原文
    line: int = field(default=0, compare=False, repr=False)  # 起始行号


# ---------------------------------------------------------------- 表格布局

@lru_cache(maxsize=2048)
def display_width(text: str) -> int:
    """文本的显示宽度：ASCII 记 1，全角/CJK 记 2，Tab 记 4。"""
    width = 0
    for ch in text:
        if ch == "\t":
            width += 4
        elif unicodedata.east_asian_width(ch) in ("W", "F"):
            width += 2
        else:
            width += 1
    return width


def split_table_row(line: str) -> list[str]:
    """把表格行切成单元格：剥首尾 `|`，按 `|` 切并去掉两侧空白。"""
    s = str(line or "").strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [cell.strip() for cell in s.split("|")]


def _pad_to(text: str, width: int) -> str:
    """按显示宽度右侧补空格到指定宽度（CJK 占两格）。"""
    gap = width - display_width(text)
    return text + " " * gap if gap > 0 else text


def table_layout(rows, *, min_width=3, pad=1) -> list[str]:
    """把切好的单元格行渲染成等宽对齐的文本行。

    返回：第 0 行表头、第 1 行 ASCII ``-`` 分隔线、其余数据行。
    分隔线不用 ``─``，部分等宽字体把它当 ambiguous 宽度渲染，会错位。
    """
    rows = [list(row) for row in rows]
    if not rows:
        return []
    n_cols = max(len(row) for row in rows)
    widths = [min_width] * n_cols
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], display_width(str(cell)))

    def render(row) -> str:
        cells = []
        for i in range(n_cols):
            cell = str(row[i]) if i < len(row) else ""
            cells.append(_pad_to(cell, widths[i]))
        return (" " * pad).join(cells)

    lines = [render(rows[0])]
    lines.append("-" * (sum(widths) + pad * (n_cols - 1)))
    for row in rows[1:]:
        lines.append(render(row))
    return lines


# ---------------------------------------------------------------- 行内解析

class _Scanner:
    def __init__(self, text: str, bold: bool, italic: bool):
        self.text = text
        self.bold = bold
        self.italic = italic
        self.out: list[Span] = []
        self.lit: list[str] = []

    def flush(self) -> None:
        if self.lit:
            value = html.unescape("".join(self.lit))
            if value:
                self.out.append(Span(value, self.bold, self.italic))
            self.lit.clear()

    def run(self) -> list[Span]:
        text = self.text
        i, n = 0, len(text)
        while i < n:
            ch = text[i]
            if ch == "\\" and i + 1 < n:
                self.lit.append(text[i + 1])
                i += 2
                continue
            if ch == "`":
                run = _run_len(text, i, "`")
                end = text.find("`" * run, i + run)
                if end != -1:
                    self.flush()
                    value = html.unescape(text[i + run:end])
                    if value:
                        self.out.append(
                            Span(value, self.bold, self.italic, True))
                    i = end + run
                    continue
            elif ch == "[":
                parsed = _parse_link(text, i)
                if parsed is not None:
                    label, url, end = parsed
                    self.flush()
                    value = html.unescape(label)
                    if value:
                        self.out.append(
                            Span(value, self.bold, self.italic,
                                 False, url))
                    i = end
                    continue
            elif text.startswith("**", i) or text.startswith("__", i):
                marker = text[i:i + 2]
                end = _find_emphasis_close(text, i + 2, marker[0])
                if end > i + 2 and text.startswith(marker, end):
                    self.flush()
                    self.out.extend(
                        _inline(text[i + 2:end], True, self.italic))
                    i = end + 2
                    continue
            elif ch in "*_":
                if ch == "_" and not _can_open_underscore(text, i):
                    self.lit.append(ch)
                    i += 1
                    continue
                end = _find_emphasis_close(text, i + 1, ch)
                if end > i + 1:
                    self.flush()
                    self.out.extend(
                        _inline(text[i + 1:end], self.bold, True))
                    i = end + 1
                    continue
            self.lit.append(ch)
            i += 1
        self.flush()
        return self.out


def _run_len(text: str, start: int, ch: str) -> int:
    end = start
    while end < len(text) and text[end] == ch:
        end += 1
    return end - start


def _is_word_char(ch: str) -> bool:
    """下划线强调只避开 ASCII 单词内部（foo_bar_baz），不误伤中文。"""
    return ch.isascii() and ch.isalnum()


def _can_open_underscore(text: str, i: int) -> bool:
    if i > 0 and _is_word_char(text[i - 1]):
        return False
    if i + 1 >= len(text) or text[i + 1].isspace():
        return False
    return True


def _find_emphasis_close(text: str, start: int, ch: str) -> int:
    """找强调的结束标记；找不到返回 -1。``*`` 跳过 ``**``。"""
    i = start
    while i < len(text):
        j = text.find(ch, i)
        if j == -1:
            return -1
        if j == start:          # 空强调没有意义
            i = j + 1
            continue
        if ch == "_" and j + 1 < len(text) and _is_word_char(text[j + 1]):
            i = j + 1
            continue
        return j
    return -1


def _parse_link(text: str, start: int) -> tuple[str, str, int] | None:
    close = text.find("]", start + 1)
    if close == -1:
        return None
    if close + 1 >= len(text) or text[close + 1] != "(":
        return None
    end = text.find(")", close + 2)
    if end == -1:
        return None
    url = text[close + 2:end].strip()
    if not _safe_url(url):
        return None
    return text[start + 1:close], url, end + 1


def _safe_url(url: str) -> bool:
    if not url:
        return False
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def _merge(spans: list[Span]) -> tuple[Span, ...]:
    merged: list[Span] = []
    for span in spans:
        if not span.text:
            continue
        if merged:
            last = merged[-1]
            if (last.bold, last.italic, last.code, last.link) == (
                    span.bold, span.italic, span.code, span.link):
                merged[-1] = Span(last.text + span.text, last.bold,
                                  last.italic, last.code, last.link)
                continue
        merged.append(span)
    return tuple(merged)


def _inline(text: str, bold: bool = False, italic: bool = False) -> list[Span]:
    return _Scanner(text, bold, italic).run()


def inline_spans(text: str) -> tuple[Span, ...]:
    """把一行（可含换行）解析成带样式的 Span 序列。"""
    return _merge(_inline(str(text or "")))


# ---------------------------------------------------------------- 块解析

_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})[ \t]+(.*)$")
_RULE_RE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_QUOTE_RE = re.compile(r"^\s{0,3}>")
_UL_RE = re.compile(r"^(\s*)([-*+])\s+(.*)$")
_OL_RE = re.compile(r"^(\s*)(\d{1,9})[.)]\s+(.*)$")
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*$")


def _match_fence(line: str) -> tuple[str, str] | None:
    match = _FENCE_RE.match(line)
    if not match:
        return None
    marker = match.group(1)
    rest = match.group(2)
    if marker[0] == "`" and "`" in rest:
        return None
    return marker, rest.strip()


def _match_list(line: str) -> tuple[int, str, str] | None:
    match = _UL_RE.match(line)
    if match:
        level = min(4, len(match.group(1)) // 2)
        return level, "•", match.group(3)
    match = _OL_RE.match(line)
    if match:
        level = min(4, len(match.group(1)) // 2)
        return level, match.group(2) + ".", match.group(3)
    return None


def _is_table_sep(line: str) -> bool:
    stripped = line.strip()
    if "|" not in stripped or "-" not in stripped:
        return False
    return set(stripped) <= set("|-: ")


def _is_table_start(lines: list[str], i: int) -> bool:
    if i + 1 >= len(lines):
        return False
    if "|" not in lines[i]:
        return False
    return _is_table_sep(lines[i + 1])


def _starts_block(lines: list[str], i: int) -> bool:
    line = lines[i]
    return bool(_match_fence(line)
                or _HEADING_RE.match(line)
                or _RULE_RE.match(line)
                or _QUOTE_RE.match(line)
                or _match_list(line)
                or _is_table_start(lines, i))


def _parse_fence(lines: list[str], i: int, fence: tuple[str, str],
                 line: int = 0) -> tuple[int, Block]:
    marker, lang = fence
    body: list[str] = []
    i += 1
    while i < len(lines):
        close = _FENCE_CLOSE_RE.match(lines[i])
        if (close and close.group(1)[0] == marker[0]
                and len(close.group(1)) >= len(marker)):
            i += 1
            break
        body.append(lines[i])
        i += 1
    return i, Block("code", text="\n".join(body), lang=lang, line=line)


def _normalize(markdown: str) -> str:
    """统一换行符为 \\n。"""
    return str(markdown or "").replace("\r\n", "\n").replace("\r", "\n")


def _parse_lines(lines: list[str], first_line: int) -> list[Block]:
    """解析已归一化的行列表；每个块记录起始行号 first_line + 下标。"""
    blocks: list[Block] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        start = first_line + i
        fence = _match_fence(line)
        if fence is not None:
            i, block = _parse_fence(lines, i, fence, start)
            blocks.append(block)
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            level = len(heading.group(1))
            content = re.sub(r"\s+#+\s*$", "", heading.group(2)).strip()
            blocks.append(Block("heading", spans=inline_spans(content),
                                level=level, line=start))
            i += 1
            continue
        if _RULE_RE.match(line):
            blocks.append(Block("rule", line=start))
            i += 1
            continue
        if _QUOTE_RE.match(line):
            quote_lines = []
            while i < len(lines) and _QUOTE_RE.match(lines[i]):
                quote_lines.append(
                    re.sub(r"^\s{0,3}>\s?", "", lines[i]))
                i += 1
            blocks.append(Block("quote",
                                spans=inline_spans("\n".join(quote_lines)),
                                line=start))
            continue
        if _is_table_start(lines, i):
            table_lines = [lines[i], lines[i + 1]]
            i += 2
            while i < len(lines) and lines[i].strip() and "|" in lines[i]:
                table_lines.append(lines[i])
                i += 1
            body = [table_lines[0]] + table_lines[2:]
            blocks.append(Block("table", text="\n".join(body), line=start))
            continue
        item = _match_list(line)
        if item is not None:
            level, marker, content = item
            blocks.append(Block("list_item", spans=inline_spans(content),
                                level=level, marker=marker, line=start))
            i += 1
            continue
        para = [line]
        i += 1
        while (i < len(lines) and lines[i].strip()
               and not _starts_block(lines, i)):
            para.append(lines[i])
            i += 1
        blocks.append(Block("paragraph",
                            spans=inline_spans("\n".join(para)),
                            line=start))
    return blocks


def parse(markdown: str) -> list[Block]:
    """解析 Markdown；对任意（流式）前缀都安全。"""
    return _parse_lines(_normalize(markdown).split("\n"), 0)


def parse_stream(markdown: str, prev_raw: str = "",
                 prev_blocks: Sequence[Block] = ()) -> list[Block]:
    """流式增量解析：新文本以上一轮为前缀时只重解析最后一个块及之后。

    追加文本只会影响最后一个块（段落续行、表格分隔行回看、未闭合围栏
    延续都落在最后块内），前面的块直接复用；不满足前提时回退全量 parse。
    """
    text = str(markdown or "")
    if not prev_blocks or not prev_raw or not text.startswith(prev_raw):
        return parse(text)
    lines = _normalize(text).split("\n")
    start = int(getattr(prev_blocks[-1], "line", 0))
    start = max(0, min(start, len(lines) - 1))
    tail = _parse_lines(lines[start:], start)
    return [*prev_blocks[:-1], *tail]
