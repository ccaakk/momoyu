# -*- coding: utf-8 -*-
"""试衣间「生成新动作」对话框测试：提交后台任务、校验错误、状态跟踪、关闭不取消。

真实 Tk 窗口（无显示环境自动跳过）；任务中心用内存假实现，不联网、不起线程。
"""

from __future__ import annotations

import gc
import tkinter as tk
import unittest

import fitting_room.fitting_room_action_dialog as dlg_mod
import fitting_room.fitting_room_client as frc
import fitting_room.fitting_room_tasks as tasks


class FakeCenter:
    """内存假任务中心：记录 submit_actions 调用并按需更新任务状态。"""

    def __init__(self):
        self.tasks = {}
        self.listeners = []
        self.submit_calls = []
        self.submit_error = None
        self.opened = 0
        self.seq = 0

    def add_listener(self, callback):
        self.listeners.append(callback)

    def remove_listener(self, callback):
        if callback in self.listeners:
            self.listeners.remove(callback)

    def emit(self):
        for callback in list(self.listeners):
            callback()

    def submit_actions(self, skin_id, display_name, actions, prompt="",
                       *, switch=True):
        self.submit_calls.append({
            "skin_id": skin_id, "display_name": display_name,
            "actions": list(actions), "prompt": prompt, "switch": switch})
        if self.submit_error is not None:
            raise self.submit_error
        self.seq += 1
        now = tasks.now_iso()
        record = tasks.TaskRecord(
            id=f"t{self.seq}", kind="actions", skin_id=skin_id,
            display_name=display_name, actions=tuple(actions), prompt=prompt,
            status="queued", phase="submit", switch=switch,
            created_at=now, updated_at=now)
        self.tasks[record.id] = record
        return record

    def get(self, task_id):
        return self.tasks.get(task_id)

    def open_dialog(self):
        self.opened += 1
        return None


_DEFAULT = object()   # make(center=...) 缺省用 self.center；传 None 表示不提供中心


class ActionDialogTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.parent = tk.Toplevel(self.root)
        self.parent.withdraw()
        self.center = FakeCenter()

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()

    def make(self, center=_DEFAULT):
        center = self.center if center is _DEFAULT else center
        dlg = dlg_mod.FittingRoomActionDialog(self.parent, "pet-a", "甲", center)
        self.addCleanup(self._close, dlg)
        self.root.update()
        return dlg

    @staticmethod
    def _close(dlg):
        try:
            dlg.destroy()
        except Exception:
            pass

    def test_missing_center_and_empty_actions_are_rejected(self):
        dlg = self.make(center=None)
        self.assertEqual(self.center.listeners, [])
        dlg._start()
        self.assertIn("后台任务中心未初始化", dlg.status_lbl.cget("text"))
        dlg2 = self.make()
        dlg2._start()
        self.assertIn("请至少勾选一个动作", dlg2.status_lbl.cget("text"))
        self.assertEqual(self.center.submit_calls, [])
        self.assertEqual(str(dlg2._start_btn.cget("state")), "normal")

    def test_submit_passes_actions_prompt_switch_false(self):
        dlg = self.make()
        self.assertEqual(self.center.listeners, [dlg._on_tasks_changed])
        dlg._action_vars["dance"].set(True)
        dlg._action_vars["sleep"].set(True)
        dlg._prompt_var.set(" 摇尾巴 ")
        dlg._start()
        self.assertEqual(len(self.center.submit_calls), 1)
        call = self.center.submit_calls[0]
        self.assertEqual(call["skin_id"], "pet-a")
        self.assertEqual(call["display_name"], "甲")
        self.assertEqual(call["actions"], ["dance", "sleep"])
        self.assertEqual(call["prompt"], " 摇尾巴 ")
        self.assertIs(call["switch"], False)
        self.assertEqual(dlg._task_id, "t1")
        self.assertEqual(str(dlg._start_btn.cget("state")), "disabled")
        self.assertIn("已加入后台任务", dlg.status_lbl.cget("text"))

    def test_submit_error_is_shown_and_can_retry(self):
        dlg = self.make()
        dlg._action_vars["dance"].set(True)
        self.center.submit_error = frc.FittingRoomError(
            "这个皮肤已有生成任务在进行")
        dlg._start()
        self.assertIn("提交失败：这个皮肤已有生成任务在进行",
                      dlg.status_lbl.cget("text"))
        self.assertIsNone(dlg._task_id)
        self.assertEqual(str(dlg._start_btn.cget("state")), "normal")
        self.center.submit_error = None
        dlg._start()
        self.assertEqual(dlg._task_id, "t1")
        self.assertEqual(len(self.center.submit_calls), 2)

    def test_status_follows_task_record_and_reenables_start(self):
        dlg = self.make()
        dlg._action_vars["dance"].set(True)
        dlg._start()
        task = self.center.get("t1")
        self.assertIn("已加入后台任务", dlg.status_lbl.cget("text"))
        self.assertEqual(str(dlg._start_btn.cget("state")), "disabled")
        task.status = "running"
        task.phase = "poll"
        task.progress_done = 1
        task.progress_total = 4
        task.message = "正在生成新动作（1/4）…"
        self.center.emit()
        text = dlg.status_lbl.cget("text")
        self.assertIn("后台任务进行中", text)
        self.assertIn("正在生成新动作（1/4）…", text)
        self.assertIn("25%", text)
        task.status = "succeeded"
        task.message = "已生成新动作并更新 甲"
        self.center.emit()
        self.assertIn("已完成：已生成新动作并更新 甲",
                      dlg.status_lbl.cget("text"))
        self.assertEqual(str(dlg._start_btn.cget("state")), "normal")

    def test_failed_and_cancelled_status_texts(self):
        dlg = self.make()
        dlg._action_vars["eat"].set(True)
        dlg._start()
        task = self.center.get("t1")
        task.status = "failed"
        task.error = "等待新动作生成超时"
        self.center.emit()
        self.assertIn("生成失败：等待新动作生成超时",
                      dlg.status_lbl.cget("text"))
        task.status = "cancelled"
        self.center.emit()
        self.assertIn("任务已取消", dlg.status_lbl.cget("text"))
        task.status = "interrupted"
        self.center.emit()
        self.assertIn("任务已中断", dlg.status_lbl.cget("text"))
        self.assertEqual(str(dlg._start_btn.cget("state")), "normal")

    def test_close_keeps_task_running_and_tasks_button_opens_window(self):
        dlg = self.make()
        dlg._action_vars["dance"].set(True)
        dlg._start()
        dlg._tasks_btn.invoke()
        self.assertEqual(self.center.opened, 1)
        dlg.destroy()
        self.assertEqual(self.center.listeners, [])
        self.assertEqual(self.center.get("t1").status, "queued")  # 关闭不取消
        self.center.emit()                                       # 已注销，不报错


if __name__ == "__main__":
    unittest.main()