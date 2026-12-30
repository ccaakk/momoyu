# -*- coding: utf-8 -*-
"""window_policy 测试：普通表单不置顶、不挂在置顶 owner 下，异常窗口降级不抛错。

真实 Tk 冒烟，无显示环境自动跳过。
"""

from __future__ import annotations

import gc
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

import settings.settings_dialog as settings_dialog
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

    def test_make_normal_window_clears_topmost_and_transient(self):
        self.root.attributes("-topmost", True)
        win = tk.Toplevel(self.root)
        self.addCleanup(self._destroy_widget, win)
        win.transient(self.root)
        win.attributes("-topmost", True)
        window_policy.make_normal_window(win)
        self.assertFalse(self._is_topmost(win))
        self.assertEqual(win.transient(), "")

    def test_make_normal_window_applies_app_icon(self):
        win = tk.Toplevel(self.root)
        self.addCleanup(self._destroy_widget, win)
        with mock.patch.object(window_policy.app_icon, "apply_window_icon") as apply_icon:
            window_policy.make_normal_window(win)
        apply_icon.assert_called_once_with(win)

    def test_make_normal_window_on_destroyed_window_does_not_raise(self):
        win = tk.Toplevel(self.root)
        win.destroy()
        window_policy.make_normal_window(win)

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