# -*- coding: utf-8 -*-
"""agent_confirm_bodies 测试：计划正文体与提问选择体（真实 Tk，无显示环境自动跳过）。"""

from __future__ import annotations

import gc
import tkinter as tk
import unittest

import agent.agent_confirm_bodies as bodies
import agent.agent_confirm_theme as ps


def _questions() -> list[dict]:
    return [
        {"question": "选哪个方案？", "header": "方案", "multi_select": False,
         "options": [
             {"label": "方案 A", "description": "先改 A"},
             {"label": "方案 B", "description": ""},
         ]},
        {"question": "要哪些功能？", "header": "功能", "multi_select": True,
         "options": [
             {"label": "甲", "description": ""},
             {"label": "乙", "description": "可选"},
             {"label": "丙", "description": ""},
         ]},
    ]


class TkBodyTests(unittest.TestCase):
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

    def _make(self, questions=None):
        body = bodies.QuestionBody(
            self.frame, _questions() if questions is None else questions)
        body.frame.pack()
        self.root.update_idletasks()
        return body

    def test_plan_body_is_read_only_and_has_no_answers(self):
        body = bodies.PlanBody(self.frame, "# 计划\n1. 改 A")
        body.frame.pack()
        content = body._text.get("1.0", "end-1c")
        self.assertIn("计划", content)
        self.assertIn("改 A", content)
        self.assertNotIn("# ", content)
        self.assertTrue(body._text.tag_ranges("h1"))
        self.assertTrue(body._text.tag_ranges("list0"))
        self.assertEqual(str(body._text.cget("state")), "disabled")
        self.assertIsNone(body.answers())
        body.on_change(lambda: None)  # 计划体没有变化事件，调用不报错

    def test_bodies_follow_palette(self):
        dark = ps.DARK_THEME
        plan = bodies.PlanBody(self.frame, "# 计划", palette=dark)
        plan.frame.pack()
        self.assertEqual(str(plan._text.cget("bg")), dark.input_bg)
        self.assertEqual(str(plan.frame.cget("bg")), dark.bg)
        self.assertEqual(str(plan._bar.cget("troughcolor")), dark.scroll_trough)
        body = bodies.QuestionBody(self.frame, _questions(), palette=dark)
        body.frame.pack()
        self.assertEqual(str(body.frame.cget("bg")), dark.bg)
        self.assertEqual(str(body._bar.cget("bg")), dark.scroll_bg)
        self.assertEqual(str(body._option_widget(False, "甲", None).cget("bg")),
                         dark.bg)
        markups = [w for w in self._descendants(body._inner)
                   if isinstance(w, bodies.markup.MarkupText)]
        self.assertTrue(markups)
        for widget in markups:
            self.assertEqual(str(widget.cget("bg")), dark.bg)

    def test_answers_none_until_all_questions_answered(self):
        body = self._make()
        self.assertIsNone(body.answers())
        body._states[0]["var"].set("方案 A")
        self.assertIsNone(body.answers())
        body._states[1]["items"][0][1].set(True)
        self.assertEqual(body.answers(),
                         {"选哪个方案？": "方案 A", "要哪些功能？": "甲"})

    def test_multi_answer_joined_in_option_order_not_pick_order(self):
        body = self._make()
        body._states[0]["var"].set("方案 B")
        for label, var in body._states[1]["items"]:
            var.set(label in ("丙", "甲"))
        self.assertEqual(body.answers()["要哪些功能？"], "甲, 丙")

    def test_multi_question_without_pick_blocks_answers(self):
        body = self._make()
        body._states[0]["var"].set("方案 B")
        self.assertIsNone(body.answers())
        body._states[0]["var"].set("")
        for _label, var in body._states[1]["items"]:
            var.set(True)
        self.assertIsNone(body.answers())

    def test_change_callback_notified_on_selection(self):
        body = self._make()
        calls = []
        body.on_change(lambda: calls.append(1))
        body._notify()
        self.assertEqual(len(calls), 1)
        body.on_change("not callable")  # 非法回调被忽略
        body._notify()
        self.assertEqual(len(calls), 2)

    def test_empty_or_invalid_questions_return_none(self):
        self.assertIsNone(self._make(questions=[]).answers())
        body = self._make(questions=[{"question": "Q", "multi_select": False,
                                      "options": [{"label": ""}]}])
        self.assertIsNone(body.answers())

    def test_widgets_are_radio_for_single_and_checkbox_for_multi(self):
        body = self._make()
        self.assertEqual(len(body._states[0]["items"]), 0)  # 单选不记 items
        self.assertEqual(len(body._states[1]["items"]), 3)  # 多选逐项记录
        kinds = [type(w).__name__ for w in self._descendants(body._inner)]
        self.assertIn("Radiobutton", kinds)
        self.assertIn("Checkbutton", kinds)

    def test_markdown_question_and_options_render_without_markers(self):
        questions = [{
            "question": "选 **哪个** `方案`？", "header": "**方案**",
            "multi_select": False,
            "options": [
                {"label": "**方案 A** 用 `A`", "description": "先改 *A*"},
                {"label": "方案 B", "description": ""},
            ]}]
        body = self._make(questions=questions)
        texts = [w.get("1.0", "end-1c")
                 for w in self._descendants(body._inner)
                 if isinstance(w, bodies.markup.MarkupText)]
        joined = "\n".join(texts)
        self.assertIn("选 哪个 方案？", joined)
        self.assertIn("方案 A 用 A", joined)
        self.assertIn("先改 A", joined)
        self.assertNotIn("**", joined)
        self.assertNotIn("`", joined)
        self.assertEqual(body._states[0]["labels"][0], "**方案 A** 用 `A`")
        self.assertEqual(body._states[0]["question"], "选 **哪个** `方案`？")

    def test_click_option_text_selects_and_keeps_raw_label(self):
        body = self._make()
        clickable = [w for w in self._descendants(body._inner)
                     if isinstance(w, bodies.markup.MarkupText)
                     and w.cget("cursor") == "hand2"]
        self.assertTrue(clickable)
        # Tk 只把鼠标事件派发给已映射窗口：临时显示 root 再点文字
        self.root.deiconify()
        self.root.geometry("400x300+0+0")
        self.root.update()
        try:
            by_text = {w.get("1.0", "end-1c"): w for w in clickable}
            by_text["方案 A"].event_generate(
                "<Button-1>", x=2, y=2, when="now")
            self.root.update()
            self.assertEqual(body._states[0]["var"].get(), "方案 A")
            self.assertIsNone(body.answers())  # 第二题未选
            # 点击多选第一项文字 → 选中
            by_text["甲"].event_generate("<Button-1>", x=2, y=2, when="now")
            self.root.update()
            self.assertTrue(body._states[1]["items"][0][1].get())
            self.assertEqual(body.answers()["要哪些功能？"], "甲")
        finally:
            self.root.withdraw()

    def _single_only(self):
        return self._make(questions=[{
            "question": "选哪个？", "header": "", "multi_select": False,
            "options": [
                {"label": "A", "description": ""},
                {"label": "B", "description": ""},
            ]}])

    def _multi_only(self):
        return self._make(questions=[{
            "question": "要哪些？", "header": "", "multi_select": True,
            "options": [
                {"label": "甲", "description": ""},
                {"label": "乙", "description": ""},
                {"label": "丙", "description": ""},
            ]}])

    def test_single_default_is_unset_and_not_tristate(self):
        body = self._single_only()
        state = body._states[0]
        value = state["var"].get()
        self.assertNotIn(value, state["labels"])
        self.assertNotEqual(value, "")
        self.assertNotEqual(value, state["tristate"])
        self.assertNotEqual(value, state["custom_value"])
        radios = [w for w in self._descendants(body._inner)
                  if isinstance(w, tk.Radiobutton)]
        self.assertTrue(radios)
        for rb in radios:
            self.assertNotEqual(str(rb.cget("tristatevalue")),
                                str(state["var"].get()))
        self.assertIsNone(body.answers())

    def test_single_custom_typed_answer(self):
        body = self._single_only()
        state = body._states[0]
        state["var"].set(state["custom_value"])
        self.assertIsNone(body.answers())  # 选了自定义但没填 → 未答
        state["custom_text"].set("  我自己写  ")
        self.assertEqual(body.answers(), {"选哪个？": "我自己写"})
        state["var"].set("A")  # 切回普通选项后忽略自定义文本
        self.assertEqual(body.answers(), {"选哪个？": "A"})

    def test_multi_custom_typed_answer_appended_after_labels(self):
        body = self._multi_only()
        state = body._states[0]
        state["items"][0][1].set(True)   # 甲
        state["custom_var"].set(True)
        self.assertIsNone(body.answers())  # 勾了自定义未填 → 未答
        state["custom_text"].set(" 自己写 ")
        self.assertEqual(body.answers(), {"要哪些？": "甲, 自己写"})
        state["items"][0][1].set(False)
        self.assertEqual(body.answers(), {"要哪些？": "自己写"})
        state["custom_var"].set(False)   # 取消勾选 → 忽略自定义文本
        self.assertIsNone(body.answers())

    def test_custom_row_selects_on_input_and_limits_length(self):
        body = self._single_only()
        state = body._states[0]
        entry = state["custom_entry"]
        self.assertIsNotNone(entry)
        self.assertTrue(entry.bind("<KeyRelease>"))
        self.assertTrue(entry.bind("<FocusIn>"))
        calls = []
        body.on_change(lambda: calls.append(1))
        state["custom_text"].set("abc")
        body._select_custom(state)
        self.assertEqual(state["var"].get(), state["custom_value"])
        self.assertGreaterEqual(len(calls), 1)
        self.assertTrue(body._validate_custom_text("x" * bodies.CUSTOM_TEXT_MAX))
        self.assertFalse(
            body._validate_custom_text("x" * (bodies.CUSTOM_TEXT_MAX + 1)))
        labels = [w.get("1.0", "end-1c")
                  for w in self._descendants(body._inner)
                  if isinstance(w, bodies.markup.MarkupText)]
        self.assertIn(bodies.CUSTOM_LABEL, labels)

    @staticmethod
    def _descendants(widget):
        out = []
        stack = [widget]
        while stack:
            current = stack.pop()
            stack.extend(current.winfo_children())
            out.append(current)
        return out


if __name__ == "__main__":
    unittest.main()