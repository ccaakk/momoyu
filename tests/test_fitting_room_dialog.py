# -*- coding: utf-8 -*-
"""试衣间桌宠窗口测试：打开自动加载、分页追加、缩略图流式出现、生成中静默轮询。

真实 Tk 窗口（无显示环境自动跳过）；网络层 mock 掉 list_skins_page / download_preview。
"""

from __future__ import annotations

import gc
import time
import tkinter as tk
import unittest
from unittest import mock

import fitting_room.fitting_room_action_dialog as action_dialog
import fitting_room.fitting_room_client as frc
import fitting_room.fitting_room_dialog as dialog
import fitting_room.fitting_room_preview as frp
import fitting_room.fitting_room_skin_page as skin_page
import fitting_room.fitting_room_skin_view as skin_view
import fitting_room.fitting_room_tasks as tasks


def _skin(index: int, status: str = "succeeded"):
    skin_id = f"pet-a-{index}"
    return frc._parse_skin({
        "id": skin_id, "displayName": f"皮肤 {index}", "status": status,
        "previewUrl": f"/api/pet/skins/{skin_id}/preview",
    })


class _App:
    def __init__(self, root):
        self.root = root
        self.cfg = {"pet_skin": "", "fitting_room": {}}


class FittingRoomDialogTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.app = _App(self.root)
        self.cfg = {"base_url": "https://x.test", "token": "tok"}
        self.all_skins = [_skin(i) for i in range(25)]
        self.calls: list[tuple[int, int]] = []
        self._running_ids: set[str] = set()
        patcher = mock.patch.object(frc, "list_installed", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(skin_page, "list_skins_page",
                                    side_effect=self._fake_page)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()

    def _fake_page(self, cfg, limit=skin_page.SKIN_PAGE_SIZE, offset=0):
        self.calls.append((limit, offset))
        page_skins = self.all_skins[offset:offset + limit]
        for skin in page_skins:
            status = "running" if skin.id in self._running_ids else "succeeded"
            object.__setattr__(skin, "status", status)
        return skin_page.SkinPage(
            skins=list(page_skins), total=len(self.all_skins),
            has_more=offset + len(page_skins) < len(self.all_skins),
            offset=offset)

    def _make(self, ctx=None):
        patcher = mock.patch.object(
            frp, "download_preview", side_effect=ctx or (
                lambda cfg, skin: b"png"))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(
            skin_view, "preview_photo",
            side_effect=lambda data, master: tk.PhotoImage(
                width=1, height=1, master=master))
        patcher.start()
        self.addCleanup(patcher.stop)
        dlg = dialog.FittingRoomDialog(self.app, cfg=self.cfg)
        self.addCleanup(self._close, dlg)
        return dlg

    @staticmethod
    def _close(dlg):
        try:
            dlg.destroy()
        except Exception:
            pass

    def _pump(self, cond, timeout=3.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.root.update()
            if cond():
                return True
            time.sleep(0.02)
        return bool(cond())

    def test_open_auto_loads_first_page_and_load_more_appends(self):
        dlg = self._make()
        self.assertTrue(self._pump(lambda: len(dlg._state.skins) == 10))
        self.assertEqual(self.calls[0], (10, 0))
        self.assertTrue(dlg._state.has_more)
        self.assertEqual(dlg._state.total, 25)
        self.assertIn("已加载 10 个", dlg.status_lbl.cget("text"))
        self.root.update()
        self.assertTrue(dlg.more_btn.winfo_ismapped())
        self.assertIn("剩余 15", dlg.more_btn.cget("text"))
        dlg.load_more()
        self.assertTrue(self._pump(lambda: len(dlg._state.skins) == 20))
        self.assertEqual(self.calls[-1], (10, 10))
        dlg.load_more()
        self.assertTrue(self._pump(lambda: len(dlg._state.skins) == 25))
        self.assertFalse(dlg._state.has_more)
        self.root.update()
        self.assertFalse(dlg.more_btn.winfo_ismapped())
        self.assertEqual(dlg.status_lbl.cget("text"), "共 25 个皮肤")

    def test_previews_stream_in_parallel_without_blocking_slow_one(self):
        def download(cfg, skin):
            if skin.id == "pet-a-0":
                time.sleep(0.5)
            return b"png"

        dlg = self._make(ctx=download)
        self.assertTrue(self._pump(
            lambda: len(dlg._preview_photos) >= 1, timeout=0.4))
        self.assertNotIn("pet-a-0", dlg._preview_photos)  # 慢图未拖住其它张
        self.assertTrue(self._pump(
            lambda: len(dlg._preview_photos) == 10, timeout=3.0))
        lbl = dlg._thumb_labels["pet-a-0"]
        self.assertTrue(lbl.cget("image"))
        self.assertEqual(lbl.cget("text"), "")

    def test_refresh_keeps_existing_previews_and_loaded_page_count(self):
        dlg = self._make()
        self.assertTrue(self._pump(lambda: len(dlg._state.skins) == 10))
        self.assertTrue(self._pump(lambda: len(dlg._preview_photos) == 10))
        dlg.load_more()
        self.assertTrue(self._pump(lambda: len(dlg._state.skins) == 20))
        self.assertTrue(self._pump(lambda: len(dlg._preview_photos) == 20))
        dlg.refresh()
        self.assertTrue(self._pump(lambda: len(dlg._state.skins) == 20))
        self.assertEqual(self.calls[-1], (20, 0))  # 刷新不收回已展开页数
        self.assertTrue(self._pump(lambda: len(dlg._preview_photos) == 20))
        self.assertEqual(len(dlg._preview_photos), 20)

    def test_silent_poll_runs_only_while_running_and_stops_after_done(self):
        self._running_ids.add("pet-a-3")
        dlg = self._make()
        self.assertTrue(self._pump(lambda: len(dlg._state.skins) == 10))
        self.assertTrue(dlg._state.needs_poll())
        self.assertIsNotNone(dlg._poll_refresh_id)
        if dlg._poll_refresh_id:
            try:
                dlg.after_cancel(dlg._poll_refresh_id)
            except tk.TclError:
                pass
            dlg._poll_refresh_id = None
        self._running_ids.clear()
        dlg._poll_refresh(dlg._gen)
        self.assertTrue(self._pump(
            lambda: not dlg._state.needs_poll()))
        self.assertIsNone(dlg._poll_refresh_id)
        self.assertTrue(all(s.status == "succeeded"
                            for s in dlg._state.skins))


class _FakeCenter:
    """内存假任务中心：记录提交、按需更新任务状态并通知监听者。"""

    def __init__(self):
        self.task_list = []
        self.listeners = []
        self.submitted = []
        self.submit_error = None
        self.opened = 0
        self.seq = 0

    def snapshot(self):
        return list(self.task_list)

    def add_listener(self, callback):
        self.listeners.append(callback)

    def remove_listener(self, callback):
        if callback in self.listeners:
            self.listeners.remove(callback)

    def emit(self):
        for callback in list(self.listeners):
            callback()

    def submit_install(self, skin, *, switch=True):
        self.submitted.append((skin, switch))
        if self.submit_error is not None:
            raise self.submit_error
        self.seq += 1
        now = tasks.now_iso()
        record = tasks.TaskRecord(
            id=f"i{self.seq}", kind="install", skin_id=skin.id,
            display_name=skin.display_name, status="queued",
            phase="download", switch=switch, created_at=now, updated_at=now)
        self.task_list.append(record)
        return record

    def open_dialog(self):
        self.opened += 1
        return None


class TaskCenterFlowTests(unittest.TestCase):
    """试衣间窗口与后台任务中心联动：提交安装、行状态、完成刷新、任务按钮。"""

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.app = _App(self.root)
        self.center = _FakeCenter()
        self.app._fitting_tasks = self.center
        self.cfg = {"base_url": "https://x.test", "token": "tok"}
        self.all_skins = [_skin(i) for i in range(5)]
        patcher = mock.patch.object(frc, "list_installed", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(
            skin_page, "list_skins_page",
            side_effect=lambda cfg, limit=skin_page.SKIN_PAGE_SIZE, offset=0:
            skin_page.SkinPage(skins=list(self.all_skins[offset:offset + limit]),
                               total=len(self.all_skins),
                               has_more=offset + limit < len(self.all_skins),
                               offset=offset))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(frp, "download_preview",
                                    side_effect=lambda cfg, skin: b"png")
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(
            skin_view, "preview_photo",
            side_effect=lambda data, master: tk.PhotoImage(
                width=1, height=1, master=master))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()

    def _make(self):
        dlg = dialog.FittingRoomDialog(self.app, cfg=self.cfg)
        self.addCleanup(self._close, dlg)
        return dlg

    @staticmethod
    def _close(dlg):
        try:
            dlg.destroy()
        except Exception:
            pass

    def _pump(self, cond, timeout=3.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.root.update()
            if cond():
                return True
            time.sleep(0.02)
        return bool(cond())

    def _loaded_dialog(self):
        dlg = self._make()
        self.assertTrue(self._pump(lambda: len(dlg._state.skins) == 5))
        return dlg

    def test_install_submits_and_row_tracks_task_lifecycle(self):
        dlg = self._loaded_dialog()
        skin = dlg._state.skins[0]
        btn = dlg._row_buttons[skin.id]
        btn.invoke()
        self.assertEqual(self.center.submitted, [(skin, True)])
        self.assertIn("已加入后台任务：下载并换装 皮肤 0",
                      dlg.status_lbl.cget("text"))
        btn = dlg._row_buttons[skin.id]
        self.assertEqual(btn.cget("text"), "排队中…")
        self.assertEqual(str(btn.cget("state")), "disabled")
        task = self.center.task_list[0]
        task.status = "running"
        task.phase = "download"
        task.progress_done = 5
        task.progress_total = 10
        self.center.emit()
        self.root.update()
        btn = dlg._row_buttons[skin.id]
        self.assertEqual(btn.cget("text"), "正在下载 50%")
        self.assertEqual(str(btn.cget("state")), "disabled")
        task.status = "succeeded"
        task.phase = ""
        task.message = "已下载并安装 皮肤 0"
        task.result_dir = "fitting-x"
        task.result_display = "皮肤 0"
        self.center.emit()
        self.root.update()
        btn = dlg._row_buttons[skin.id]
        self.assertEqual(btn.cget("text"), "下载并换装")
        self.assertEqual(str(btn.cget("state")), "normal")
        self.assertEqual(dlg.status_lbl.cget("text"), "已下载并安装 皮肤 0")

    def test_failed_install_and_submit_error_show_status(self):
        dlg = self._loaded_dialog()
        skin = dlg._state.skins[1]
        dlg._install(skin)
        task = self.center.task_list[0]
        task.status = "failed"
        task.error = "网络错误"
        self.center.emit()
        self.root.update()
        self.assertEqual(dlg.status_lbl.cget("text"), "下载失败：网络错误")
        self.assertEqual(str(dlg._row_buttons[skin.id].cget("state")), "normal")
        self.center.submit_error = frc.FittingRoomError("刷新列表失败")
        dlg._install(skin)
        self.assertEqual(dlg.status_lbl.cget("text"), "下载失败：刷新列表失败")
        self.assertEqual(len(self.center.submitted), 2)

    def test_tasks_button_and_action_dialog_use_center(self):
        dlg = self._loaded_dialog()
        dlg._open_tasks()
        self.assertEqual(self.center.opened, 1)
        dlg._open_action_dialog("pet-a-0", "皮肤 0")
        act = dlg._action_dialog
        self.assertIsInstance(act, action_dialog.FittingRoomActionDialog)
        self.assertIs(act._center, self.center)
        self.addCleanup(self._close, act)
        dlg._open_action_dialog("pet-a-0", "皮肤 0")
        self.assertIs(dlg._action_dialog, act)      # 已打开时唤起同一个窗口

    def test_missing_center_reports_error(self):
        del self.app._fitting_tasks
        dlg = self._loaded_dialog()
        dlg._open_tasks()
        self.assertIn("后台任务中心未初始化", dlg.status_lbl.cget("text"))
        dlg._install(dlg._state.skins[0])
        self.assertIn("后台任务中心未初始化", dlg.status_lbl.cget("text"))
        dlg._open_action_dialog("pet-a-0", "皮肤 0")
        self.assertFalse(hasattr(dlg, "_action_dialog"))
        self.assertEqual(str(dlg._row_buttons["pet-a-0"].cget("state")), "normal")

    def test_destroy_unregisters_center_listener(self):
        center = self.center
        dlg = self._make()
        self.assertIn(dlg._on_tasks_changed, center.listeners)
        dlg.destroy()
        self.assertEqual(center.listeners, [])
        center.emit()                       # 已注销，不报错


if __name__ == "__main__":
    unittest.main()