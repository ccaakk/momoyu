# -*- coding: utf-8 -*-
"""桌宠头顶对话气泡绘制（Tk UI）：柔和浅蓝卡片 + 描边 + 投影 + 高光 / 微阴影。

设计目标：
- 只操作传入的 Canvas 对象（cv.create_text / bbox / create_polygon / create_line /
  tag_raise），不 import work_timer，不做 IO / 网络。
- 所有绘制项统一带 ("bubble", kind) 标签，兼容桌宠 delete("bubble") /
  find_withtag("bubble") / 优先级顶替与清除逻辑。
- 配色按 kind 区分（normal / thinking / thought / agent），未知 kind 回退 normal。
- 任何 Tk 绘制异常返回 False，不向上抛出。
"""

from __future__ import annotations

import tkinter as tk

# 气泡配色表：fg 文字色、fill 卡片底色、outline 描边色、shade 底部微阴影色
KIND_STYLES = {
    "normal": {
        "fg": "#16324a",
        "fill": "#eaf6ff",
        "outline": "#7cc7ee",
        "shade": "#d3e6f7",
    },
    "thinking": {
        "fg": "#52667a",
        "fill": "#eaf2fa",
        "outline": "#a3c1dc",
        "shade": "#c9d8e8",
    },
    "thought": {
        "fg": "#5d6f80",
        "fill": "#f0f5fa",
        "outline": "#b6c8d9",
        "shade": "#ccd8e4",
    },
    "agent": {
        "fg": "#0f2d40",
        "fill": "#e2f4ff",
        "outline": "#4fc3f7",
        "shade": "#c2e4fb",
    },
}
DEFAULT_KIND = "normal"
SHADOW_COLOR = "#0f2a3d"      # 投影颜色（画布透明色下呈点状半透明）
SHADOW_STIPPLE = "gray25"     # 投影点阵密度（更稀疏更柔和）
HIGHLIGHT_COLOR = "#ffffff"   # 卡片顶部内侧高光线

# 未缩放像素常量（按 zoom 换算）
FONT_SIZE = 9
TEXT_TOP_OFFSET = 14
TEXT_V_PADDING = 9
CARD_RADIUS = 10
TAIL_W = 18
TAIL_LEFT_MIN = 12
TAIL_RIGHT_KEEP = 26
TAIL_DOWN_MAX = 13
TAIL_DOWN_MIN = 8
TAIL_HEAD_GAP = 4
SHADOW_OFFSET = 2
EDGE_INSET = 2
MIN_INNER_SPAN = 4
TAIL_BORDER = 1              # 尾巴外轮廓描边宽度（像素）


def _px(n: int, zoom: float) -> int:
    """按缩放倍率把未缩放像素换算成整数像素（最小 1）。"""
    return max(1, int(round(n * zoom)))


def _normalize_kind(kind: object) -> str:
    """把任意 kind 规范成配色表里的名字；非法 / 未知值回退 normal。"""
    if isinstance(kind, str):
        key = kind.strip().lower()
        if key in KIND_STYLES:
            return key
    return DEFAULT_KIND


def style_for(kind: object) -> dict:
    """返回 kind 对应的气泡配色（未知 / 非法输入回退 normal）。"""
    return KIND_STYLES[_normalize_kind(kind)]


def _rounded_points(x1: int, y1: int, x2: int, y2: int, r: int) -> list:
    """圆角矩形多边形点集（配合 create_polygon(smooth=True) 使用）。"""
    return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]


def _draw_shapes(cv, x1: int, y1: int, x2: int, y2: int, tail_x: int,
                 tail_tip_y: int, zoom: float, style: dict, tags: tuple) -> None:
    """绘制投影、尾巴、卡片、接缝遮盖与高光 / 微阴影线（文字需调用方后置）。"""
    r = _px(CARD_RADIUS, zoom)
    tail_w = _px(TAIL_W, zoom)
    tip_x = tail_x + tail_w // 2
    dx = dy = _px(SHADOW_OFFSET, zoom)
    # ① 投影：卡片 + 尾巴整体向右下偏移
    cv.create_polygon(_rounded_points(x1 + dx, y1 + dy, x2 + dx, y2 + dy, r),
                      smooth=True, fill=SHADOW_COLOR, outline="",
                      stipple=SHADOW_STIPPLE, tags=tags)
    cv.create_polygon(tail_x + dx, y2 - 1 + dy, tip_x + dx, tail_tip_y + dy,
                      tail_x + tail_w + dx, y2 - 1 + dy,
                      fill=SHADOW_COLOR, outline="",
                      stipple=SHADOW_STIPPLE, tags=tags)
    # ② 尾巴外轮廓（填充描边色）+ ③ 卡片本体
    cv.create_polygon(tail_x, y2 - 1, tip_x, tail_tip_y, tail_x + tail_w,
                      y2 - 1, fill=style["outline"],
                      outline=style["outline"], tags=tags)
    cv.create_polygon(_rounded_points(x1, y1, x2, y2, r), smooth=True,
                      fill=style["fill"], outline=style["outline"],
                      tags=tags)
    # ④ 尾巴内填充：略缩进盖住卡片底边描边，并与卡片底色接缝无缝
    inset = _px(TAIL_BORDER, zoom)
    cv.create_polygon(tail_x + inset, y2 - 1, tip_x, tail_tip_y - inset,
                      tail_x + tail_w - inset, y2 - 1,
                      fill=style["fill"], outline="", tags=tags)
    # ⑤ 顶部内侧高光 + 底部内侧微阴影
    if x2 - x1 > r * 2 + _px(MIN_INNER_SPAN, zoom):
        edge = _px(EDGE_INSET, zoom)
        cv.create_line(x1 + r, y1 + edge, x2 - r, y1 + edge,
                       fill=HIGHLIGHT_COLOR, width=1, tags=tags)
        cv.create_line(x1 + r, y2 - edge, x2 - r, y2 - edge,
                       fill=style["shade"], width=1, tags=tags)


def draw_bubble(cv, *, anchor_x: int, top: int, pad: int, max_w: int,
                width: int, side: int, zoom: float, head_top: int,
                text: object, kind: object = "normal") -> bool:
    """在 cv 上绘制一个头顶气泡并返回是否成功。

    - 文本为空 / bbox 取不到时返回 False（不留气泡）；所有 Tk 异常吞掉返回 False。
    - 其余布局规则与旧版 _say 保持一致：文字居中，卡片夹在 [side, width - side]，
      尾巴从卡片底部指向 head_top 附近。
    """
    text = str(text or "")
    if not text:
        return False
    key = _normalize_kind(kind)
    style = KIND_STYLES[key]
    tags = ("bubble", key)
    try:
        font_size = max(7, int(round(FONT_SIZE * zoom)))
        t = cv.create_text(anchor_x, top + _px(TEXT_TOP_OFFSET, zoom),
                           text=text, fill=style["fg"], tags=tags,
                           font=("Microsoft YaHei UI", font_size),
                           width=max_w, justify="center")
        bbox = cv.bbox(t)
        if not bbox:
            return False
        vpad = _px(TEXT_V_PADDING, zoom)
        x1 = max(side, bbox[0] - pad)
        y1 = max(top, bbox[1] - vpad)
        x2 = min(width - side, bbox[2] + pad)
        y2 = bbox[3] + vpad
        tail_w = _px(TAIL_W, zoom)
        tail_x = min(max(x1 + tail_w, bbox[0] + _px(TAIL_LEFT_MIN, zoom)),
                     x2 - _px(TAIL_RIGHT_KEEP, zoom))
        tail_tip_y = min(y2 + _px(TAIL_DOWN_MAX, zoom),
                         max(y2 + _px(TAIL_DOWN_MIN, zoom),
                             head_top - _px(TAIL_HEAD_GAP, zoom)))
        _draw_shapes(cv, x1, y1, x2, y2, tail_x, tail_tip_y, zoom, style, tags)
        cv.tag_raise(t)
        return True
    except tk.TclError:
        try:
            cv.delete("bubble")  # 清理绘制到一半的气泡项
        except tk.TclError:
            pass
        return False


__all__ = [
    "DEFAULT_KIND",
    "KIND_STYLES",
    "SHADOW_COLOR",
    "SHADOW_STIPPLE",
    "HIGHLIGHT_COLOR",
    "style_for",
    "draw_bubble",
]