# -*- coding: utf-8 -*-
"""agent_confirm_markup 测试：行内 / 块级 Markdown 富文本渲染与自动高度（真实 Tk，无显示环境自动跳过）。"""

from __future__ import annotations

import gc
import tkinter as tk
import unittest

import agent.agent_confirm_markup as mk
import agent.agent_confirm_theme as ps


class PlainInlineTests(unittest.TestCase):
    def test_plain_inline_strips_inline_markers(self):
        self.assertEqual(mk.plain_inline("**粗体** 和 `code` 及 *斜体*"), "粗体 和 code 及 斜体")
        self.assertEqual(mk.plain_inline(""), "")
        self.assertEqual(mk.plain_inline(None), "")
        self.assertEqual(mk.plain_inline("[链接](https://example.com)"), "链接")

    def test_count_as_int_handles_tk_variants(self):
        self.assertEqual(mk.count_as_int(42), 42)
        self.assertEqual(mk.count_as_int((7,)), 7)
        self.assertEqual(mk.count_as_int(()), 0)
        self.assertEqual(mk.count_as_int(None), 0)
        self.assertEqual(mk.count_as_int("bad"), 0)

    def test_module_has_no_chat_view_or_work_timer_import(self):
        self.assertNotIn("chat_view", mk.__dict__)
        self.assertNotIn("work_timer", mk.__dict__)


class TkMarkupTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.frame = tk.Frame(self.root)
        self.frame.pack()

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()  # 主线程回收残留 Tk 引用环，避免其他线程 GC 触发 Tcl_AsyncDelete

    def _make(self, palette=None, **kwargs):
        widget = mk.MarkupText(self.frame, palette, **kwargs)
        widget.pack(fill="x")
        return widget

    def test_inline_bold_and_code_tags_remove_markers(self):
        widget = self._make()
        widget.render_inline("**粗体** 和 `code` 及 *斜体* [链接](https://a.example)")
        content = widget.get("1.0", "end-1c")
        self.assertEqual(content, "粗体 和 code 及 斜体 链接")
        self.assertEqual(str(widget.cget("state")), "disabled")
        self.assertTrue(widget.tag_ranges("bold"))
        self.assertTrue(widget.tag_ranges("italic"))
        self.assertTrue(widget.tag_ranges("code"))
        self.assertTrue(widget.tag_ranges("link"))
        bold_range = widget.tag_ranges("bold")
        self.assertEqual(widget.get(bold_range[0], bold_range[1]), "粗体")

    def test_blocks_render_headings_lists_code_quote_and_table(self):
        widget = self._make(blocks=True)
        widget.render_blocks(
            "# 标题\n\n- 一项\n- 二项\n\n> 引用\n\n| 列A | 列B |\n| --- | --- |\n"
            "| 甲 | 乙 |\n\n```python\nprint('hi')\n```")
        content = widget.get("1.0", "end-1c")
        self.assertIn("标题", content)
        self.assertIn("• 一项", content)
        self.assertIn("• 二项", content)
        self.assertIn("引用", content)
        self.assertIn("甲", content)
        self.assertIn("print('hi')", content)
        self.assertNotIn("# ", content)
        self.assertNotIn("```", content)
        self.assertNotIn("| --- |", content)
        self.assertTrue(widget.tag_ranges("h1"))
        self.assertTrue(widget.tag_ranges("list0"))
        self.assertTrue(widget.tag_ranges("quote"))
        self.assertTrue(widget.tag_ranges("codeblock"))
        self.assertTrue(widget.tag_ranges("table_head"))

    def test_render_uses_blocks_flag(self):
        widget = self._make(blocks=True)
        widget.render("## 二级")
        self.assertIn("二级", widget.get("1.0", "end-1c"))
        self.assertTrue(widget.tag_ranges("h2"))
        inline = self._make()
        inline.render("# 不是标题")
        self.assertEqual(inline.get("1.0", "end-1c"), "# 不是标题")

    def test_auto_height_grows_after_wrap(self):
        widget = self._make(auto_height=True, width=24)
        widget.render_inline("短的")
        widget._fit_height()
        short_h = int(widget.cget("height"))
        widget.render_inline("很长的文本 " * 40)
        widget._fit_height()
        tall_h = int(widget.cget("height"))
        self.assertGreater(tall_h, short_h)
        self.assertGreater(tall_h, 1)

    def test_auto_height_ignores_unlaid_out_and_small_width_changes(self):
        widget = self._make(auto_height=True, width=24)
        widget.render_inline("很长很长的文本 " * 30)
        height = int(widget.cget("height"))
        widget._on_configure(type("E", (), {"width": 12})())
        self.assertEqual(int(widget.cget("height")), height)
        widget._fitted_width = 0
        widget._on_configure(type("E", (), {"width": 4})())
        self.assertEqual(int(widget.cget("height")), height)

    def test_palettes_apply_background_and_foreground(self):
        for pal in (ps.DARK_THEME, ps.LIGHT_THEME):
            widget = mk.MarkupText(self.frame, pal)
            widget.pack(fill="x")
            self.assertEqual(str(widget.cget("bg")), pal.bg)
            self.assertEqual(str(widget.cget("fg")), pal.fg)
            widget.render_blocks("```js\nconst a = 1;\n```")
            self.assertTrue(widget.tag_ranges("codeblock"))
            self.assertEqual(
                str(widget.tag_cget("codeblock", "background")), pal.input_bg)

    def test_inline_can_override_bg_fg_font(self):
        pal = ps.LIGHT_THEME
        widget = self._make(pal, auto_height=True, bg=pal.bg, fg=pal.muted,
                            font=pal.font_small, cursor="hand2")
        self.assertEqual(str(widget.cget("fg")), pal.muted)
        self.assertIn(str(pal.font_small[1]), str(widget.cget("font")))
        self.assertEqual(str(widget.cget("cursor")), "hand2")


if __name__ == "__main__":
    unittest.main()