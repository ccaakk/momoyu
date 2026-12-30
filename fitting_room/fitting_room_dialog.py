# -*- coding: utf-8 -*-
"""fitting_room_dialog.py —— 试衣间桌宠窗口（Tk）

从桌宠右键菜单 / 设置页打开：
    已配置试衣间账号时打开即拉第一页（GET /api/pet/skins?limit=&offset=，默认每页 10 条）；
    「刷新」按已加载条数重拉前几页（不收回已展开的页数）；滚动到底或「加载更多」追加下一页
    缩略图在后台并行下载，每张完成即原地替换占位（不重建行、不等整批）
    列表里有生成中的皮肤时每 2 秒静默刷新前几页，全部完成后停止
    「下载并换装」提交到后台任务中心（关窗也继续，完成后自动安装并切换桌宠）
    「生成动作…」提交到后台任务中心（窗口存活时按任务记录显示状态）；「使用」「删除」本地皮肤
不做后台定时轮询之外（仅生成中皮肤）的网络访问；未配置账号时打开窗口只读本地已安装列表。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from tkinter import messagebox

import fitting_room.fitting_room_action_dialog as fitting_room_action_dialog  # 生成新动作对话框（Tk）
import fitting_room.fitting_room_client as fitting_room_client
import fitting_room.fitting_room_meta as fitting_room_meta  # 皮肤安装元数据（纯标准库）
import fitting_room.fitting_room_preview as fitting_room_preview  # 列表缩略图下载（纯标准库）
import fitting_room.fitting_room_skin_page as skin_page  # 分页查询与累积状态（纯标准库）
import fitting_room.fitting_room_skin_view as skin_view  # 缩略图/时间/大小展示辅助
import fitting_room.fitting_room_tasks as tasks  # 任务状态常量与进度纯函数
import core.window_policy as window_policy  # 窗口层级策略：普通表单不置顶

CARD = "#191e26"
BG = "#20242c"
FG = "#e8eaed"
ACCENT = "#4fc3f7"
GREEN = "#6ee7a0"
GRAY = "#8b93a1"
P_ERROR = "#ff8a80"
PREVIEW_WORKERS = 4      # 缩略图并行下载线程数
POLL_REFRESH_MS = 2000   # 生成中皮肤的静默轮询间隔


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
        self._switching = False
        self._center = getattr(app, "_fitting_tasks", None)  # 后台任务中心（可为 None）
        self._task_refresh_id = None                        # 任务变化合并刷新定时器
        self._seen_install_ids = (tasks.finished_install_ids(
            self._center.snapshot()) if self._center is not None else set())
        self._state = skin_page.SkinListState()  # 服务器皮肤分页累积状态
        self._local = []       # 本地已安装的试衣间皮肤
        self._row_buttons = {}  # skin id -> 下载/更新按钮
        self._row_labels = {}   # skin id -> 按钮默认文案
        self._thumb_labels = {}  # skin id -> 缩略图/占位 Label（原地换图）
        self._preview_photos = {}  # skin id -> 列表缩略图 PhotoImage（保持引用）
        self._preview_cfg = None   # 本次刷新用的配置，供缩略图后台线程复用
        self._preview_pool = None  # 缩略图并行下载线程池
        self._loading_more = False
        self._poll_refresh_id = None  # 生成中皮肤的静默轮询定时器
        self._loaded = False

        self.title("WorkTimer 试衣间桌宠")
        self.configure(bg=BG, padx=14, pady=10)
        self.resizable(False, False)
        window_policy.make_normal_window(self)
        self._build_ui()
        self.geometry("620x500")
        window_policy.place_centered(self, width=620, height=500,
                                     avoid=window_policy.avoid_windows(app))

        self._poll_id = self.after(80, self._poll)
        if self._center is not None:
            self._center.add_listener(self._on_tasks_changed)
        self._local = self._read_local()
        self._render()
        self._auto_refresh_on_open()

    def _build_ui(self) -> None:
        """顶部按钮栏、滚动列表画布、底部分页/状态栏与底部说明。"""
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
        tk.Button(top, text="任务", command=self._open_tasks,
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
        self.more_btn = tk.Button(nav, text="加载更多", command=self.load_more,
                                  bg="#3a4048", fg=FG, relief="flat",
                                  font=("Microsoft YaHei UI", 8))

        tk.Label(self, text="已配置试衣间时打开即加载列表（每页 10 条，滚动到底或点"
                            "「加载更多」取下一页），皮肤保存在 assets/pets/ 下。",
                 bg=BG, fg=GRAY, font=("Microsoft YaHei UI", 7)).pack(
                     anchor="w", pady=(6, 0))

    # ---- 小部件 ----
    @staticmethod
    def _button(parent, text, command, accent=False):
        return tk.Button(
            parent, text=text, command=command, relief="flat",
            bg=ACCENT if accent else "#3a4048",
            fg="#111" if accent else FG,
            font=("Microsoft YaHei UI", 8, "bold" if accent else "normal"),
            padx=6, pady=2)

    def _auto_refresh_on_open(self):
        """已配置试衣间（地址合法且有令牌）时打开窗口即拉第一页；否则提示点刷新。"""
        cfg = self._effective_cfg()
        if not str(cfg.get("token") or "").strip():
            self._status("点「刷新」获取服务器上的皮肤列表", GRAY)
            return
        try:
            fitting_room_client.validate_base_url(cfg.get("base_url"))
        except fitting_room_client.FittingRoomError as exc:
            self._status(str(exc), P_ERROR)
            return
        self.refresh()

    def _on_wheel(self, event):
        try:
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        except tk.TclError:
            return
        self._maybe_load_more_on_scroll()

    def _maybe_load_more_on_scroll(self):
        """滚动到底时自动加载下一页（有更多且未在加载中才触发）。"""
        if not self._state.has_more or self._loading_more:
            return
        try:
            _, bottom = self.canvas.yview()
        except tk.TclError:
            return
        if bottom >= 0.999:
            self.load_more()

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
        if not self._closed:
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

    # ---- 刷新 / 分页 ----
    def refresh(self):
        """重拉第一页：保留已展开的条数（不收回已加载页）与已有缩略图。"""
        if self._closed:
            return
        self._gen += 1
        gen = self._gen
        limit = self._state.refresh_limit()
        self._loaded = False
        self._loading_more = False
        self._state.reset()
        self._sync_more_btn()
        self._local = self._read_local()
        self._render()
        self._status("正在刷新列表…", ACCENT)
        self._request_page(gen, limit, 0, append=False)

    def load_more(self):
        """追加下一页皮肤（按钮或滚到底触发）；加载失败保留已加载列表。"""
        st = self._state
        if self._closed or self._loading_more or not st.has_more:
            return
        self._loading_more = True
        self._sync_more_btn()
        self._request_page(self._gen, skin_page.SKIN_PAGE_SIZE,
                           len(st.skins), append=True)

    def _request_page(self, gen, limit, offset, append, silent=False):
        """后台请求一页皮肤并把结果投入队列（_handle 按 gen 校验是否过期）。"""
        cfg = self._effective_cfg()
        self._preview_cfg = cfg

        def worker():
            try:
                page = skin_page.list_skins_page(cfg, limit=limit,
                                                 offset=offset)
            except fitting_room_client.FittingRoomError as exc:
                self._queue.put(("page", gen, append, silent, None,
                                 str(exc)))
            except Exception:
                self._queue.put(("page", gen, append, silent, None,
                                 "刷新失败，请稍后再试。"))
            else:
                self._queue.put(("page", gen, append, silent, page, ""))

        threading.Thread(target=worker, daemon=True).start()

    def _start_previews(self, gen, skins):
        """并行按 previewUrl 取缩略图；每张完成即回传，某张失败只影响该张占位。"""
        targets = [s for s in skins
                   if s.status == "succeeded" and s.preview_path
                   and s.id not in self._preview_photos]
        if not targets:
            return
        cfg = self._preview_cfg
        if self._preview_pool is None:
            self._preview_pool = ThreadPoolExecutor(
                max_workers=PREVIEW_WORKERS)

        def fetch(skin):
            if gen != self._gen:
                return
            try:
                data = fitting_room_preview.download_preview(cfg, skin)
            except Exception:
                return
            if gen == self._gen:
                self._queue.put(("preview", gen, skin.id, data))

        for skin in targets:
            try:
                self._preview_pool.submit(fetch, skin)
            except RuntimeError:
                break

    def _apply_page(self, gen, append, silent, page, err):
        """应用一页结果：更新列表/缩略图/状态栏，并按生成中状态调度静默轮询。"""
        if append:
            self._loading_more = False
        if err:
            self._sync_more_btn()
            if not append and not silent:
                self._loaded = True
                self._state.reset()
                self._local = self._read_local()
                self._render()
                self._status(f"刷新失败：{err}", P_ERROR)
            elif not silent:
                self._status(f"加载更多失败：{err}", P_ERROR)
            if silent:
                self._schedule_poll(gen)
            return
        fresh = self._state.apply(page, append=append)
        self._loaded = True
        self._prune_previews()
        self._local = self._read_local()
        self._render(keep_scroll=(append or silent))
        self._start_previews(gen, fresh)
        self._sync_more_btn()
        if not silent:
            self._update_list_status()
        self._schedule_poll(gen)

    def _update_list_status(self):
        """状态栏显示总数与已加载数（分页后未加载完时带「已加载 X 个」）。"""
        skins = self._state.skins
        if not skins:
            self._status("还没有桌宠皮肤", GRAY)
            return
        total = self._state.total
        loaded = len(skins)
        text = (f"共 {total} 个皮肤" if loaded >= total
                else f"共 {total} 个皮肤，已加载 {loaded} 个")
        self._status(text, GREEN)

    def _prune_previews(self):
        """丢掉已不在当前列表里的缩略图缓存（仍在列表里的刷新后立刻可见）。"""
        ids = {s.id for s in self._state.skins}
        for skin_id in list(self._preview_photos):
            if skin_id not in ids:
                del self._preview_photos[skin_id]

    def _apply_preview(self, skin_id, data):
        """解码一张缩略图并原地替换该行的占位 Label（不重建行、不跳滚动）。"""
        if skin_id not in {s.id for s in self._state.skins}:
            return
        photo = skin_view.preview_photo(data, self)
        if photo is None:
            return
        self._preview_photos[skin_id] = photo
        lbl = self._thumb_labels.get(skin_id)
        if lbl is not None:
            try:
                lbl.config(image=photo, text="")
            except tk.TclError:
                pass

    def _sync_more_btn(self):
        """底部「加载更多（剩余 N）」按钮的显隐与文案/可用状态。"""
        btn = self.more_btn
        if not self._state.has_more:
            btn.pack_forget()
            return
        text = ("加载中…" if self._loading_more
                else f"加载更多（剩余 {self._state.remaining}）")
        state = "disabled" if self._loading_more else "normal"
        try:
            btn.config(text=text, state=state)
            if not btn.winfo_ismapped():
                btn.pack(side="right", padx=(0, 6))
        except tk.TclError:
            pass

    # ---- 静默轮询（仅列表里有生成中皮肤时） ----
    def _schedule_poll(self, gen):
        """有生成中皮肤才安排下一次静默刷新；没有则停掉定时器。"""
        if self._poll_refresh_id:
            try:
                self.after_cancel(self._poll_refresh_id)
            except tk.TclError:
                pass
            self._poll_refresh_id = None
        if self._closed or not self._state.needs_poll():
            return
        try:
            self._poll_refresh_id = self.after(
                POLL_REFRESH_MS, lambda: self._poll_refresh(gen))
        except tk.TclError:
            self._poll_refresh_id = None

    def _poll_refresh(self, gen):
        """静默重拉前几页（保留已展开页数与滚动位置，不改状态栏文字）。"""
        self._poll_refresh_id = None
        if self._closed or gen != self._gen:
            return
        if not self._state.needs_poll():
            return
        if self._loading_more:
            self._schedule_poll(gen)
            return
        self._request_page(gen, self._state.refresh_limit(), 0,
                           append=False, silent=True)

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
        if kind == "preview":
            _, gen, skin_id, data = msg
            if gen == self._gen and not self._closed:
                self._apply_preview(skin_id, data)
            return
        if kind == "page":
            _, gen, append, silent, page, err = msg
            if gen != self._gen or self._closed:
                self._loading_more = False
                return
            self._apply_page(gen, append, silent, page, err)

    # ---- 行渲染 ----
    def _render(self, keep_scroll=False):
        """重画皮肤行；keep_scroll=True 时保持当前滚动位置（安装/更新后不跳顶）。"""
        top = self.canvas.yview()[0] if keep_scroll else 0.0
        for widget in self.rows.winfo_children():
            widget.destroy()
        self._row_buttons = {}
        self._row_labels = {}
        self._thumb_labels = {}
        skins = self._state.skins
        server_ids = {s.id for s in skins}
        for skin in skins:
            self._build_server_row(skin)
        for entry in self._local:
            slug = entry.get("slug") or ""
            if slug and slug in server_ids:
                continue
            self._build_local_row(entry)
        if not skins and not self._local:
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
        status = skin_view.STATUS_LABELS.get(
            skin.status, skin.status or "未知状态")
        parts = [status]
        if skin.slot_label:
            parts.append(skin.slot_label)
        summary = skin.action_summary()
        if summary:
            parts.append(summary)
        updated = skin_view.fmt_time(skin.updated_at)
        if updated:
            parts.append(f"更新 {updated}")
        size = skin_view.fmt_size(skin.bundle_bytes)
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
        holder = tk.Frame(row, bg=CARD, width=skin_view.PREVIEW_W,
                          height=skin_view.PREVIEW_H)
        holder.pack(side="left", padx=(8, 0), pady=4)
        holder.pack_propagate(False)
        photo = self._preview_photos.get(skin_id)
        if photo is not None:
            lbl = tk.Label(holder, image=photo, bg=CARD)
        else:
            lbl = tk.Label(holder, text="暂无\n预览", bg=CARD, fg=GRAY,
                           justify="center",
                           font=("Microsoft YaHei UI", 7))
        lbl.pack(expand=True)
        self._thumb_labels[skin_id] = lbl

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
        task = (tasks.active_install_task(self._center.snapshot(), skin_id)
                if self._center is not None else None)
        if task is not None:
            text, enabled = tasks.install_task_text(task), False
        else:
            text, enabled = label, not self._switching
        try:
            btn.config(text=text, state="normal" if enabled else "disabled")
        except tk.TclError:
            pass

    # ---- 后台任务中心联动 ----

    def _on_tasks_changed(self):
        """任务中心通知变化：合并到 after_idle 刷新行按钮与完成状态。"""
        if self._closed or self._task_refresh_id is not None:
            return
        try:
            self._task_refresh_id = self.after_idle(self._apply_task_update)
        except tk.TclError:
            self._task_refresh_id = None

    def _apply_task_update(self):
        """刷新行按钮状态；新结束的安装任务更新列表与状态栏。"""
        self._task_refresh_id = None
        if self._closed or self._center is None:
            return
        try:
            fresh = tasks.pop_new_finished_installs(self._center.snapshot(),
                                                    self._seen_install_ids)
            for task in fresh:
                if task.status == "succeeded":
                    self._local = self._read_local()
                    self._render(keep_scroll=True)
                    display = task.result_display or task.display_name
                    self._status(f"已下载并安装 {display}", GREEN)
                elif task.status == "failed":
                    self._status(f"下载失败：{task.error or '请稍后再试。'}",
                                 P_ERROR)
            for sid in self._row_buttons:
                self._set_row_state(sid)
            if fresh:
                self._sync_more_btn()
        except tk.TclError:
            pass

    def _require_center(self):
        """后台任务中心；未初始化时在状态栏提示并返回 None。"""
        if self._center is not None:
            return self._center
        self._status("后台任务中心未初始化，请重启 WorkTimer 后再试。", P_ERROR)
        return None

    def _open_tasks(self):
        """顶部「任务」按钮：打开试衣间后台任务窗口。"""
        center = self._require_center()
        if callable(getattr(center, "open_dialog", None)):
            center.open_dialog()

    def _action_button(self, btns, slug, display):
        self._button(btns, "生成动作…", lambda: self._open_action_dialog(
            slug, display)).pack(fill="x", pady=(4, 0))

    def _open_action_dialog(self, skin_id, display):
        dlg = getattr(self, "_action_dialog", None)
        if dlg is not None and dlg.winfo_exists():
            return dlg.lift()
        center = self._require_center()
        if center is None:
            return
        self._action_dialog = fitting_room_action_dialog.FittingRoomActionDialog(
            self, skin_id, display, center)

    # ---- 操作 ----
    def _install(self, skin):
        """「下载并换装」：提交到后台任务中心（switch=True，关窗也继续）。"""
        if self._switching or self._closed:
            return
        center = self._require_center()
        if center is None:
            return
        try:
            center.submit_install(skin, switch=True)
        except Exception as exc:  # noqa: BLE001 - 中文错误直接展示
            self._status(f"下载失败：{exc}", P_ERROR)
            return
        self._status(f"已加入后台任务：下载并换装 {skin.display_name}"
                     "（关闭窗口也会继续）", ACCENT)
        self._set_row_state(skin.id)

    def _switch_to(self, dir_name, display, done_text=None, fail_text=None):
        """切换皮肤（桌宠开着时异步）；完成后更新状态栏并刷新列表。"""
        if self._closed or self._switching:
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
        if self._switching:
            return
        self._switch_to(dir_name, display)

    def _delete(self, dir_name, display):
        if self._switching:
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
        if self._center is not None:
            try:
                self._center.remove_listener(self._on_tasks_changed)
            except Exception:  # noqa: BLE001
                pass
        for attr in ("_poll_id", "_poll_refresh_id", "_task_refresh_id"):
            after_id = getattr(self, attr, None)
            if after_id:
                try:
                    self.after_cancel(after_id)
                except tk.TclError:
                    pass
            setattr(self, attr, None)
        pool = self._preview_pool
        self._preview_pool = None
        if pool is not None:
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
        super().destroy()