# -*- coding: utf-8 -*-
"""设置窗口（多页签）：左侧导航 + 右侧滚动页面 + 底部保存 / 取消。

从 work_timer.py 拆出并改版：7 个页签（工作时间 / 薪资 / 桌宠 / AI 接入 / Agent 联动 /
试衣间 / 关于）。页面内容在 settings_pages / settings_agent，动作与异步任务在
settings_ops，校验与配置合并（纯逻辑）在 settings_save，视觉主题在 settings_theme。
依赖 FloatingWindow（dlg.app：cfg / apply_config / _pet_meta / _agent_watch / pet）。
"""

from __future__ import annotations

import queue
import tkinter as tk
from tkinter import messagebox, ttk

import settings.settings_agent as settings_agent  # Agent 联动页（含钩子安装 / 钩子状态刷新）
import settings.settings_ops as settings_ops  # 动作与异步任务（测试连接 / 更新 / 碎碎念）
import settings.settings_pages as settings_pages  # 其余页签内容
import settings.settings_save as settings_save  # 校验与配置合并（纯逻辑）
import settings.settings_theme as theme  # 配色与控件工厂
import version  # 应用版本号
import core.window_policy as window_policy  # 窗口层级策略：普通表单不置顶、二级窗口居中避让

# 左侧导航：页签 key 与标题（顺序即显示顺序）
NAV_ITEMS = (
    ("work", "工作时间"),
    ("pay", "薪资"),
    ("pet", "桌宠"),
    ("ai", "AI 接入"),
    ("agent", "Agent 联动"),
    ("fitting", "试衣间"),
    ("about", "关于"),
)
SIDEBAR_WIDTH = 150
# destroy 时需要取消的轮询定时器属性名
POLL_ATTRS = ("_ai_test_poll", "_fitting_poll", "_mind_poll",
              "_update_poll")


def collect_fields(dlg) -> dict:
    """从各页签的 Tk 变量收集字段 dict（纯值），交给 settings_save.build_new_config 校验。"""
    weekend = dlg.weekend_var.get()
    return {
        "pay_mode": "hourly" if dlg.mode_var.get() == "时薪" else "monthly",
        "monthly_salary": dlg.monthly_var.get(),
        "hourly_salary": dlg.hourly_var.get(),
        "work_start": dlg.start_var.get(),
        "work_end": dlg.end_var.get(),
        "lunch_start": dlg.lunch1_var.get(),
        "lunch_end": dlg.lunch2_var.get(),
        "weekend_mode": "single" if "单休" in weekend else "double",
        "rest_day": "sat" if "休周六" in weekend else "sun",
        "payday": dlg.payday_var.get(),
        "use_holiday_api": bool(dlg.api_var.get()),
        "reminder_enabled": bool(dlg.reminder_var.get()),
        "reminder_interval_min": dlg.reminder_interval_var.get(),
        "ai": {
            "enabled": bool(dlg.ai_enabled_var.get()),
            "provider": dlg.ai_provider_var.get(),
            "base_url": dlg.ai_base_var.get(),
            "model": dlg.ai_model_var.get(),
            "api_key": dlg.ai_key_var.get(),
            "timeout_s": dlg.ai_timeout_var.get(),
            "chat_reply_length": dlg.ai_reply_length_var.get(),
        },
        "mind": {
            "enabled": bool(dlg.mind_enabled_var.get()),
            "ai_heartbeat_enabled": bool(dlg.mind_heartbeat_var.get()),
            "heartbeat_per_day": dlg.mind_heartbeat_day_var.get(),
            "heartbeat_idle_min": dlg.mind_idle_var.get(),
            "thought_interval_s": dlg.mind_thought_interval_var.get(),
            "quiet_start": dlg.mind_quiet_start_var.get(),
            "quiet_end": dlg.mind_quiet_end_var.get(),
            "auto_pool_supplement": bool(dlg.mind_supplement_var.get()),
            "pool_cooldown_min": dlg.mind_pool_cooldown_var.get(),
        },
        "fitting_room": {
            "base_url": dlg.fitting_base_var.get(),
            "token": dlg.fitting_token_var.get(),
            "auto_update_check": bool(dlg.fitting_auto_update_var.get()),
            "auto_update_check_hours": dlg.fitting_auto_update_hours_var.get(),
        },
        "agent_watch": {
            "enabled": bool(dlg.agent_enabled_var.get()),
            "confirm": bool(dlg.agent_confirm_var.get()),
            "style": dlg.agent_style_var.get(),
        },
    }


class SettingsDialog(tk.Toplevel):
    """设置窗口：左侧 7 个页签导航，右侧为当前页签的卡片内容，底部保存 / 取消。

    模态（grab_set）；普通窗口不置顶，可被其它应用覆盖。所有页面在打开时一次性建好（变量跨页共享、输入不丢），
    切换页签只做 pack / pack_forget；保存失败弹窗提示且不关闭，成功则 apply_config 并关闭。
    """

    def __init__(self, app, tab: str = ""):
        super().__init__(app.root)
        self.app = app
        self._updating = False   # 防 trace 递归：写折算值时抑制回调
        self._active = ""
        self._pages: dict[str, tk.Frame] = {}
        self._nav: dict[str, tuple] = {}
        self._ai_queue = queue.Queue()
        self._fitting_queue = queue.Queue()
        self._update_queue = queue.Queue()
        self._mind_queue = queue.Queue()
        self._ai_test_poll = None
        self._fitting_poll = None
        self._update_poll = None
        self._mind_poll = None
        self._ai_testing = False
        self._fitting_testing = False
        self._update_checking = False
        self._mind_busy = False
        self._ai_edit_widgets: list = []

        self.title("WorkTimer 设置")
        self.configure(bg=theme.BG)
        self.resizable(False, False)
        window_policy.make_normal_window(self)
        theme.setup_styles(self)
        sc_w, sc_h = self.winfo_screenwidth(), self.winfo_screenheight()
        width, height = min(680, sc_w - 80), min(640, sc_h - 120)
        self.geometry(f"{width}x{height}")
        self._build_layout()
        self._build_pages()
        self.bind("<Escape>", lambda _e: self.destroy())
        self._show_page(tab or getattr(app, "_settings_tab", "work"))
        window_policy.place_centered(self, width=width, height=height,
                                     avoid=window_policy.avoid_windows(app))
        try:
            self.grab_set()
        except tk.TclError:
            pass

    # ---- 布局 ----
    def _build_layout(self) -> None:
        """底部操作条 + 左侧导航栏 + 右侧滚动内容区（单个 Canvas 承载所有页面）。"""
        footer = tk.Frame(self, bg=theme.PANEL)
        footer.pack(side="bottom", fill="x")
        tk.Frame(footer, bg=theme.BORDER, height=1).pack(fill="x")
        inner = tk.Frame(footer, bg=theme.PANEL)
        inner.pack(fill="x", padx=16, pady=10)
        tk.Label(inner, text="修改后点「保存」生效", bg=theme.PANEL,
                 fg=theme.MUTED, font=theme.FONT_SMALL).pack(side="left")
        theme.flat_button(inner, "保存", self._save,
                          kind="primary").pack(side="right")
        theme.flat_button(inner, "取消", self.destroy).pack(
            side="right", padx=(0, 8))

        main = tk.Frame(self, bg=theme.BG)
        main.pack(fill="both", expand=True)
        sidebar = tk.Frame(main, bg=theme.PANEL, width=SIDEBAR_WIDTH)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        self._build_sidebar(sidebar)
        tk.Frame(main, bg=theme.BORDER, width=1).pack(side="left", fill="y")
        host = tk.Frame(main, bg=theme.BG)
        host.pack(side="left", fill="both", expand=True)
        self._canvas = tk.Canvas(host, bg=theme.BG, highlightthickness=0, bd=0)
        self._canvas.pack(side="left", fill="both", expand=True)
        vbar = ttk.Scrollbar(host, orient="vertical",
                             style="wt.Vertical.TScrollbar",
                             command=self._canvas.yview)
        vbar.pack(side="right", fill="y")
        self._canvas.configure(yscrollcommand=vbar.set)
        self._holder = tk.Frame(self._canvas, bg=theme.BG)
        self._holder_win = self._canvas.create_window(
            (0, 0), window=self._holder, anchor="nw")
        self._holder.bind(
            "<Configure>",
            lambda _e: self._canvas.configure(
                scrollregion=self._canvas.bbox("all")))
        self._canvas.bind(
            "<Configure>",
            lambda e: self._canvas.itemconfigure(self._holder_win, width=e.width))
        self._canvas.bind("<MouseWheel>", self._on_wheel)

    def _build_sidebar(self, sidebar: tk.Frame) -> None:
        """左侧导航：标题 + 7 个页签项（选中态 ACCENT 竖条 / 文字，悬停变色）+ 底部版本号。"""
        tk.Label(sidebar, text="设置", bg=theme.PANEL, fg=theme.FG,
                 font=(theme.FONT_FAMILY, 12, "bold"), anchor="w").pack(
                     fill="x", padx=16, pady=(14, 10))
        for key, label in NAV_ITEMS:
            item = tk.Frame(sidebar, bg=theme.PANEL, cursor="hand2")
            item.pack(fill="x", pady=1)
            bar = tk.Frame(item, bg=theme.PANEL, width=3)
            bar.pack(side="left", fill="y")
            lbl = tk.Label(item, text=label, bg=theme.PANEL, fg=theme.MUTED,
                           font=theme.FONT_BODY, anchor="w", padx=13, pady=7,
                           cursor="hand2")
            lbl.pack(side="left", fill="x", expand=True)
            for widget in (item, bar, lbl):
                widget.bind("<Button-1>", lambda _e, k=key: self._show_page(k))
            for widget in (item, lbl):
                widget.bind("<Enter>",
                            lambda _e, k=key: self._nav_hover(k, True))
                widget.bind("<Leave>",
                            lambda _e, k=key: self._nav_hover(k, False))
            self._nav[key] = (item, bar, lbl)
        tk.Label(sidebar, text=f"v{version.APP_VERSION}", bg=theme.PANEL,
                 fg=theme.MUTED, font=theme.FONT_SMALL, anchor="w").pack(
                     side="bottom", fill="x", padx=16, pady=12)

    def _nav_hover(self, key: str, on: bool) -> None:
        """非当前页签悬停时文字与底色提亮。"""
        if key == self._active or key not in self._nav:
            return
        item, _bar, lbl = self._nav[key]
        color = theme.HOVER if on else theme.PANEL
        item.config(bg=color)
        lbl.config(bg=color)

    def _build_pages(self) -> None:
        """一次性构建全部页签内容（跨页共享变量、trace 与置灰逻辑才安全）。"""
        builders = {
            "work": settings_pages.build_work_page,
            "pay": settings_pages.build_pay_page,
            "pet": settings_pages.build_pet_page,
            "ai": settings_pages.build_ai_page,
            "agent": settings_agent.build_agent_page,
            "fitting": settings_pages.build_fitting_page,
            "about": settings_pages.build_about_page,
        }
        for key, _label in NAV_ITEMS:
            page = tk.Frame(self._holder, bg=theme.BG)
            builders[key](self, page)
            self._pages[key] = page
        self._bind_wheel(self._holder)

    def _bind_wheel(self, widget: tk.Misc) -> None:
        """给内容区内所有控件绑定滚轮滚动（悬停在任何子控件上都能滚）。"""
        widget.bind("<MouseWheel>", self._on_wheel)
        for child in widget.winfo_children():
            self._bind_wheel(child)

    def _on_wheel(self, event) -> str:
        """设置内容区滚轮：内容未超出时不动，避免无意义的抖动。"""
        try:
            bbox = self._canvas.bbox("all")
            if not bbox or bbox[3] - bbox[1] <= self._canvas.winfo_height():
                return "break"
            self._canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        except tk.TclError:
            return "break"
        return "break"

    def _show_page(self, key: str) -> None:
        """切换页签：旧页 pack_forget、新页 pack，滚动回顶部并记住上次页签。"""
        if key not in self._pages:
            key = NAV_ITEMS[0][0]
        if key == self._active:
            return
        if self._active in self._pages:
            self._pages[self._active].pack_forget()
        self._pages[key].pack(fill="x", padx=18, pady=(14, 6))
        self._active = key
        for k, (item, bar, lbl) in self._nav.items():
            if k == key:
                item.config(bg=theme.HOVER)
                lbl.config(bg=theme.HOVER, fg=theme.ACCENT)
                bar.config(bg=theme.ACCENT)
            else:
                item.config(bg=theme.PANEL)
                lbl.config(bg=theme.PANEL, fg=theme.MUTED)
                bar.config(bg=theme.PANEL)
        self._canvas.yview_moveto(0)
        self.app._settings_tab = key
        if key == "agent":
            settings_agent.refresh_agent_hooks(self)

    # ---- 动作 / 保存 / 关闭 ----
    def _sync_mode_fields(self) -> None:
        """按薪资模式切可编辑性（实现见 settings_ops）。"""
        settings_ops.sync_mode_fields(self)

    def _update_tip(self) -> None:
        """刷新薪资折算提示（实现见 settings_ops）。"""
        settings_ops.update_tip(self)

    def _save(self) -> None:
        """收集字段 → settings_save 校验合并 → apply_config 并关闭；失败弹窗且保持打开。"""
        new_cfg, err = settings_save.build_new_config(
            collect_fields(self), self.app.cfg)
        if new_cfg is None:
            messagebox.showwarning("WorkTimer", err, parent=self)
            return
        self.app.apply_config(new_cfg)
        self.destroy()

    def destroy(self) -> None:
        """关闭前取消所有进行中的轮询定时器，避免对已销毁控件 after 回调。"""
        for attr in POLL_ATTRS:
            poll_id = getattr(self, attr, None)
            if poll_id is None:
                continue
            try:
                self.after_cancel(poll_id)
            except tk.TclError:
                pass
            setattr(self, attr, None)
        super().destroy()


__all__ = [
    "NAV_ITEMS",
    "SIDEBAR_WIDTH",
    "collect_fields",
    "SettingsDialog",
]