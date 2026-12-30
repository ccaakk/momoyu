# -*- coding: utf-8 -*-
"""试衣间后台任务中心测试：菜单/续跑、任务栏进度与闪烁、点击钩子、完成动作、自动更新检查。

真实 Tk root（无显示环境自动跳过）+ 假任务栏 presence / 假应用对象；任务执行器用假 runner
（只做存储与记录），不联网、不起线程。
"""

from __future__ import annotations

import gc
import os
import tempfile
import tkinter as tk
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import fitting_room.fitting_room_client as frc
import fitting_room.fitting_room_task_center as task_center
import fitting_room.fitting_room_tasks as tasks


class FakePresence:
    """记录 center 对任务栏的调用（真实 TaskbarPresence 已在 test_taskbar_presence 覆盖）。"""

    def __init__(self):
        self.progress = []        # show_progress 参数（fraction 或 None）
        self.cleared = 0
        self.suffixes = []
        self.hooks = []
        self.flashes = 0
        self.hook = None

    def show_progress(self, fraction=None):
        self.progress.append(fraction)

    def clear_progress(self):
        self.cleared += 1

    def set_status_suffix(self, text):
        self.suffixes.append(text)

    def set_click_hook(self, callback):
        self.hook = callback
        self.hooks.append(callback)

    def flash(self, count=3):
        self.flashes += 1
        return True


class FakePet:
    def __init__(self):
        self.said = []

    def _say(self, text, **kwargs):
        self.said.append(text)


class FakeApp:
    def __init__(self, root):
        self.root = root
        self.cfg = {"pet_skin": "", "fitting_room": {}}
        self.menu = tk.Menu(root, tearoff=0)
        for label in ("记一笔", "桌宠库", "试衣间桌宠", "设置"):
            self.menu.add_command(label=label)
        self.pet = FakePet()
        self.applied = []          # [(dir_name, on_done)]
        self._taskbar_presence = FakePresence()

    def apply_skin(self, name, on_done=None):
        self.applied.append((name, on_done))


class FakeRunner:
    """只记录调用并改内存 store 的假执行器；不建线程、不联网。"""

    def __init__(self, store, cfg_getter):
        self.store = store
        self.cfg_getter = cfg_getter
        self.resume_calls = 0
        self.shutdown_calls = 0
        self.mark_seen_calls = 0
        self.update_submits = 0
        self.cancelled = []
        self.retried = []
        self.dismissed = []
        self.cleared_result = 0
        self.submit_error = None

    def resume_interrupted(self):
        self.resume_calls += 1
        return 0

    def shutdown(self):
        self.shutdown_calls += 1

    def mark_seen(self, task_id=None):
        self.mark_seen_calls += 1
        changed = False
        for task in self.store.snapshot():
            if task.status not in tasks.NOTIFY_STATUSES or task.seen:
                continue
            if task_id is not None and task.id != task_id:
                continue
            task.seen = True
            changed = True
        return changed

    def submit_update_check(self):
        if self.submit_error is not None:
            raise self.submit_error
        self.update_submits += 1
        now = tasks.now_iso()
        record = tasks.TaskRecord(id=f"chk-{self.update_submits}",
                                  kind="update_check", status="queued",
                                  phase="check", created_at=now,
                                  updated_at=now)
        self.store.add(record)
        return record

    def cancel(self, task_id):
        task = self.store.get(task_id)
        if task is None or task.status not in tasks.ACTIVE_STATUSES:
            return False
        self.cancelled.append(task_id)
        task.status = "cancelled"
        return True

    def retry(self, task_id):
        task = self.store.get(task_id)
        if task is None or task.status not in tasks.RETRYABLE_STATUSES:
            return None
        self.retried.append(task_id)
        task.status = "queued"
        return task

    def dismiss(self, task_id):
        task = self.store.get(task_id)
        if task is None or task.status in tasks.ACTIVE_STATUSES:
            return False
        self.dismissed.append(task_id)
        return self.store.remove(task_id)

    def clear_finished(self):
        return self.cleared_result


class _CenterCase(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {frc.ENV_BASE_URL: "",
                                               frc.ENV_TOKEN: ""})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = FakeApp(self.root)
        self.runner = None

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()

    def make_center(self, *, attach=True, cfg=None):
        if cfg is not None:
            self.app.cfg["fitting_room"] = cfg

        def factory(store, getter):
            self.runner = FakeRunner(store, getter)
            return self.runner

        center = task_center.TaskCenter(self.app, self.tmp.name,
                                        runner_factory=factory)
        self.addCleanup(center.shutdown)
        if attach:
            center.attach()
        return center

    def add_task(self, center, **kwargs):
        now = tasks.now_iso()
        base = dict(id="t1", kind="actions", skin_id="pet-abc",
                    display_name="甲", actions=("dance",), status="running",
                    phase="poll", progress_done=5, progress_total=10,
                    created_at=now, updated_at=now)
        base.update(kwargs)
        record = tasks.TaskRecord(**base)
        center.store.add(record)
        return record


class AttachAndMenuTests(_CenterCase):
    def test_install_inserts_menu_resumes_and_pumps(self):
        app = self.app
        with mock.patch.object(task_center.TaskCenter, "open_dialog") as op:
            center = task_center.install(app, self.tmp.name)
            self.addCleanup(center.shutdown)
            self.assertIs(app._fitting_tasks, center)
            self.assertIs(task_center.install(app, self.tmp.name), center)
            labels = [app.menu.entrycget(i, "label")
                      for i in range(app.menu.index("end") + 1)]
            self.assertEqual(labels[3], task_center.MENU_LABEL)
            self.assertEqual(labels[2], "试衣间桌宠")
            self.assertEqual(labels[4], "设置")
            self.assertIsNotNone(center._pump_id)
            app.menu.invoke(task_center.MENU_INDEX)
            op.assert_called_once_with()

    def test_attach_resumes_and_binds_root_destroy(self):
        center = self.make_center()
        self.assertEqual(self.runner.resume_calls, 1)
        self.assertFalse(center._closed)
        # 子控件销毁事件不触发 shutdown
        center._on_root_destroy(SimpleNamespace(widget=self.app.menu))
        self.assertFalse(center._closed)
        center._on_root_destroy(SimpleNamespace(widget=self.root))
        self.assertTrue(center._closed)
        self.assertEqual(self.runner.shutdown_calls, 1)

    def test_listeners_notified_only_on_change_and_isolated(self):
        center = self.make_center(cfg={"auto_update_check": False})
        calls = []

        def bad():
            calls.append("bad")
            raise RuntimeError("listener bug")

        center.add_listener(bad)
        center.add_listener(lambda: calls.append("ok"))
        task = self.add_task(center, status="queued", phase="submit",
                             progress_done=0, progress_total=0)
        center._sync()
        self.assertEqual(calls.count("ok"), 1)
        self.assertEqual(calls.count("bad"), 1)
        center._sync()                      # 无变化不重复通知
        self.assertEqual(calls.count("ok"), 1)
        task.message = "进度变了"
        center._sync()
        self.assertEqual(calls.count("ok"), 2)
        center.remove_listener(bad)


class TaskbarSyncTests(_CenterCase):
    def test_progress_suffix_flash_hook_and_seen(self):
        center = self.make_center(cfg={"auto_update_check": False})
        presence = self.app._taskbar_presence
        task = self.add_task(center, progress_done=5, progress_total=10,
                             created_at=tasks.now_iso())
        center._sync()
        self.assertEqual(presence.progress[-1], 0.5)
        self.assertEqual(presence.suffixes[-1], " - 试衣间任务进行中 1")
        self.assertIsNone(presence.hook)
        self.assertEqual(presence.flashes, 0)
        # 无总进度 → 不确定态
        task.progress_total = 0
        center._sync()
        self.assertIsNone(presence.progress[-1])
        # 完成（未查看）→ 清除进度、后缀改完成、闪烁、安装点击钩子
        before = presence.cleared
        task.status = "succeeded"
        task.phase = ""
        task.message = "全部完成"
        task.seen = False
        center._sync()
        self.assertEqual(presence.cleared, before + 1)
        self.assertEqual(presence.suffixes[-1], " - 试衣间任务完成")
        self.assertEqual(presence.flashes, 1)
        self.assertEqual(presence.hook, center._on_taskbar_click)
        opened = []
        center.open_dialog = lambda: opened.append(1)
        self.assertTrue(presence.hook())
        self.assertEqual(opened, [1])
        # 任务窗口可见 → mark_seen 后后缀清空、钩子取消
        center._dialog = SimpleNamespace(winfo_exists=lambda: True,
                                         state=lambda: "normal")
        center._sync()
        self.assertTrue(task.seen)
        self.assertEqual(self.runner.mark_seen_calls, 1)
        self.assertEqual(presence.suffixes[-1], "")
        self.assertIsNone(presence.hook)

    def test_stored_unseen_task_on_startup_does_not_flash(self):
        store = tasks.TaskStore(self.tmp.name)
        now = tasks.now_iso()
        store.add(tasks.TaskRecord(id="old", kind="install",
                                   skin_id="pet-a", display_name="甲",
                                   status="succeeded", seen=False,
                                   result_dir="fitting-a", created_at=now,
                                   updated_at=now))
        store.save()
        center = self.make_center(cfg={"auto_update_check": False})
        presence = self.app._taskbar_presence
        self.assertEqual(presence.flashes, 0)
        self.assertEqual(self.app.applied, [])
        self.assertEqual(presence.suffixes[-1], " - 试衣间任务完成")
        self.assertEqual(presence.hook, center._on_taskbar_click)

    def test_new_task_between_syncs_finished_is_notified(self):
        center = self.make_center(cfg={"auto_update_check": False})
        presence = self.app._taskbar_presence
        center._sync()
        self.add_task(center, id="fresh", status="succeeded", phase="",
                      progress_total=0, kind="update_check", seen=False)
        center._sync()
        self.assertEqual(presence.flashes, 1)
        self.assertEqual(presence.suffixes[-1], " - 试衣间任务完成")


class CompletionActionTests(_CenterCase):
    def test_actions_switch_true_calls_apply_skin_and_say(self):
        center = self.make_center(cfg={"auto_update_check": False})
        task = self.add_task(center, id="a1", switch=True,
                             created_at=tasks.now_iso())
        center._sync()
        task.status = "succeeded"
        task.result_dir = "fitting-abc"
        task.result_display = "甲"
        task.message = "已生成新动作并更新 甲"
        task.seen = False
        center._sync()
        self.assertEqual([item[0] for item in self.app.applied],
                         ["fitting-abc"])
        self.assertTrue(callable(self.app.applied[0][1]))
        self.assertTrue(any("甲" in text for text in self.app.pet.said))
        center._sync()                      # 不重复 apply / 气泡
        self.assertEqual(len(self.app.applied), 1)

    def test_switch_false_applies_only_when_current_skin(self):
        center = self.make_center(cfg={"auto_update_check": False})
        self.app.cfg["pet_skin"] = "fitting-b"
        other = self.add_task(center, id="o1", switch=False)
        current = self.add_task(center, id="c1", switch=False)
        center._sync()
        other.status = "succeeded"
        other.result_dir = "fitting-a"
        current.status = "succeeded"
        current.result_dir = "fitting-b"
        current.result_display = "乙"
        center._sync()
        self.assertEqual([item[0] for item in self.app.applied],
                         ["fitting-b"])

    def test_failed_task_says_once_and_unseen_update_check_says(self):
        center = self.make_center(cfg={"auto_update_check": False})
        failed = self.add_task(center, id="f1", kind="install")
        check = self.add_task(center, id="u1", kind="update_check",
                              skin_id="", switch=False)
        center._sync()
        failed.status = "failed"
        failed.error = "下载失败"
        failed.seen = False
        check.status = "succeeded"
        check.updates = ("甲", "乙")
        check.seen = False
        center._sync()
        said = self.app.pet.said
        self.assertTrue(any("失败" in text for text in said))
        self.assertTrue(any("2 个皮肤有更新" in text for text in said))
        self.assertEqual(self.app.applied, [])
        failed.seen = True
        self.assertEqual(center._completion_say(failed), "")

    def test_missing_apply_skin_callback(self):
        center = self.make_center(cfg={"auto_update_check": False})
        self.app.apply_skin = None
        task = self.add_task(center, id="a2", switch=True)
        center._sync()
        task.status = "succeeded"
        task.result_dir = "fitting-a"
        center._sync()                      # 不抛异常
        self.assertEqual(self.app.applied, [])

    def test_apply_skin_done_callback_updates_message_on_error(self):
        center = self.make_center(cfg={"auto_update_check": False})
        task = self.add_task(center, id="a3", switch=True)
        center._sync()
        task.status = "succeeded"
        task.result_dir = "fitting-a"
        center._sync()
        done = self.app.applied[0][1]
        done(True, "")
        done(False, "皮肤文件损坏")
        self.assertIn("皮肤文件损坏", task.message)


class AutoUpdateCheckTests(_CenterCase):
    def _cfg(self, **overrides):
        cfg = {"base_url": "https://fit.test", "token": "tok",
               "auto_update_check": True, "auto_update_check_hours": 6}
        cfg.update(overrides)
        return cfg

    def test_disabled_by_default(self):
        center = self.make_center(attach=False,
                                  cfg={"base_url": "https://fit.test",
                                       "token": "tok"})
        self.assertFalse(center._check_auto_update_now())
        self.assertEqual(self.runner.update_submits, 0)

    def test_enabled_submits_once_and_dedupes(self):
        center = self.make_center(attach=False, cfg=self._cfg())
        self.assertTrue(center._check_auto_update_now())
        self.assertEqual(self.runner.update_submits, 1)
        self.assertFalse(center._check_auto_update_now())   # 活动任务去重
        self.assertEqual(self.runner.update_submits, 1)

    def test_requires_valid_url_and_token(self):
        center = self.make_center(attach=False, cfg=self._cfg(token=""))
        self.assertFalse(center._check_auto_update_now())
        center.app.cfg["fitting_room"] = self._cfg(
            base_url="http://example.com")
        self.assertFalse(center._check_auto_update_now())
        self.assertEqual(self.runner.update_submits, 0)

    def test_interval_and_due(self):
        center = self.make_center(attach=False, cfg=self._cfg())
        self.assertTrue(center._update_due(6))              # 无记录视为到期
        recent = (datetime.now() - timedelta(hours=1)).isoformat(
            timespec="seconds")
        center.store.last_update_check = recent
        self.assertFalse(center._update_due(6))
        self.assertFalse(center._check_auto_update_now())
        old = (datetime.now() - timedelta(hours=7)).isoformat(
            timespec="seconds")
        center.store.last_update_check = old
        self.assertTrue(center._check_auto_update_now())
        self.assertEqual(self.runner.update_submits, 1)
        center.store.last_update_check = "bad"
        self.assertTrue(center._update_due("bad"))          # 非法回默认 6，仍到期

    def test_submit_error_is_swallowed(self):
        center = self.make_center(attach=False, cfg=self._cfg())
        self.runner.submit_error = frc.FittingRoomError("网络错误")
        self.assertFalse(center._check_auto_update_now())


class ShutdownTests(_CenterCase):
    def test_shutdown_closes_dialog_and_cancels_pump(self):
        center = self.make_center(cfg={"auto_update_check": False})
        self.assertIsNotNone(center._pump_id)
        dialog = SimpleNamespace(winfo_exists=lambda: True,
                                 destroyed=[], state=lambda: "normal")

        def destroy():
            dialog.destroyed.append(1)

        dialog.destroy = destroy
        center._dialog = dialog
        center.shutdown()
        self.assertTrue(center._closed)
        self.assertEqual(dialog.destroyed, [1])
        self.assertEqual(self.runner.shutdown_calls, 1)
        center.shutdown()                     # 幂等
        self.assertEqual(self.runner.shutdown_calls, 1)


if __name__ == "__main__":
    unittest.main()