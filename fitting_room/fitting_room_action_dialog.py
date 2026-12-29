# -*- coding: utf-8 -*-
"""fitting_room_action_dialog.py —— 试衣间「生成新动作」对话框（Tk）

职责：
    给已安装的试衣间图集皮肤勾选要追加的动作（dance 跳舞 / eat 干饭 / sleep 打盹）
    与可选提示词 -> 后台线程调用 fitting_room_generate.generate_and_install
    （提交任务、轮询进度、校验下载、原子安装）-> 完成后回调 on_done(目录名, 显示名)

关闭或点「取消生成」只放弃等待，服务端任务可能仍在继续；失败只在状态行提示。
依赖 tkinter / 窗口策略，纯逻辑在 fitting_room_generate。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk

import core.window_policy as window_policy  # 窗口层级策略：普通表单不置顶
import fitting_room.fitting_room_generate as fitting_room_generate  # 纯逻辑：提交/轮询/安装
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
    """生成新动作窗口：勾选动作 + 提示词 -> 后台生成并在完成后回调 on_done。"""

    def __init__(self, parent, skin_id, display_name, cfg, *, on_done=None):
        super().__init__(parent)
        self.skin_id = str(skin_id or "")
        self.display_name = str(display_name or self.skin_id)
        self._cfg = cfg
        self._on_done = on_done
        self._closed = False
        self._running = False
        self._cancel_flag = threading.Event()
        self._queue = queue.Queue()
        self._poll_id = None
        self._action_vars = {}
        self._prompt_var = tk.StringVar(master=self, value="")
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_window_close)
        self._place_near_parent(parent)
        self._poll_id = self.after(120, self._poll)

    # ---- 界面 ----
    def _build_ui(self):
        self.title("WorkTimer 生成新动作")
        self.configure(bg=BG, padx=16, pady=12)
        self.resizable(False, False)
        window_policy.make_normal_window(self)

        tk.Label(self, text=f"给「{self.display_name}」生成新动作", bg=BG, fg=FG,
                 font=(FONT, 11, "bold")).pack(anchor="w")
        tk.Label(self, text="勾选要追加的动作（每个动作约需 1 分钟，计入试衣间个人月度额度）；"
                            "生成后自动下载并更新这个皮肤。",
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
        self._close_btn = tk.Button(
            btns, text="关闭", command=self._on_close_click, bg="#3a4048",
            fg=FG, relief="flat", font=(FONT, 9), padx=10, pady=3)
        self._close_btn.pack(side="right")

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
        if self._closed or self._running:
            return
        actions = self._selected_actions()
        if not actions:
            self._status("请至少勾选一个动作。", P_ERROR)
            return
        self._running = True
        self._cancel_flag.clear()
        self._start_btn.config(state="disabled")
        self._close_btn.config(text="取消生成")
        self._status("正在提交新动作生成任务…", ACCENT)
        prompt = self._prompt_var.get()
        cfg = self._cfg

        def worker():
            try:
                name, display = fitting_room_generate.generate_and_install(
                    cfg, self.skin_id, actions, prompt=prompt,
                    progress=lambda msg: self._queue.put(("progress", msg)),
                    cancel=self._cancel_flag.is_set)
            except Exception as exc:  # noqa: BLE001 - 中文提示统一展示
                self._queue.put(("error", str(exc) or "生成新动作失败，请稍后再试。"))
            else:
                self._queue.put(("done", name, display))

        threading.Thread(target=worker, daemon=True).start()

    def _cancel(self):
        if not self._running or self._cancel_flag.is_set():
            return
        self._cancel_flag.set()
        try:
            self._close_btn.config(state="disabled", text="正在取消…")
        except tk.TclError:
            pass
        self._status("正在取消等待（服务端任务可能仍在继续）…", GRAY)

    def _on_close_click(self):
        if self._running:
            self._cancel()
        else:
            self.destroy()

    def _on_window_close(self):
        self._cancel_flag.set()
        self.destroy()

    # ---- 队列轮询 ----
    def _poll(self):
        if self._closed:
            return
        try:
            while True:
                self._handle(self._queue.get_nowait())
        except queue.Empty:
            pass
        except tk.TclError:
            return
        if self._closed:
            return
        try:
            self._poll_id = self.after(120, self._poll)
        except tk.TclError:
            pass

    def _handle(self, msg):
        kind = msg[0]
        if kind == "progress":
            self._status(msg[1], ACCENT)
        elif kind == "error":
            self._finish_running()
            self._status(f"生成失败：{msg[1]}", P_ERROR)
        elif kind == "done":
            self._finish_running()
            self._status(f"已生成新动作并更新 {msg[2]}", GREEN)
            if self._on_done is not None:
                try:
                    self._on_done(msg[1], msg[2])
                except Exception:  # noqa: BLE001 - 回调失败不影响窗口收尾
                    pass
            try:
                self.after(200, self.destroy)
            except tk.TclError:
                pass

    def _finish_running(self):
        self._running = False
        try:
            self._start_btn.config(state="normal")
            self._close_btn.config(state="normal", text="关闭")
        except tk.TclError:
            pass

    # ---- 生命周期 ----
    def destroy(self):
        if self._closed:
            return
        self._closed = True
        self._cancel_flag.set()
        if self._poll_id:
            try:
                self.after_cancel(self._poll_id)
            except tk.TclError:
                pass
        self._poll_id = None
        super().destroy()


__all__ = ["FittingRoomActionDialog"]