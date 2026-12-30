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
    def __init__(self, state="iconic", exists=True, frame="0x1000"):
        self._state = state
        self.exists = exists
        self.frame = frame
        self.iconify_calls = 0
        self.withdraw_calls = 0
        self.deiconify_calls = 0
        self.bindings = {}
        self._title = taskbar_presence.ANCHOR_TITLE

    def wm_frame(self):
        return self.frame

    def title(self, value=None):
        if value is not None:
            self._title = value
        return self._title

    def state(self):
        return self._state

    def winfo_exists(self):
        return self.exists

    def iconify(self):
        self.iconify_calls += 1
        self._state = "iconic"

    def withdraw(self):
        self.withdraw_calls += 1
        self._state = "withdrawn"

    def deiconify(self):
        self.deiconify_calls += 1
        self._state = "normal"

    def bind(self, sequence, handler):
        self.bindings[sequence] = handler

    def protocol(self, name, handler):
        self.bindings[name] = handler


class FakeOwner:
    """可被暴露的登记窗口桩：wm_frame 给出十六进制句柄，bind 记录 <Destroy> 回调。"""

    def __init__(self, frame="0x1234"):
        self._frame = frame
        self.bindings = {}

    def wm_frame(self):
        return self._frame

    def bind(self, sequence, handler, add=None):
        self.bindings[sequence] = handler


class FakeExposed:
    """taskbar_expose.Exposed 的替身：记录 hwnd / 回调 / release 次数。"""

    def __init__(self, hwnd, on_activate):
        self.hwnd = hwnd
        self.on_activate = on_activate
        self.release_calls = 0

    def release(self):
        self.release_calls += 1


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

    def test_claim_routes_activation_and_restores_default_after_release(self):
        app, presence = self._presence("normal")
        owner = object()
        calls = []
        presence.claim(owner, title="WorkTimer - Claude Code 权限确认",
                       activate=lambda: calls.append("activate"),
                       close=lambda: calls.append("close"))
        self.assertEqual(presence.anchor.title(),
                         "WorkTimer - Claude Code 权限确认")
        presence._on_activate()
        app.root.idle_callback()
        self.assertEqual(calls, ["activate"])
        self.assertEqual(presence.anchor.iconify_calls, 1)
        self.assertNotIn("lift", app.root.calls)
        self.assertTrue(presence.release(owner))
        self.assertEqual(presence.anchor.title(), taskbar_presence.ANCHOR_TITLE)
        presence.anchor._state = "normal"
        app.root.calls.clear()
        presence._on_activate()
        app.root.idle_callback()
        self.assertEqual(app.root.calls.count("lift"), 1)
        self.assertEqual(app.root.calls.count("focus_force"), 1)

    def test_claim_close_defers_once_without_quitting(self):
        app, presence = self._presence("iconic")
        owner = object()
        calls = []
        presence.claim(owner, close=lambda: calls.append("close"))
        presence._on_close()
        presence._on_close()
        self.assertFalse(presence._closing)
        self.assertEqual(app.quit_calls, 0)
        self.assertEqual(app.root.calls.count("after_idle"), 1)
        app.root.idle_callback()
        self.assertEqual(calls, ["close"])
        self.assertEqual(app.quit_calls, 0)

    def test_stale_close_after_release_is_noop(self):
        app, presence = self._presence("iconic")
        owner = object()
        calls = []
        presence.claim(owner, close=lambda: calls.append("close"))
        presence._on_close()
        callback = app.root.idle_callback
        presence.release(owner)
        callback()
        self.assertEqual(calls, [])
        self.assertEqual(app.quit_calls, 0)

    def test_claim_callback_errors_do_not_quit(self):
        app, presence = self._presence("iconic")
        owner = object()

        def boom():
            raise RuntimeError("boom")

        presence.claim(owner, close=boom)
        presence._on_close()
        app.root.idle_callback()
        self.assertEqual(app.quit_calls, 0)
        self.assertFalse(presence._closing)

        presence.release(owner)
        presence._ready = True
        presence.anchor._state = "normal"
        presence.claim(owner, activate=boom)
        presence._on_activate()
        app.root.idle_callback()
        self.assertEqual(app.quit_calls, 0)
        self.assertEqual(app.root.calls.count("lift"), 1)


class ExposeClaimTests(unittest.TestCase):
    """登记窗口暴露成任务栏窗口：占位窗让位 / 延后恢复 / 兜底回收。"""

    def _presence(self, anchor_state="iconic"):
        app = FakeApp()
        presence = taskbar_presence.TaskbarPresence(app, platform="win32")
        presence.anchor = FakeAnchor(state=anchor_state)
        presence._ready = True
        return app, presence

    def _expose(self, handles):
        def fake(hwnd, on_activate=None):
            handle = FakeExposed(hwnd, on_activate)
            handles.append(handle)
            return handle
        return mock.patch.object(taskbar_presence.taskbar_expose, "expose",
                                 side_effect=fake)

    def test_claim_exposes_owner_withdraws_anchor_and_release_defers_restore(self):
        app, presence = self._presence("iconic")
        owner, handles = FakeOwner(), []
        with self._expose(handles):
            presence.claim(owner, title="WorkTimer - Claude Code 权限确认",
                           activate=lambda: None)
            self.assertEqual(handles[0].hwnd, 0x1234)
            self.assertIs(presence._handoff.handle, handles[0])
            self.assertIs(presence._handoff.owner, owner)
            self.assertEqual(presence.anchor.withdraw_calls, 1)
            self.assertEqual(presence.anchor.state(), "withdrawn")
            self.assertIn("<Destroy>", owner.bindings)
            presence.claim(owner, title="WorkTimer - Claude Code 权限确认")
        self.assertEqual(len(handles), 1)          # 重复登记同一 owner 不重复暴露
        self.assertTrue(presence.release(owner))
        self.assertEqual(handles[0].release_calls, 1)
        self.assertEqual(presence.anchor.deiconify_calls, 0)   # 恢复已延后
        self.assertEqual(presence.anchor.title(), taskbar_presence.ANCHOR_TITLE)
        app.root.idle_callback()
        self.assertEqual(presence.anchor.deiconify_calls, 1)
        self.assertEqual(presence.anchor.state(), "iconic")
        self.assertFalse(presence._ready)
        before = app.root.calls.count("after_idle")
        presence.anchor._state = "normal"
        presence._on_activate()                    # 预热期间的 Map / FocusIn 不算点击
        self.assertEqual(app.root.calls.count("after_idle"), before)
        app.root.timer_callback()
        self.assertTrue(presence._ready)

    def test_claim_after_release_cancels_pending_restore(self):
        app, presence = self._presence("iconic")
        first, second, handles = FakeOwner("0x1111"), FakeOwner("0x2222"), []
        with self._expose(handles):
            presence.claim(first)
            presence.release(first)
            presence.claim(second)
        self.assertEqual(len(handles), 2)
        self.assertEqual(handles[0].release_calls, 1)
        self.assertEqual(presence.anchor.deiconify_calls, 0)
        self.assertEqual(presence.anchor.state(), "withdrawn")
        self.assertIn("after_cancel", app.root.calls)
        app.root.idle_callback()                   # 旧 idle 回调即便跑到也不恢复
        self.assertEqual(presence.anchor.deiconify_calls, 0)

    def test_expose_failure_keeps_anchor_with_title(self):
        app, presence = self._presence("normal")
        owner = FakeOwner()
        with mock.patch.object(taskbar_presence.taskbar_expose, "expose",
                               return_value=None):
            presence.claim(owner, title="WorkTimer - Claude Code 权限确认")
        self.assertFalse(presence._handoff.active)
        self.assertIsNone(presence._handoff.owner)
        self.assertEqual(presence.anchor.withdraw_calls, 0)
        self.assertEqual(presence.anchor.title(), "WorkTimer - Claude Code 权限确认")
        with mock.patch.object(taskbar_presence.taskbar_expose, "expose",
                               side_effect=OSError("boom")):
            self.assertTrue(presence.release(owner))
            presence.claim(owner, title="WorkTimer - Claude Code 权限确认")
        self.assertFalse(presence._handoff.active)

    def test_exposed_activation_coalesces_and_skips_anchor_iconify(self):
        app, presence = self._presence("iconic")
        owner, handles, calls = FakeOwner(), [], []
        with self._expose(handles):
            presence.claim(owner, activate=lambda: calls.append("activate"))
        handle = handles[0]
        app.root.calls.clear()
        handle.on_activate()
        handle.on_activate()
        self.assertEqual(app.root.calls.count("after_idle"), 1)
        app.root.idle_callback()
        self.assertEqual(calls, ["activate"])
        self.assertEqual(presence.anchor.iconify_calls, 0)
        self.assertNotIn("lift", app.root.calls)

    def test_exposed_owner_destroy_restores_anchor_without_release(self):
        app, presence = self._presence("iconic")
        owner, handles = FakeOwner(), []
        with self._expose(handles):
            presence.claim(owner, title="WorkTimer - Claude Code 权限确认")
        destroy = owner.bindings["<Destroy>"]
        destroy(SimpleNamespace(widget=object()))  # 子控件销毁事件不算
        self.assertEqual(handles[0].release_calls, 0)
        self.assertIs(presence._handoff.owner, owner)
        destroy(SimpleNamespace(widget=owner))
        self.assertEqual(handles[0].release_calls, 1)
        self.assertIsNone(presence._handoff.owner)
        self.assertIsNone(presence._claim_owner)
        self.assertEqual(presence.anchor.title(), taskbar_presence.ANCHOR_TITLE)
        self.assertFalse(presence.release(owner))
        app.root.idle_callback()
        self.assertEqual(presence.anchor.deiconify_calls, 1)

    def test_presence_destroy_releases_exposed_handle(self):
        app, presence = self._presence("iconic")
        owner, handles = FakeOwner(), []
        with self._expose(handles):
            presence.claim(owner)
        presence._on_destroy(SimpleNamespace(widget=presence.anchor))
        self.assertTrue(presence._closed)
        self.assertEqual(handles[0].release_calls, 1)
        self.assertIsNone(presence._handoff.handle)

    def test_claim_fallback_after_exposed_restores_withdrawn_anchor(self):
        app, presence = self._presence("iconic")
        first, second, handles = FakeOwner("0x1111"), FakeOwner("0x2222"), []
        with self._expose(handles):
            presence.claim(first)
            presence.release(first)
        with mock.patch.object(taskbar_presence.taskbar_expose, "expose",
                               return_value=None):
            presence.claim(second, title="WorkTimer - Claude Code 提问")
        self.assertEqual(presence.anchor.deiconify_calls, 1)
        self.assertEqual(presence.anchor.state(), "iconic")
        self.assertFalse(presence._ready)
        self.assertEqual(presence.anchor.title(), "WorkTimer - Claude Code 提问")
        app.root.timer_callback()
        self.assertTrue(presence._ready)


class TaskbarNotificationsTests(unittest.TestCase):
    """任务栏进度条 / 闪烁 / 标题后缀 / 点击钩子。"""

    class FakeBar:
        def __init__(self):
            self.calls = []

        def show(self, hwnd, fraction):
            self.calls.append(("show", hwnd, fraction))
            return True

        def clear(self, hwnd):
            self.calls.append(("clear", hwnd))
            return True

    def _presence(self):
        app = FakeApp()
        presence = taskbar_presence.TaskbarPresence(app, platform="win32")
        presence.anchor = FakeAnchor(state="normal", frame="0x1000")
        presence._ready = True
        bar = self.FakeBar()
        presence._progress_api = bar
        return app, presence, bar

    def _expose(self, handles):
        def fake(hwnd, on_activate=None):
            handle = FakeExposed(hwnd, on_activate)
            handles.append(handle)
            return handle
        return mock.patch.object(taskbar_presence.taskbar_expose, "expose",
                                 side_effect=fake)

    def test_button_hwnd_is_anchor_and_progress_applies(self):
        app, presence, bar = self._presence()
        self.assertEqual(presence.button_hwnd(), 0x1000)
        presence.clear_progress()            # 从未显示过：不调用
        self.assertEqual(bar.calls, [])
        presence.show_progress(0.5)
        self.assertEqual(bar.calls, [("show", 0x1000, 0.5)])
        presence.show_progress(None)
        presence.clear_progress()
        self.assertEqual(bar.calls[-2:], [("show", 0x1000, None),
                                         ("clear", 0x1000)])

    def test_progress_follows_taskbar_button_owner_and_returns(self):
        app, presence, bar = self._presence()
        owner, handles = FakeOwner("0x2222"), []
        presence.show_progress(0.25)
        with self._expose(handles):
            presence.claim(owner, title="WorkTimer - Claude Code 权限确认")
            self.assertEqual(presence.button_hwnd(), 0x2222)
            self.assertEqual(bar.calls[-1], ("show", 0x2222, 0.25))
        self.assertTrue(presence.release(owner))
        self.assertEqual(presence.button_hwnd(), 0x1000)
        self.assertEqual(bar.calls[-1], ("show", 0x1000, 0.25))
        bar.calls.clear()
        app.root.idle_callback()             # 占位窗恢复后重新应用
        self.assertIn(("show", 0x1000, 0.25), bar.calls)

    def test_status_suffix_hidden_while_claim_active(self):
        app, presence, _bar = self._presence()
        owner, handles = FakeOwner("0x2222"), []
        presence.set_status_suffix(" - 试衣间任务完成")
        self.assertEqual(presence.anchor.title(),
                         taskbar_presence.ANCHOR_TITLE + " - 试衣间任务完成")
        presence.set_status_suffix("")
        self.assertEqual(presence.anchor.title(), taskbar_presence.ANCHOR_TITLE)
        presence.set_status_suffix(" - 试衣间任务进行中 1")
        with self._expose(handles):
            presence.claim(owner, title="WorkTimer - Claude Code 权限确认")
            self.assertEqual(presence.anchor.title(),
                             "WorkTimer - Claude Code 权限确认")
        presence.release(owner)
        self.assertEqual(presence.anchor.title(),
                         taskbar_presence.ANCHOR_TITLE + " - 试衣间任务进行中 1")

    def test_click_hook_can_take_over_taskbar_click(self):
        app, presence, _bar = self._presence()
        app.hidden = True
        calls = []
        presence.set_click_hook(lambda: calls.append("hook") or True)
        presence._on_activate()
        app.root.idle_callback()
        self.assertEqual(calls, ["hook"])
        self.assertTrue(app.hidden)                     # 没有唤出悬浮窗
        self.assertNotIn("lift", app.root.calls)
        self.assertEqual(presence.anchor.state(), "iconic")
        presence.anchor._state = "normal"
        presence.set_click_hook(lambda: calls.append("hook2") or False)
        presence._on_activate()
        with mock.patch.object(taskbar_presence, "_alpha_normal",
                               return_value=0.94):
            app.root.idle_callback()
        self.assertEqual(calls, ["hook", "hook2"])
        self.assertFalse(app.hidden)                    # 钩子未处理 → 正常唤出
        self.assertIn("lift", app.root.calls)

    def test_click_hook_error_falls_back_to_reveal(self):
        app, presence, _bar = self._presence()
        app.hidden = True

        def boom():
            raise RuntimeError("boom")

        presence.set_click_hook(boom)
        presence._on_activate()
        with mock.patch.object(taskbar_presence, "_alpha_normal",
                               return_value=0.94):
            app.root.idle_callback()
        self.assertFalse(app.hidden)

    def test_flash_targets_current_button_window(self):
        app, presence, _bar = self._presence()
        owner, handles = FakeOwner("0x2222"), []
        with mock.patch.object(taskbar_presence.taskbar_progress, "flash",
                               return_value=True) as fake_flash:
            self.assertTrue(presence.flash(4))
            fake_flash.assert_called_with(0x1000, count=4, platform="win32")
            with self._expose(handles):
                presence.claim(owner)
                self.assertTrue(presence.flash())
            fake_flash.assert_called_with(0x2222, count=3, platform="win32")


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