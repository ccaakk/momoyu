# -*- coding: utf-8 -*-
"""agent_confirm_bodies 测试：计划正文体与提问选择体（真实 Tk，无显示环境自动跳过）。"""

from __future__ import annotations

import gc
import tkinter as tk
import unittest

import agent_confirm_bodies as bodies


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
        self.assertEqual(body._text.get("1.0", "end-1c"), "# 计划\n1. 改 A")
        self.assertEqual(str(body._text.cget("state")), "disabled")
        self.assertIsNone(body.answers())
        body.on_change(lambda: None)  # 计划体没有变化事件，调用不报错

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
        kinds = [type(w).__name__ for w in body._inner.winfo_children()]
        self.assertIn("Radiobutton", kinds)
        self.assertIn("Checkbutton", kinds)


if __name__ == "__main__":
    unittest.main()