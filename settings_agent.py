# -*- coding: utf-8 -*-
"""设置窗口「Agent 联动」页：启用开关、实时状态展示、Claude Code 钩子安装 / 卸载与状态刷新。

依赖 settings_dialog.SettingsDialog 实例（dlg）与 dlg.app._agent_watch（agent_watch.AgentWatcher）。
不 import work_timer；钩子安装只在用户点按钮时执行，且只改 Claude Code 的 settings.json（先备份）。
"""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import messagebox, ttk

import agent_watch  # 观察器 / 钩子安装（纯逻辑 + 本地文件 IO）
import settings_theme as theme  # 设置窗口配色与控件工厂

# Agent 联动状态 → 展示文案 / 颜色 / 信号来源文案
STATE_LABELS = {
    "": "未检测到运行中的会话",
    "thinking": "思考中",
    "working": "忙碌执行",
    "waiting": "等你确认",
    "done": "刚完成",
}
STATE_COLORS = {
    "": theme.MUTED,
    "thinking": "#b39ddb",
    "working": theme.ACCENT,
    "waiting": theme.ORANGE,
    "done": theme.GREEN,
}
SOURCE_LABELS = {
    "transcript": "会话记录文件",
    "hook": "Claude Code 钩子事件",
    "resolved": "权限确认结果",
    "permission_request": "权限确认请求",
    "session_end": "会话结束",
    "": "—",
}
EMPTY_STATUS = {
    "enabled": False, "confirm": False, "state": "", "source": "",
    "age_s": None, "file": "", "error": "", "ui_attached": False,
    "counts": {"waiting": 0, "working": 0, "thinking": 0, "done": 0},
    "active_count": 0, "summary": "", "sessions": [], "pending": 0,
}
# 实时状态刷新间隔（毫秒）
REFRESH_MS = 1000
# 会话列表最多展示条数
SESSION_LIST_MAX = 5


def _watch(dlg):
    """取 FloatingWindow 上的 AgentWatcher（缺失时返回 None，页面仍可打开）。"""
    return getattr(dlg.app, "_agent_watch", None)


def _age_text(age_s) -> str:
    """事件年龄 → '3 秒前' / '2 分钟前' / '1.5 小时前'；缺失返回 '—'。"""
    if age_s is None:
        return "—"
    try:
        sec = max(0.0, float(age_s))
    except (TypeError, ValueError):
        return "—"
    if sec < 60:
        return f"{sec:.0f} 秒前"
    if sec < 3600:
        return f"{sec / 60:.0f} 分钟前"
    return f"{sec / 3600:.1f} 小时前"


def _short_path(path: str) -> str:
    """路径只显示最后两级（'项目/会话.jsonl'），避免长路径撑破卡片。"""
    parts = path.replace("\\", "/").rstrip("/").split("/")
    return "/".join(parts[-2:]) if len(parts) > 2 else path


def _render_sessions(dlg, st: dict) -> None:
    """把多会话摘要与会话列表（最多 5 条）渲染到「实时状态」卡片。"""
    summary = str(st.get("summary") or "")
    active = int(st.get("active_count") or 0)
    dlg.agent_sessions_lbl.config(
        text=summary if summary else "没有活跃会话",
        fg=theme.FG if active else theme.MUTED)
    rows = st.get("sessions") or []
    lines = []
    for row in rows[:SESSION_LIST_MAX]:
        if not isinstance(row, dict):
            continue
        label = str(row.get("label") or row.get("id") or "会话")
        state = str(row.get("state_label")
                    or STATE_LABELS.get(str(row.get("state") or ""), ""))
        age = _age_text(row.get("activity_age_s", row.get("age_s")))
        lines.append(f"{label} — {state}（{age}）")
    if len(rows) > SESSION_LIST_MAX:
        lines.append(f"… 另有 {len(rows) - SESSION_LIST_MAX} 个会话")
    dlg.agent_session_list_lbl.config(text="\n".join(lines) if lines else "—")


def _render_state(dlg, st: dict) -> None:
    """把观察器状态渲染到「实时状态」卡片的各个标签。"""
    enabled = bool(st.get("enabled"))
    if not enabled:
        dlg.agent_state_lbl.config(
            text="未启用（勾选上方开关并保存后生效）", fg=theme.MUTED)
        dlg.agent_source_lbl.config(text="—")
        dlg.agent_age_lbl.config(text="—", fg=theme.FG)
        dlg.agent_file_lbl.config(text="—")
        dlg.agent_sessions_lbl.config(text="—", fg=theme.MUTED)
        dlg.agent_session_list_lbl.config(text="—")
        return
    state = str(st.get("state") or "")
    dlg.agent_state_lbl.config(text=STATE_LABELS.get(state, state),
                               fg=STATE_COLORS.get(state, theme.FG))
    dlg.agent_source_lbl.config(
        text=SOURCE_LABELS.get(str(st.get("source") or ""), "—"))
    error = str(st.get("error") or "")
    if error:
        dlg.agent_age_lbl.config(text=f"轮询出错：{error}", fg=theme.DANGER)
    else:
        dlg.agent_age_lbl.config(text=_age_text(st.get("age_s")), fg=theme.FG)
    path = str(st.get("file") or "")
    dlg.agent_file_lbl.config(text=_short_path(path) if path else "—")
    _render_sessions(dlg, st)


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
    if installed:
        text = ("已安装：UserPromptSubmit / Notification / Stop / "
                "SessionEnd / PermissionRequest 五个事件")
        fg = theme.GREEN
    elif legacy:
        text = ("检测到旧版 3 事件钩子（未完整安装）：点「安装 Claude Code 钩子」"
                "升级到 5 个事件，不会重复添加，.bak 备份不会被覆盖")
        fg = theme.ORANGE
    else:
        text = ("未安装（可选）：只靠会话文件也能检测思考 / 忙碌 / 完成，"
                "装钩子后可即时感知「等你确认」，并支持在桌宠旁确认权限")
        fg = theme.MUTED
    dlg.agent_hook_lbl.config(text=text, fg=fg)
    try:
        dlg.agent_install_btn.config(
            state="normal" if (node and not installed) else "disabled")
        dlg.agent_uninstall_btn.config(
            state="normal" if (installed or legacy) else "disabled")
    except tk.TclError:
        pass


def refresh_agent_status(dlg, *, hooks: bool = True) -> None:
    """刷新实时状态标签；hooks=True 时一并刷新钩子安装状态。控件已销毁时静默返回。"""
    watch = _watch(dlg)
    try:
        st = watch.status() if watch is not None else EMPTY_STATUS
        _render_state(dlg, st)
        if hooks:
            _render_hooks(dlg)
    except tk.TclError:
        pass


def start_status_refresh(dlg) -> None:
    """启动每秒一次的实时状态刷新（页面构建时调用；destroy 会取消定时器）。"""

    def tick():
        refresh_agent_status(dlg, hooks=False)
        try:
            dlg._agent_refresh_id = dlg.after(REFRESH_MS, tick)
        except tk.TclError:
            dlg._agent_refresh_id = None

    refresh_agent_status(dlg)
    try:
        dlg._agent_refresh_id = dlg.after(REFRESH_MS, tick)
    except tk.TclError:
        dlg._agent_refresh_id = None


def _data_dir(dlg) -> str:
    """钩子脚本 / 事件文件所在的数据目录（与 work_timer 的配置目录一致）。"""
    watch = _watch(dlg)
    if watch is not None:
        return watch.data_dir()
    return os.path.join(os.path.expanduser("~"), ".momoyu")


def install_claude_hooks(dlg) -> None:
    """按钮回调：安装 Claude Code 钩子（首次改 settings.json 前备份；5 个事件）。"""
    settings = agent_watch.claude_settings_path()
    ok, msg = agent_watch.install_hooks(settings, _data_dir(dlg))
    if not ok:
        messagebox.showwarning("WorkTimer", msg, parent=dlg)
    refresh_agent_status(dlg)


def uninstall_claude_hooks(dlg) -> None:
    """按钮回调：卸载 momoyu 写入的 Claude Code 钩子（只删自己的条目）。"""
    settings = agent_watch.claude_settings_path()
    ok, msg = agent_watch.uninstall_hooks(settings)
    if not ok:
        messagebox.showwarning("WorkTimer", msg, parent=dlg)
    refresh_agent_status(dlg)


def _build_hook_card(dlg, parent) -> None:
    """「Claude Code 钩子（可选）」卡片：Node 检测、settings.json 路径、状态与安装 / 卸载按钮。"""
    body = theme.card(
        parent, "Claude Code 钩子（可选）",
        "钩子让桌宠即时感知提交提示词 / 需要确认 / 回答结束 / 会话结束，并在打开「桌宠旁确认」"
        "时等待你点击允许或拒绝（最长约 9 分钟，超时 / 关桌宠 / 关开关自动交回 Claude Code "
        "原生确认框）；只写本地文件，不联网、不读消息正文。")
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
        "只追加 UserPromptSubmit / Notification / Stop / SessionEnd / PermissionRequest "
        "五个事件，其它设置与钩子原样保留；「卸载钩子」只删除 momoyu 写入的条目。"
        "新开的 Claude Code 会话自动生效，已在运行的会话重启后生效。")


def build_agent_page(dlg, parent) -> None:
    """Agent 联动页：启用开关、实时状态卡片、Claude Code 钩子卡片（并启动状态刷新）。"""
    agent_cfg = agent_watch.clean_config(dlg.app.cfg.get("agent_watch"))
    body = theme.card(
        parent, "联动开关",
        "默认关闭。开启后桌宠会随 Claude Code 的状态改变动作与台词；只读本机 "
        "~/.claude/projects 下的会话文件与本地钩子事件，不读消息正文、不联网、不消耗 Token。"
        "多会话时按「等待确认 > 忙碌 > 思考 > 刚完成」汇总，状态持续跟随 Claude Code。")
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
        "开启确认框后：Claude Code 发出权限请求时，桌宠旁会弹出「允许（本次）/ 拒绝 / "
        "交给 CC 原生确认框」；只有你亲手点「允许」才会放行，超时、关闭桌宠或关闭开关都会"
        "交回 Claude Code 原生确认框；AskUserQuestion / ExitPlanMode 始终走原生界面。"
        "需要安装新版钩子。")

    body = theme.card(parent, "实时状态", "修改上方开关后点「保存」立即生效，无需重启。")
    host = theme.field_row(body, "当前状态", 9)
    dlg.agent_state_lbl = tk.Label(host, text="", bg=theme.PANEL, fg=theme.MUTED,
                                   font=theme.FONT_BODY, anchor="w")
    dlg.agent_state_lbl.pack(side="left")
    host = theme.field_row(body, "信号来源", 9)
    dlg.agent_source_lbl = tk.Label(host, text="—", bg=theme.PANEL, fg=theme.FG,
                                    font=theme.FONT_BODY, anchor="w")
    dlg.agent_source_lbl.pack(side="left")
    host = theme.field_row(body, "最近事件", 9)
    dlg.agent_age_lbl = tk.Label(host, text="—", bg=theme.PANEL, fg=theme.FG,
                                 font=theme.FONT_BODY, anchor="w")
    dlg.agent_age_lbl.pack(side="left")
    host = theme.field_row(body, "会话文件", 9)
    dlg.agent_file_lbl = tk.Label(host, text="—", bg=theme.PANEL, fg=theme.MUTED,
                                  font=theme.FONT_SMALL, anchor="w")
    dlg.agent_file_lbl.pack(side="left")
    host = theme.field_row(body, "多会话", 9)
    dlg.agent_sessions_lbl = tk.Label(
        host, text="—", bg=theme.PANEL, fg=theme.MUTED,
        font=theme.FONT_SMALL, anchor="w", justify="left", wraplength=330)
    dlg.agent_sessions_lbl.pack(side="left")
    host = theme.field_row(body, "会话列表", 9)
    dlg.agent_session_list_lbl = tk.Label(
        host, text="—", bg=theme.PANEL, fg=theme.FG, font=theme.FONT_SMALL,
        anchor="w", justify="left", wraplength=330)
    dlg.agent_session_list_lbl.pack(side="left")
    _build_hook_card(dlg, parent)
    start_status_refresh(dlg)


__all__ = [
    "STATE_LABELS",
    "STATE_COLORS",
    "SOURCE_LABELS",
    "REFRESH_MS",
    "refresh_agent_status",
    "start_status_refresh",
    "install_claude_hooks",
    "uninstall_claude_hooks",
    "build_agent_page",
]