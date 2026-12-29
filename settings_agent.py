# -*- coding: utf-8 -*-
"""设置窗口「Agent 联动」页：启用开关与 Claude Code 钩子安装 / 卸载（纯配置，不含实时状态）。

实时状态显示在桌宠头顶气泡里。
依赖 settings_dialog.SettingsDialog 实例（dlg）与 dlg.app._agent_watch（agent_watch.AgentWatcher）。
不 import work_timer；钩子安装只在用户点按钮时执行，且只改 Claude Code 的 settings.json（先备份）。
"""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import messagebox, ttk

import agent_watch  # 观察器 / 钩子安装（纯逻辑 + 本地文件 IO）
import settings_theme as theme  # 设置窗口配色与控件工厂


def _watch(dlg):
    """取 FloatingWindow 上的 AgentWatcher（缺失时返回 None，页面仍可打开）。"""
    return getattr(dlg.app, "_agent_watch", None)


def _render_hooks(dlg) -> None:
    """刷新 Node 检测、settings.json 路径、钩子安装状态与安装 / 卸载按钮可用性。"""
    node = agent_watch.find_node()
    dlg.agent_node_lbl.config(
        text=f"已检测到 Node.js：{node}" if node
        else "未找到 Node.js（装钩子需要；npm 版 momoyu 自带 Node）",
        fg=theme.GREEN if node else theme.ORANGE)
    settings = agent_watch.claude_settings_path()
    dlg.agent_settings_lbl.config(text=settings)
    installed = agent_watch.hooks_installed(settings)
    legacy = (not installed) and agent_watch.legacy_hooks_present(settings)
    partial = ((not installed) and (not legacy)
               and agent_watch.partial_hooks_present(settings))
    if installed:
        text = ("已安装：UserPromptSubmit / Notification / Stop / SessionEnd / "
                "PermissionRequest / PreToolUse 六个事件")
        fg = theme.GREEN
    elif legacy:
        text = ("检测到旧版 3 事件钩子（未完整安装）：点「安装 Claude Code 钩子」"
                "升级到 6 个事件，不会重复添加，.bak 备份不会被覆盖")
        fg = theme.ORANGE
    elif partial:
        text = ("检测到旧版 5 事件钩子（未完整安装）：点「安装 Claude Code 钩子」"
                "升级到 6 个事件（新增 PreToolUse：计划批准 / 提问选择），"
                "不会重复添加，.bak 备份不会被覆盖")
        fg = theme.ORANGE
    else:
        text = ("未安装（可选）：只靠会话文件也能检测思考 / 忙碌 / 完成，"
                "装钩子后可即时感知「等你确认」，并支持在桌宠旁确认权限、"
                "批准计划与回答提问")
        fg = theme.MUTED
    dlg.agent_hook_lbl.config(text=text, fg=fg)
    try:
        dlg.agent_install_btn.config(
            state="normal" if (node and not installed) else "disabled")
        dlg.agent_uninstall_btn.config(
            state="normal" if (installed or legacy or partial) else "disabled")
    except tk.TclError:
        pass


def refresh_agent_hooks(dlg) -> None:
    """刷新钩子安装状态（Node / 路径 / 安装状态 / 按钮）；控件已销毁时静默。"""
    try:
        _render_hooks(dlg)
    except tk.TclError:
        pass


def _data_dir(dlg) -> str:
    """钩子脚本 / 事件文件所在的数据目录（与 work_timer 的配置目录一致）。"""
    watch = _watch(dlg)
    if watch is not None:
        return watch.data_dir()
    return os.path.join(os.path.expanduser("~"), ".momoyu")


def install_claude_hooks(dlg) -> None:
    """按钮回调：安装 Claude Code 钩子（首次改 settings.json 前备份；6 个事件）。"""
    settings = agent_watch.claude_settings_path()
    ok, msg = agent_watch.install_hooks(settings, _data_dir(dlg))
    if not ok:
        messagebox.showwarning("WorkTimer", msg, parent=dlg)
    refresh_agent_hooks(dlg)


def uninstall_claude_hooks(dlg) -> None:
    """按钮回调：卸载 momoyu 写入的 Claude Code 钩子（只删自己的条目）。"""
    settings = agent_watch.claude_settings_path()
    ok, msg = agent_watch.uninstall_hooks(settings)
    if not ok:
        messagebox.showwarning("WorkTimer", msg, parent=dlg)
    refresh_agent_hooks(dlg)


def _build_hook_card(dlg, parent) -> None:
    """「Claude Code 钩子（可选）」卡片：Node 检测、settings.json 路径、状态与安装 / 卸载按钮。"""
    body = theme.card(
        parent, "Claude Code 钩子（可选）",
        "钩子让桌宠即时感知提交提示词 / 需要确认 / 回答结束 / 会话结束，并在打开「桌宠旁确认」"
        "时等待你点击允许或拒绝、批准计划或回答提问（最长约 9 分钟，超时 / 关桌宠 / 关开关自动交回 "
        "Claude Code 原生确认框）；只写本地文件，不联网、不读消息正文。")
    host = theme.field_row(body, "Node.js", 9)
    dlg.agent_node_lbl = tk.Label(
        host, text="检测中…", bg=theme.PANEL, fg=theme.MUTED,
        font=theme.FONT_SMALL, anchor="w", justify="left", wraplength=330)
    dlg.agent_node_lbl.pack(side="left")
    host = theme.field_row(body, "配置文件", 9)
    dlg.agent_settings_lbl = tk.Label(
        host, text="", bg=theme.PANEL, fg=theme.MUTED,
        font=theme.FONT_SMALL, anchor="w", justify="left", wraplength=330)
    dlg.agent_settings_lbl.pack(side="left")
    host = theme.field_row(body, "安装状态", 9)
    dlg.agent_hook_lbl = tk.Label(
        host, text="", bg=theme.PANEL, fg=theme.MUTED,
        font=theme.FONT_SMALL, anchor="w", justify="left", wraplength=330)
    dlg.agent_hook_lbl.pack(side="left")
    btns = tk.Frame(body, bg=theme.PANEL)
    btns.pack(fill="x", pady=(8, 0))
    dlg.agent_install_btn = theme.flat_button(
        btns, "安装 Claude Code 钩子", lambda: install_claude_hooks(dlg),
        kind="primary")
    dlg.agent_install_btn.pack(side="left")
    dlg.agent_uninstall_btn = theme.flat_button(
        btns, "卸载钩子", lambda: uninstall_claude_hooks(dlg))
    dlg.agent_uninstall_btn.pack(side="left", padx=(10, 0))
    theme.hint(
        body,
        "安装时会修改 ~/.claude/settings.json：首次修改前备份为 settings.json.momoyu.bak；"
        "只追加 UserPromptSubmit / Notification / Stop / SessionEnd / PermissionRequest / "
        "PreToolUse（仅 AskUserQuestion / ExitPlanMode）六个事件，其它设置与钩子原样保留；"
        "「卸载钩子」按当前文件只删除 momoyu 写入的条目，不会回滚你后来改的其它设置。"
        "新开的 Claude Code 会话自动生效，已在运行的会话重启后生效。")


def build_agent_page(dlg, parent) -> None:
    """Agent 联动页：联动开关卡片 + Claude Code 钩子卡片（不设定时器；实时状态在桌宠气泡）。"""
    agent_cfg = agent_watch.clean_config(dlg.app.cfg.get("agent_watch"))
    body = theme.card(
        parent, "联动开关",
        "默认关闭。开启后桌宠会随 Claude Code 的状态改变动作与台词；只读本机 "
        "~/.claude/projects 下的会话文件与本地钩子事件，不读消息正文、不联网、不消耗 Token。"
        "多会话时按「等待确认 > 忙碌 > 思考 > 刚完成」汇总，状态持续跟随 Claude Code。"
        "实时状态见桌宠头顶气泡。")
    dlg.agent_enabled_var = tk.BooleanVar(value=bool(agent_cfg["enabled"]))
    ttk.Checkbutton(body, text="启用 AI Agent 状态联动（首版仅支持 Claude Code）",
                    variable=dlg.agent_enabled_var,
                    style="wt.TCheckbutton").pack(anchor="w")
    dlg.agent_confirm_var = tk.BooleanVar(value=bool(agent_cfg["confirm"]))
    ttk.Checkbutton(body, text="在桌宠旁弹出权限确认框（默认关闭）",
                    variable=dlg.agent_confirm_var,
                    style="wt.TCheckbutton").pack(anchor="w", pady=(4, 0))
    theme.hint(
        body,
        "开启确认框后：Claude Code 发出权限请求时，桌宠旁会弹出 PowerShell 蓝底确认面板"
        "（标题条可最小化 / 最大化 / 关闭），提供"
        "「允许一次 / 总是允许（仅当 Claude Code 给出可记住的规则时显示）/ 拒绝 / 交给 CC 原生确认框」；"
        "计划批准（ExitPlanMode）可点「批准并执行 / 拒绝，继续规划」，"
        "提问（AskUserQuestion，含单选与复选框多选）在面板里选好提交后 Claude Code 直接采用。"
        "只有你亲手操作才会生效，超时、关闭桌宠或关闭开关都会交回 Claude Code 原生确认框；"
        "需要重新安装新版钩子（6 个事件，含 PreToolUse）。")
    _build_hook_card(dlg, parent)
    refresh_agent_hooks(dlg)


__all__ = [
    "refresh_agent_hooks",
    "install_claude_hooks",
    "uninstall_claude_hooks",
    "build_agent_page",
]
