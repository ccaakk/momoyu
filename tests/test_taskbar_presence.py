# -*- coding: utf-8 -*-
"""taskbar_presence 测试：唤出逻辑、激活合并、关闭幂等、AUMID 与安装守卫。

真实 Tk 冒烟用例在无显示环境自动跳过；不验证 Windows 是否真的画出任务栏按钮。
"""

from __future__ import annotations

import gc
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

import core.taskbar_presence as taskbar_presence


class FakeRoot:
    def __init__(self, exists=True):
        self.exists = exists
        self.attrs = []
        self.calls = []
        self.idle_callback = None
        self.timer_callback = None
        self.lift_error = None

    def winfo_exists(self):
        return self.exists

    def attributes(self, *args):
        self.attrs.append(args)

    def lift(self):
        if self.lift_error is not None:
            raise self.lift_error
        self.calls.append("lift")

    def focus_force(self):
        self.calls.append("focus_force")

    def after_idle(self, fn):
        self.calls.append("after_idle")
        self.idle_callback = fn
        return "idle-id"

    def after(self, _ms, fn):
        self.timer_callback = fn
        return "timer-id"

    def after_cancel(self, _aid):
        self.calls.append("after_cancel")

    def winfo_screenwidth(self):
        return 1920


class FakeApp:
    def __init__(self):
        self.root = FakeRoot()
        self.hidden = False
        self.dock_edge = ""
        self.dock_expanded = True
        self.modal = False
        self.calls = []
        self.quit_calls = 0

    def _modal_active(self):
        return self.modal

    def _expand_dock(self):
        self.calls.append("expand_dock")
        self.dock_expanded = True

    def _quit(self):
        self.quit_calls += 1


class FakeAnchor:
    def __init__(self, state="iconic", exists=True):
        self._state = state
        self.exists = exists
        self.iconify_calls = 0
        self.bindings = {}

    def state(self):
        return self._state

    def winfo_exists(self):
        return self.exists

    def iconify(self):
        self.iconify_calls += 1
        self._state = "iconic"

    def bind(self, sequence, handler):
        self.bindings[sequence] = handler

    def protocol(self, name, handler):
        self.bindings[name] = handler


class RevealFloatingTests(unittest.TestCase):
    def test_hidden_card_restores_alpha_and_focus(self):
        app = FakeApp()
        app.hidden = True
        with mock.patch.object(taskbar_presence, "_alpha_normal", return_value=0.94):
            self.assertTrue(taskbar_presence.reveal_floating(app))
        self.assertFalse(app.hidden)
        self.assertEqual(app.root.attrs, [("-alpha", 0.94)])
        self.assertEqual(app.root.calls, ["lift", "focus_force"])

    def test_dock_collapsed_expands_before_unhide(self):
        app = FakeApp()
        app.hidden = True
        app.dock_edge = "left"
        app.dock_expanded = False
        with mock.patch.object(taskbar_presence, "_alpha_normal", return_value=0.94):
            self.assertTrue(taskbar_presence.reveal_floating(app))
        self.assertEqual(app.calls, ["expand_dock"])
        self.assertTrue(app.dock_expanded)
        self.assertFalse(app.hidden)
        self.assertEqual(app.root.attrs, [("-alpha", 0.94)])
        self.assertEqual(app.root.calls, ["lift", "focus_force"])

    def test_visible_card_only_lifts_and_focuses(self):
        app = FakeApp()
        self.assertTrue(taskbar_presence.reveal_floating(app))
        self.assertEqual(app.calls, [])
        self.assertEqual(app.root.attrs, [])
        self.assertEqual(app.root.calls, ["lift", "focus_force"])

    def test_visible_dock_collapsed_expands(self):
        app = FakeApp()
        app.dock_edge = "right"
        app.dock_expanded = False
        self.assertTrue(taskbar_presence.reveal_floating(app))
        self.assertEqual(app.calls, ["expand_dock"])
        self.assertEqual(app.root.calls, ["lift", "focus_force"])

    def test_modal_grab_blocks_reveal(self):
        app = FakeApp()
        app.modal = True
        app.hidden = True
        self.assertFalse(taskbar_presence.reveal_floating(app))
        self.assertTrue(app.hidden)
        self.assertEqual(app.root.calls, [])
        self.assertEqual(app.root.attrs, [])

    def test_destroyed_root_returns_false(self):
        app = FakeApp()
        app.root.exists = False
        self.assertFalse(taskbar_presence.reveal_floating(app))
        self.assertEqual(app.root.calls, [])

    def test_lift_failure_still_restores_alpha(self):
        app = FakeApp()
        app.hidden = True
        app.root.lift_error = tk.TclError("gone")
        with mock.patch.object(taskbar_presence, "_alpha_normal", return_value=0.94):
            self.assertTrue(taskbar_presence.reveal_floating(app))
        self.assertFalse(app.hidden)
        self.assertEqual(app.root.attrs, [("-alpha", 0.94)])


class PresenceHandlerTests(unittest.TestCase):
    def _presence(self, anchor_state="normal"):
        app = FakeApp()
        presence = taskbar_presence.TaskbarPresence(app, platform="win32")
        presence.anchor = FakeAnchor(state=anchor_state)
        presence._ready = True
        return app, presence

    def test_activate_coalesces_into_single_idle_reveal(self):
        app, presence = self._presence("normal")
        app.hidden = True
        presence._on_activate()
        presence._on_activate()
        self.assertEqual(app.root.calls.count("after_idle"), 1)
        with mock.patch.object(taskbar_presence, "_alpha_normal", return_value=0.94):
            app.root.idle_callback()
        self.assertFalse(app.hidden)
        self.assertEqual(presence.anchor.iconify_calls, 1)
        self.assertEqual(presence.anchor.state(), "iconic")

    def test_activation_ignored_before_ready_or_while_iconic(self):
        app, presence = self._presence("normal")
        presence._ready = False
        presence._on_activate()
        self.assertNotIn("after_idle", app.root.calls)
        presence._ready = True
        presence.anchor._state = "iconic"
        presence._on_activate()
        self.assertNotIn("after_idle", app.root.calls)

    def test_mark_ready_minimizes_anchor(self):
        app, presence = self._presence("normal")
        presence._ready = False
        presence._mark_ready()
        self.assertTrue(presence._ready)
        self.assertEqual(presence.anchor.iconify_calls, 1)

    def test_close_handler_is_idempotent(self):
        app, presence = self._presence("iconic")
        presence._on_close()
        presence._on_close()
        self.assertEqual(app.quit_calls, 1)
        self.assertTrue(presence._closing)

    def test_destroy_ignores_child_widget_event(self):
        app, presence = self._presence("iconic")
        presence._on_destroy(SimpleNamespace(widget=object()))
        self.assertFalse(presence._closed)
        presence._on_destroy(SimpleNamespace(widget=presence.anchor))
        self.assertTrue(presence._closed)
        presence._on_close()
        self.assertEqual(app.quit_calls, 0)

    def test_close_after_destroy_is_noop(self):
        app, presence = self._presence("iconic")
        presence._closed = True
        presence._on_close()
        self.assertEqual(app.quit_calls, 0)

    def test_run_reveal_after_close_does_nothing(self):
        app, presence = self._presence("normal")
        presence._closing = True
        presence._run_reveal()
        self.assertEqual(app.root.calls, [])
        self.assertEqual(presence.anchor.iconify_calls, 0)


class ConfigureProcessTests(unittest.TestCase):
    def _api(self, result=0, error=None):
        calls = []

        def fn(app_id):
            calls.append(app_id)
            if error is not None:
                raise error
            return result

        return SimpleNamespace(SetCurrentProcessExplicitAppUserModelID=fn), calls

    def test_windows_success(self):
        api, calls = self._api(0)
        self.assertTrue(taskbar_presence.configure_process("Momoyu.Test", api=api))
        self.assertEqual(calls, ["Momoyu.Test"])

    def test_windows_failure_returns_false(self):
        api, _ = self._api(-1)
        self.assertFalse(taskbar_presence.configure_process("Momoyu.Test", api=api))
        api, _ = self._api(error=RuntimeError("boom"))
        self.assertFalse(taskbar_presence.configure_process("Momoyu.Test", api=api))

    def test_non_windows_and_bad_app_id_skip_api(self):
        api, calls = self._api(0)
        self.assertFalse(taskbar_presence.configure_process(
            "Momoyu.Test", platform="linux", api=api))
        self.assertFalse(taskbar_presence.configure_process("", api=api))
        self.assertFalse(taskbar_presence.configure_process("   ", api=api))
        self.assertFalse(taskbar_presence.configure_process(123, api=api))
        self.assertEqual(calls, [])


class InstallGuardTests(unittest.TestCase):
    def test_non_windows_install_is_noop(self):
        app = FakeApp()
        self.assertIsNone(taskbar_presence.install(app, platform="linux"))
        self.assertFalse(hasattr(app, "_taskbar_presence"))

    def test_install_is_idempotent(self):
        app = FakeApp()
        first = taskbar_presence.TaskbarPresence(app, platform="win32")
        app._taskbar_presence = first
        self.assertIs(taskbar_presence.install(app, platform="win32"), first)


class TkTaskbarSmokeTests(unittest.TestCase):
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

    def test_presence_creates_hidden_anchor_and_destroys_cleanly(self):
        app = SimpleNamespace(root=self.root, hidden=False, dock_edge="",
                              dock_expanded=True, _quit=lambda: None)
        presence = taskbar_presence.TaskbarPresence(app, platform="win32")
        self.assertTrue(presence.start())
        anchor = presence.anchor
        self.assertIsInstance(anchor, tk.Toplevel)
        self.assertEqual(anchor.title(), taskbar_presence.ANCHOR_TITLE)
        self.assertEqual(float(anchor.attributes("-alpha")), 0.0)
        self.assertTrue(anchor.winfo_geometry().startswith("1x1+"),
                        anchor.winfo_geometry())
        self.assertEqual(anchor.state(), "iconic")
        self.assertTrue(anchor.protocol("WM_DELETE_WINDOW"))
        anchor.destroy()
        self.assertTrue(presence._closed)

    def test_install_creates_once_and_sets_app_attribute(self):
        app = SimpleNamespace(root=self.root, hidden=False, dock_edge="",
                              dock_expanded=True, _quit=lambda: None,
                              _modal_active=lambda: False)
        first = taskbar_presence.install(app)
        self.assertIsInstance(first, taskbar_presence.TaskbarPresence)
        self.assertIs(taskbar_presence.install(app), first)
        try:
            first.anchor.destroy()
        except Exception:
            pass


if __name__ == "__main__":
    unittest.main()