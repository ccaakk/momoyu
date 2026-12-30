# -*- coding: utf-8 -*-
"""设置窗口各页签内容：工作时间 / 薪资 / 桌宠 / AI 接入 / 试衣间 / 关于。

build_*_page(dlg, parent) 在 parent 内用 settings_theme 的卡片与控件工厂摆好各行，
并创建 Tk 变量挂到 dlg 上（变量名与 settings_dialog._fields / settings_ops 读取的名字一致）。
Agent 联动页在 settings_agent.py（需要钩子安装逻辑）。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import fitting_room.fitting_room_client as fitting_room_client  # 试衣间配置归一化
import pet.pet_ai as pet_ai  # AI 预设与回复长度常量
import pet.pet_mind as pet_mind  # 心智配置与碎碎念间隔范围
import settings.settings_ops as settings_ops  # 页面按钮动作（测试连接 / 更新 / 碎碎念等）
import settings.settings_theme as theme  # 配色与控件工厂
import version  # 应用版本号


def _radios(parent: tk.Misc, var: tk.Variable, values) -> None:
    """一组扁平暗色单选按钮（卡片内水平排列）。"""
    for text in values:
        ttk.Radiobutton(parent, text=text, variable=var, value=text,
                        style="wt.TRadiobutton").pack(side="left", padx=(0, 12))


def _weekend_text(cfg: dict) -> str:
    """配置 → 休息制度单选项文案（与保存时的反向映射一致）。"""
    if cfg.get("weekend_mode") != "single":
        return "双休"
    return "单休（休周六）" if cfg.get("rest_day") == "sat" else "单休（休周日）"


# ---------------------------------------------------------------- 工作时间

def build_work_page(dlg, parent) -> None:
    """工作时间页：考勤制度（休息制度 / 上下班 / 午休 / 节假日）+ 健康提醒。"""
    c = dlg.app.cfg
    body = theme.card(parent, "考勤制度",
                      "时间格式 HH:MM，支持非 8 小时制；休息制度决定月计薪天数。")
    host = theme.field_row(body, "休息制度")
    dlg.weekend_var = tk.StringVar(value=_weekend_text(c))
    _radios(host, dlg.weekend_var, ["双休", "单休（休周日）", "单休（休周六）"])

    host = theme.field_row(body, "上班时间")
    dlg.start_var = tk.StringVar(value=c["work_start"])
    theme.input(host, dlg.start_var, 8)

    host = theme.field_row(body, "下班时间")
    dlg.end_var = tk.StringVar(value=c["work_end"])
    theme.input(host, dlg.end_var, 8)

    host = theme.field_row(body, "午休时间")
    dlg.lunch1_var = tk.StringVar(value=c["lunch_start"])
    dlg.lunch2_var = tk.StringVar(value=c["lunch_end"])
    theme.input(host, dlg.lunch1_var, 6)
    tk.Label(host, text="~", bg=theme.PANEL, fg=theme.MUTED).pack(
        side="left", padx=4)
    theme.input(host, dlg.lunch2_var, 6)

    dlg.api_var = tk.BooleanVar(value=bool(c["use_holiday_api"]))
    ttk.Checkbutton(body, text="启用节假日 API（自动判断工作日 / 调休 / 节假日）",
                    variable=dlg.api_var, style="wt.TCheckbutton").pack(
                        anchor="w", pady=(6, 0))

    body = theme.card(parent, "健康提醒", "仅上班时段生效；到点弹窗会叫醒打瞌睡的桌宠。")
    host = theme.field_row(body, "提醒")
    dlg.reminder_var = tk.BooleanVar(value=bool(c.get("reminder_enabled", True)))
    ttk.Checkbutton(host, text="启用，每", variable=dlg.reminder_var,
                    style="wt.TCheckbutton").pack(side="left")
    dlg.reminder_interval_var = tk.StringVar(
        value=str(c.get("reminder_interval_min", 60)))
    theme.spin(host, dlg.reminder_interval_var, 5, 240, 5)
    theme.suffix(host, "分钟")


# ---------------------------------------------------------------- 薪资

def build_pay_page(dlg, parent) -> None:
    """薪资页：计薪方式 / 月薪 / 时薪 + 折算提示 + 发薪日。"""
    c = dlg.app.cfg
    body = theme.card(parent, "薪资模式",
                      "不生效的那一栏只读显示折算值，保存时一并写入。")
    host = theme.field_row(body, "计薪方式")
    dlg.mode_var = tk.StringVar(
        value="月薪" if c["pay_mode"] == "monthly" else "时薪")
    _radios(host, dlg.mode_var, ["月薪", "时薪"])

    host = theme.field_row(body, "月薪（元/月）")
    dlg.monthly_var = tk.StringVar(value=str(c["monthly_salary"]))
    dlg.monthly_entry = theme.input(host, dlg.monthly_var, 12)

    host = theme.field_row(body, "时薪（元/小时）")
    dlg.hourly_var = tk.StringVar(value=str(c["hourly_salary"]))
    dlg.hourly_entry = theme.input(host, dlg.hourly_var, 12)

    theme.divider(body, pady=(10, 6))
    dlg.tip_lbl = tk.Label(body, fg=theme.MUTED, bg=theme.PANEL,
                           font=theme.FONT_SMALL, justify="left", anchor="w",
                           text="")
    dlg.tip_lbl.pack(fill="x")
    dlg._sync_mode_fields()
    # 时间 / 制度 / 薪资字段变动时刷新提示里的有效时薪
    for var in (dlg.start_var, dlg.end_var, dlg.lunch1_var, dlg.lunch2_var,
                dlg.weekend_var, dlg.monthly_var, dlg.hourly_var):
        var.trace_add("write", lambda *_: dlg._update_tip())
    dlg.mode_var.trace_add("write", lambda *_: dlg._sync_mode_fields())

    body = theme.card(parent, "发薪日", "小月自动取月末。")
    host = theme.field_row(body, "每月发薪日")
    dlg.payday_var = tk.StringVar(value=str(c.get("payday", 15)))
    theme.spin(host, dlg.payday_var, 1, 31, 5)
    theme.suffix(host, "日")


# ---------------------------------------------------------------- 桌宠

def _mind_heartbeat_rows(dlg, body, mind_cfg: dict) -> None:
    """低频 AI 情绪反馈开关 / 次数 / 空闲阈值，以及碎碎念自动补充与冷却。"""
    dlg.mind_heartbeat_var = tk.BooleanVar(
        value=bool(mind_cfg["ai_heartbeat_enabled"]))
    ttk.Checkbutton(
        body, text="启用低频 AI 情绪反馈（仅长时间空闲，每次 ≤120 tokens）",
        variable=dlg.mind_heartbeat_var,
        style="wt.TCheckbutton").pack(anchor="w", pady=(8, 0))
    host = theme.field_row(body, "情绪反馈")
    dlg.mind_heartbeat_day_var = tk.StringVar(
        value=str(mind_cfg["heartbeat_per_day"]))
    theme.spin(host, dlg.mind_heartbeat_day_var, 0, 10, 3)
    theme.suffix(host, "次/天 · 空闲")
    dlg.mind_idle_var = tk.StringVar(value=str(mind_cfg["heartbeat_idle_min"]))
    theme.spin(host, dlg.mind_idle_var, 1, 60, 3)
    theme.suffix(host, "分钟后")

    dlg.mind_supplement_var = tk.BooleanVar(
        value=bool(mind_cfg["auto_pool_supplement"]))
    ttk.Checkbutton(
        body, text="碎碎念不足时自动补充（每个时段独立冷却，用完后复用已用碎碎念）",
        variable=dlg.mind_supplement_var,
        style="wt.TCheckbutton").pack(anchor="w", pady=(8, 0))
    host = theme.field_row(body, "补充冷却")
    dlg.mind_pool_cooldown_var = tk.StringVar(
        value=str(mind_cfg["pool_cooldown_min"]))
    theme.spin(host, dlg.mind_pool_cooldown_var, 5, 180, 4)
    theme.suffix(host, "分钟/每个时段 · 每次约 1.2k tokens")


def _mind_pool_buttons(dlg, body) -> None:
    """生成碎碎念 / 重置心情好感按钮与状态标签（桌宠未打开时生成按钮置灰）。"""
    btns = tk.Frame(body, bg=theme.PANEL)
    btns.pack(fill="x", pady=(8, 0))
    pet_open = settings_ops.pet_window_open(dlg.app)
    dlg.mind_pool_btn = theme.flat_button(
        btns, "生成碎碎念…", lambda: settings_ops.generate_mind_pool(dlg))
    dlg.mind_pool_btn.pack(side="left")
    if not pet_open:
        dlg.mind_pool_btn.config(state="disabled")
    dlg.mind_reset_btn = theme.flat_button(
        btns, "重置心情 / 好感", lambda: settings_ops.reset_mind_state(dlg))
    dlg.mind_reset_btn.pack(side="left", padx=(8, 0))
    dlg.mind_status_lbl = tk.Label(btns, text="", bg=theme.PANEL,
                                   fg=theme.MUTED, font=theme.FONT_SMALL)
    dlg.mind_status_lbl.pack(side="left", padx=(10, 0))
    if not pet_open:
        dlg.mind_status_lbl.config(text="桌宠未打开，打开桌宠后才能生成碎碎念")


def build_pet_page(dlg, parent) -> None:
    """桌宠页：陪伴开关、碎碎念间隔 / 安静时段、心跳节奏与碎碎念池按钮。"""
    mind_cfg = pet_mind.clean_mind_config(dlg.app.cfg.get("mind"))
    body = theme.card(
        parent, "桌宠陪伴（大部分行为不消耗 Token）",
        "碎碎念按角色存入未用池，说过的进入已用回收池；保留 30 天、各最多 400 条；"
        "不足时只补充当前时段 + common（每次 10 条），每个时段独立冷却；用完后按最久未用"
        "顺序复用，最后使用内置台词。情绪反馈每次 ≤120 tokens；其余全部本地完成。")
    dlg.mind_enabled_var = tk.BooleanVar(value=bool(mind_cfg["enabled"]))
    ttk.Checkbutton(body, text="启用陪伴（心情 / 好感 / 碎碎念）",
                    variable=dlg.mind_enabled_var,
                    style="wt.TCheckbutton").pack(anchor="w")

    host = theme.field_row(body, "碎碎念")
    dlg.mind_thought_interval_var = tk.StringVar(
        value=str(mind_cfg["thought_interval_s"]))
    theme.spin(host, dlg.mind_thought_interval_var,
               pet_mind.THOUGHT_INTERVAL_MIN_S,
               pet_mind.THOUGHT_INTERVAL_MAX_S, 5)
    theme.suffix(host, "秒一次（10~3600）")

    host = theme.field_row(body, "安静时段")
    dlg.mind_quiet_start_var = tk.StringVar(value=mind_cfg["quiet_start"])
    theme.input(host, dlg.mind_quiet_start_var, 5)
    tk.Label(host, text="-", bg=theme.PANEL, fg=theme.MUTED).pack(
        side="left", padx=4)
    dlg.mind_quiet_end_var = tk.StringVar(value=mind_cfg["quiet_end"])
    theme.input(host, dlg.mind_quiet_end_var, 5)
    theme.suffix(host, "（不主动冒话）", padx=(6, 0))

    _mind_heartbeat_rows(dlg, body, mind_cfg)
    theme.divider(body, pady=(10, 6))
    _mind_pool_buttons(dlg, body)


# ---------------------------------------------------------------- AI 接入

def _ai_preset_row(dlg, body, ai: dict) -> None:
    """服务预设下拉（Menubutton，避免与 grab_set 冲突的 Combobox）与文档按钮。"""
    host = theme.field_row(body, "服务预设")
    dlg.ai_provider_var = tk.StringVar(value=ai["provider"])
    dlg.ai_preset_btn = tk.Menubutton(
        host, text="", width=16, bg=theme.INPUT, fg=theme.FG,
        activebackground=theme.HOVER, activeforeground=theme.FG, relief="flat",
        highlightthickness=0, font=theme.FONT_BODY)
    preset_menu = tk.Menu(dlg.ai_preset_btn, tearoff=0)
    for preset in pet_ai.provider_presets():
        preset_menu.add_command(
            label=preset.name,
            command=lambda p=preset: settings_ops.apply_ai_preset(dlg, p))
    dlg.ai_preset_btn.config(menu=preset_menu)
    dlg.ai_preset_btn.pack(side="left")
    dlg.ai_doc_btn = theme.flat_button(
        host, "文档", lambda: settings_ops.open_ai_docs(dlg))
    dlg.ai_doc_btn.pack(side="left", padx=(8, 0))


def _ai_key_row(dlg, body, ai: dict):
    """API Key 输入框（掩码）+ 显示切换复选框；返回复选框供置灰列表使用。"""
    host = theme.field_row(body, "API Key")
    dlg.ai_key_var = tk.StringVar(value=ai["api_key"])
    dlg.ai_key_entry = theme.input(host, dlg.ai_key_var, 22, show="*")
    dlg.ai_key_show_var = tk.BooleanVar(value=False)
    dlg.ai_key_show_chk = ttk.Checkbutton(
        host, text="显示", variable=dlg.ai_key_show_var,
        command=lambda: settings_ops.toggle_ai_key(dlg),
        style="wt.TCheckbutton")
    dlg.ai_key_show_chk.pack(side="left", padx=(8, 0))
    return dlg.ai_key_show_chk


def _ai_reply_row(dlg, body, ai: dict) -> None:
    """回复长度下拉（短 / 适中 / 详细）与篇幅说明。"""
    host = theme.field_row(body, "回复长度")
    dlg.ai_reply_length_var = tk.StringVar(value=ai["chat_reply_length"])
    dlg.ai_reply_btn = tk.Menubutton(
        host, text="", width=6, bg=theme.INPUT, fg=theme.FG,
        activebackground=theme.HOVER, activeforeground=theme.FG, relief="flat",
        highlightthickness=0, font=theme.FONT_BODY)
    reply_menu = tk.Menu(dlg.ai_reply_btn, tearoff=0)
    for key in pet_ai.CHAT_REPLY_LENGTHS:
        reply_menu.add_command(
            label=pet_ai.CHAT_REPLY_LENGTH_LABELS[key],
            command=lambda k=key: settings_ops.set_ai_reply_length(dlg, k))
    dlg.ai_reply_btn.config(menu=reply_menu)
    dlg.ai_reply_btn.pack(side="left")
    theme.suffix(host, "短 2~4 句 / 适中 150~400 字 / 详细 400~900 字",
                 padx=(8, 0))


def _ai_test_row(dlg, body, ai: dict) -> None:
    """超时秒数 + 测试连接按钮与结果标签。"""
    host = theme.field_row(body, "超时与测试")
    dlg.ai_timeout_var = tk.StringVar(value=str(ai["timeout_s"]))
    dlg.ai_timeout_spin = theme.spin(host, dlg.ai_timeout_var, 5, 60, 4)
    theme.suffix(host, "秒", padx=(4, 10))
    dlg.ai_test_btn = theme.flat_button(
        host, "测试连接", lambda: settings_ops.test_ai(dlg))
    dlg.ai_test_btn.pack(side="left")
    dlg.ai_test_lbl = tk.Label(host, text="", bg=theme.PANEL, fg=theme.MUTED,
                               font=theme.FONT_SMALL)
    dlg.ai_test_lbl.pack(side="left", padx=(10, 0))


def build_ai_page(dlg, parent) -> None:
    """AI 接入页（可选，OpenAI 兼容）：总开关、预设、地址、模型、Key、回复长度与测试。"""
    ai = pet_ai.clean_ai_config(dlg.app.cfg.get("ai"))
    body = theme.card(
        parent,
        hint="API Key 以明文保存在本机 worktimer_config.json；建议使用专用 Key，"
             "或用环境变量 WORKTIMER_AI_API_KEY 覆盖。未勾选总开关时整块置灰。")
    head = theme.card_head(body, "AI 接入（可选）")
    dlg.ai_enabled_var = tk.BooleanVar(value=bool(ai["enabled"]))
    dlg.ai_enabled_chk = ttk.Checkbutton(
        head, text="启用 AI（总开关）", variable=dlg.ai_enabled_var,
        command=lambda: settings_ops.refresh_ai_edit_state(dlg),
        style="wt.TCheckbutton")
    dlg.ai_enabled_chk.pack(side="right")
    _ai_preset_row(dlg, body, ai)

    host = theme.field_row(body, "接口地址")
    dlg.ai_base_var = tk.StringVar(value=ai["base_url"])
    dlg.ai_base_entry = theme.input(host, dlg.ai_base_var, 34)

    host = theme.field_row(body, "模型")
    dlg.ai_model_var = tk.StringVar(value=ai["model"])
    dlg.ai_model_entry = theme.input(host, dlg.ai_model_var, 22)
    dlg.ai_model_hint = tk.Label(host, text="", bg=theme.PANEL,
                                 fg=theme.MUTED, font=theme.FONT_SMALL)
    dlg.ai_model_hint.pack(side="left", padx=(8, 0))

    show_chk = _ai_key_row(dlg, body, ai)
    _ai_reply_row(dlg, body, ai)
    _ai_test_row(dlg, body, ai)

    dlg._ai_edit_widgets = [
        dlg.ai_preset_btn, dlg.ai_doc_btn, dlg.ai_base_entry,
        dlg.ai_model_entry, dlg.ai_key_entry, show_chk,
        dlg.ai_reply_btn, dlg.ai_timeout_spin, dlg.ai_test_btn,
    ]
    settings_ops.apply_ai_preset(dlg, pet_ai.preset_by_id(ai["provider"]),
                                 reset_base=False, set_model=False)
    settings_ops.refresh_ai_edit_state(dlg)
    settings_ops.set_ai_reply_length(dlg, ai["chat_reply_length"])


# ---------------------------------------------------------------- 试衣间

def build_fitting_page(dlg, parent) -> None:
    """试衣间桌宠页（可选）：服务器地址 / 个人令牌 / 测试 / 刷新皮肤列表 / 打开桌宠页。"""
    fit = fitting_room_client.clean_fitting_config(
        dlg.app.cfg.get("fitting_room"))
    body = theme.card(
        parent, "试衣间桌宠（可选）",
        "在网页「桌宠」页生成个人令牌后粘贴到这里；令牌以明文保存在本机 "
        "worktimer_config.json，可用环境变量 WORKTIMER_FITTING_TOKEN 覆盖。"
        "只在测试连接、刷新列表、生成动作、下载皮肤、检查更新时访问试衣间"
        "（后台定时检查默认关闭）。")
    host = theme.field_row(body, "服务器地址")
    dlg.fitting_base_var = tk.StringVar(value=fit["base_url"])
    dlg.fitting_base_entry = theme.input(host, dlg.fitting_base_var, 34)

    host = theme.field_row(body, "个人令牌")
    dlg.fitting_token_var = tk.StringVar(value=fit["token"])
    dlg.fitting_token_entry = theme.input(host, dlg.fitting_token_var, 22,
                                          show="*")
    dlg.fitting_token_show_var = tk.BooleanVar(value=False)
    ttk.Checkbutton(host, text="显示", variable=dlg.fitting_token_show_var,
                    command=lambda: settings_ops.toggle_fitting_token(dlg),
                    style="wt.TCheckbutton").pack(side="left", padx=(8, 0))

    btns = tk.Frame(body, bg=theme.PANEL)
    btns.pack(fill="x", pady=(8, 0))
    theme.flat_button(
        btns, "打开桌宠页",
        lambda: settings_ops.open_fitting_page(dlg)).pack(side="left")
    dlg.fitting_test_btn = theme.flat_button(
        btns, "测试连接", lambda: settings_ops.test_fitting(dlg))
    dlg.fitting_test_btn.pack(side="left", padx=(8, 0))
    dlg.fitting_list_btn = theme.flat_button(
        btns, "刷新皮肤列表", lambda: settings_ops.open_fitting_list(dlg))
    dlg.fitting_list_btn.pack(side="left", padx=(8, 0))
    dlg.fitting_test_lbl = tk.Label(btns, text="", bg=theme.PANEL,
                                    fg=theme.MUTED, font=theme.FONT_SMALL)
    dlg.fitting_test_lbl.pack(side="left", padx=(10, 0))

    host = theme.field_row(body, "后台检查更新")
    dlg.fitting_auto_update_var = tk.BooleanVar(value=fit["auto_update_check"])
    ttk.Checkbutton(host, text="定时检查已安装皮肤是否有更新（只读查询）",
                    variable=dlg.fitting_auto_update_var,
                    style="wt.TCheckbutton").pack(side="left")
    dlg.fitting_auto_update_hours_var = tk.StringVar(
        value=str(fit["auto_update_check_hours"]))
    tk.Label(host, text="每", bg=theme.PANEL, fg=theme.FG,
             font=theme.FONT_BODY).pack(side="left", padx=(12, 0))
    theme.input(host, dlg.fitting_auto_update_hours_var, 4).pack(
        side="left", padx=(4, 0))
    tk.Label(host, text="小时一次（1~168，默认 6）", bg=theme.PANEL,
             fg=theme.MUTED, font=theme.FONT_SMALL).pack(side="left",
                                                          padx=(4, 0))


# ---------------------------------------------------------------- 关于

def build_about_page(dlg, parent) -> None:
    """关于页：当前版本、检查更新按钮与结果、使用小提示。"""
    body = theme.card(
        parent, "版本与更新",
        "通过 npm 安装：更新请运行 momoyu update 或 npm install -g momoyu@latest；"
        "重新安装 / 修复：momoyu reinstall。")
    host = theme.field_row(body, "当前版本", 10)
    tk.Label(host, text=f"v{version.APP_VERSION}", bg=theme.PANEL, fg=theme.FG,
             font=theme.FONT_BODY).pack(side="left")
    dlg.update_btn = theme.flat_button(
        host, "检查更新", lambda: settings_ops.check_update(dlg))
    dlg.update_btn.pack(side="left", padx=(14, 0))
    dlg.update_lbl = tk.Label(host, text="", bg=theme.PANEL, fg=theme.MUTED,
                              font=theme.FONT_SMALL)
    dlg.update_lbl.pack(side="left", padx=(10, 0))

    body = theme.card(parent, "小提示")
    theme.hint(body, "左键拖动移动悬浮窗，双击临时隐身，右键打开菜单。"
                     "桌宠上按住 Ctrl 滚轮可缩放；设置保存后立即生效。")


__all__ = [
    "build_work_page",
    "build_pay_page",
    "build_pet_page",
    "build_ai_page",
    "build_fitting_page",
    "build_about_page",
]