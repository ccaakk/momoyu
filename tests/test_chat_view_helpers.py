# -*- coding: utf-8 -*-
"""chat_view 里纯逻辑 helper 的单测：只 import 模块，不创建 Tk root。"""

import unittest

import chat.chat_view as chat_view
import chat.markdown_lite as markdown_lite
from chat.chat_view import (
    at_bottom,
    common_block_prefix,
    count_as_int,
    render_start_index,
)


def blocks(text):
    return markdown_lite.parse(text)


class CommonBlockPrefixTests(unittest.TestCase):
    def test_identical_lists(self):
        sample = blocks("# 标题\n\n第一段\n\n- 列表")
        self.assertEqual(common_block_prefix(sample, sample), len(sample))

    def test_appended_block(self):
        old = blocks("第一段\n\n第二段")
        new = blocks("第一段\n\n第二段\n\n第三段")
        self.assertEqual(common_block_prefix(old, new), len(old))

    def test_growing_last_block(self):
        old = blocks("第一段")
        new = blocks("第一段还有")
        self.assertEqual(common_block_prefix(old, new), 0)

    def test_changed_first_block(self):
        old = blocks("a\n\nb\n\nc")
        new = blocks("A\n\nb\n\nc")
        self.assertEqual(common_block_prefix(old, new), 0)

    def test_table_lookahead_can_reclassify_earlier_block(self):
        # "|-" 是表格分隔行前缀；追加 x 后整段回落为普通段落，
        # 说明「只重渲染最后一块」的捷径不安全，必须比较公共前缀。
        old = blocks("正文\n\n| a | b |\n|-")
        new = blocks("正文\n\n| a | b |\n|-x")
        self.assertEqual(old[0], new[0])
        self.assertNotEqual(old[1], new[1])
        self.assertEqual(common_block_prefix(old, new), 1)


class RenderStartIndexTests(unittest.TestCase):
    OLD = blocks("第一段\n\n第二段")

    def check(self, new_text, **overrides):
        options = dict(final=False, same_header=True, was_markdown=True,
                       extends=True)
        options.update(overrides)
        return render_start_index(self.OLD, blocks(new_text), **options)

    def test_final_forces_full(self):
        self.assertEqual(self.check("第一段\n\n第二段", final=True), 0)

    def test_header_change_forces_full(self):
        self.assertEqual(
            self.check("第一段\n\n第二段", same_header=False), 0)

    def test_non_markdown_previous_forces_full(self):
        self.assertEqual(
            self.check("第一段\n\n第二段", was_markdown=False), 0)

    def test_non_extension_forces_full(self):
        self.assertEqual(
            self.check("第一段\n\n第二段", extends=False), 0)

    def test_first_render_forces_full(self):
        self.assertEqual(render_start_index(
            [], blocks("第一段"), final=False, same_header=True,
            was_markdown=True, extends=True), 0)

    def test_changed_prefix_starts_at_change(self):
        self.assertEqual(self.check("第一段改\n\n第二段"), 0)

    def test_growing_tail_block_only_rerenders_tail(self):
        self.assertEqual(self.check("第一段\n\n第二段继续"), 1)

    def test_appended_block_caps_at_old_tail(self):
        # 即使旧块全部相同，也要带上旧尾块：清掉尾部光标 / 让刚闭合的
        # 代码块重新上色，才能与全量渲染逐字符一致。
        self.assertEqual(self.check("第一段\n\n第二段\n\n第三段"), 1)


class AtBottomTests(unittest.TestCase):
    def test_exact_bottom(self):
        self.assertTrue(at_bottom(100, 100))

    def test_within_slack(self):
        self.assertTrue(at_bottom(98, 100))
        self.assertTrue(at_bottom(99.5, 100))

    def test_above_slack(self):
        self.assertFalse(at_bottom(90, 100))


class CountAsIntTests(unittest.TestCase):
    def test_plain_int(self):
        self.assertEqual(count_as_int(17), 17)

    def test_single_element_tuple(self):
        self.assertEqual(count_as_int((42,)), 42)

    def test_none_and_empty(self):
        self.assertEqual(count_as_int(None), 0)
        self.assertEqual(count_as_int(()), 0)

    def test_invalid_text(self):
        self.assertEqual(count_as_int("abc"), 0)

    def test_numeric_string(self):
        self.assertEqual(count_as_int("23"), 23)


if __name__ == "__main__":
    unittest.main()
