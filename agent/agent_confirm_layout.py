# -*- coding: utf-8 -*-
"""确认面板的纯布局逻辑（不依赖 tkinter，可离线单测）：默认尺寸、窗口状态与屏幕内定位。

- 默认面板尺寸约 PowerShell 经典 80×25 控制台（640×≥430）。
- 窗口状态取值为 normal（跟随桌宠）/ maximized（铺满屏幕）/ minimized（收成标题条），
  实际的窗口操作在 UI 层（agent_confirm_ui）。
- panel_position 计算面板左上角：优先桌宠右侧，其次左侧 / 上方 / 下方，最后夹进屏幕。
"""

from __future__ import annotations

# 面板尺寸与定位常量（默认 640×≥430 ≈ PowerShell 经典 80×25 控制台大小）
PANEL_WIDTH = 640
PANEL_MIN_HEIGHT = 430
PANEL_GAP = 12
PANEL_MARGIN = 8
PANEL_DETAIL_LINES = 10
# 窗口状态：normal 跟随桌宠 / maximized 铺满屏幕 / minimized 收成标题条
WIN_STATES = ("normal", "maximized", "minimized")


def clamp(value: int, low: int, high: int) -> int:
    """把 value 夹进 [low, high]；区间非法（high < low）时返回 low。"""
    if high < low:
        return low
    return max(low, min(high, value))


def panel_position(pet_x: int, pet_y: int, pet_w: int, pet_h: int,
                   panel_w: int, panel_h: int, screen_w: int,
                   screen_h: int) -> tuple[int, int]:
    """计算面板左上角：优先桌宠右侧 12px，其次左侧 / 上方 / 下方，最后夹进屏幕。

    所有方位都放不下时取右侧候选并夹进屏幕；面板比屏幕还大时夹到 PANEL_MARGIN。
    """
    max_x = max(PANEL_MARGIN, screen_w - panel_w - PANEL_MARGIN)
    max_y = max(PANEL_MARGIN, screen_h - panel_h - PANEL_MARGIN)
    mid_x = pet_x + (pet_w - panel_w) // 2
    mid_y = pet_y + (pet_h - panel_h) // 2
    candidates = (
        (pet_x + pet_w + PANEL_GAP, mid_y),
        (pet_x - PANEL_GAP - panel_w, mid_y),
        (mid_x, pet_y - PANEL_GAP - panel_h),
        (mid_x, pet_y + pet_h + PANEL_GAP),
    )
    for x, y in candidates:
        if PANEL_MARGIN <= x <= max_x and PANEL_MARGIN <= y <= max_y:
            return (int(x), int(y))
    x, y = candidates[0]
    return (clamp(int(x), PANEL_MARGIN, max_x),
            clamp(int(y), PANEL_MARGIN, max_y))


def drag_position(x: int, y: int, panel_w: int, title_h: int,
                  screen_w: int, screen_h: int) -> tuple[int, int]:
    """把用户拖动后的面板左上角夹进屏幕：左右完整留在屏内，标题条上下不出屏。

    面板比屏幕宽（高）时对应轴上界退化为 0（贴左上角），保证标题条始终可抓回。
    """
    max_x = max(0, int(screen_w) - max(1, int(panel_w)))
    max_y = max(0, int(screen_h) - max(1, int(title_h)))
    return (clamp(int(x), 0, max_x), clamp(int(y), 0, max_y))


__all__ = [
    "PANEL_WIDTH",
    "PANEL_MIN_HEIGHT",
    "PANEL_GAP",
    "PANEL_MARGIN",
    "PANEL_DETAIL_LINES",
    "WIN_STATES",
    "clamp",
    "panel_position",
    "drag_position",
]