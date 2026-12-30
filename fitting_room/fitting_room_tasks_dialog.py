# -*- coding: utf-8 -*-
"""fitting_room_tasks_dialog.py —— 试衣间后台任务窗口（Tk）。

职责：
    列出 TaskCenter 的全部任务（进行中 / 已结束）：种类、状态、阶段、进度条、消息 / 失败原因
    顶部：本机记录的本月动作提交数（明确标注以试衣间为准）、「检查更新」「清除已完成」
    行内按钮：进行中「取消」；失败 / 取消 / 中断「重试」「移除」；已完成「移除」
    监听 TaskCenter 变化合并刷新（after_idle）；关闭窗口任务继续在后台运行
不执行任务、不直接联网；任务状态与操作全部经由 center（fitting_room_task_center）。
"""

from __future__ import annotations

import tkinter as tk

import core.window_policy as window_policy  # 窗口层级策略：普通表单不置顶
import fitting_room.fitting_room_tasks as tasks  # 任务状态常量与标签（纯逻辑）

CARD = "#191e26"       # 任务行底色
BG = "#20242c"         # 窗口底色
BTN = "#3a4048"        # 普通按钮底色
FG = "#e8eaed"
ACCENT = "#4fc3f7"
GREEN = "#6ee7a0"
GRAY = "#8b93a1"
P_ERROR = "#ff8a80"
FONT = "Microsoft YaHei UI"
WIN_W = 640
WIN_H = 470
BAR_W = 180            # 行内进度条宽度
BAR_H = 6              # 行内进度条高度

_NOTE_TEXT = ("关闭本窗口任务会继续在后台进行；退出程序后下次启动会接着未完成的任务；"
              "只在生成动作、下载皮肤或检查更新时联网。")


class FittingRoomTasksDialog(tk.Toplevel):
    """试衣间后台任务窗口：查看进度、取消 / 重试 / 移除任务、手动检查更新。"""

    def __init__(self, app, center):
        super().__init__(app.root)
        self.app = app
        self.center = center
        self._closed = False
        self._refresh_id = None
        self.title("WorkTimer 试衣间任务")
        self.configure(bg=BG, padx=14, pady=10)
        self.resizable(False, False)
        window_policy.make_normal_window(self)
        self._build_ui()
        self.geometry(f"{WIN_W}x{WIN_H}")
        window_policy.place_centered(self, width=WIN_W, height=WIN_H,
                                     avoid=window_policy.avoid_windows(app))
        self.center.add_listener(self._on_center_event)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._refresh()

    # ---- 界面 ----
    def _build_ui(self) -> None:
        """顶部标题与按钮、月度计数、滚动列表、底部状态与说明。"""
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x")
        tk.Label(top, text="试衣间后台任务", bg=BG, fg=FG,
                 font=(FONT, 10, "bold")).pack(side="left")
        self._top_button(top, "关闭", self.destroy)
        self._top_button(top, "清除已完成", self._on_clear_finished)
        self._top_button(top, "检查更新", self._on_check_update)

        self.quota_lbl = tk.Label(self, text="", bg=BG, fg=GRAY, anchor="w",
                                  font=(FONT, 8))
        self.quota_lbl.pack(fill="x", pady=(4, 6))

        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(wrap, width=WIN_W - 40, height=WIN_H - 150,
                                bg=CARD, highlightthickness=0, bd=0)
        bar = tk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.rows = tk.Frame(self.canvas, bg=CARD)
        self._rows_item = self.canvas.create_window(0, 0, anchor="nw",
                                                    window=self.rows)
        self.rows.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfig(
            self._rows_item, width=e.width))
        self.canvas.bind("<MouseWheel>", self._on_wheel)

        self.status_lbl = tk.Label(self, text="", bg=BG, fg=GRAY, anchor="w",
                                   justify="left", wraplength=WIN_W - 40,
                                   font=(FONT, 8))
        self.status_lbl.pack(fill="x", pady=(6, 0))
        tk.Label(self, text=_NOTE_TEXT, bg=BG, fg=GRAY, anchor="w",
                 justify="left", wraplength=WIN_W - 40,
                 font=(FONT, 7)).pack(fill="x", pady=(4, 0))

    @staticmethod
    def _top_button(parent, text, command):
        btn = tk.Button(parent, text=text, command=command, bg=BTN, fg=FG,
                        relief="flat", font=(FONT, 8), padx=6, pady=2)
        btn.pack(side="right", padx=(6, 0))
        return btn

    def _row_button(self, parent, text, command, accent=False):
        btn = tk.Button(parent, text=text, command=command, relief="flat",
                        bg=ACCENT if accent else BTN,
                        fg="#111" if accent else FG,
                        font=(FONT, 8, "bold" if accent else "normal"),
                        padx=6, pady=2)
        btn.pack(fill="x")
        return btn

    def _on_wheel(self, event):
        try:
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        except tk.TclError:
            return

    def _bind_wheel(self, widget):
        widget.bind("<MouseWheel>", self._on_wheel)
        for child in widget.winfo_children():
            self._bind_wheel(child)

    def _status(self, text, color=GRAY):
        try:
            self.status_lbl.config(text=text, fg=color)
        except tk.TclError:
            pass

    # ---- 刷新 ----
    def _on_center_event(self) -> None:
        """center 通知任务变化：合并到 after_idle 刷新，避免一次同步多次重建。"""
        if self._closed or self._refresh_id is not None:
            return
        try:
            self._refresh_id = self.after_idle(self._refresh)
        except tk.TclError:
            self._refresh_id = None

    @staticmethod
    def _ordered(task_list) -> list:
        """显示顺序：进行中在前（按创建先后），已结束在后（最近更新的在前）。"""
        active = [t for t in task_list if t.status in tasks.ACTIVE_STATUSES]
        finished = [t for t in task_list if t.status not in tasks.ACTIVE_STATUSES]
        active.sort(key=lambda t: (t.created_at or "", t.id))
        finished.sort(key=lambda t: (t.updated_at or "", t.created_at or ""),
                      reverse=True)
        return active + finished

    def _refresh(self) -> None:
        """重建任务行并刷新月度计数；保留当前滚动位置。"""
        self._refresh_id = None
        if self._closed:
            return
        try:
            top = self.canvas.yview()[0]
            for widget in self.rows.winfo_children():
                widget.destroy()
            task_list = self.center.snapshot()
            self.quota_lbl.config(
                text=(f"本月已提交动作任务 {self.center.month_action_count()} 个"
                      "（本机记录，实际额度以试衣间为准）"))
            ordered = self._ordered(task_list)
            if not ordered:
                tk.Label(self.rows, text="还没有试衣间任务：在试衣间里点「下载并换装」"
                                         "或「生成动作…」，关闭窗口也会继续。",
                         bg=CARD, fg=GRAY, justify="left", wraplength=540,
                         font=(FONT, 9)).pack(padx=12, pady=28)
            for task in ordered:
                self._build_row(task)
            self.canvas.update_idletasks()
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
            self.canvas.yview_moveto(top if ordered else 0.0)
        except tk.TclError:
            pass

    # ---- 任务行 ----
    def _build_row(self, task) -> None:
        row = tk.Frame(self.rows, bg=CARD)
        row.pack(fill="x", padx=6, pady=3)
        info = tk.Frame(row, bg=CARD)
        info.pack(side="left", fill="x", expand=True, padx=(8, 4), pady=4)
        self._row_info(info, task)
        btns = tk.Frame(row, bg=CARD)
        btns.pack(side="right", padx=(4, 6), pady=4)
        self._row_buttons(btns, task)
        self._bind_wheel(row)

    @staticmethod
    def _status_color(task) -> str:
        if task.status in tasks.ACTIVE_STATUSES:
            return ACCENT
        if task.status == "succeeded":
            return GREEN
        if task.status == "failed":
            return P_ERROR
        return GRAY

    def _row_info(self, info, task) -> None:
        """任务行左侧：标题、状态行、阶段消息 / 失败原因 / 更新列表、进度条。"""
        tk.Label(info, text=task.label(), bg=CARD, fg=FG, anchor="w",
                 justify="left", wraplength=400,
                 font=(FONT, 10, "bold")).pack(anchor="w")
        tk.Label(info, text=task.status_text(), bg=CARD,
                 fg=self._status_color(task), anchor="w",
                 font=(FONT, 8)).pack(anchor="w")
        if task.status in tasks.ACTIVE_STATUSES and task.message:
            tk.Label(info, text=task.message, bg=CARD, fg=GRAY, anchor="w",
                     justify="left", wraplength=400,
                     font=(FONT, 8)).pack(anchor="w")
        if task.status in ("failed", "interrupted") and task.error:
            tk.Label(info, text=f"原因：{task.error}", bg=CARD, fg=P_ERROR,
                     anchor="w", justify="left", wraplength=400,
                     font=(FONT, 8)).pack(anchor="w")
        if task.status == "succeeded" and task.message:
            tk.Label(info, text=task.message, bg=CARD, fg=GREEN, anchor="w",
                     justify="left", wraplength=400,
                     font=(FONT, 8)).pack(anchor="w")
        if task.kind == "update_check" and task.updates:
            tk.Label(info, text="有更新：" + "、".join(task.updates[:8]),
                     bg=CARD, fg=ACCENT, anchor="w", justify="left",
                     wraplength=400, font=(FONT, 8)).pack(anchor="w")
        fraction = tasks.task_fraction(task)
        if task.status in tasks.ACTIVE_STATUSES and fraction is not None:
            self._progress_bar(info, fraction[0], fraction[1])

    @staticmethod
    def _progress_bar(parent, done, total) -> None:
        """细进度条（Canvas）；宽度按 done/total 比例填充。"""
        width = BAR_W
        canvas = tk.Canvas(parent, width=width, height=BAR_H, bg="#2f353f",
                           highlightthickness=0, bd=0)
        canvas.pack(anchor="w", pady=(4, 0))
        ratio = max(0.0, min(1.0, done / total if total > 0 else 0.0))
        if ratio > 0:
            canvas.create_rectangle(0, 0, int(width * ratio), BAR_H,
                                    fill=ACCENT, outline="")

    def _row_buttons(self, btns, task) -> None:
        """任务行右侧按钮：进行中「取消」；可重试「重试」+「移除」；已完成「移除」。"""
        task_id = task.id
        if task.status in tasks.ACTIVE_STATUSES:
            self._row_button(btns, "取消", lambda i=task_id: self._on_cancel(i))
            return
        if task.status in tasks.RETRYABLE_STATUSES:
            self._row_button(btns, "重试",
                             lambda i=task_id: self._on_retry(i), accent=True)
        self._row_button(btns, "移除",
                         lambda i=task_id: self._on_dismiss(i))

    # ---- 操作 ----
    def _on_cancel(self, task_id) -> None:
        if self.center.cancel(task_id):
            self._status("正在取消任务…", GRAY)
        else:
            self._status("任务已经结束，无需取消。", GRAY)

    def _on_retry(self, task_id) -> None:
        if self.center.retry(task_id) is not None:
            self._status("已重新排队任务。", ACCENT)
        else:
            self._status("任务状态已变化，无法重试。", GRAY)

    def _on_dismiss(self, task_id) -> None:
        if self.center.dismiss(task_id):
            self._status("已移除任务记录。", GRAY)
        else:
            self._status("任务还在进行中，不能移除。", P_ERROR)

    def _on_clear_finished(self) -> None:
        count = self.center.clear_finished()
        if count:
            self._status(f"已清除 {count} 个已结束的任务。", GREEN)
        else:
            self._status("没有可清除的已结束任务。", GRAY)

    def _on_check_update(self) -> None:
        try:
            self.center.submit_update_check()
        except Exception as exc:  # noqa: BLE001 - 中文错误直接展示
            self._status(str(exc) or "提交检查更新失败。", P_ERROR)
            return
        self._status("已开始检查已安装皮肤是否有更新。", ACCENT)

    # ---- 生命周期 ----
    def destroy(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.center.remove_listener(self._on_center_event)
        if self._refresh_id is not None:
            try:
                self.after_cancel(self._refresh_id)
            except tk.TclError:
                pass
            self._refresh_id = None
        super().destroy()


__all__ = ["FittingRoomTasksDialog"]