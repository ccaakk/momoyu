# -*- coding: utf-8 -*-
"""确认面板窗口层级测试（真实 Tk，无显示环境自动跳过）：等待作答期间置顶、不抢焦点、模态窗打开时让位。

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

import agent.agent_confirm_ui as ui
import agent.agent_permission as agent_permission
from agent.agent_confirm_controller import ConfirmController


class PanelTopmostTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.tmp = tempfile.mkdtemp(prefix="momoyu-top-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.inbox = agent_permission.AgentInbox(self.tmp)
        self.pet = tk.Toplevel(self.root)
        self.pet.geometry("200x150+300+300")
        self.pet.update()
        self.addCleanup(self._destroy_widget, self.pet)
        self.clock = [1000.0]

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()  # 主线程回收残留 Tk 引用环，避免其他线程 GC 触发 Tcl_AsyncDelete

    @staticmethod
    def _destroy_widget(widget):
        try:
            widget.destroy()
        except Exception:
            pass

    @staticmethod
    def _is_topmost(win) -> bool:
        return bool(int(win.attributes("-topmost")))

    def _new_modal(self):
        """已 grab_set 的模态 Toplevel（模拟设置窗）。调用方负责 grab_release。"""
        modal = tk.Toplevel(self.root)
        modal.geometry("300x200+50+50")
        modal.update()
        self.addCleanup(self._destroy_widget, modal)
        modal.grab_set()
        self.root.update()
        return modal

    def _put_request(self, req_id: str = "r_top00000-1",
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

    def _controller(self, refresh_ms: int = 5000):
        # always 与真实 AgentWatcher.respond_request 一致为 keyword-only
        def respond(req, decision, answers=None, *, always=False):
            return self.inbox.respond(req, decision, answers, always=always)

        ctrl = ConfirmController(
            self.root, lambda: self.pet, self.inbox.pending, respond,
            tick_ms=60, refresh_ms=refresh_ms, clock=lambda: self.clock[0])
        self.addCleanup(ctrl.destroy)
        return ctrl

    def _show_request(self, ctrl, req_id: str = "r_top00000-1") -> dict:
        req = self._put_request(req_id)
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        return req

    # ---- 无模态：等待作答期间置顶，不抢焦点 ----
    def test_panel_is_always_on_top_without_modal(self):
        panel = ui.PermissionConfirmPanel(self.root, lambda *a: None)
        self.addCleanup(self._destroy_widget, panel)
        self.assertTrue(self._is_topmost(panel))

    def test_controller_panel_is_topmost(self):
        ctrl = self._controller()
        self._show_request(ctrl)
        self.assertIsNotNone(ctrl.panel)
        self.assertTrue(self._is_topmost(ctrl.panel))

    def test_show_keeps_topmost_and_does_not_force_focus(self):
        panel = ui.PermissionConfirmPanel(self.root, lambda *a: None)
        self.addCleanup(self._destroy_widget, panel)
        calls: list[int] = []
        panel.focus_force = lambda: calls.append(1)
        now = time.time()
        panel.show({"v": 1, "id": "r_show0000-1", "nonce": "n",
                    "created_ts": now, "expires_ts": now + 300.0,
                    "tool_name": "Bash", "summary": "Bash · ls", "detail": "ls"},
                   1, 1)
        self.root.update()
        self.assertTrue(self._is_topmost(panel))
        self.assertEqual(calls, [])

    # ---- 应用内模态（grab Toplevel）：面板让位到其下 ----
    def test_panel_with_modal_master_is_not_always_on_top(self):
        modal = self._new_modal()
        try:
            lifts: list[int] = []
            modal.lift = lambda: lifts.append(1)
            panel = ui.PermissionConfirmPanel(modal, lambda *a: None)
            self.addCleanup(self._destroy_widget, panel)
            self.assertFalse(self._is_topmost(panel))
            self.assertGreaterEqual(len(lifts), 1)
            now = time.time()
            panel.show({"v": 1, "id": "r_modal000-1", "nonce": "n",
                        "created_ts": now, "expires_ts": now + 300.0,
                        "tool_name": "Bash", "summary": "Bash · ls", "detail": "ls"},
                       1, 1)
            self.root.update()
            self.assertFalse(self._is_topmost(panel))
            self.assertGreaterEqual(len(lifts), 2)  # show 后再次把模态窗抬回最前
        finally:
            try:
                modal.grab_release()
            except tk.TclError:
                pass

    def test_panel_show_raises_modal_grab_window_above_panel(self):
        modal = self._new_modal()
        try:
            lifts: list[int] = []
            modal.lift = lambda: lifts.append(1)
            ctrl = self._controller()
            self._show_request(ctrl)
            self.assertIsNotNone(ctrl.panel)
            self.assertFalse(self._is_topmost(ctrl.panel))
            self.assertGreaterEqual(len(lifts), 1)
        finally:
            try:
                modal.grab_release()
            except tk.TclError:
                pass

    def test_tick_rebuilds_panel_when_modal_grab_changes(self):
        ctrl = self._controller()
        req = self._show_request(ctrl)
        panel1 = ctrl.panel
        self.assertIsNotNone(panel1)
        self.assertIs(panel1.master, self.root)
        self.assertTrue(self._is_topmost(panel1))
        modal = self._new_modal()
        try:
            ctrl._tick()  # 250ms 跟随 tick 内即感知模态打开
            self.root.update()
            self.assertIsNot(ctrl.panel, panel1)
            self.assertFalse(panel1.exists())
            self.assertIs(ctrl.panel.master, modal)
            self.assertFalse(self._is_topmost(ctrl.panel))
            self.assertEqual(ctrl.current["id"], req["id"])
            self.assertIsNotNone(ctrl.panel._allow_btn)
        finally:
            try:
                modal.grab_release()
            except tk.TclError:
                pass
        ctrl._tick()  # 模态关闭后恢复了置顶
        self.root.update()
        self.assertIs(ctrl.panel.master, self.root)
        self.assertTrue(self._is_topmost(ctrl.panel))
        self.assertEqual(ctrl.current["id"], req["id"])

    def test_tick_rebuilds_topmost_when_modal_is_destroyed(self):
        ctrl = self._controller()
        self._show_request(ctrl)
        panel1 = ctrl.panel
        modal = self._new_modal()
        ctrl._tick()  # 面板挂到模态下
        self.root.update()
        self.assertIs(ctrl.panel.master, modal)
        modal.destroy()  # 模态被销毁（连带销毁作为其子窗的面板）
        self.root.update()
        self.assertFalse(panel1.exists())
        ctrl._tick()
        self.root.update()
        self.assertIsNotNone(ctrl.panel)
        self.assertIs(ctrl.panel.master, self.root)
        self.assertTrue(self._is_topmost(ctrl.panel))

    # ---- 无变化 / 非模态 grab 不重建 ----
    def test_tick_does_not_rebuild_panel_without_modal_change(self):
        ctrl = self._controller()
        self._show_request(ctrl)
        panel = ctrl.panel
        ctrl._tick()
        self.root.update()
        self.assertIs(ctrl.panel, panel)
        self.assertTrue(self._is_topmost(panel))

    def test_menu_grab_does_not_rebuild_panel(self):
        ctrl = self._controller()
        self._show_request(ctrl)
        panel = ctrl.panel
        menu = tk.Menu(self.root, tearoff=0)
        self.addCleanup(self._destroy_widget, menu)
        original = self.root.grab_current
        self.root.grab_current = lambda: menu
        self.addCleanup(setattr, self.root, "grab_current", original)
        ctrl._tick()
        self.root.update()
        self.assertIs(ctrl.panel, panel)
        self.assertTrue(self._is_topmost(panel))


if __name__ == "__main__":
    unittest.main()