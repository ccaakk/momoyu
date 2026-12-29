# -*- coding: utf-8 -*-
"""Pygments 封装：把代码块词法着色成 (文本, 颜色, 粗斜体) 序列。

纯逻辑模块，不依赖 Tk。`highlight_code` 对相同 (代码, 语言, 风格)
结果做 LRU 缓存——聊天流式渲染每 40ms 全量重绘，缓存让"已闭合
代码块"的重复高亮零成本。未安装 pygments / 未知语言 / 超长代码
一律降级为单一纯文本 run（color 为空串，由 Tk 侧继承代码块前景色）。
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

try:
    import pygments
    from pygments import lexers as _pygments_lexers
    from pygments import styles as _pygments_styles
    from pygments.util import ClassNotFound as _ClassNotFound
    HAS_PYGMENTS = True
except ImportError:          # 源码运行未装 pygments 时全量降级
    HAS_PYGMENTS = False

# 代码块超过这个长度不再跑词法分析（流式 + 打包体积兜底）
MAX_HIGHLIGHT_CHARS = 6000

# 常见语言别名 → pygments lexer 名
_LANG_ALIASES = {
    "py": "python",
    "py3": "python",
    "python3": "python",
    "js": "javascript",
    "node": "javascript",
    "ts": "typescript",
    "sh": "bash",
    "shell": "bash",
    "zsh": "bash",
    "yml": "yaml",
    "golang": "go",
    "c++": "cpp",
    "cxx": "cpp",
    "md": "markdown",
    "rb": "ruby",
    "rs": "rust",
    "kt": "kotlin",
}


@dataclass(frozen=True)
class CodeRun:
    """一段同颜色的代码文本；color 为空串表示继承默认前景色。"""

    text: str
    color: str = ""
    bold: bool = False
    italic: bool = False


def normalize_lang(lang: str) -> str:
    """代码块语言名小写化并归一化常用别名；空串原样返回。"""
    name = str(lang or "").strip().lower()
    if not name:
        return ""
    return _LANG_ALIASES.get(name, name)


def lang_display(lang: str) -> str:
    """代码块工具栏上的语言标签：有 lexer 用其正式名，否则原样。"""
    name = normalize_lang(lang)
    if not name or not HAS_PYGMENTS:
        return str(lang or "").strip()
    try:
        return _pygments_lexers.get_lexer_by_name(name).name
    except _ClassNotFound:
        return str(lang or "").strip()


def _make_lexer(name: str):
    try:
        lexer = _pygments_lexers.get_lexer_by_name(name)
    except _ClassNotFound:
        return None
    # 关闭 pygments 默认的换行修剪/补齐，保证 token 文本拼接后与原文一致
    lexer.stripnl = False
    lexer.ensurenl = False
    return lexer


def _style_of(style_name: str):
    try:
        return _pygments_styles.get_style_by_name(style_name)
    except _ClassNotFound:
        return None


@lru_cache(maxsize=64)
def _highlight_cached(code: str, lang: str, style_name: str) -> tuple[CodeRun, ...]:
    lexer = _make_lexer(lang)
    style = _style_of(style_name)
    if lexer is None or style is None:
        return (CodeRun(code),)
    runs: list[CodeRun] = []
    try:
        for token, value in pygments.lex(code, lexer):
            style_for = style.style_for_token(token)
            color = style_for.get("color") or ""
            if color and not color.startswith("#"):
                color = "#" + color
            key = (color, bool(style_for.get("bold")),
                   bool(style_for.get("italic")))
            if runs and runs[-1].color == key[0] and \
                    runs[-1].bold == key[1] and runs[-1].italic == key[2]:
                runs[-1] = CodeRun(runs[-1].text + value, *key)
            elif value:
                runs.append(CodeRun(value, *key))
    except Exception:                    # 任何词法异常都退回纯文本
        return (CodeRun(code),)
    return tuple(runs)


def highlight_code(code: str, lang: str, style_name: str) -> list[CodeRun]:
    """把代码着色成 run 序列；无法高亮时返回单一纯文本 run。"""
    code = str(code or "")
    if not code:
        return []
    name = normalize_lang(lang)
    if (not HAS_PYGMENTS or not name or len(code) > MAX_HIGHLIGHT_CHARS):
        return [CodeRun(code)]
    return list(_highlight_cached(code, name, str(style_name or "")))
