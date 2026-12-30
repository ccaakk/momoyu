# -*- coding: utf-8 -*-
"""fitting_room_skin_view.py —— 试衣间皮肤列表的展示辅助（无 tkinter，可离线单测部分）

职责：
    preview_photo：PNG 字节 -> 列表缩略图 PhotoImage（Pillow ImageTk，缺失或损坏返回 None）
    fmt_time / fmt_size / STATUS_LABELS：行内文字格式化与状态中文名

不 import tkinter，不在导入时加载 Pillow；ImageTk 在调用时才导入（可选依赖缺失降级）。
"""

from __future__ import annotations

import io
from datetime import datetime

PREVIEW_W = 54   # 列表缩略图宽（480×640 待机帧按 3:4 缩放）
PREVIEW_H = 72   # 列表缩略图高

STATUS_LABELS = {
    "running": "生成中…",
    "succeeded": "已完成",
    "failed": "生成失败",
}


def preview_photo(data, master):
    """PNG 字节 -> 列表缩略图 PhotoImage；Pillow 缺失或图片损坏返回 None。"""
    if not data:
        return None
    try:
        from PIL import Image, ImageTk
        with Image.open(io.BytesIO(data)) as img:
            img = img.convert("RGBA")
            img.thumbnail((PREVIEW_W, PREVIEW_H), Image.LANCZOS)
            return ImageTk.PhotoImage(img, master=master)
    except Exception:
        return None


def fmt_time(text) -> str:
    """ISO 时间 -> 本地 'MM-DD HH:MM'；解析失败返回空串。"""
    if not text:
        return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.astimezone().strftime("%m-%d %H:%M")
    except ValueError:
        return text[:16]


def fmt_size(size) -> str:
    """字节数 -> 'x.x MB' / 'N KB'；非法或 <= 0 返回空串。"""
    try:
        n = int(size or 0)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    return f"{max(1, round(n / 1024))} KB"


__all__ = [
    "PREVIEW_W",
    "PREVIEW_H",
    "STATUS_LABELS",
    "preview_photo",
    "fmt_time",
    "fmt_size",
]