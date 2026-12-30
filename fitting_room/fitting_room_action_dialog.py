# -*- coding: utf-8 -*-
"""fitting_room_action_dialog.py —— 试衣间「生成新动作」对话框（Tk）

职责：
    给已安装的试衣间图集皮肤勾选要追加的动作（dance 跳舞 / eat 干饭 / sleep 打盹）
    与可选提示词 -> 提交到任务中心（FittingRoomTaskCenter.submit_actions）后台执行
    （提交任务、轮询进度、校验下载、原子安装、完成后自动更新皮肤）
    -> 窗口存活时按 center 里的任务记录显示进度 / 成功 / 失败状态

关闭窗口不再取消任务：任务继续在后台进行，可在「试衣间任务…」窗口查看 / 取消 / 重试。
依赖 tkinter / 窗口策略，任务状态与执行在 fitting_room_task_center / _task_runner。
"""

from __future__ import annotations

import tkinter as tk

import core.window_policy as window_policy  # 窗口层级策略：普通表单不置顶
import fitting_room.fitting_room_generate as fitting_room_generate  # 动作/提示词校验纯逻辑
import fitting_room.fitting_room_tasks as tasks  # 任务状态常量（纯逻辑）
import pet.pet_actions as pet_actions  # 可选动作中文标签

CARD = "#262b34"       # 动作选项区底色
BG = "#20242c"         # 对话框底色
INPUT_BG = "#2f353f"   # 输入框底色
FG = "#e8eaed"
ACCENT = "#4fc3f7"
GREEN = "#6ee7a0"
GRAY = "#8b93a1"
P_ERROR = "#ff8a80"
FONT = "Microsoft YaHei UI"


class FittingRoomActionDialog(tk.Toplevel):
    """生成新动作窗口：勾选动作 + 提示词 -> 提交后台任务并在窗口内跟踪状态。"""

    def __init__(self, parent, skin_id, display_name, center):
        super().__init__(parent)
        self.skin_id = str(skin_id or "")
        self.display_name = str(display_name or self.skin_id)
        self._center = center
        self._closed = False
        self._task_id = None      # 当前窗口跟踪的任务 id（提交成功后记录）
        self._action_vars = {}
        self._prompt_var = tk.StringVar(master=self, value="")
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._place_near_parent(parent)
        if self._center is not None:
            self._center.add_listener(self._on_tasks_changed)

    # ---- 界面 ----
    def _build_ui(self):
        self.title("WorkTimer 生成新动作")
        self.configure(bg=BG, padx=16, pady=12)
        self.resizable(False, False)
        window_policy.make_normal_window(self)

        tk.Label(self, text=f"给「{self.display_name}」生成新动作", bg=BG, fg=FG,
                 font=(FONT, 11, "bold")).pack(anchor="w")
        tk.Label(self, text="勾选要追加的动作（每个动作约需 1 分钟，计入试衣间个人月度额度）；"
                            "提交后在后台生成并自动下载更新这个皮肤，关闭窗口也会继续。",
                 bg=BG, fg=GRAY, justify="left", wraplength=420,
                 font=(FONT, 8)).pack(anchor="w", pady=(4, 8))

        box = tk.Frame(self, bg=CARD, padx=10, pady=8)
        box.pack(fill="x")
        tk.Label(box, text="新动作（可多选）", bg=CARD, fg=FG,
                 font=(FONT, 9, "bold")).pack(anchor="w", pady=(0, 4))
        for name in fitting_room_generate.ALLOWED_ACTIONS:
            var = tk.BooleanVar(master=self, value=False)
            self._action_vars[name] = var
            label = pet_actions.label_for(None, name) or \
                fitting_room_generate.action_label(name)
            tk.Checkbutton(
                box, text=f"{label}（{name}）", variable=var, bg=CARD, fg=FG,
                selectcolor=INPUT_BG, activebackground=CARD, activeforeground=FG,
                highlightthickness=0, bd=0, anchor="w",
                font=(FONT, 9)).pack(anchor="w")

        tk.Label(self, text="补充要求（可选，最多 500 字）", bg=BG, fg=GRAY,
                 font=(FONT, 8)).pack(anchor="w", pady=(10, 2))
        tk.Entry(self, textvariable=self._prompt_var, bg=INPUT_BG, fg=FG,
                 insertbackground=FG, relief="flat",
                 font=(FONT, 9)).pack(fill="x")

        btns = tk.Frame(self, bg=BG)
        btns.pack(fill="x", pady=(10, 4))
        self._start_btn = tk.Button(
            btns, text="开始生成", command=self._start, bg=ACCENT, fg="#111",
            relief="flat", disabledforeground=GRAY,
            font=(FONT, 9, "bold"), padx=10, pady=3)
        self._start_btn.pack(side="left")
        self._tasks_btn = tk.Button(
            btns, text="任务窗口", command=self._open_tasks, bg="#3a4048",
            fg=FG, relief="flat", font=(FONT, 9), padx=10, pady=3)
        self._tasks_btn.pack(side="left", padx=(8, 0))
        tk.Button(btns, text="关闭", command=self.destroy, bg="#3a4048",
                  fg=FG, relief="flat", font=(FONT, 9),
                  padx=10, pady=3).pack(side="right")

        self.status_lbl = tk.Label(self, text="", bg=BG, fg=GRAY, anchor="w",
                                   justify="left", wraplength=420,
                                   font=(FONT, 8))
        self.status_lbl.pack(fill="x", pady=(4, 0))

    def _place_near_parent(self, parent):
        try:
            self.update_idletasks()
            w, h = max(440, self.winfo_reqwidth()), self.winfo_reqheight()
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            x = max(20, min(parent.winfo_x() + 60, sw - w - 20))
            y = max(20, min(parent.winfo_y() + 70, sh - h - 20))
            self.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            pass

    def _status(self, text, color=GRAY):
        try:
            self.status_lbl.config(text=text, fg=color)
        except tk.TclError:
            pass

    # ---- 操作 ----
    def _selected_actions(self):
        return [name for name in fitting_room_generate.ALLOWED_ACTIONS
                if self._action_vars[name].get()]

    def _start(self):
        if self._closed:
            return
        if self._center is None:
            self._status("后台任务中心未初始化，请重启 WorkTimer 后再试。", P_ERROR)
            return
        actions = self._selected_actions()
        if not actions:
            self._status("请至少勾选一个动作。", P_ERROR)
            return
        try:
            record = self._center.submit_actions(
                self.skin_id, self.display_name, actions,
                prompt=self._prompt_var.get(), switch=False)
        except Exception as exc:  # noqa: BLE001 - 校验/去重失败中文直接展示
            self._status(f"提交失败：{exc}", P_ERROR)
            return
        self._task_id = record.id
        self._start_btn.config(state="disabled")
        self._sync_task_status()

    def _open_tasks(self):
        if self._center is not None and callable(
                getattr(self._center, "open_dialog", None)):
            self._center.open_dialog()

    # ---- 任务状态跟踪 ----
    def _on_tasks_changed(self):
        if not self._closed and self._task_id is not None:
            try:
                self._sync_task_status()
            except tk.TclError:
                pass

    def _sync_task_status(self):
        """按 center 里当前任务记录更新状态行与「开始生成」按钮可用状态。"""
        task = None
        if self._center is not None and self._task_id is not None:
            task = self._center.get(self._task_id)
        if task is None:
            return
        self._start_btn.config(
            state="disabled" if task.status in tasks.ACTIVE_STATUSES
            else "normal")
        if task.status == "queued":
            self._status("已加入后台任务，关闭本窗口也会继续；完成后自动更新皮肤。",
                         ACCENT)
        elif task.status == "running":
            extra = task.message or tasks.PHASE_LABELS.get(task.phase, "")
            pct = tasks.progress_percent(task)
            if pct is not None:
                extra = f"{extra}（{pct}%）" if extra else f"{pct}%"
            self._status(f"后台任务进行中{f'：{extra}' if extra else ''}", ACCENT)
        elif task.status == "succeeded":
            self._status(f"已完成：{task.message or '新动作已更新'}", GREEN)
        elif task.status == "failed":
            self._status(f"生成失败：{task.error or '请稍后再试。'}", P_ERROR)
        elif task.status == "cancelled":
            self._status("任务已取消，可在「任务窗口」里重试。", GRAY)
        elif task.status == "interrupted":
            self._status("任务已中断，可在「任务窗口」里重试。", GRAY)

    # ---- 生命周期 ----
    def destroy(self):
        if self._closed:
            return
        self._closed = True
        if self._center is not None:
            try:
                self._center.remove_listener(self._on_tasks_changed)
            except Exception:  # noqa: BLE001
                pass
        super().destroy()


__all__ = ["FittingRoomActionDialog"]