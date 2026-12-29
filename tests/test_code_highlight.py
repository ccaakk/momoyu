# -*- coding: utf-8 -*-
"""code_highlight 单元测试：纯逻辑，不碰 Tk、不联网。"""

import re
import unittest

import chat.code_highlight as code_highlight
from chat.code_highlight import (
    HAS_PYGMENTS,
    CodeRun,
    highlight_code,
    lang_display,
    normalize_lang,
)


class NormalizeLangTests(unittest.TestCase):
    def test_common_aliases(self):
        self.assertEqual(normalize_lang("py"), "python")
        self.assertEqual(normalize_lang("js"), "javascript")
        self.assertEqual(normalize_lang("py3"), "python")

    def test_case_and_whitespace(self):
        self.assertEqual(normalize_lang("  Python "), "python")
        self.assertEqual(normalize_lang("RUST"), "rust")

    def test_empty(self):
        self.assertEqual(normalize_lang(""), "")
        self.assertEqual(normalize_lang("   "), "")


class LangDisplayTests(unittest.TestCase):
    def test_known_lang_uses_lexer_name(self):
        self.assertEqual(lang_display("python"), "Python")

    def test_unknown_lang_kept_as_is(self):
        self.assertEqual(
            lang_display("definitely-not-a-lang"), "definitely-not-a-lang")

    def test_empty(self):
        self.assertEqual(lang_display(""), "")


class HighlightTests(unittest.TestCase):
    SAMPLE = "def f(x):\n    return x + 1\n\n# 中文注释 🎉\nprint(f('你好'))\n"

    def test_pygments_available(self):
        self.assertTrue(HAS_PYGMENTS)

    def test_lossless_with_chinese_and_emoji(self):
        runs = highlight_code(self.SAMPLE, "python", "monokai")
        self.assertEqual("".join(r.text for r in runs), self.SAMPLE)

    def test_python_code_yields_multiple_colors(self):
        runs = highlight_code("x = 1  # 注释", "python", "monokai")
        colors = {r.color for r in runs if r.color}
        self.assertGreaterEqual(len(colors), 2)

    def test_colors_are_hex(self):
        runs = highlight_code(self.SAMPLE, "python", "monokai")
        for run in runs:
            if run.color:
                self.assertTrue(run.color.startswith("#"), run.color)

    def test_unknown_lang_single_plain_run(self):
        runs = highlight_code("hello 世界", "definitely-not-a-lang", "monokai")
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].text, "hello 世界")
        self.assertEqual(runs[0].color, "")

    def test_oversize_code_falls_back_to_plain_run(self):
        code = "x = 1\n" * 1500  # > 6000 字符
        runs = highlight_code(code, "python", "monokai")
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].text, code)
        self.assertEqual(runs[0].color, "")

    def test_empty_code_returns_empty(self):
        self.assertEqual(highlight_code("", "python", "monokai"), [])

    def test_cache_returns_equal_result(self):
        first = highlight_code("x = 1", "python", "monokai")
        second = highlight_code("x = 1", "python", "monokai")
        self.assertEqual(first, second)

    def test_styles_cached_separately(self):
        dark = highlight_code("x = 1", "python", "monokai")
        light = highlight_code("x = 1", "python", "friendly")
        self.assertIsNot(dark, light)

    def test_code_run_defaults(self):
        run = CodeRun(text="x", color="#ffffff")
        self.assertFalse(run.bold)
        self.assertFalse(run.italic)


if __name__ == "__main__":
    unittest.main()
