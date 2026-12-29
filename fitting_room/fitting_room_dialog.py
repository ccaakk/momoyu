# -*- coding: utf-8 -*-
"""fitting_room_dialog.py —— 试衣间桌宠窗口（Tk）

从桌宠右键菜单 / 设置页打开：
    「刷新」拉取当前账号在试衣间生成的桌宠皮肤列表（只发一次 GET /api/pet/skins）
    刷新后在后台按 previewUrl 取列表缩略图（失败不影响列表）
    「下载并换装」下载 bundle.zip -> 校验 -> 原子安装 -> 切换桌宠
    「使用」「删除」本地已安装的试衣间皮肤（只删 source.provider=fitting-room）
不做后台定时轮询：打开窗口只读本地已安装列表，点刷新、点下载时才联网。
"""

from __future__ import annotations

import io
import queue
import threading
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import messagebox

import fitting_room.fitting_room_action_dialog as fitting_room_action_dialog  # 生成新动作对话框（Tk）
import fitting_room.fitting_room_client as fitting_room_client
import fitting_room.fitting_room_meta as fitting_room_meta  # 皮肤安装元数据（纯标准库）
import fitting_room.fitting_room_preview as fitting_room_preview  # 列表缩略图下载（纯标准库）
import core.window_policy as window_policy  # 窗口层级策略：普通表单不置顶

CARD = "#191e26"
BG = "#20242c"
FG = "#e8eaed"
ACCENT = "#4fc3f7"
GREEN = "#6ee7a0"
GRAY = "#8b93a1"
P_ERROR = "#ff8a80"
PREVIEW_W = 54   # 列表缩略图宽（480×640 待机帧按 3:4 缩放）
PREVIEW_H = 72   # 列表缩略图高


def _preview_photo(data, master):
    """PNG 字节 -> 列表缩略图 PhotoImage；Pillow 缺失或图片损坏返回 None。"""
    if not data:
        return None
    try:
        from PIL import Image, ImageTk
        with Image.open(io.BytesIO(data)) as img:
            img = img.convert("RGBA")
            img.thumbnail((PREVIEW_W, PREVIEW_H), Image.LANCZOS)
            return ImageTk.PhotoImage(img, master=master)
    except Exception:
        return None

STATUS_LABELS = {
    "running": "生成中…",
    "succeeded": "已完成",
    "failed": "生成失败",
}


def _fmt_time(text):
    """ISO 时间 -> 本地 'MM-DD HH:MM'；解析失败返回空串。"""
    if not text:
        return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.astimezone().strftime("%m-%d %H:%M")
    except ValueError:
        return text[:16]


def _fmt_size(size):
    try:
        n = int(size or 0)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    return f"{max(1, round(n / 1024))} KB"


class FittingRoomDialog(tk.Toplevel):
    """试衣间桌宠：列出服务器上的皮肤，下载并换装到本地。"""

    def __init__(self, app, cfg=None):
        super().__init__(app.root)
        self.app = app
        self._cfg = cfg    # None=实时读 app.cfg["fitting_room"]；设置页可传未保存的字段值
        self._closed = False
        self._gen = 0
        self._queue = queue.Queue()
        self._poll_id = None
        self._busy = False
        self._switching = False
        self._installing_id = None
        self._install_text = ""
        self._skins = []       # 服务器返回的 SkinSummary
        self._local = []       # 本地已安装的试衣间皮肤
        self._row_buttons = {}  # skin id -> 下载/更新按钮
        self._row_labels = {}   # skin id -> 按钮默认文案
        self._preview_photos = {}  # skin id -> 列表缩略图 PhotoImage（保持引用）
        self._preview_cfg = None   # 本次刷新用的配置，供缩略图后台线程复用
        self._loaded = False

        self.title("WorkTimer 试衣间桌宠")
        self.configure(bg=BG, padx=14, pady=10)
        self.resizable(False, False)
        window_policy.make_normal_window(self)

        top = tk.Frame(self, bg=BG)
        top.pack(fill="x")
        tk.Label(top, text="试衣间桌宠", bg=BG, fg=FG,
                 font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
        tk.Button(top, text="刷新", command=self.refresh, bg="#3a4048",
                  fg=FG, relief="flat",
                  font=("Microsoft YaHei UI", 8)).pack(side="right")
        tk.Button(top, text="打开桌宠页", command=self._open_page,
                  bg="#3a4048", fg=FG, relief="flat",
                  font=("Microsoft YaHei UI", 8)).pack(side="right", padx=(0, 8))

        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, pady=(8, 6))
        self.canvas = tk.Canvas(wrap, width=590, height=340, bg=CARD,
                                highlightthickness=0, bd=0)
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

        nav = tk.Frame(self, bg=BG)
        nav.pack(fill="x")
        self.status_lbl = tk.Label(nav, text="", bg=BG, fg=GRAY, anchor="w",
                                   font=("Microsoft YaHei UI", 8))
        self.status_lbl.pack(side="left", fill="x", expand=True)
        tk.Button(nav, text="关闭", command=self.destroy, bg="#3a4048", fg=FG,
                  relief="flat",
                  font=("Microsoft YaHei UI", 8)).pack(side="right")

        tk.Label(self, text="打开窗口只显示本地皮肤；点刷新/下载才访问试衣间，"
                            "皮肤保存在 assets/pets/ 下。",
                 bg=BG, fg=GRAY, font=("Microsoft YaHei UI", 7)).pack(
                     anchor="w", pady=(6, 0))

        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        x = max(20, min(app.root.winfo_x() + 20, sw - 660))
        y = max(20, min(app.root.winfo_y() + 20, sh - 560))
        self.geometry(f"620x500+{x}+{y}")

        self._poll_id = self.after(80, self._poll)
        self._local = self._read_local()
        self._render()
        self._status("点「刷新」获取服务器上的皮肤列表", GRAY)

    # ---- 小部件 ----
    @staticmethod
    def _button(parent, text, command, accent=False):
        return tk.Button(
            parent, text=text, command=command, relief="flat",
            bg=ACCENT if accent else "#3a4048",
            fg="#111" if accent else FG,
            font=("Microsoft YaHei UI", 8, "bold" if accent else "normal"),
            padx=6, pady=2)

    def _on_wheel(self, event):
        try:
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        except tk.TclError:
            pass

    def _bind_wheel(self, widget):
        widget.bind("<MouseWheel>", self._on_wheel)
        for child in widget.winfo_children():
            self._bind_wheel(child)

    def _status(self, text, color=GRAY):
        try:
            self.status_lbl.config(text=text, fg=color)
        except tk.TclError:
            pass

    # ---- 配置 ----
    def _effective_cfg(self):
        raw = self._cfg if self._cfg is not None else \
            self.app.cfg.get("fitting_room")
        return fitting_room_client.effective_config(raw)

    def update_cfg(self, cfg):
        """设置页把当前输入（可能未保存）传给已打开的窗口并刷新。"""
        self._cfg = fitting_room_client.clean_fitting_config(cfg)
        if not self._closed and not self._busy:
            self.refresh()

    def _read_local(self):
        try:
            return fitting_room_client.list_installed()
        except Exception:
            return []

    def _open_page(self):
        try:
            webbrowser.open(
                fitting_room_client.pet_page_url(self._effective_cfg()))
        except Exception as exc:
            self._status(str(exc), P_ERROR)

    # ---- 刷新列表 ----
    def refresh(self):
        if self._closed or self._busy:
            return
        self._gen += 1
        gen = self._gen
        self._loaded = False
        self._skins = []
        self._preview_photos = {}
        self._local = self._read_local()
        self._render()
        self._status("正在刷新列表…", ACCENT)
        cfg = self._effective_cfg()
        self._preview_cfg = cfg

        def worker():
            try:
                skins = fitting_room_client.list_skins(cfg)
            except fitting_room_client.FittingRoomError as exc:
                self._queue.put(("list", gen, None, str(exc)))
            except Exception:
                self._queue.put(("list", gen, None, "刷新失败，请稍后再试。"))
            else:
                self._queue.put(("list", gen, skins, ""))

        threading.Thread(target=worker, daemon=True).start()

    def _start_previews(self, gen, skins):
        """后台按 previewUrl 顺序取缩略图；某张失败只影响该张占位。"""
        targets = [s for s in skins
                   if s.status == "succeeded" and s.preview_path]
        if not targets:
            return
        cfg = self._preview_cfg

        def worker():
            got = {}
            for skin in targets:
                if gen != self._gen:
                    return
                try:
                    got[skin.id] = fitting_room_preview.download_preview(
                        cfg, skin)
                except Exception:
                    continue
            if got:
                self._queue.put(("previews", gen, got))

        threading.Thread(target=worker, daemon=True).start()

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
        if not self._closed:
            try:
                self._poll_id = self.after(80, self._poll)
            except tk.TclError:
                pass

    def _handle(self, msg):
        kind = msg[0]
        if kind == "previews":
            _, gen, got = msg
            if gen != self._gen or self._closed:
                return
            known = {s.id for s in self._skins}
            changed = False
            for skin_id, data in got.items():
                if skin_id not in known:
                    continue
                photo = _preview_photo(data, self)
                if photo is not None:
                    self._preview_photos[skin_id] = photo
                    changed = True
            if changed:
                self._render(keep_scroll=True)
            return
        if kind == "list":
            _, gen, skins, err = msg
            if gen != self._gen or self._closed:
                return
            self._loaded = True
            if err:
                self._skins = []
                self._local = self._read_local()
                self._render()
                self._status(f"刷新失败：{err}", P_ERROR)
                return
            self._skins = skins
            self._local = self._read_local()
            self._render()
            self._start_previews(gen, skins)
            if skins:
                self._status(f"共 {len(skins)} 个皮肤", GREEN)
            else:
                self._status("还没有桌宠皮肤", GRAY)
        elif kind == "install_progress":
            _, _gen, skin_id, text = msg
            if self._closed or skin_id != self._installing_id:
                return
            self._install_text = text
            self._set_row_state(skin_id)
            self._status(text, ACCENT)
        elif kind == "install_ok":
            _, _gen, skin_id, name, display = msg
            if self._closed or skin_id != self._installing_id:
                return
            self._busy = False
            self._installing_id = None
            self._install_text = ""
            self._local = self._read_local()
            self._render(keep_scroll=True)
            self._switch_to(name, display, f"已下载并切换到 {display}",
                            "安装完成，但切换皮肤失败")
        elif kind == "install_err":
            _, _gen, skin_id, _display, err = msg
            if self._closed or skin_id != self._installing_id:
                return
            self._busy = False
            self._installing_id = None
            self._install_text = ""
            self._render(keep_scroll=True)
            self._status(f"下载失败：{err}", P_ERROR)

    # ---- 行渲染 ----
    def _render(self, keep_scroll=False):
        """重画皮肤行；keep_scroll=True 时保持当前滚动位置（安装/更新后不跳顶）。"""
        top = self.canvas.yview()[0] if keep_scroll else 0.0
        for widget in self.rows.winfo_children():
            widget.destroy()
        self._row_buttons = {}
        self._row_labels = {}
        server_ids = {s.id for s in self._skins}
        for skin in self._skins:
            self._build_server_row(skin)
        for entry in self._local:
            slug = entry.get("slug") or ""
            if slug and slug in server_ids:
                continue
            self._build_local_row(entry)
        if not self._skins and not self._local:
            if self._loaded:
                text = ("还没有桌宠皮肤：先到网页「桌宠」页生成，"
                        "再回来点「刷新」。")
            else:
                text = ("正在刷新…" if self._gen
                        else "点「刷新」获取服务器列表。")
            tk.Label(self.rows, text=text, bg=CARD, fg=GRAY, justify="left",
                     wraplength=540,
                     font=("Microsoft YaHei UI", 9)).pack(padx=12, pady=28)
        if top > 0:
            try:
                self.canvas.update_idletasks()
                self.canvas.yview_moveto(top)
            except tk.TclError:
                pass
        else:
            self.canvas.yview_moveto(0)

    def _server_info(self, info, skin, has_update):
        """服务器行左侧信息区：名称 + 状态摘要 + 更新/错误/生成中提示。"""
        tk.Label(info, text=skin.display_name, bg=CARD, fg=FG, anchor="w",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
        status = STATUS_LABELS.get(skin.status, skin.status or "未知状态")
        parts = [status]
        if skin.slot_label:
            parts.append(skin.slot_label)
        summary = skin.action_summary()
        if summary:
            parts.append(summary)
        updated = _fmt_time(skin.updated_at)
        if updated:
            parts.append(f"更新 {updated}")
        size = _fmt_size(skin.bundle_bytes)
        if size:
            parts.append(size)
        color = GRAY
        if skin.status == "failed":
            color = P_ERROR
        elif skin.status == "running":
            color = ACCENT
        tk.Label(info, text=" · ".join(parts), bg=CARD, fg=color, anchor="w",
                 justify="left", wraplength=380,
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w")
        if has_update:
            tk.Label(info, text="有更新：本地是旧版本，可点「更新」重新下载",
                     bg=CARD, fg=ACCENT, anchor="w",
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w")
        if skin.status == "failed" and skin.error:
            tk.Label(info, text=f"原因：{skin.error[:160]}", bg=CARD, fg=P_ERROR,
                     anchor="w", justify="left", wraplength=380,
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w")
        if skin.status == "running":
            tk.Label(info, text="生成中，稍后点「刷新」查看", bg=CARD, fg=GRAY,
                     anchor="w",
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w")

    def _server_buttons(self, btns, skin, installed, dir_name, current,
                        has_update):
        """服务器行右侧按钮区：使用 / 更新 / 删除 / 下载并换装。"""
        if installed is not None:
            if current:
                tk.Button(btns, text="使用中", state="disabled", bg="#2f353f",
                          fg=GRAY, disabledforeground=GRAY, relief="flat",
                          font=("Microsoft YaHei UI", 8)).pack(fill="x")
            else:
                self._button(
                    btns, "使用",
                    lambda i=dir_name, d=skin.display_name: self._use(i, d),
                    accent=True).pack(fill="x")
            if has_update and skin.status == "succeeded" and dir_name:
                btn = self._button(
                    btns, "更新", lambda s=skin: self._install(s), accent=True)
                btn.config(disabledforeground="#111")
                btn.pack(fill="x", pady=(4, 0))
                self._row_buttons[skin.id] = btn
                self._row_labels[skin.id] = "更新"
                self._set_row_state(skin.id)
            if skin.status == "succeeded" and skin.render_kind == "atlas" and dir_name:
                self._action_button(btns, skin.id, skin.display_name)
            self._button(
                btns, "删除",
                lambda i=dir_name, d=skin.display_name: self._delete(i, d)
            ).pack(fill="x", pady=(4, 0))
        elif skin.status == "succeeded" and dir_name:
            btn = self._button(btns, "下载并换装",
                               lambda s=skin: self._install(s), accent=True)
            btn.config(disabledforeground="#111")
            btn.pack(fill="x")
            self._row_buttons[skin.id] = btn
            self._row_labels[skin.id] = "下载并换装"
            self._set_row_state(skin.id)
        else:
            tk.Button(btns, text="—", state="disabled", bg="#2f353f",
                      fg=GRAY, disabledforeground=GRAY, relief="flat",
                      font=("Microsoft YaHei UI", 8)).pack(fill="x")

    def _build_server_row(self, skin):
        try:
            dir_name = fitting_room_client.skin_dir_name(skin.id)
        except Exception:
            dir_name = None
        installed = next((e for e in self._local
                          if e.get("slug") == skin.id), None)
        if installed is not None:
            dir_name = installed["id"]
        current = bool(dir_name and self.app.cfg.get("pet_skin") == dir_name)
        has_update = bool(installed is not None and
                          fitting_room_meta.update_available(
                              installed, skin.updated_at, skin.bundle_sha256))

        row = tk.Frame(self.rows, bg=CARD)
        row.pack(fill="x", padx=6, pady=3)
        self._build_thumb(row, skin.id)
        info = tk.Frame(row, bg=CARD)
        info.pack(side="left", fill="x", expand=True, padx=(8, 4), pady=4)
        self._server_info(info, skin, has_update)
        btns = tk.Frame(row, bg=CARD)
        btns.pack(side="right", padx=(4, 6), pady=4)
        self._server_buttons(btns, skin, installed, dir_name, current,
                             has_update)
        self._bind_wheel(row)

    def _build_thumb(self, row, skin_id):
        """服务器行最左侧的全身待机缩略图；未取到或解码失败时显示占位。"""
        holder = tk.Frame(row, bg=CARD, width=PREVIEW_W, height=PREVIEW_H)
        holder.pack(side="left", padx=(8, 0), pady=4)
        holder.pack_propagate(False)
        photo = self._preview_photos.get(skin_id)
        if photo is not None:
            tk.Label(holder, image=photo, bg=CARD).pack(expand=True)
        else:
            tk.Label(holder, text="暂无\n预览", bg=CARD, fg=GRAY,
                     justify="center",
                     font=("Microsoft YaHei UI", 7)).pack(expand=True)

    def _build_local_row(self, entry):
        dir_name = entry["id"]
        display = entry.get("display_name") or dir_name
        current = self.app.cfg.get("pet_skin") == dir_name
        row = tk.Frame(self.rows, bg=CARD)
        row.pack(fill="x", padx=6, pady=3)
        info = tk.Frame(row, bg=CARD)
        info.pack(side="left", fill="x", expand=True, padx=(8, 4), pady=4)
        tk.Label(info, text=display, bg=CARD, fg=FG, anchor="w",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
        tk.Label(info, text="本地已安装（试衣间列表里没有这个皮肤）", bg=CARD,
                 fg=GRAY, anchor="w",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w")
        btns = tk.Frame(row, bg=CARD)
        btns.pack(side="right", padx=(4, 6), pady=4)
        if current:
            tk.Button(btns, text="使用中", state="disabled", bg="#2f353f",
                      fg=GRAY, disabledforeground=GRAY, relief="flat",
                      font=("Microsoft YaHei UI", 8)).pack(fill="x")
        else:
            self._button(btns, "使用",
                         lambda i=dir_name, d=display: self._use(i, d),
                         accent=True).pack(fill="x")
        if (slug := entry.get("slug") or "") and fitting_room_meta.skin_is_atlas(dir_name):
            self._action_button(btns, slug, display)
        self._button(btns, "删除",
                     lambda i=dir_name, d=display: self._delete(i, d)
                     ).pack(fill="x", pady=(4, 0))
        self._bind_wheel(row)

    def _set_row_state(self, skin_id):
        btn = self._row_buttons.get(skin_id)
        if btn is None:
            return
        label = self._row_labels.get(skin_id, "下载并换装")
        if skin_id == self._installing_id:
            text, enabled = (self._install_text or "准备中…"), False
        else:
            text, enabled = label, not self._busy
        try:
            btn.config(text=text, state="normal" if enabled else "disabled")
        except tk.TclError:
            pass

    def _action_button(self, btns, slug, display):
        self._button(btns, "生成动作…", lambda: self._open_action_dialog(
            slug, display)).pack(fill="x", pady=(4, 0))

    def _open_action_dialog(self, skin_id, display):
        dlg = getattr(self, "_action_dialog", None)
        if dlg is not None and dlg.winfo_exists():
            return dlg.lift()
        self._action_dialog = fitting_room_action_dialog.FittingRoomActionDialog(
            self, skin_id, display, self._effective_cfg(), on_done=self._on_actions_done)

    def _on_actions_done(self, dir_name, display):
        if self.app.cfg.get("pet_skin") == dir_name:
            self._switch_to(dir_name, display, f"已添加新动作并重新加载 {display}",
                            "已添加新动作，但重新加载皮肤失败")
        else:
            self._local = self._read_local()
            self._render(keep_scroll=True)
            self._status(f"已给 {display} 添加新动作，切到它即可播放", GREEN)

    # ---- 操作 ----
    def _install(self, skin):
        if self._busy or self._switching or self._closed:
            return
        self._busy = True
        self._installing_id = skin.id
        self._install_text = "正在下载…"
        for sid in self._row_buttons:
            self._set_row_state(sid)
        self._status(f"正在下载 {skin.display_name}…", ACCENT)
        gen = self._gen
        cfg = self._effective_cfg()

        def worker():
            try:
                self._queue.put(
                    ("install_progress", gen, skin.id, "正在下载皮肤包…"))
                data = fitting_room_client.download_bundle(cfg, skin.id)
                name, display = fitting_room_client.install_skin(
                    data,
                    progress=lambda msg: self._queue.put(
                        ("install_progress", gen, skin.id, msg)),
                    expected_sha256=skin.bundle_sha256 or None,
                    expected_bytes=skin.bundle_bytes or None,
                    source_updated_at=skin.updated_at or "")
            except Exception as exc:
                self._queue.put(
                    ("install_err", gen, skin.id, skin.display_name,
                     str(exc)))
            else:
                self._queue.put(("install_ok", gen, skin.id, name, display))

        threading.Thread(target=worker, daemon=True).start()

    def _switch_to(self, dir_name, display, done_text=None, fail_text=None):
        """切换皮肤（桌宠开着时异步）；完成后更新状态栏并刷新列表。"""
        if self._closed or self._busy or self._switching:
            return
        self._switching = True
        self._status(f"正在切换到 {display}…", ACCENT)
        self._render(keep_scroll=True)

        def done(ok, err):
            self._switching = False
            if self._closed:
                return
            try:
                self._local = self._read_local()
                self._render(keep_scroll=True)
                if ok:
                    self._status(done_text or f"已切换为 {display}", GREEN)
                    pet = getattr(self.app, "pet", None)
                    if pet is not None:
                        try:
                            pet._say("你好呀！", priority=2)
                        except Exception:
                            pass
                elif err:
                    self._status(f"{fail_text or '切换失败'}：{err}", P_ERROR)
                else:
                    self._status(fail_text or "切换失败，已保留原桌宠",
                                 P_ERROR)
            except tk.TclError:
                pass

        try:
            self.app.apply_skin(dir_name, on_done=done)
        except Exception as exc:
            self._switching = False
            self._status(f"切换失败：{exc}", P_ERROR)

    def _use(self, dir_name, display):
        if self._busy or self._switching:
            return
        self._switch_to(dir_name, display)

    def _delete(self, dir_name, display):
        if self._busy or self._switching:
            return
        if not messagebox.askyesno(
                "WorkTimer",
                f"删除本地皮肤「{display}」？\n\n"
                "只会删除电脑上的皮肤文件，不会影响试衣间网页里的记录。",
                parent=self):
            return
        try:
            fitting_room_client.uninstall(dir_name)
        except Exception as exc:
            self._status(str(exc), P_ERROR)
            return
        if self.app.cfg.get("pet_skin") == dir_name:
            self.app.apply_skin("")
        self._local = self._read_local()
        self._render()
        self._status(f"已删除 {display}", GRAY)

    # ---- 生命周期 ----
    def destroy(self):
        if self._closed:
            return
        self._closed = True
        self._gen += 1
        if self._poll_id:
            try:
                self.after_cancel(self._poll_id)
            except tk.TclError:
                pass
        self._poll_id = None
        super().destroy()