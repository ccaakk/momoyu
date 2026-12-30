# -*- coding: utf-8 -*-
"""taskbar_expose 测试：扩展样式改写、命令判断、句柄解析、暴露 / 还原与 WndProc 分发。

真实 user32 用 FakeUser32 注入；冒烟用例用真实 Tk 窗口（无显示 / 非 Windows 自动跳过），
但不断言 Windows 任务栏实际画出了按钮或缩略图。
"""

from __future__ import annotations

import tkinter as tk
import unittest

import core.taskbar_expose as taskbar_expose


class FakeUser32:
    """记录调用的假 user32：样式表 + WndProc 表 + 失败注入。"""

    def __init__(self, styles=None, fail=None, parent=0):
        self.styles = dict(styles or {})
        self.procs = {}
        self.calls = []
        self.fail = set(fail or ())
        self.parent_result = parent
        self.proc_results = []   # call_window_proc 的返回值队列（缺省 7）

    def _maybe_fail(self, name):
        if name in self.fail:
            raise OSError(name)

    def get_long(self, hwnd, index):
        self._maybe_fail("get_long")
        self.calls.append(("get_long", hwnd, index))
        return self.styles.get((hwnd, index), 0)

    def set_long(self, hwnd, index, value):
        self._maybe_fail("set_long")
        self.calls.append(("set_long", hwnd, index, value))
        old = self.styles.get((hwnd, index), 0)
        self.styles[(hwnd, index)] = value
        return old

    def show_window(self, hwnd, command):
        self._maybe_fail("show_window")
        self.calls.append(("show_window", hwnd, command))

    def call_window_proc(self, proc, hwnd, msg, wparam, lparam):
        self._maybe_fail("call_window_proc")
        self.calls.append(("call_window_proc", proc, hwnd, msg, wparam, lparam))
        return self.proc_results.pop(0) if self.proc_results else 7

    def parent(self, hwnd):
        self._maybe_fail("parent")
        return self.parent_result

    def wndproc_type(self):
        self._maybe_fail("wndproc_type")
        return lambda fn: fn      # 测试里不经过 ctypes，直接包住 Python 函数

    def set_wndproc(self, hwnd, proc):
        self._maybe_fail("set_wndproc")
        self.calls.append(("set_wndproc", hwnd, proc))
        old = self.procs.get(hwnd, 0x1000)
        self.procs[hwnd] = proc
        return old


class FakeOwner:
    """登记窗口桩：提供 wm_frame / winfo_id / title / bind。"""

    def __init__(self, frame="0x1234", win_id=0, title=""):
        self._frame = frame
        self._win_id = win_id
        self._title = title
        self.bindings = {}

    def wm_frame(self):
        return self._frame

    def winfo_id(self):
        return self._win_id

    def title(self, value=None):
        if value is not None:
            self._title = value
        return self._title

    def bind(self, sequence, handler, add=None):
        self.bindings[sequence] = handler


class PureHelperTests(unittest.TestCase):
    def test_appwindow_exstyle_sets_and_clears_flags_keeps_other_bits(self):
        style = taskbar_expose.WS_EX_TOOLWINDOW | 0x10
        result = taskbar_expose.appwindow_exstyle(style)
        self.assertTrue(result & taskbar_expose.WS_EX_APPWINDOW)
        self.assertFalse(result & taskbar_expose.WS_EX_TOOLWINDOW)
        self.assertTrue(result & 0x10)

    def test_appwindow_exstyle_bad_input_falls_back_to_appwindow(self):
        self.assertEqual(taskbar_expose.appwindow_exstyle(None),
                         taskbar_expose.WS_EX_APPWINDOW)
        self.assertEqual(taskbar_expose.appwindow_exstyle("bad"),
                         taskbar_expose.WS_EX_APPWINDOW)

    def test_is_taskbar_toggle_command(self):
        self.assertTrue(taskbar_expose.is_taskbar_toggle_command(0xF020))
        self.assertTrue(taskbar_expose.is_taskbar_toggle_command(0xF123))
        self.assertFalse(taskbar_expose.is_taskbar_toggle_command(0xF060))   # SC_CLOSE
        self.assertFalse(taskbar_expose.is_taskbar_toggle_command(0))
        self.assertFalse(taskbar_expose.is_taskbar_toggle_command(None))

    def test_parse_hwnd(self):
        self.assertEqual(taskbar_expose.parse_hwnd("0x00120001"), 0x120001)
        self.assertEqual(taskbar_expose.parse_hwnd("0x0"), 0)
        self.assertEqual(taskbar_expose.parse_hwnd(""), 0)
        self.assertEqual(taskbar_expose.parse_hwnd(None), 0)
        self.assertEqual(taskbar_expose.parse_hwnd("zz"), 0)


class FrameHwndTests(unittest.TestCase):
    def test_prefers_wm_frame(self):
        self.assertEqual(taskbar_expose.frame_hwnd(
            FakeOwner(frame="0x1234", win_id=0x999), platform="win32"), 0x1234)

    def test_falls_back_to_parent_of_winfo_id(self):
        owner = FakeOwner(frame="", win_id=0x222)
        api = FakeUser32(parent=0x333)
        self.assertEqual(taskbar_expose.frame_hwnd(
            owner, api=api, platform="win32"), 0x333)

    def test_falls_back_to_winfo_id_without_parent(self):
        owner = FakeOwner(frame="", win_id=0x222)
        self.assertEqual(taskbar_expose.frame_hwnd(
            owner, api=FakeUser32(parent=0), platform="win32"), 0x222)

    def test_non_windows_or_missing_methods_return_zero(self):
        self.assertEqual(taskbar_expose.frame_hwnd(FakeOwner(), platform="linux"), 0)
        self.assertEqual(taskbar_expose.frame_hwnd(object(), platform="win32"), 0)


class ExposeTests(unittest.TestCase):
    HWND = 0x1234

    def _api(self, **kwargs):
        styles = {(self.HWND, taskbar_expose.GWL_EXSTYLE):
                  taskbar_expose.WS_EX_TOOLWINDOW | 0x10}
        return FakeUser32(styles=styles, **kwargs)

    def test_expose_sets_style_subclasses_and_release_restores(self):
        api = self._api()
        calls = []
        handle = taskbar_expose.expose(
            self.HWND, on_activate=lambda: calls.append("activate"),
            api=api, platform="win32")
        self.assertIsNotNone(handle)
        style = api.styles[(self.HWND, taskbar_expose.GWL_EXSTYLE)]
        self.assertTrue(style & taskbar_expose.WS_EX_APPWINDOW)
        self.assertFalse(style & taskbar_expose.WS_EX_TOOLWINDOW)
        self.assertTrue(style & 0x10)
        shows = [c[2] for c in api.calls if c[0] == "show_window"]
        self.assertEqual(shows, [taskbar_expose.SW_HIDE, taskbar_expose.SW_SHOWNA])
        callback = api.procs[self.HWND]
        self.assertNotEqual(callback, 0x1000)

        api.calls.clear()
        self.assertEqual(callback(self.HWND, taskbar_expose.WM_SYSCOMMAND,
                                  taskbar_expose.SC_MINIMIZE, 0), 0)
        self.assertEqual(calls, ["activate"])
        self.assertFalse(any(c[0] == "call_window_proc" for c in api.calls))

        api.proc_results = [99]
        self.assertEqual(callback(self.HWND, 0x0010, 0, 0), 99)
        self.assertIn(("call_window_proc", 0x1000, self.HWND, 0x0010, 0, 0),
                      api.calls)

        handle.release()
        self.assertEqual(api.procs[self.HWND], 0x1000)
        self.assertEqual(api.styles[(self.HWND, taskbar_expose.GWL_EXSTYLE)],
                         taskbar_expose.WS_EX_TOOLWINDOW | 0x10)

    def test_release_is_idempotent(self):
        api = self._api()
        handle = taskbar_expose.expose(
            self.HWND, on_activate=lambda: None, api=api, platform="win32")
        handle.release()
        api.calls.clear()
        handle.release()
        self.assertEqual(api.calls, [])

    def test_rejects_bad_input(self):
        api = self._api()
        self.assertIsNone(taskbar_expose.expose(
            0, on_activate=lambda: None, api=api, platform="win32"))
        self.assertIsNone(taskbar_expose.expose(
            self.HWND, on_activate=None, api=api, platform="win32"))
        self.assertIsNone(taskbar_expose.expose(
            self.HWND, on_activate=lambda: None, api=api, platform="linux"))
        self.assertIsNone(taskbar_expose.expose(
            "bad", on_activate=lambda: None, api=api, platform="win32"))

    def test_get_long_failure_returns_none(self):
        api = self._api(fail={"get_long"})
        self.assertIsNone(taskbar_expose.expose(
            self.HWND, on_activate=lambda: None, api=api, platform="win32"))

    def test_subclass_failure_returns_none_and_keeps_style(self):
        api = self._api(fail={"set_wndproc"})
        self.assertIsNone(taskbar_expose.expose(
            self.HWND, on_activate=lambda: None, api=api, platform="win32"))
        self.assertEqual(api.styles[(self.HWND, taskbar_expose.GWL_EXSTYLE)],
                         taskbar_expose.WS_EX_TOOLWINDOW | 0x10)

    def test_show_failure_rolls_back_style_and_proc(self):
        api = self._api(fail={"show_window"})
        self.assertIsNone(taskbar_expose.expose(
            self.HWND, on_activate=lambda: None, api=api, platform="win32"))
        self.assertEqual(api.styles[(self.HWND, taskbar_expose.GWL_EXSTYLE)],
                         taskbar_expose.WS_EX_TOOLWINDOW | 0x10)
        self.assertEqual(api.procs[self.HWND], 0x1000)

    def test_activate_callback_error_is_swallowed(self):
        api = self._api()
        handle = taskbar_expose.expose(
            self.HWND, on_activate=lambda: (_ for _ in ()).throw(RuntimeError("x")),
            api=api, platform="win32")
        callback = api.procs[self.HWND]
        self.assertEqual(callback(self.HWND, taskbar_expose.WM_SYSCOMMAND,
                                  taskbar_expose.SC_RESTORE, 0), 0)

    def test_dispatch_decision(self):
        self.assertEqual(taskbar_expose.Exposed.dispatch(
            taskbar_expose.WM_SYSCOMMAND, taskbar_expose.SC_MINIMIZE), "activate")
        self.assertEqual(taskbar_expose.Exposed.dispatch(
            taskbar_expose.WM_SYSCOMMAND, taskbar_expose.SC_RESTORE), "activate")
        self.assertEqual(taskbar_expose.Exposed.dispatch(
            taskbar_expose.WM_SYSCOMMAND, 0xF060), "forward")    # SC_CLOSE 不拦
        self.assertEqual(taskbar_expose.Exposed.dispatch(0x0010, 0), "forward")


class TkExposeSmokeTests(unittest.TestCase):
    """真实 Tk overrideredirect 窗口：暴露后扩展样式含 APPWINDOW，release 后还原。"""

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

    def test_expose_overrideredirect_window_sets_appwindow_and_release_restores(self):
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        x = self.root.winfo_screenwidth() + 200
        win.geometry(f"200x120+{x}+200")
        win.update()
        hwnd = taskbar_expose.frame_hwnd(win)
        self.assertTrue(hwnd)
        handle = taskbar_expose.expose(hwnd, on_activate=lambda: None)
        if handle is None:
            self.skipTest("当前环境无法暴露任务栏窗口")
        api = taskbar_expose._default_api()
        style = api.get_long(hwnd, taskbar_expose.GWL_EXSTYLE)
        self.assertTrue(style & taskbar_expose.WS_EX_APPWINDOW, hex(style))
        self.assertFalse(style & taskbar_expose.WS_EX_TOOLWINDOW, hex(style))
        handle.release()
        style = api.get_long(hwnd, taskbar_expose.GWL_EXSTYLE)
        self.assertFalse(style & taskbar_expose.WS_EX_APPWINDOW, hex(style))

    def test_expose_preserves_topmost_style_across_expose_and_release(self):
        """置顶窗口暴露成任务栏窗口（确认面板）前后 WS_EX_TOPMOST 位保持不变。"""
        ws_ex_topmost = 0x00000008
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        x = self.root.winfo_screenwidth() + 200
        win.geometry(f"200x120+{x}+200")
        win.update()
        hwnd = taskbar_expose.frame_hwnd(win)
        self.assertTrue(hwnd)
        api = taskbar_expose._default_api()
        style = api.get_long(hwnd, taskbar_expose.GWL_EXSTYLE)
        self.assertTrue(style & ws_ex_topmost, hex(style))
        handle = taskbar_expose.expose(hwnd, on_activate=lambda: None)
        if handle is None:
            self.skipTest("当前环境无法暴露任务栏窗口")
        style = api.get_long(hwnd, taskbar_expose.GWL_EXSTYLE)
        self.assertTrue(style & ws_ex_topmost, hex(style))
        handle.release()
        style = api.get_long(hwnd, taskbar_expose.GWL_EXSTYLE)
        self.assertTrue(style & ws_ex_topmost, hex(style))


if __name__ == "__main__":
    unittest.main()