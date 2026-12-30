# -*- coding: utf-8 -*-
"""app_icon 测试：图标路径解析、平台守卫、设置失败降级不抛错。

Tk 冒烟用例在无显示环境自动跳过。
"""

from __future__ import annotations

import gc
import os
import tempfile
import tkinter as tk
import unittest
from unittest import mock

import core.app_icon as app_icon
import core.app_paths as app_paths


class IconPathTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, app_icon, "_WARNED", app_icon._WARNED)

    def test_repo_icon_exists(self):
        path = app_icon.icon_path()
        self.assertTrue(path and path.endswith(os.path.join("assets", "icon.ico")))
        self.assertTrue(os.path.isfile(path))

    def test_missing_icon_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(app_icon.icon_path(tmp))

    def test_explicit_resource_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "assets"))
            ico = os.path.join(tmp, "assets", "icon.ico")
            with open(ico, "wb") as fh:
                fh.write(b"\0")
            self.assertEqual(app_icon.icon_path(tmp), ico)

    def test_bad_resource_dir_returns_none(self):
        self.assertIsNone(app_icon.icon_path(""))
        self.assertIsNone(app_icon.icon_path(123))       # type: ignore[arg-type]

    def test_frozen_resource_dir_used(self):
        with mock.patch.object(app_paths, "resource_dir", return_value=""):
            self.assertIsNone(app_icon.icon_path())


class FakeWindow:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def iconbitmap(self, path):
        self.calls.append(path)
        if self.error is not None:
            raise self.error


class ApplyWindowIconTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, app_icon, "_WARNED", app_icon._WARNED)
        app_icon._WARNED = False

    def test_non_windows_is_noop(self):
        win = FakeWindow()
        self.assertFalse(app_icon.apply_window_icon(win, platform="linux"))
        self.assertEqual(win.calls, [])

    def test_windows_applies_icon_path(self):
        win = FakeWindow()
        with mock.patch.object(app_icon, "icon_path", return_value=r"C:\x\icon.ico"), \
                mock.patch.object(app_icon.os.path, "isfile", return_value=True):
            self.assertTrue(app_icon.apply_window_icon(win, platform="win32"))
        self.assertEqual(win.calls, [r"C:\x\icon.ico"])

    def test_missing_icon_degrades(self):
        win = FakeWindow()
        self.assertFalse(app_icon.apply_window_icon(win, platform="win32",
                                                    path=r"C:\missing.ico"))
        self.assertEqual(win.calls, [])

    def test_tcl_error_degrades_without_raising(self):
        win = FakeWindow(error=tk.TclError("bad icon"))
        with mock.patch.object(app_icon, "icon_path", return_value=r"C:\x\icon.ico"), \
                mock.patch.object(app_icon.os.path, "isfile", return_value=True):
            self.assertFalse(app_icon.apply_window_icon(win, platform="win32"))
        self.assertEqual(len(win.calls), 1)

    def test_destroyed_window_degrades(self):
        win = FakeWindow(error=tk.TclError("window disallowed"))
        self.assertFalse(app_icon.apply_window_icon(win, platform="win32",
                                                    path=app_icon.icon_path()))


class TkAppIconSmokeTests(unittest.TestCase):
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
        gc.collect()

    def test_apply_on_real_window_does_not_raise(self):
        win = tk.Toplevel(self.root)
        try:
            app_icon.apply_window_icon(win)
        finally:
            try:
                win.destroy()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()