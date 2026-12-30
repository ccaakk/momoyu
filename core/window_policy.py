# -*- coding: utf-8 -*-
"""窗口策略（Tk）：普通表单 / 弹窗不置顶、不挂在置顶 owner 下，并统一应用图标与默认弹出位置。

悬浮窗（FloatingWindow.root）与桌宠（BigFishPet）保持置顶；设置、聊天、桌宠库、试衣间、
提成记录、历史记忆选择、健康提醒都通过 make_normal_window 离开置顶层，允许被其它应用
（如记事本）覆盖；任务栏上的这些窗口统一显示 assets/icon.ico（由 core.app_icon 设置）。
唯一例外是 Agent 确认面板：同样经 make_normal_window 清 transient / 设图标，但由自身在
等待作答期间置顶（不抢焦点），应用内有模态窗口持 grab 时让到其下（判断见 modal_toplevel）。

二级窗口（设置、聊天、桌宠库、试衣间、提成记录、健康提醒）通过 place_centered 在屏幕居中
弹出：居中位置与当时可见、置顶的悬浮窗 / 桌宠重叠时，挪到屏内重叠最少、离居中最近的位置
（纯逻辑见 core.window_layout），不再跟随悬浮窗当前位置偏移。place_centered 只改位置，
不改窗口层级。
依赖 tkinter，无显示环境可跳过相关测试。
"""

from __future__ import annotations

import tkinter as tk

import core.app_icon as app_icon  # 统一窗口图标 assets/icon.ico
import core.window_layout as window_layout  # 弹窗默认位置纯逻辑（居中 / 避让）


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


def modal_toplevel(win: tk.Misc, *, exclude=None) -> tk.Toplevel | None:
    """当前持有应用级 grab 的模态 Toplevel（排除 exclude）；没有则返回 None。

    只认 tk.Toplevel：右键菜单等非 Toplevel 的 grab 不算模态（否则面板会被反复重建、
    甚至挂到菜单下）。沿用现有约定：模态窗口不用 ttk.Combobox（其弹出列表也是 Toplevel）。
    grab_current() 异常时按无模态处理。
    """
    try:
        grab = win.grab_current()
    except (tk.TclError, AttributeError):
        return None
    if grab is None or grab is exclude or not isinstance(grab, tk.Toplevel):
        return None
    return grab


def place_centered(win: tk.Misc, *, width: int | None = None,
                   height: int | None = None, avoid=()) -> tuple[int, int] | None:
    """把二级窗口放到屏幕默认位置：居中，并避开 avoid 中可见的置顶宿主（悬浮窗 / 桌宠）。

    width / height 显式给出尺寸时直接使用；缺省取窗口当前已布局尺寸（>1 才可信），再退回
    请求尺寸。avoid 里的 None、已销毁 / 不可见窗口、非窗口对象一律跳过。只改位置，
    不改置顶 / transient。成功返回落点 (x, y)；窗口已销毁或平台异常时静默降级返回 None。
    """
    try:
        win.update_idletasks()
        sw = int(win.winfo_screenwidth())
        sh = int(win.winfo_screenheight())
        w = _measure(width, win.winfo_width, win.winfo_reqwidth)
        h = _measure(height, win.winfo_height, win.winfo_reqheight)
        rects = [r for r in (_screen_rect(item) for item in avoid or ())
                 if r is not None]
        x, y = window_layout.dialog_position(w, h, sw, sh, rects)
        win.geometry(f"+{x}+{y}")
        return x, y
    except (tk.TclError, ValueError, TypeError):
        return None


def avoid_windows(app) -> tuple:
    """二级窗口避让的置顶宿主：(app.root, app.pet)；缺失的属性按 None，由 place_centered 跳过。"""
    return (getattr(app, "root", None), getattr(app, "pet", None))


def _measure(value: int | None, actual, requested) -> int:
    """窗口尺寸：显式值优先；否则已布局尺寸（>1 才可信）；再退回请求尺寸；都拿不到按 1。"""
    try:
        if value is not None:
            return max(1, int(value))
    except (TypeError, ValueError):
        pass
    for getter in (actual, requested):
        try:
            size = int(getter())
        except (tk.TclError, ValueError, TypeError):
            continue
        if size > 1:
            return size
    return 1


def _screen_rect(win) -> tuple[int, int, int, int] | None:
    """Tk 窗口在屏幕上的矩形 (left, top, right, bottom)；None / 不存在 / 不可见 / 非窗口返回 None。"""
    if win is None:
        return None
    try:
        if not win.winfo_exists() or not win.winfo_viewable():
            return None
        w, h = int(win.winfo_width()), int(win.winfo_height())
        if w <= 0 or h <= 0:
            return None
        left, top = int(win.winfo_rootx()), int(win.winfo_rooty())
        return (left, top, left + w, top + h)
    except (tk.TclError, AttributeError, TypeError, ValueError):
        return None


__all__ = [
    "make_normal_window",
    "modal_toplevel",
    "place_centered",
    "avoid_windows",
]
