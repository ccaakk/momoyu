# -*- coding: utf-8 -*-
"""agent_pet_ui 测试：常驻气泡与抖动提醒（真实 Tk 冒烟，无显示环境自动跳过）。"""

from __future__ import annotations

import gc
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

import agent.agent_pet_ui as pet_ui


class _FakePet(tk.Toplevel):
    """最小桌宠替身：真实 Canvas + 与 BigFishPet 同语义的 _say / _clear_bubble。"""

    def __init__(self, master):
        super().__init__(master)
        self.W, self.H = 240, 200
        self.zoom = 1.0
        self._closed = False
        self._drag = None
        self._motion = SimpleNamespace(_flying=False, _dragging=False)
        self._bubble_priority = 0
        self.say_calls: list[tuple] = []
        self.cleared = 0
        self.moves: list[str] = []
        self.cv = tk.Canvas(self, width=self.W, height=self.H)
        self.cv.pack()
        self.geometry("240x200+100+100")
        self.moves.clear()

    def geometry(self, spec=None):
        if spec:
            self.moves.append(spec)
        return super().geometry(spec)

    def _schedule(self, ms, fn):
        self.after(ms, fn)

    def _say(self, text, *, kind="normal", priority=0, duration_ms=None):
        if self.cv.find_withtag("bubble") and priority < self._bubble_priority:
            return False
        self.cv.delete("bubble")
        self.say_calls.append((text, kind, priority, duration_ms))
        self.cv.create_text(10, 10, text=text, tags=("bubble", kind))
        self._bubble_priority = priority
        return True

    def _clear_bubble(self):
        self.cv.delete("bubble")
        self._bubble_priority = 0
        self.cleared += 1

    def bubble_text(self) -> str:
        ids = self.cv.find_withtag("agent")
        if not ids:
            return ""
        return self.cv.itemcget(ids[0], "text")


class TkPetUITests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.pet = _FakePet(self.root)
        self.pet.update()
        self.addCleanup(self._destroy_widget, self.pet)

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

    def test_bubble_shown_once_and_not_redrawn_for_same_text(self):
        ui = pet_ui.AgentPetUI(self.pet)
        ui.sync("思考中…")
        self.assertEqual(len(self.pet.say_calls), 1)
        text, kind, priority, duration = self.pet.say_calls[0]
        self.assertEqual((text, kind, priority), ("思考中…", "agent", 2))
        self.assertEqual(duration, pet_ui.AGENT_BUBBLE_MS)
        self.assertEqual(self.pet.bubble_text(), "思考中…")
        ui.sync("思考中…")
        ui.sync("思考中…")
        self.assertEqual(len(self.pet.say_calls), 1)

    def test_text_change_replaces_and_empty_clears(self):
        ui = pet_ui.AgentPetUI(self.pet)
        ui.sync("思考中…")
        ui.sync("2 个活跃会话：1 等待确认 · 1 思考")
        self.assertEqual(len(self.pet.say_calls), 2)
        self.assertEqual(self.pet.bubble_text(),
                         "2 个活跃会话：1 等待确认 · 1 思考")
        ui.sync("")
        self.assertEqual(self.pet.cleared, 1)
        self.assertEqual(self.pet.cv.find_withtag("bubble"), ())
        ui.sync("")
        self.assertEqual(self.pet.cleared, 1)

    def test_reminder_overrides_then_agent_bubble_restored(self):
        ui = pet_ui.AgentPetUI(self.pet)
        ui.sync("思考中…")
        self.assertTrue(self.pet._say("喝口水吧", priority=3))
        self.assertEqual(self.pet.cv.find_withtag("agent"), ())
        ui.sync("思考中…")  # 提醒优先级更高：本轮不改
        self.assertEqual(self.pet.bubble_text(), "")
        self.assertEqual(self.pet.cv.find_withtag("bubble") != (), True)
        self.pet._clear_bubble()  # 提醒消失
        ui.sync("思考中…")     # 下一轮补回
        self.assertEqual(self.pet.bubble_text(), "思考中…")

    def test_empty_text_does_not_clear_reminder_bubble(self):
        ui = pet_ui.AgentPetUI(self.pet)
        self.pet._say("提醒", priority=3)
        ui.sync("")
        self.assertEqual(self.pet.cleared, 0)
        self.assertTrue(self.pet.cv.find_withtag("bubble"))

    def test_alert_shakes_and_returns_to_origin(self):
        ui = pet_ui.AgentPetUI(self.pet)
        x0, y0 = self.pet.winfo_x(), self.pet.winfo_y()
        with mock.patch.object(pet_ui, "SHAKE_STEP_MS", 1):
            ui.sync("等你确认！", alert=True)
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and len(self.pet.moves) < len(
                    pet_ui.SHAKE_OFFSETS):
                self.root.update()
                time.sleep(0.005)
            self.root.update()
        self.assertEqual(len(self.pet.moves), len(pet_ui.SHAKE_OFFSETS))
        self.assertEqual(self.pet.moves[-1], f"+{x0}+{y0}")
        self.assertGreater(len(set(self.pet.moves)), 1)
        self.assertEqual((self.pet.winfo_x(), self.pet.winfo_y()), (x0, y0))

    def test_shake_skipped_while_dragging_or_flying(self):
        ui = pet_ui.AgentPetUI(self.pet)
        self.pet._drag = object()
        ui.sync("等你确认！", alert=True)
        self.assertEqual(self.pet.moves, [])
        self.pet._drag = None
        self.pet._motion._flying = True
        ui.sync("等你确认！", alert=True)
        self.assertEqual(self.pet.moves, [])

    def test_closed_or_broken_pet_is_tolerated(self):
        ui = pet_ui.AgentPetUI(self.pet)
        with mock.patch.object(self.pet, "_say", side_effect=tk.TclError("x")):
            ui.sync("思考中…")
        self.pet._closed = True
        ui.sync("思考中…", alert=True)
        self.assertEqual(self.pet.moves, [])
        dummy = object()
        pet_ui.AgentPetUI(dummy).sync("思考中…", alert=True)


if __name__ == "__main__":
    unittest.main()
