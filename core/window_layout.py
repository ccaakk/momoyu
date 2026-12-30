# -*- coding: utf-8 -*-
"""core/window_layout.py —— 二级窗口弹出位置的纯逻辑（不依赖 tkinter，可离线单测）。

职责：
    center_position：屏幕居中位置（窗口比屏幕大时贴左上）
    dialog_position：先屏幕居中；居中矩形与置顶宿主（悬浮窗 / 桌宠）矩形相交（含间距）时，
        挪到屏内重叠最少、离居中位置最近的候选位置（正常情况即零重叠且完全在屏内）
    clip_rect / expand_rect / overlap_area：避让矩形裁剪到屏幕、按间距外扩、相交面积
设计目标：
- 输入一律容错：非数值 / 坏矩形 / 完全在屏外的矩形按 0 或直接忽略，不抛异常。
- 候选顺序固定（居中 → 每个避让矩形的左 / 右 / 上 / 下邻位 → 屏幕四角），评分
  (重叠面积, 到居中的距离平方, 候选序号) 取最小，结果确定可复现；复杂度 O(k²)，k 为有效矩形数。
"""

from __future__ import annotations

AVOID_GAP = 12   # 弹窗与避让窗口之间保留的最小间距（px）


def _to_int(value) -> int:
    """非数值（None / 字符串 / 对象）按 0 处理，不抛异常。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def center_position(win_w, win_h, screen_w, screen_h) -> tuple[int, int]:
    """屏幕居中：窗口左上角 (x, y)。

    窗口比屏幕大时对应轴取 0（贴左上）；屏幕非正当 (0, 0)；非数值尺寸按 0 处理。
    """
    ww = max(0, _to_int(win_w))
    wh = max(0, _to_int(win_h))
    sw, sh = _to_int(screen_w), _to_int(screen_h)
    if sw <= 0 or sh <= 0:
        return (0, 0)
    return (max(0, (sw - ww) // 2), max(0, (sh - wh) // 2))


def clip_rect(rect, screen_w, screen_h) -> tuple[int, int, int, int] | None:
    """把矩形 (left, top, right, bottom) 转整数并裁剪进屏幕。

    坏结构 / 空矩形 / 裁剪后为空（完全在屏外）返回 None。
    """
    try:
        left, top, right, bottom = (int(v) for v in rect)
    except (TypeError, ValueError):
        return None
    if right <= left or bottom <= top:
        return None
    sw, sh = _to_int(screen_w), _to_int(screen_h)
    left, top = max(0, left), max(0, top)
    right, bottom = min(sw, right), min(sh, bottom)
    if right <= left or bottom <= top:
        return None
    return (left, top, right, bottom)


def expand_rect(rect: tuple[int, int, int, int], gap) -> tuple[int, int, int, int]:
    """把矩形按 gap 向外扩一圈；非法 / 负 gap 按 0 处理。"""
    g = max(0, _to_int(gap))
    return (rect[0] - g, rect[1] - g, rect[2] + g, rect[3] + g)


def overlap_area(x: int, y: int, win_w: int, win_h: int,
                 rect: tuple[int, int, int, int]) -> int:
    """窗口矩形 (x, y, x + win_w, y + win_h) 与 rect 的相交面积；不相交返回 0。"""
    dx = min(x + win_w, rect[2]) - max(x, rect[0])
    dy = min(y + win_h, rect[3]) - max(y, rect[1])
    if dx <= 0 or dy <= 0:
        return 0
    return dx * dy


def _candidates(base_x: int, base_y: int, win_w: int, win_h: int,
                max_x: int, max_y: int, obstacles) -> list[tuple[int, int]]:
    """候选位置（按固定顺序，已夹进屏幕）：居中 → 每个避让矩形的左 / 右 / 上 / 下邻位 → 四角。"""
    raw = [(base_x, base_y)]
    for left, top, right, bottom in obstacles:
        raw.extend((
            (left - win_w, base_y),
            (right, base_y),
            (base_x, top - win_h),
            (base_x, bottom),
        ))
    raw.extend(((0, 0), (max_x, 0), (0, max_y), (max_x, max_y)))
    return [(min(max(0, x), max_x), min(max(0, y), max_y)) for x, y in raw]


def dialog_position(win_w, win_h, screen_w, screen_h,
                    avoid=(), gap=AVOID_GAP) -> tuple[int, int]:
    """二级弹窗默认位置：屏幕居中，并避开 avoid 中的置顶宿主矩形。

    avoid：屏幕坐标矩形 (left, top, right, bottom) 的可迭代对象（悬浮窗 / 桌宠）；
    坏矩形、完全在屏外的矩形忽略，其余先裁剪进屏幕再按 gap 外扩。
    居中与所有避让矩形都不相交时直接返回居中；否则在所有候选里取
    (重叠面积, 到居中的距离平方, 候选序号) 最小者——优先零重叠，全都有重叠时取重叠最小的。
    屏幕非正返回 (0, 0)；窗口尺寸非法按 1，窗口比屏幕大时夹到左上。
    """
    ww = max(1, _to_int(win_w))
    wh = max(1, _to_int(win_h))
    sw, sh = _to_int(screen_w), _to_int(screen_h)
    if sw <= 0 or sh <= 0:
        return (0, 0)
    base = center_position(ww, wh, sw, sh)
    obstacles = []
    try:
        items = list(avoid or ())
    except TypeError:
        items = []
    for rect in items:
        clipped = clip_rect(rect, sw, sh)
        if clipped is not None:
            obstacles.append(expand_rect(clipped, gap))
    if not obstacles:
        return base
    if all(overlap_area(base[0], base[1], ww, wh, ob) == 0 for ob in obstacles):
        return base
    max_x, max_y = max(0, sw - ww), max(0, sh - wh)
    best = None
    for order, (x, y) in enumerate(
            _candidates(base[0], base[1], ww, wh, max_x, max_y, obstacles)):
        area = sum(overlap_area(x, y, ww, wh, ob) for ob in obstacles)
        dist = (x - base[0]) ** 2 + (y - base[1]) ** 2
        key = (area, dist, order)
        if best is None or key < best[0]:
            best = (key, (x, y))
    return best[1]


__all__ = [
    "AVOID_GAP",
    "center_position",
    "clip_rect",
    "expand_rect",
    "overlap_area",
    "dialog_position",
]