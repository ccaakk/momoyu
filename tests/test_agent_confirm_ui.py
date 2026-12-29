# -*- coding: utf-8 -*-
"""agent_confirm_ui 测试：定位纯函数 + 真实 Tk 面板冒烟（无显示环境自动跳过）。"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import tkinter as tk
import unittest

import agent_confirm_ui as ui
import agent_permission


class PanelPositionTests(unittest.TestCase):
    def test_right_side_preferred(self):
        pos = ui._panel_position(100, 100, 200, 200, 380, 300, 1920, 1080)
        self.assertEqual(pos, (312, 50))

    def test_left_side_when_right_does_not_fit(self):
        pos = ui._panel_position(1700, 100, 200, 200, 380, 300, 1920, 1080)
        self.assertEqual(pos, (1308, 50))

    def test_above_when_neither_side_fits(self):
        pos = ui._panel_position(250, 400, 100, 100, 380, 300, 700, 900)
        self.assertEqual(pos, (110, 88))

    def test_below_when_above_does_not_fit(self):
        pos = ui._panel_position(250, 100, 100, 100, 380, 300, 700, 900)
        self.assertEqual(pos, (110, 212))

    def test_clamped_into_screen(self):
        pos = ui._panel_position(250, 200, 100, 100, 380, 300, 500, 400)
        self.assertEqual(pos, (112, 92))

    def test_top_left_corner_is_clamped(self):
        pos = ui._panel_position(0, 0, 100, 100, 380, 300, 1920, 1080)
        self.assertEqual(pos, (112, 8))


class TkPanelSmokeTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.tmp = tempfile.mkdtemp(prefix="momoyu-cui-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.inbox = agent_permission.AgentInbox(self.tmp)
        self.pet = tk.Toplevel(self.root)
        self.pet.geometry("200x150+300+300")
        self.pet.update()
        self.addCleanup(self._destroy_widget, self.pet)
        self.responded: list[tuple[str, str]] = []
        self.respond_ok = True

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass

    @staticmethod
    def _destroy_widget(widget):
        try:
            widget.destroy()
        except Exception:
            pass

    def _put_request(self, req_id: str = "r_12345678-abcd-ef01",
                     offset: float = -2.0) -> dict:
        now = time.time()
        req = {
            "v": 1, "id": req_id,
            "nonce": "0123456789abcdef0123456789abcdef",
            "created_ts": now + offset, "expires_ts": now + 300.0,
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

    def _controller(self, respond=None):
        def default_respond(req, decision):
            self.responded.append((req["id"], decision))
            if not self.respond_ok:
                return False
            return self.inbox.respond(req, decision)

        ctrl = ui.ConfirmController(
            self.root, lambda: self.pet, self.inbox.pending,
            respond or default_respond, tick_ms=60)
        self.addCleanup(ctrl.destroy)
        return ctrl

    def _response(self, req_id: str) -> dict | None:
        path = self.inbox.response_path(req_id)
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def test_panel_shown_near_pet_and_allow_writes_response(self):
        ctrl = self._controller()
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertIsNotNone(panel)
        self.assertTrue(panel.exists())
        expected = ui._panel_position(
            self.pet.winfo_rootx(), self.pet.winfo_rooty(),
            self.pet.winfo_width(), self.pet.winfo_height(),
            panel.WIDTH, panel.winfo_reqheight(),
            self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self.assertLessEqual(abs(panel.winfo_x() - expected[0]), 2)
        self.assertLessEqual(abs(panel.winfo_y() - expected[1]), 2)
        self.assertIn("第 1 / 1 个", panel._queue_lbl.cget("text"))
        self.assertIn("proj-a", panel._sub_lbl.cget("text"))
        self.assertIn("abcdefgh", panel._sub_lbl.cget("text"))
        self.assertIn("Bash", panel._tool_lbl.cget("text"))
        self.assertIn("npm test", panel._summary_lbl.cget("text"))
        self.assertEqual(panel._detail.get("1.0", "end-1c"), "npm test")
        panel._allow_btn.invoke()
        self.root.update()
        self.assertEqual(self.responded, [(req["id"], "allow")])
        self.assertEqual(self._response(req["id"])["decision"], "allow")
        self.assertIsNone(ctrl.current)
        self.assertIsNone(ctrl.panel)

    def test_escape_and_close_defer(self):
        ctrl = self._controller()
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertTrue(panel.bind("<Escape>"))
        panel.focus_force()
        self.root.update()
        panel.event_generate("<Escape>", when="now")
        self.root.update()
        self.assertEqual(self._response(req["id"])["decision"], "defer")
        self.assertIsNone(ctrl.panel)

    def test_deny_and_defer_buttons(self):
        ctrl = self._controller()
        req1 = self._put_request("r_deny0000-1")
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        ctrl.panel._deny_btn.invoke()
        self.root.update()
        self.assertEqual(self._response(req1["id"])["decision"], "deny")
        req2 = self._put_request("r_defer000-2")
        ctrl.refresh()
        self.root.update()
        ctrl.panel._defer_btn.invoke()
        self.root.update()
        self.assertEqual(self._response(req2["id"])["decision"], "defer")

    def test_write_failure_keeps_item_and_shows_error(self):
        ctrl = self._controller()
        self.respond_ok = False
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        panel._allow_btn.invoke()
        self.root.update()
        self.assertIsNotNone(ctrl.current)
        self.assertEqual(ctrl.current["id"], req["id"])
        self.assertTrue(panel.exists())
        self.assertIn("失败", panel._error_lbl.cget("text"))
        self.assertEqual(str(panel._allow_btn.cget("state")), "normal")
        self.assertIsNone(self._response(req["id"]))

    def test_pet_close_suspends_defers_and_destroys_panel(self):
        ctrl = self._controller()
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        self.assertIsNotNone(ctrl.panel)
        self.pet.destroy()
        ctrl._tick()
        self.root.update()
        self.assertEqual(self._response(req["id"])["decision"], "defer")
        self.assertIsNone(ctrl.panel)
        self.assertFalse(ctrl.active)

    def test_modal_grab_uses_grab_window_as_master(self):
        modal = tk.Toplevel(self.root)
        modal.geometry("300x200+50+50")
        modal.update()
        self.addCleanup(self._destroy_widget, modal)
        modal.grab_set()
        self.root.update()
        ctrl = self._controller()
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertIsNotNone(panel)
        self.assertIs(panel.master, modal)
        panel._allow_btn.invoke()
        self.root.update()
        self.assertEqual(self._response(req["id"])["decision"], "allow")
        try:
            modal.grab_release()
        except tk.TclError:
            pass

    def test_queue_fifo_and_badge(self):
        ctrl = self._controller()
        req1 = self._put_request("r_first000-1", offset=-5.0)
        req2 = self._put_request("r_second00-2", offset=-1.0)
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        self.assertEqual(ctrl.current["id"], req1["id"])
        self.assertIn("第 1 / 2 个", ctrl.panel._queue_lbl.cget("text"))
        ctrl.panel._allow_btn.invoke()
        self.root.update()
        self.assertEqual(ctrl.current["id"], req2["id"])
        self.assertIn("第 1 / 1 个", ctrl.panel._queue_lbl.cget("text"))
        ctrl.destroy()
        self.assertEqual(self._response(req2["id"])["decision"], "defer")
        self.assertIsNone(ctrl.panel)

    def test_disappeared_request_auto_advances(self):
        ctrl = self._controller()
        req1 = self._put_request("r_gone0000-1", offset=-5.0)
        req2 = self._put_request("r_alive000-2", offset=-1.0)
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        self.assertEqual(ctrl.current["id"], req1["id"])
        os.unlink(self.inbox.request_path(req1["id"]))
        ctrl.refresh()
        self.root.update()
        self.assertEqual(ctrl.current["id"], req2["id"])
        self.assertEqual(self._response(req1["id"])["decision"], "defer")
        self.assertIsNotNone(ctrl.panel)
        ctrl.destroy()

    def test_refresh_without_pending_creates_no_panel(self):
        ctrl = self._controller()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        self.assertIsNone(ctrl.panel)
        self.assertIsNone(ctrl.current)


if __name__ == "__main__":
    unittest.main()
