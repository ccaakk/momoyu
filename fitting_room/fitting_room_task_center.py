# -*- coding: utf-8 -*-
"""fitting_room_task_center.py —— 试衣间后台任务中心（Tk 适配 / 编排）。

职责：
    install(app, data_dir)：创建任务中心并挂到 app._fitting_tasks；读取
        <data_dir>/fitting_room_tasks.json、续跑未完成任务、把「试衣间任务…」插入右键菜单、
        绑定 root 退出清理
    TaskCenter：试衣间窗口 / 生成动作对话框 / 任务窗口的统一任务接口；用 root.after 定时泵
        对比任务快照：
        * 派发监听者（任务窗口、试衣间窗口刷新行状态）
        * 任务栏：汇总进度条、运行中/完成的标题后缀、新结束任务闪烁、未查看时点击打开任务窗口
        * 完成动作：actions / install 成功按 switch 或当前皮肤调用 app.apply_skin；桌宠气泡提示
        * 任务窗口可见时把已结束任务标为已查看
        * 可选后台更新检查（opt-in，只读 GET；间隔 1..168 小时，默认 6，存 last_update_check）
不执行任务（fitting_room_task_runner），不实现窗口（fitting_room_tasks_dialog）。
"""

from __future__ import annotations

import time
import tkinter as tk
from datetime import datetime

import fitting_room.fitting_room_client as fitting_room_client  # 配置归一化与环境变量覆盖（纯标准库）
import fitting_room.fitting_room_task_runner as task_runner  # 后台任务执行器（无 Tk）
import fitting_room.fitting_room_tasks as tasks  # 任务模型 / 存储 / 纯函数

PUMP_MS = 200                 # 任务快照泵间隔（毫秒）
AUTO_CHECK_TICK_S = 60.0      # 后台更新检查的到期判定间隔（秒）
MENU_INDEX = 3                # 「试衣间任务…」插入右键菜单的位置（试衣间桌宠之后）
MENU_LABEL = "试衣间任务…"


class TaskCenter:
    """任务中心：持有 TaskStore + TaskRunner，在 Tk 线程驱动界面与任务栏联动。"""

    def __init__(self, app, data_dir, *, runner_factory=None):
        self.app = app
        self.root = app.root
        self.store = tasks.TaskStore(data_dir)
        self.store.load()
        if runner_factory is not None:
            self.runner = runner_factory(self.store, self._raw_cfg)
        else:
            self.runner = task_runner.TaskRunner(self.store, self._raw_cfg)
        self._listeners: list = []
        self._prev_status: dict = {}      # task id -> 上次同步时的状态
        self._last_sig = None             # 上次通知监听者时的任务快照签名
        self._progress_key = None         # 上次应用到任务栏的进度 (state, done, total)
        self._suffix = ""
        self._hook_installed = False
        self._applied: set = set()        # 已处理过完成动作（apply_skin / 气泡）的任务
        self._dialog = None
        self._pump_id = None
        self._closed = False
        self._auto_tick_at = 0.0

    # ---- 配置 / 任务接口 ----
    def _raw_cfg(self):
        """当前试衣间配置原始值（app.cfg["fitting_room"]）。"""
        cfg = getattr(self.app, "cfg", None)
        if isinstance(cfg, dict):
            return cfg.get("fitting_room")
        return None

    def effective_cfg(self):
        """归一化 + 环境变量覆盖后的试衣间配置。"""
        return fitting_room_client.effective_config(self._raw_cfg())

    def submit_actions(self, skin_id, display_name, actions, prompt="",
                       *, switch: bool = True):
        """提交动作生成任务（校验 / 去重失败抛 FittingRoomError）。"""
        return self.runner.submit_actions(skin_id, display_name, actions, prompt,
                                          switch=switch)

    def submit_install(self, skin, *, switch: bool = True):
        """提交下载并换装任务（同皮肤活动任务去重）。"""
        return self.runner.submit_install(skin, switch=switch)

    def submit_update_check(self):
        """提交检查更新任务（已有活动检查任务时返回它）。"""
        return self.runner.submit_update_check()

    def cancel(self, task_id) -> bool:
        return self.runner.cancel(task_id)

    def retry(self, task_id):
        return self.runner.retry(task_id)

    def dismiss(self, task_id) -> bool:
        return self.runner.dismiss(task_id)

    def clear_finished(self) -> int:
        return self.runner.clear_finished()

    def snapshot(self) -> list:
        return self.store.snapshot()

    def get(self, task_id):
        return self.store.get(task_id)

    def month_action_count(self) -> int:
        """本机记录的本月动作生成任务数（实际额度以试衣间为准）。"""
        return tasks.month_action_count(self.snapshot())

    # ---- 监听者 ----
    def add_listener(self, callback) -> None:
        """注册任务变化监听（回调无参数，在 Tk 线程调用）。"""
        if callable(callback) and callback not in self._listeners:
            self._listeners.append(callback)

    def remove_listener(self, callback) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _notify_listeners(self) -> None:
        for callback in list(self._listeners):
            try:
                callback()
            except Exception:  # noqa: BLE001 - 监听者异常不影响任务中心
                pass

    @staticmethod
    def _signature(task_list) -> tuple:
        """任务快照签名：任一展示字段变化才通知监听者刷新。"""
        return tuple(
            (t.id, t.status, t.phase, t.progress_done, t.progress_total,
             t.message, t.error, t.seen, t.updates)
            for t in task_list)

    # ---- 启动 / 停止 ----
    def attach(self) -> None:
        """插菜单、绑退出清理、续跑未完成任务并开始定时泵。"""
        self._install_menu_item()
        self._bind_root_close()
        try:
            self.runner.resume_interrupted()
        except Exception:  # noqa: BLE001 - 续跑失败不影响应用启动
            pass
        self._sync()
        self._schedule_pump()

    def _install_menu_item(self) -> None:
        menu = getattr(self.app, "menu", None)
        if menu is None:
            return
        try:
            menu.insert_command(MENU_INDEX, label=MENU_LABEL,
                                command=self.open_dialog)
        except tk.TclError:
            try:
                menu.add_command(label=MENU_LABEL, command=self.open_dialog)
            except tk.TclError:
                pass

    def _bind_root_close(self) -> None:
        try:
            self.root.bind("<Destroy>", self._on_root_destroy, add="+")
        except tk.TclError:
            pass

    def _on_root_destroy(self, event) -> None:
        """主窗销毁（退出应用）时收尾；子控件销毁事件忽略。"""
        if getattr(event, "widget", None) is not self.root:
            return
        self.shutdown()

    def _schedule_pump(self) -> None:
        if self._closed:
            return
        try:
            self._pump_id = self.root.after(PUMP_MS, self._pump)
        except tk.TclError:
            self._pump_id = None

    def _pump(self) -> None:
        self._pump_id = None
        if self._closed:
            return
        try:
            self._sync()
        except Exception:  # noqa: BLE001 - 单次同步失败不终止定时泵
            pass
        self._schedule_pump()

    def shutdown(self) -> None:
        """退出：停泵、停后台任务（未完成状态留待下次启动续跑）、关任务窗口。"""
        if self._closed:
            return
        self._closed = True
        if self._pump_id is not None:
            try:
                self.root.after_cancel(self._pump_id)
            except Exception:
                pass
            self._pump_id = None
        dialog, self._dialog = self._dialog, None
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.destroy()
            except Exception:
                pass
        try:
            self.runner.shutdown()
        except Exception:  # noqa: BLE001 - 退出阶段尽量不抛
            pass

    # ---- 定时同步 ----
    def _sync(self) -> None:
        """对比任务快照：标已查看、更新任务栏、触发完成动作、通知监听者、到期自动检查更新。"""
        if self._dialog_visible():
            try:
                self.runner.mark_seen()
            except Exception:  # noqa: BLE001
                pass
        task_list = self.snapshot()
        finished_now = self._collect_finished(task_list)
        notify = any(tasks.needs_notify(t) for t in finished_now)
        self._sync_taskbar(task_list, notify=notify)
        self._run_completion_actions(finished_now)
        self._prev_status = {t.id: t.status for t in task_list}
        sig = self._signature(task_list)
        if sig != self._last_sig:
            self._last_sig = sig
            self._notify_listeners()
        self._maybe_auto_update_check()

    def _collect_finished(self, task_list) -> list:
        """本次同步里从活动态（或新出现）进入结束态、且还没处理过的任务。"""
        finished = []
        for task in task_list:
            if task.id in self._applied:
                continue
            prev = self._prev_status.get(task.id)
            if task.status in tasks.ACTIVE_STATUSES:
                continue
            if prev is None and self._last_sig is None:
                continue        # 首次同步：已有历史任务不补动画/不补换皮
            if prev is None or prev in tasks.ACTIVE_STATUSES:
                finished.append(task)
        return finished

    # ---- 任务栏 ----
    def _presence(self):
        presence = getattr(self.app, "_taskbar_presence", None)
        return presence if presence is not None else None

    def _sync_taskbar(self, task_list, *, notify: bool) -> None:
        """任务栏进度 / 标题后缀 / 点击钩子 / 完成闪烁。"""
        presence = self._presence()
        if presence is None:
            return
        state, done, total = tasks.aggregate_progress(task_list)
        progress_key = (state, done, total)
        try:
            if progress_key != self._progress_key:
                self._progress_key = progress_key
                if state == "none":
                    presence.clear_progress()
                elif state == "indeterminate":
                    presence.show_progress(None)
                else:
                    presence.show_progress(done / total if total > 0 else None)
            suffix = tasks.taskbar_suffix(task_list)
            if suffix != self._suffix:
                self._suffix = suffix
                presence.set_status_suffix(suffix)
            need_hook = tasks.has_unseen(task_list)
            if need_hook != self._hook_installed:
                self._hook_installed = need_hook
                presence.set_click_hook(self._on_taskbar_click if need_hook else None)
            if notify:
                presence.flash()
        except Exception:  # noqa: BLE001 - 任务栏异常不影响任务流转
            pass

    def _on_taskbar_click(self) -> bool:
        """任务栏点击钩子：有未查看结果时打开任务窗口（返回 True 表示已接管点击）。"""
        if not self._closed and tasks.has_unseen(self.snapshot()):
            self.open_dialog()
            return True
        return False

    # ---- 完成动作（换皮 / 气泡） ----
    def _run_completion_actions(self, finished_now) -> None:
        for task in finished_now:
            self._applied.add(task.id)
            try:
                self._on_task_finished(task)
            except Exception:  # noqa: BLE001 - 单任务收尾失败不影响其他任务
                pass

    def _on_task_finished(self, task) -> None:
        """任务结束：成功的 actions/install 按需换皮；桌宠在开着时气泡提示一句。"""
        if task.status == "succeeded" and task.kind in ("actions", "install"):
            self._apply_installed_skin(task)
        said = self._completion_say(task)
        if said:
            pet = getattr(self.app, "pet", None)
            if pet is not None:
                try:
                    pet._say(said, priority=2)
                except Exception:  # noqa: BLE001 - 气泡失败忽略
                    pass

    def _apply_installed_skin(self, task) -> None:
        """swap 规则：任务 switch=True 或该皮肤正是当前桌宠皮肤时调用 apply_skin。"""
        dir_name = task.result_dir or ""
        if not dir_name:
            return
        cfg = getattr(self.app, "cfg", None)
        current = cfg.get("pet_skin") if isinstance(cfg, dict) else None
        if not (task.switch or current == dir_name):
            return
        apply_skin = getattr(self.app, "apply_skin", None)
        if not callable(apply_skin):
            return
        apply_skin(dir_name, on_done=self._make_apply_done(task))

    @staticmethod
    def _make_apply_done(_task):
        """apply_skin 完成回调：失败只记在任务 message（任务窗口可读），不抛异常。"""

        def done(ok, err=None):
            if ok or not err:
                return
            try:
                _task.message = f"皮肤已安装，但切换失败：{err}"
            except Exception:  # noqa: BLE001
                pass

        return done

    @staticmethod
    def _completion_say(task) -> str:
        """任务结束的桌宠气泡文案（空串表示不提示）。"""
        if task.status == "succeeded":
            if task.kind == "actions":
                return f"「{task.result_display or task.display_name}」的新动作好了！"
            if task.kind == "install":
                return f"已换上新皮肤「{task.result_display or task.display_name}」"
            if task.kind == "update_check" and task.updates:
                return f"发现 {len(task.updates)} 个皮肤有更新，点任务栏看看"
            return ""
        if task.status == "failed" and not task.seen:
            return "试衣间有个任务失败了，点任务栏看看"
        return ""

    # ---- 任务窗口 ----
    def _dialog_visible(self) -> bool:
        dialog = self._dialog
        if dialog is None:
            return False
        try:
            return bool(dialog.winfo_exists()) and dialog.state() != "withdrawn"
        except Exception:  # noqa: BLE001
            return False

    def open_dialog(self):
        """打开（或唤起）任务窗口单例；已打开时只置前。"""
        dialog = self._dialog
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.deiconify()
                    dialog.lift()
                    dialog.focus_force()
                    return dialog
            except tk.TclError:
                pass
        import fitting_room.fitting_room_tasks_dialog as fitting_room_tasks_dialog
        self._dialog = fitting_room_tasks_dialog.FittingRoomTasksDialog(self.app, self)
        return self._dialog

    # ---- 后台更新检查（opt-in） ----
    def _maybe_auto_update_check(self) -> None:
        """每 AUTO_CHECK_TICK_S 秒判定一次是否到期；开启且令牌有效才提交检查任务。"""
        now = time.monotonic()
        if now < self._auto_tick_at:
            return
        self._auto_tick_at = now + AUTO_CHECK_TICK_S
        self._check_auto_update_now()

    def _check_auto_update_now(self) -> bool:
        """立即判定并（到期时）提交检查更新任务；返回是否提交。"""
        cfg = fitting_room_client.clean_fitting_config(self._raw_cfg())
        if not cfg.get("auto_update_check"):
            return False
        try:
            eff = fitting_room_client.effective_config(self._raw_cfg())
            fitting_room_client.validate_base_url(eff.get("base_url"))
            if not str(eff.get("token") or "").strip():
                return False
        except fitting_room_client.FittingRoomError:
            return False
        if tasks.active_task_for(self.snapshot(), "update_check") is not None:
            return False
        if not self._update_due(cfg.get("auto_update_check_hours")):
            return False
        try:
            self.runner.submit_update_check()
            return True
        except Exception:  # noqa: BLE001 - 自动检查失败等下一轮
            return False

    def _update_due(self, hours) -> bool:
        """距上次成功/提交的更新检查是否已过间隔小时数（无记录视为到期）。"""
        last = tasks.parse_iso(self.store.last_update_check)
        if last is None:
            return True
        try:
            interval_h = float(hours)
        except (TypeError, ValueError):
            interval_h = fitting_room_client.AUTO_UPDATE_CHECK_HOURS_DEFAULT
        delta = (datetime.now() - last).total_seconds()
        if delta < 0:
            return False
        return delta >= interval_h * 3600.0


def install(app, data_dir):
    """为应用安装试衣间后台任务中心；已安装返回现有实例。

    任务存储放在 data_dir（与配置同目录）；挂到 app._fitting_tasks 防止被回收。
    """
    existing = getattr(app, "_fitting_tasks", None)
    if isinstance(existing, TaskCenter):
        return existing
    center = TaskCenter(app, data_dir)
    app._fitting_tasks = center
    center.attach()
    return center


__all__ = ["TaskCenter", "install", "PUMP_MS", "MENU_LABEL", "MENU_INDEX"]