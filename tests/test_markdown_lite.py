# -*- coding: utf-8 -*-
"""markdown_lite 单元测试：纯解析，不碰 Tk、不联网。"""

import unittest

import chat.markdown_lite as markdown_lite


def spans_text(spans):
    return "".join(span.text for span in spans)


def inline(text):
    return markdown_lite.inline_spans(text)


class InlineTests(unittest.TestCase):
    def test_bold_italic_and_inline_code(self):
        spans = inline("**粗** *斜* `code` 普通")
        self.assertEqual(spans_text(spans), "粗 斜 code 普通")
        bold = [s for s in spans if s.bold]
        italic = [s for s in spans if s.italic]
        code = [s for s in spans if s.code]
        self.assertEqual([s.text for s in bold], ["粗"])
        self.assertEqual([s.text for s in italic], ["斜"])
        self.assertEqual([s.text for s in code], ["code"])

    def test_underscore_emphasis_outside_words(self):
        spans = inline("_斜_ foo_bar_baz __粗__")
        self.assertEqual(spans_text(spans), "斜 foo_bar_baz 粗")
        self.assertEqual([s.text for s in spans if s.italic], ["斜"])
        self.assertEqual([s.text for s in spans if s.bold], ["粗"])

    def test_nested_bold_italic(self):
        spans = inline("**_x_**")
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0].text, "x")
        self.assertTrue(spans[0].bold)
        self.assertTrue(spans[0].italic)

    def test_unmatched_markers_are_literal(self):
        for text in ("**hi", "*hi", "`hi", "~~hi", "[x](http://a"):
            spans = inline(text)
            self.assertEqual(spans_text(spans), text)
            self.assertFalse(any(s.bold or s.italic or s.code for s in spans))
            self.assertFalse(any(s.link for s in spans))

    def test_links_only_http_https(self):
        spans = inline("[站点](https://example.com/a)")
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0].text, "站点")
        self.assertEqual(spans[0].link, "https://example.com/a")
        for text in ("[x](javascript:alert(1))", "[x](file:///etc/passwd)"):
            spans = inline(text)
            self.assertEqual(spans_text(spans), text)
            self.assertFalse(any(s.link for s in spans))

    def test_backslash_escapes_and_entities(self):
        spans = inline(r"\*不是斜体\* &amp; &lt;ok&gt;")
        self.assertEqual(spans_text(spans), "*不是斜体* & <ok>")
        self.assertFalse(any(s.italic for s in spans))


class BlockTests(unittest.TestCase):
    def test_headings_and_paragraphs(self):
        blocks = markdown_lite.parse("# 标题\n### 三级\n\n第一行\n第二行\n\n结尾")
        self.assertEqual(blocks[0].kind, "heading")
        self.assertEqual(blocks[0].level, 1)
        self.assertEqual(spans_text(blocks[0].spans), "标题")
        self.assertEqual(blocks[1].level, 3)
        self.assertEqual(blocks[2].kind, "paragraph")
        self.assertEqual(spans_text(blocks[2].spans), "第一行\n第二行")
        self.assertEqual(spans_text(blocks[3].spans), "结尾")

    def test_fenced_code_keeps_markdown_raw(self):
        blocks = markdown_lite.parse("```python\nprint('**x**')\n```\n后续")
        self.assertEqual(blocks[0].kind, "code")
        self.assertEqual(blocks[0].lang, "python")
        self.assertEqual(blocks[0].text, "print('**x**')")
        self.assertEqual(blocks[1].kind, "paragraph")

    def test_unclosed_fence_takes_rest(self):
        blocks = markdown_lite.parse("```\na\nb")
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].kind, "code")
        self.assertEqual(blocks[0].text, "a\nb")

    def test_lists_with_indent_and_numbers(self):
        blocks = markdown_lite.parse("- 一\n  - 二\n1. 三\n10) 四")
        self.assertEqual([b.kind for b in blocks], ["list_item"] * 4)
        self.assertEqual([b.marker for b in blocks], ["•", "•", "1.", "10."])
        self.assertEqual([b.level for b in blocks], [0, 1, 0, 0])
        self.assertEqual(spans_text(blocks[1].spans), "二")

    def test_quote_and_rule(self):
        blocks = markdown_lite.parse("> 第一句\n> 第二句\n---")
        self.assertEqual(blocks[0].kind, "quote")
        self.assertEqual(spans_text(blocks[0].spans), "第一句\n第二句")
        self.assertEqual(blocks[1].kind, "rule")

    def test_table_falls_back_to_raw_lines(self):
        blocks = markdown_lite.parse("| a | b |\n|---|---|\n| 1 | 2 |")
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].kind, "table")
        self.assertEqual(blocks[0].text, "| a | b |\n| 1 | 2 |")

    def test_plain_text_without_markdown(self):
        blocks = markdown_lite.parse("就一句普通的话")
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].kind, "paragraph")
        self.assertEqual(spans_text(blocks[0].spans), "就一句普通的话")


class StreamingPrefixTests(unittest.TestCase):
    SAMPLE = (
        "# 标题\n\n第一段 **加粗** 和 *斜体*，还有 `code`。\n\n"
        "```python\nx = 1\n```\n\n- 列表\n1. 有序\n\n"
        "> 引用\n\n[链接](https://example.com) 与表格：\n\n"
        "| a | b |\n|---|---|\n| 1 | 2 |\n"
    )

    def test_every_prefix_parses(self):
        for end in range(len(self.SAMPLE) + 1):
            blocks = markdown_lite.parse(self.SAMPLE[:end])
            for block in blocks:
                for span in block.spans:
                    if span.link is not None:
                        self.assertTrue(
                            span.link.startswith(("http://", "https://")),
                            span.link)
                    self.assertIsInstance(span.text, str)

    def test_no_half_open_flags_in_prefixes(self):
        # 未闭合的标记必须留作字面量，不能被标记成粗体/斜体/代码
        for text in ("**粗", "*斜", "`code", "[文字](https://a"):
            for block in markdown_lite.parse(text):
                for span in block.spans:
                    self.assertFalse(
                        span.bold or span.italic or span.code or span.link,
                        (text, span))


class TableFunctionTests(unittest.TestCase):
    def test_split_table_row_strips_pipes_and_spaces(self):
        self.assertEqual(markdown_lite.split_table_row("| a | b |"), ["a", "b"])
        self.assertEqual(markdown_lite.split_table_row("a | bb"), ["a", "bb"])
        self.assertEqual(markdown_lite.split_table_row("| 单 | 元 |"),
                         ["单", "元"])

    def test_table_layout_ascii_alignment(self):
        lines = markdown_lite.table_layout([["a", "bb"], ["ccc", "d"]])
        self.assertEqual(lines[0], "a   bb ")
        self.assertEqual(lines[1], "-" * 7)
        self.assertEqual(lines[2], "ccc d  ")

    def test_table_layout_cjk_width_counts_double(self):
        lines = markdown_lite.table_layout([["名称", "值"], ["x", "yes"]])
        # 第 0 列宽 = max(3, 名称=4, x=1) = 4；第 1 列 = max(3, 值=2, yes=3) = 3
        for line in lines:
            self.assertEqual(markdown_lite.display_width(line), 8, line)
        self.assertEqual(lines[1], "-" * 8)

    def test_table_layout_single_column_and_empty(self):
        self.assertEqual(
            markdown_lite.table_layout([["a"], ["bb"]]), ["a  ", "---", "bb "])
        self.assertEqual(markdown_lite.table_layout([]), [])

    def test_table_layout_keeps_inner_spaces_and_min_width(self):
        lines = markdown_lite.table_layout([["a b", "c"]])
        self.assertEqual(lines[0], "a b c  ")
        self.assertEqual(lines[1], "-" * 7)

    def test_display_width_tab_cjk_ascii(self):
        self.assertEqual(markdown_lite.display_width("\t"), 4)
        self.assertEqual(markdown_lite.display_width("中"), 2)
        self.assertEqual(markdown_lite.display_width("ab"), 2)
        self.assertEqual(markdown_lite.display_width("a中b"), 4)
        self.assertEqual(markdown_lite.display_width(""), 0)

    def test_chat_view_reuses_display_width(self):
        import chat.chat_view as chat_view
        self.assertIs(chat_view._display_width, markdown_lite.display_width)


_STREAM_SAMPLES = [
    "# 标题\n\n第一段\n第二行继续\n\n- 列表一\n- 列表二\n  1. 嵌套\n\n"
    "> 引用一\n> 引用二\n\n---\n\n尾段",
    "| 名称 | 值 |\n| --- | --- |\n| a | 1 |\n| b | 2 |\n\n| 单独 |\n不是表格\n",
    "前文\n\n```python\nprint('hi')\nx = 1\n```\n\n后文 **粗体** 和 "
    "[链接](https://example.com)",
    "```\n未闭合围栏\n| a | b |\n|---|---|\n",
    "| a | b |\n| --- | --- |\n",
    "段落一\n| x | y |\n| --- | --- |\n| 1 | 2 |\n",
    "~~~\n代码\n~~~\n\n# 标题\n\n1. 一\n2. 二\n\n> 引用\n普通",
    "**粗体** 和 *斜体* 与 `code`\n\n| a |\n| - |\n| 1 |",
    "line1\r\nline2\r\n\r\n| a |\r\n| - |\r\n| 1 |\r\n",
]


class ParseStreamTests(unittest.TestCase):
    def test_every_prefix_matches_full_parse(self):
        for sample in _STREAM_SAMPLES:
            for end in range(1, len(sample) + 1):
                prefix = sample[:end]
                prev = sample[:end - 1]
                got = markdown_lite.parse_stream(
                    prefix, prev, markdown_lite.parse(prev))
                full = markdown_lite.parse(prefix)
                self.assertEqual(got, full, (sample, end))
                self.assertEqual([b.line for b in got],
                                 [b.line for b in full], (sample, end))

    def test_streaming_progression_matches_full_parse(self):
        for sample in _STREAM_SAMPLES:
            blocks = []
            prev = ""
            for end in range(1, len(sample) + 1):
                cur = sample[:end]
                blocks = markdown_lite.parse_stream(cur, prev, blocks)
                full = markdown_lite.parse(cur)
                self.assertEqual(blocks, full, (sample, end))
                self.assertEqual([b.line for b in blocks],
                                 [b.line for b in full], (sample, end))
                prev = cur

    def test_non_prefix_change_falls_back_to_full_parse(self):
        prev_raw = "# 标题\n\n旧内容"
        got = markdown_lite.parse_stream(
            "# 标题\n\n新内容", prev_raw, markdown_lite.parse(prev_raw))
        self.assertEqual(got, markdown_lite.parse("# 标题\n\n新内容"))

    def test_empty_previous_state_does_full_parse(self):
        text = "# 标题\n正文"
        self.assertEqual(markdown_lite.parse_stream(text, "", []),
                         markdown_lite.parse(text))
        self.assertEqual(markdown_lite.parse_stream(text, "x", []),
                         markdown_lite.parse(text))

    def test_block_line_numbers(self):
        blocks = markdown_lite.parse(
            "# 标题\n\n第一段\n续行\n\n- 项\n\n```\ncode\n```")
        self.assertEqual([b.line for b in blocks], [0, 2, 5, 7])

    def test_block_equality_ignores_line(self):
        self.assertEqual(markdown_lite.Block("rule", line=0),
                         markdown_lite.Block("rule", line=5))

    def test_display_width_is_cached(self):
        markdown_lite.display_width.cache_clear()
        value = markdown_lite.display_width("缓存测试abc")
        hits = markdown_lite.display_width.cache_info().hits
        again = markdown_lite.display_width("缓存测试abc")
        self.assertEqual(value, again)
        self.assertEqual(value, 11)
        self.assertEqual(markdown_lite.display_width.cache_info().hits,
                         hits + 1)


if __name__ == "__main__":
    unittest.main()
