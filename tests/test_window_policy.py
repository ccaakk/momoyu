# -*- coding: utf-8 -*-
"""window_policy 测试：普通表单不置顶、不挂在置顶 owner 下，place_centered 居中/避让，异常降级不抛错。

真实 Tk 冒烟，无显示环境自动跳过。
"""

from __future__ import annotations

import gc
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

import settings.settings_dialog as settings_dialog
import core.window_layout as window_layout
import core.window_policy as window_policy


class TkWindowPolicyTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()  # 主线程回收残留 Tk 引用环，避免其他线程 GC 触发 TclAsyncDelete

    @staticmethod
    def _destroy_widget(widget):
        try:
            widget.destroy()
        except Exception:
            pass

    @staticmethod
    def _is_topmost(win) -> bool:
        return bool(int(win.attributes("-topmost")))

    def _new_toplevel(self):
        win = tk.Toplevel(self.root)
        self.addCleanup(self._destroy_widget, win)
        return win

    @staticmethod
    def _geometry_xy(win) -> tuple[int, int]:
        _, _, rest = win.geometry().partition("+")
        xs, _, ys = rest.partition("+")
        return int(xs), int(ys)

    # ---- make_normal_window ----
    def test_make_normal_window_clears_topmost_and_transient(self):
        self.root.attributes("-topmost", True)
        win = self._new_toplevel()
        win.transient(self.root)
        win.attributes("-topmost", True)
        window_policy.make_normal_window(win)
        self.assertFalse(self._is_topmost(win))
        self.assertEqual(win.transient(), "")

    def test_make_normal_window_applies_app_icon(self):
        win = self._new_toplevel()
        with mock.patch.object(window_policy.app_icon, "apply_window_icon") as apply_icon:
            window_policy.make_normal_window(win)
        apply_icon.assert_called_once_with(win)

    def test_make_normal_window_on_destroyed_window_does_not_raise(self):
        win = tk.Toplevel(self.root)
        win.destroy()
        window_policy.make_normal_window(win)

    # ---- modal_toplevel ----
    def _new_grab_modal(self):
        modal = tk.Toplevel(self.root)
        modal.geometry("300x200+50+50")
        modal.update()
        self.addCleanup(self._destroy_widget, modal)
        modal.grab_set()
        return modal

    def test_modal_toplevel_returns_grab_toplevel_and_honors_exclude(self):
        self.assertIsNone(window_policy.modal_toplevel(self.root))
        modal = self._new_grab_modal()
        try:
            self.assertIs(window_policy.modal_toplevel(self.root), modal)
            self.assertIsNone(window_policy.modal_toplevel(self.root, exclude=modal))
            self.assertIsNone(window_policy.modal_toplevel(modal, exclude=modal))
        finally:
            modal.grab_release()

    def test_modal_toplevel_ignores_non_toplevel_grab_and_errors(self):
        menu = tk.Menu(self.root)
        self.addCleanup(self._destroy_widget, menu)
        self.assertIsNone(window_policy.modal_toplevel(
            SimpleNamespace(grab_current=lambda: menu)))

        def boom():
            raise tk.TclError("gone")

        self.assertIsNone(window_policy.modal_toplevel(
            SimpleNamespace(grab_current=boom)))

    # ---- place_centered / avoid_windows ----
    def test_place_centered_uses_center_when_nothing_to_avoid(self):
        dlg = self._new_toplevel()
        dlg.geometry("200x100")
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        expected = window_layout.center_position(200, 100, sw, sh)
        pos = window_policy.place_centered(dlg, width=200, height=100)
        self.assertEqual(pos, expected)
        self.assertEqual(self._geometry_xy(dlg), expected)
        self.assertFalse(self._is_topmost(dlg))   # 只改位置，不改窗口层级

    def test_place_centered_avoids_visible_host_at_center(self):
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        host = tk.Toplevel(self.root)
        self.addCleanup(self._destroy_widget, host)
        host.overrideredirect(True)
        host.geometry(f"300x200+{(sw - 300) // 2}+{(sh - 200) // 2}")
        host.update()
        dlg = self._new_toplevel()
        dlg.geometry("200x100")
        pos = window_policy.place_centered(dlg, width=200, height=100, avoid=(host,))
        self.assertIsNotNone(pos)
        rect = window_policy._screen_rect(host)
        self.assertIsNotNone(rect)
        x, y = pos
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(x + 200, sw)
        self.assertLessEqual(y + 100, sh)
        expanded = window_layout.expand_rect(rect, window_layout.AVOID_GAP)
        self.assertEqual(window_layout.overlap_area(x, y, 200, 100, expanded), 0)

    def test_place_centered_ignores_missing_or_destroyed_avoid(self):
        dlg = self._new_toplevel()
        dlg.geometry("200x100")
        dead = tk.Toplevel(self.root)
        dead.destroy()
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        expected = window_layout.center_position(200, 100, sw, sh)
        pos = window_policy.place_centered(
            dlg, width=200, height=100, avoid=(None, dead, "not-a-window"))
        self.assertEqual(pos, expected)

    def test_place_centered_uses_natural_size_when_not_given(self):
        dlg = self._new_toplevel()
        tk.Label(dlg, text="hello", width=30, height=8).pack()
        pos = window_policy.place_centered(dlg)
        self.assertIsNotNone(pos)
        self.assertEqual(pos, self._geometry_xy(dlg))

    def test_place_centered_on_destroyed_window_returns_none(self):
        dlg = self._new_toplevel()
        dlg.destroy()
        self.assertIsNone(window_policy.place_centered(dlg, width=200, height=100))

    def test_avoid_windows_reads_root_and_optional_pet(self):
        pet = self._new_toplevel()
        app = SimpleNamespace(root=self.root)
        self.assertEqual(window_policy.avoid_windows(app), (self.root, None))
        app2 = SimpleNamespace(root=self.root, pet=pet)
        self.assertEqual(window_policy.avoid_windows(app2), (self.root, pet))

    # ---- settings 等窗口 ----
    def test_settings_dialog_uses_normal_window(self):
        app = SimpleNamespace(root=self.root, _settings_tab="work")
        with mock.patch.object(settings_dialog.SettingsDialog, "_build_layout"), \
                mock.patch.object(settings_dialog.SettingsDialog, "_build_pages"), \
                mock.patch.object(settings_dialog.SettingsDialog, "_show_page"):
            dlg = settings_dialog.SettingsDialog(app)
        self.addCleanup(self._destroy_widget, dlg)
        self.assertFalse(self._is_topmost(dlg))
        self.assertEqual(dlg.transient(), "")


if __name__ == "__main__":
    unittest.main()