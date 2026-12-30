# -*- coding: utf-8 -*-
"""窗口层级策略（Tk）：普通表单 / 弹窗不置顶、不挂在置顶 owner 下，并统一应用图标。

悬浮窗（FloatingWindow.root）与桌宠（BigFishPet）保持置顶；设置、聊天、桌宠库、
试衣间、提成记录、历史记忆选择、健康提醒与 Agent 确认面板都通过
make_normal_window 离开置顶层，允许被其它应用（如记事本）覆盖；任务栏上的这些
窗口统一显示 assets/icon.ico（由 core.app_icon 设置）。
依赖 tkinter，无显示环境可跳过相关测试。
"""

from __future__ import annotations

import tkinter as tk

import core.app_icon as app_icon


def make_normal_window(win: tk.Misc) -> None:
    """把窗口设为普通窗口：清除 transient 归属并取消置顶，同时设置应用图标。

    窗口已销毁或平台不支持对应属性时静默降级（窗口其余逻辑仍可继续）。
    """
    try:
        win.transient("")
    except tk.TclError:
        pass
    try:
        win.attributes("-topmost", False)
    except tk.TclError:
        pass
    app_icon.apply_window_icon(win)