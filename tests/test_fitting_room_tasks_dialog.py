# -*- coding: utf-8 -*-
"""试衣间任务窗口测试：行渲染、进度条、按钮操作、监听刷新与单例打开/销毁。

真实 Tk 窗口（无显示环境自动跳过）；center 用内存假实现记录调用，
最后一个用例用真实 TaskCenter + 假 runner 验证 open_dialog 单例与窗口注销。
"""

from __future__ import annotations

import gc
import os
import tempfile
import tkinter as tk
import unittest
from unittest import mock

import fitting_room.fitting_room_client as frc
import fitting_room.fitting_room_task_center as task_center
import fitting_room.fitting_room_tasks as tasks
import fitting_room.fitting_room_tasks_dialog as dlg_mod
import test_fitting_room_task_center as tcc


class FakeCenter:
    def __init__(self):
        self.task_list = []
        self.listeners = []
        self.month_count = 0
        self.cancel_result = True
        self.retry_result = True
        self.dismiss_result = True
        self.cleared = 0
        self.submit_error = None
        self.submitted = 0
        self.calls = []

    def snapshot(self):
        return list(self.task_list)

    def month_action_count(self):
        return self.month_count

    def add_listener(self, callback):
        self.listeners.append(callback)

    def remove_listener(self, callback):
        if callback in self.listeners:
            self.listeners.remove(callback)

    def emit(self):
        for callback in list(self.listeners):
            callback()

    def cancel(self, task_id):
        self.calls.append(("cancel", task_id))
        return self.cancel_result

    def retry(self, task_id):
        self.calls.append(("retry", task_id))
        return object() if self.retry_result else None

    def dismiss(self, task_id):
        self.calls.append(("dismiss", task_id))
        return self.dismiss_result

    def clear_finished(self):
        self.calls.append(("clear_finished",))
        return self.cleared

    def submit_update_check(self):
        self.calls.append(("submit_update_check",))
        if self.submit_error is not None:
            raise self.submit_error
        self.submitted += 1


class FakeApp:
    def __init__(self, root):
        self.root = root
        self.cfg = {"pet_skin": "", "fitting_room": {}}
        self.pet = None


def _walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from _walk(child)


def _labels(dlg):
    return [str(w.cget("text")) for w in _walk(dlg) if isinstance(w, tk.Label)]


def _buttons(dlg):
    out = {}
    for w in _walk(dlg):
        if isinstance(w, tk.Button):
            out.setdefault(str(w.cget("text")), []).append(w)
    return out


class _DialogCase(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.app = FakeApp(self.root)
        self.center = FakeCenter()

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()

    def make_dialog(self):
        dlg = dlg_mod.FittingRoomTasksDialog(self.app, self.center)
        self.addCleanup(self._close, dlg)
        self.root.update()
        return dlg

    @staticmethod
    def _close(dlg):
        try:
            dlg.destroy()
        except Exception:
            pass


class RenderTests(_DialogCase):
    def test_empty_state_and_quota(self):
        self.center.month_count = 0
        dlg = self.make_dialog()
        labels = _labels(dlg)
        self.assertTrue(any("还没有试衣间任务" in t for t in labels))
        self.assertTrue(any(
            t == "本月已提交动作任务 0 个（本机记录，实际额度以试衣间为准）"
            for t in labels))
        self.assertIn("关闭本窗口任务会继续在后台进行", "\n".join(labels))
        self.assertEqual(self.center.listeners, [dlg._on_center_event])
        dlg.destroy()
        self.assertEqual(self.center.listeners, [])

    def test_rows_render_each_status_and_buttons(self):
        now = tasks.now_iso()
        self.center.task_list = [
            tasks.TaskRecord(id="r1", kind="actions", skin_id="pet-a",
                             display_name="甲", status="running", phase="poll",
                             progress_done=1, progress_total=2,
                             message="正在生成新动作（1/2）…",
                             created_at=now, updated_at=now),
            tasks.TaskRecord(id="s1", kind="install", skin_id="pet-b",
                             display_name="乙", status="succeeded",
                             message="已下载并安装 乙", result_dir="fitting-b",
                             result_display="乙", created_at=now,
                             updated_at=now),
            tasks.TaskRecord(id="f1", kind="actions", skin_id="pet-c",
                             display_name="丙", status="failed",
                             error="网络错误", error_stage="download",
                             created_at=now, updated_at=now),
            tasks.TaskRecord(id="i1", kind="actions", skin_id="pet-d",
                             display_name="丁", status="interrupted",
                             error="上次运行未完成，可点「重试」继续。",
                             created_at=now, updated_at=now),
        ]
        self.center.month_count = 3
        dlg = self.make_dialog()
        labels = _labels(dlg)
        joined = "\n".join(labels)
        self.assertIn("本月已提交动作任务 3 个", joined)
        self.assertIn("生成动作 · 甲", labels)
        self.assertIn("进行中 · 等待生成 · 50%", labels)
        self.assertIn("正在生成新动作（1/2）…", labels)
        self.assertIn("下载并换装 · 乙", labels)
        self.assertIn("已完成", labels)
        self.assertIn("已下载并安装 乙", labels)
        self.assertIn("失败", labels)
        self.assertIn("原因：网络错误", labels)
        self.assertIn("已中断", labels)
        self.assertIn("原因：上次运行未完成，可点「重试」继续。", labels)
        buttons = _buttons(dlg)
        self.assertEqual(len(buttons.get("取消", [])), 1)
        self.assertEqual(len(buttons.get("重试", [])), 2)
        self.assertEqual(len(buttons.get("移除", [])), 3)
        self.assertGreaterEqual(len(buttons.get("检查更新", [])), 1)
        self.assertGreaterEqual(len(buttons.get("清除已完成", [])), 1)
        self.assertGreaterEqual(len(buttons.get("关闭", [])), 1)
        # 进行中任务排在已结束任务之前
        self.assertLess(labels.index("生成动作 · 甲"), labels.index("下载并换装 · 乙"))

    def test_update_check_lists_updates(self):
        self.center.task_list = [tasks.TaskRecord(
            id="u1", kind="update_check", status="succeeded", phase="",
            message="发现 2 个皮肤有更新：甲、乙",
            updates=("甲", "乙"), created_at=tasks.now_iso(),
            updated_at=tasks.now_iso())]
        dlg = self.make_dialog()
        labels = _labels(dlg)
        self.assertIn("有更新：甲、乙", labels)
        self.assertIn("发现 2 个皮肤有更新：甲、乙", labels)
        self.assertEqual(_buttons(dlg).get("重试"), None)

    def test_progress_bar_drawn_for_measurable_running(self):
        now = tasks.now_iso()
        self.center.task_list = [
            tasks.TaskRecord(id="r1", kind="install", skin_id="pet-a",
                             display_name="甲", status="running",
                             phase="download", progress_done=5,
                             progress_total=10, created_at=now,
                             updated_at=now),
            tasks.TaskRecord(id="r2", kind="actions", skin_id="pet-b",
                             display_name="乙", status="running",
                             phase="poll", progress_done=1,
                             progress_total=0, created_at=now,
                             updated_at=now),
        ]
        dlg = self.make_dialog()
        bar_canvases = [w for w in _walk(dlg)
                        if isinstance(w, tk.Canvas) and w is not dlg.canvas]
        self.assertEqual(len(bar_canvases), 1)     # 只有可计量的任务画进度条
        canvas = bar_canvases[0]
        items = canvas.find_all()
        self.assertEqual(len(items), 1)
        coords = canvas.coords(items[0])
        self.assertAlmostEqual(coords[2] - coords[0],
                               dlg_mod.BAR_W * 0.5, delta=1.5)


class ActionTests(_DialogCase):
    def _with_tasks(self):
        now = tasks.now_iso()
        self.center.task_list = [
            tasks.TaskRecord(id="r1", kind="actions", skin_id="pet-a",
                             display_name="甲", status="running",
                             phase="poll", created_at=now, updated_at=now),
            tasks.TaskRecord(id="f1", kind="actions", skin_id="pet-b",
                             display_name="乙", status="failed",
                             error="网络错误", created_at=now,
                             updated_at=now),
        ]
        return self.make_dialog()

    def test_cancel_retry_dismiss_and_feedback(self):
        dlg = self._with_tasks()
        buttons = _buttons(dlg)
        buttons["取消"][0].invoke()
        self.assertIn(("cancel", "r1"), self.center.calls)
        self.assertIn("取消", dlg.status_lbl.cget("text"))
        # 重试失败/已取消 → 状态行提示无法重试
        self.center.retry_result = False
        _buttons(dlg)["重试"][0].invoke()
        self.assertIn(("retry", "f1"), self.center.calls)
        self.assertIn("无法重试", dlg.status_lbl.cget("text"))
        self.center.retry_result = True
        _buttons(dlg)["重试"][0].invoke()
        self.assertIn("已重新排队", dlg.status_lbl.cget("text"))
        # 移除：成功 / 进行中不能移除
        _buttons(dlg)["移除"][0].invoke()
        self.assertIn(("dismiss", "f1"), self.center.calls)
        self.center.dismiss_result = False
        _buttons(dlg)["移除"][-1].invoke()
        self.assertIn("不能移除", dlg.status_lbl.cget("text"))
        self.center.cancel_result = False
        _buttons(dlg)["取消"][0].invoke()
        self.assertIn("无需取消", dlg.status_lbl.cget("text"))

    def test_clear_finished_and_check_update(self):
        dlg = self._with_tasks()
        self.center.cleared = 2
        _buttons(dlg)["清除已完成"][0].invoke()
        self.assertIn(("clear_finished",), self.center.calls)
        self.assertIn("已清除 2 个", dlg.status_lbl.cget("text"))
        self.center.cleared = 0
        _buttons(dlg)["清除已完成"][0].invoke()
        self.assertIn("没有可清除", dlg.status_lbl.cget("text"))
        _buttons(dlg)["检查更新"][0].invoke()
        self.assertEqual(self.center.submitted, 1)
        self.assertIn("已开始检查", dlg.status_lbl.cget("text"))
        self.center.submit_error = frc.FittingRoomError("请先填写令牌")
        _buttons(dlg)["检查更新"][0].invoke()
        self.assertIn("请先填写令牌", dlg.status_lbl.cget("text"))


class RefreshTests(_DialogCase):
    def test_center_event_refreshes_coalesced_and_destroy_unregisters(self):
        dlg = self.make_dialog()
        self.assertIn("还没有试衣间任务", "\n".join(_labels(dlg)))
        now = tasks.now_iso()
        self.center.task_list.append(tasks.TaskRecord(
            id="n1", kind="install", skin_id="pet-x", display_name="新皮肤",
            status="queued", phase="download", created_at=now, updated_at=now))
        self.center.month_count = 1
        self.center.emit()
        self.center.emit()                 # 合并到一次 after_idle
        self.root.update()
        labels = _labels(dlg)
        self.assertIn("下载并换装 · 新皮肤", labels)
        self.assertIn("本月已提交动作任务 1 个", "\n".join(labels))
        dlg.destroy()
        self.assertEqual(self.center.listeners, [])
        self.center.emit()                 # 已注销：不报错
        self.assertTrue(dlg._closed)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {frc.ENV_BASE_URL: "",
                                               frc.ENV_TOKEN: ""})
        patcher.start()
        self.addCleanup(patcher.stop)
        app = tcc.FakeApp(self.root)
        app.cfg["fitting_room"] = {"auto_update_check": False}

        def factory(store, getter):
            return tcc.FakeRunner(store, getter)

        self.center = task_center.TaskCenter(app, tmp.name,
                                             runner_factory=factory)
        self.addCleanup(self.center.shutdown)
        self.center.attach()
        self.root.update()

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()

    def test_open_dialog_singleton_and_reopen_after_destroy(self):
        first = self.center.open_dialog()
        self.assertIsInstance(first, dlg_mod.FittingRoomTasksDialog)
        self.root.update()
        self.assertIs(self.center.open_dialog(), first)     # 单例唤起
        first.destroy()
        self.root.update()
        second = self.center.open_dialog()
        self.assertIsInstance(second, dlg_mod.FittingRoomTasksDialog)
        self.assertIsNot(second, first)
        self.root.update()

    def test_add_task_then_dialog_refreshes_and_marks_seen(self):
        self.center._sync()                # 先做一次空同步，后续变化才触发事件
        now = tasks.now_iso()
        task = tasks.TaskRecord(id="t1", kind="update_check",
                                status="succeeded", message="发现 1 个皮肤有更新：甲",
                                updates=("甲",), seen=False, created_at=now,
                                updated_at=now)
        self.center.store.add(task)
        self.center._sync()
        presence = self.center.app._taskbar_presence
        self.assertEqual(presence.suffixes[-1], " - 试衣间任务完成")
        dlg = self.center.open_dialog()
        self.root.update()
        self.assertIn("检查更新", _labels(dlg))
        self.assertTrue(any("甲" in t for t in _labels(dlg)))
        # 窗口可见时同步把任务标为已查看 → 后缀清空
        self.center._sync()
        self.assertTrue(task.seen)
        self.assertEqual(presence.suffixes[-1], "")


if __name__ == "__main__":
    unittest.main()