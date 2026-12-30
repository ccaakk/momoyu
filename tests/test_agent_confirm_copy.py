# -*- coding: utf-8 -*-
"""确认面板「复制」测试：权限 / 计划 / 提问三种内容的剪贴板文本（无显示环境自动跳过）。"""

from __future__ import annotations

import gc
import tkinter as tk
import unittest

import agent.agent_confirm_ui as ui


class ConfirmCopyTests(unittest.TestCase):
    """直接构建面板并 show 请求，点「复制」后读剪贴板核对纯文本。"""

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.panel = ui.PermissionConfirmPanel(self.root, lambda *a: None)
        self.addCleanup(self._close_panel)

    def _close_panel(self):
        try:
            self.panel.close()
        except Exception:
            pass

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()

    def _copy(self) -> str:
        self.panel._copy_btn.invoke()
        self.root.update()
        return self.root.clipboard_get()

    def test_permission_copy_contains_tool_summary_and_raw_detail(self):
        self.panel.show({
            "kind": "permission", "tool_name": "Bash",
            "summary": "Bash · **npm test**",
            "detail": "npm test -- --runInBand"}, 1, 1)
        text = self._copy()
        self.assertIn("工具：Bash", text)
        self.assertIn("摘要：Bash · npm test", text)
        self.assertIn("npm test -- --runInBand", text)
        self.assertNotIn("**", text)

    def test_plan_copy_keeps_raw_markdown(self):
        plan = "# 计划\n\n1. 改 A\n\n```python\nprint(1)\n```"
        self.panel.show({
            "kind": "plan", "tool_name": "ExitPlanMode", "plan": plan}, 1, 1)
        self.assertEqual(self._copy(), plan)

    def test_question_copy_lists_options_and_selection(self):
        questions = [
            {"question": "选哪个**方案**？", "header": "方案",
             "multi_select": False,
             "options": [{"label": "方案 A"}, {"label": "方案 B"}]},
            {"question": "要哪些功能？", "header": "功能",
             "multi_select": True,
             "options": [{"label": "甲"}, {"label": "乙"}]},
        ]
        self.panel.show({
            "kind": "question", "tool_name": "AskUserQuestion",
            "questions": questions}, 1, 1)
        body = self.panel._question_body
        states = body._states
        states[0]["var"].set(states[0]["custom_value"])
        states[0]["custom_text"].set("自己写")
        states[1]["items"][0][1].set(True)
        body._notify()
        text = self._copy()
        self.assertIn("方案", text)
        self.assertIn("选哪个方案？", text)
        self.assertNotIn("**", text)
        self.assertIn("[ ] 方案 A", text)
        self.assertIn("[x] Type something：自己写", text)
        self.assertIn("[x] 甲", text)
        self.assertIn("[ ] 乙", text)

    def test_copy_without_content_sets_error(self):
        self.panel.show({
            "kind": "plan", "tool_name": "ExitPlanMode", "plan": ""}, 1, 1)
        self.panel._copy_btn.invoke()
        self.root.update()
        self.assertIn("没有可复制", self.panel._error_lbl.cget("text"))


if __name__ == "__main__":
    unittest.main()