# -*- coding: utf-8 -*-
"""确认面板标题条拖动测试（真实 Tk，无显示环境自动跳过）：拖动移动、位置保持、夹屏与窗口状态。

独立成文件，避免 tests/test_agent_confirm_ui.py 超过 800 行上限。
"""

from __future__ import annotations

import gc
import json
import os
import shutil
import tempfile
import time
import tkinter as tk
import unittest
from types import SimpleNamespace

import agent.agent_confirm_layout as layout
import agent.agent_confirm_ui as ui
import agent.agent_permission as agent_permission
from agent.agent_confirm_controller import ConfirmController


class PanelDragTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.tmp = tempfile.mkdtemp(prefix="momoyu-drag-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.inbox = agent_permission.AgentInbox(self.tmp)
        self.pet = tk.Toplevel(self.root)
        self.pet.geometry("200x150+300+300")
        self.pet.update()
        self.addCleanup(self._destroy_widget, self.pet)

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()

    @staticmethod
    def _destroy_widget(widget):
        try:
            widget.destroy()
        except Exception:
            pass

    def _put_request(self, req_id: str = "r_drag000-1") -> dict:
        now = time.time()
        req = {
            "v": 1, "id": req_id,
            "nonce": "0123456789abcdef0123456789abcdef",
            "created_ts": now - 2.0, "expires_ts": now + 300.0,
            "session": "abcdefgh-1234", "project": "proj-a",
            "tool_name": "Bash", "tool_use_id": "t1",
            "summary": "Bash · npm test", "detail": "npm test",
        }
        directory = self.inbox.requests_dir()
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, req_id + ".json"), "w",
                  encoding="utf-8") as fh:
            json.dump(req, fh)
        return req

    def _show_panel(self):
        def respond(req, decision, answers=None, *, always=False):
            return self.inbox.respond(req, decision, answers, always=always)

        # 不用周期 tick：本文件的定位都显式调用 ctrl._position_panel()，而 60ms 的 tick 在慢机器
        # （CI）上会在断言前触发，把 update_position 传入的高度改回 layout_height()（449）导致竞态
        ctrl = ConfirmController(
            self.root, lambda: self.pet, self.inbox.pending,
            respond, tick_ms=60_000)
        self.addCleanup(ctrl.destroy)
        self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        return ctrl, ctrl.panel

    @staticmethod
    def _fake_event(x_root: int, y_root: int):
        return SimpleNamespace(x_root=x_root, y_root=y_root)

    def _expected_drag_xy(self, panel, dx: int, dy: int,
                          x0: int, y0: int) -> tuple[int, int]:
        """拖动 (dx, dy) 后的期望左上角（按 layout.drag_position 夹在屏幕内）。"""
        return layout.drag_position(
            x0 + dx, y0 + dy, panel.WIDTH, panel._titlebar_height(),
            int(self.root.winfo_screenwidth()),
            int(self.root.winfo_screenheight()))

    def _drag(self, panel, dx: int, dy: int) -> tuple[int, int]:
        """模拟按住标题条拖动 (dx, dy) 并松开；断言位置变化等于期望值。"""
        x0, y0 = int(panel.winfo_x()), int(panel.winfo_y())
        panel._drag_press(self._fake_event(500, 400))
        panel._drag_motion(self._fake_event(500 + dx, 400 + dy))
        panel._drag_release(self._fake_event(500 + dx, 400 + dy))
        self.root.update()
        expected = self._expected_drag_xy(panel, dx, dy, x0, y0)
        self.assertLessEqual(abs(panel.winfo_x() - expected[0]), 2)
        self.assertLessEqual(abs(panel.winfo_y() - expected[1]), 2)
        return expected

    def test_titlebar_drag_moves_panel_and_stops_following_pet(self):
        ctrl, panel = self._show_panel()
        self.assertTrue(panel._titlebar.bind("<ButtonPress-1>"))
        self.assertTrue(panel._titlebar.bind("<B1-Motion>"))
        self.assertTrue(panel._titlebar.bind("<ButtonRelease-1>"))
        self.assertFalse(panel.user_moved)
        expected = self._drag(panel, 40, 30)
        self.assertTrue(panel.user_moved)
        # 拖动后控制器定位 / 刷新不再把面板拉回桌宠旁
        ctrl._position_panel()
        self.root.update()
        self.assertLessEqual(abs(panel.winfo_x() - expected[0]), 2)
        self.assertLessEqual(abs(panel.winfo_y() - expected[1]), 2)
        # 传入其它坐标也只更新高度，不改变拖动后的左上角
        panel.update_position(9999, 9999, 500)
        self.root.update()
        self.assertLessEqual(abs(panel.winfo_x() - expected[0]), 2)
        self.assertLessEqual(abs(panel.winfo_y() - expected[1]), 2)
        self.assertGreaterEqual(int(panel.winfo_height()), 500 - 2)

    def test_titlebar_press_without_motion_keeps_following_pet(self):
        ctrl, panel = self._show_panel()
        panel._drag_press(self._fake_event(500, 400))
        panel._drag_release(self._fake_event(500, 400))
        self.assertFalse(panel.user_moved)
        ctrl._position_panel()
        self.root.update()
        expected = ui._panel_position(
            self.pet.winfo_rootx(), self.pet.winfo_rooty(),
            self.pet.winfo_width(), self.pet.winfo_height(),
            panel.WIDTH, panel.layout_height(),
            self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self.assertLessEqual(abs(panel.winfo_x() - expected[0]), 2)
        self.assertLessEqual(abs(panel.winfo_y() - expected[1]), 2)

    def test_drag_is_clamped_into_screen(self):
        _ctrl, panel = self._show_panel()
        panel._drag_press(self._fake_event(500, 400))
        panel._drag_motion(self._fake_event(500000, 500000))
        self.root.update()
        sw = int(self.root.winfo_screenwidth())
        sh = int(self.root.winfo_screenheight())
        self.assertLessEqual(abs(int(panel.winfo_x())
                                 - (sw - panel.WIDTH)), 2)
        self.assertLessEqual(abs(int(panel.winfo_y())
                                 - (sh - panel._titlebar_height())), 2)
        panel._drag_motion(self._fake_event(-500000, -500000))
        self.root.update()
        self.assertLessEqual(abs(int(panel.winfo_x())), 2)
        self.assertLessEqual(abs(int(panel.winfo_y())), 2)
        panel._drag_release(self._fake_event(0, 0))

    def test_maximized_ignores_drag_and_restore_keeps_dragged_position(self):
        ctrl, panel = self._show_panel()
        dragged = self._drag(panel, 40, 30)
        panel._toggle_maximize()
        self.root.update()
        panel._drag_press(self._fake_event(100, 100))
        panel._drag_motion(self._fake_event(300, 300))
        panel._drag_release(self._fake_event(300, 300))
        self.root.update()
        self.assertEqual(int(panel.geometry().partition("x")[0]),
                         int(self.root.winfo_screenwidth()))
        panel._toggle_maximize()
        self.root.update()
        self.assertEqual(panel._win_state, "normal")
        self.assertLessEqual(abs(panel.winfo_x() - dragged[0]), 2)
        self.assertLessEqual(abs(panel.winfo_y() - dragged[1]), 2)
        ctrl._position_panel()
        self.root.update()
        self.assertLessEqual(abs(panel.winfo_x() - dragged[0]), 2)
        self.assertLessEqual(abs(panel.winfo_y() - dragged[1]), 2)

    def test_minimized_panel_can_be_dragged(self):
        _ctrl, panel = self._show_panel()
        panel._toggle_minimize()
        self.root.update()
        self._drag(panel, 30, 20)
        self.assertTrue(panel.user_moved)
        self.assertEqual(panel._win_state, "minimized")
        self.assertEqual(panel.layout_height(), panel._titlebar_height())


if __name__ == "__main__":
    unittest.main()