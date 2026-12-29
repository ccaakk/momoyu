# -*- coding: utf-8 -*-
"""zoom_preview.py —— 桌宠缩放预览的皮肤缓存（不依赖 tkinter，可离线单测）。

职责：
    PreviewCache：按 (底图 cache_key 或 id, 缩放百分比) LRU 复用
    pet_skin.scale_skin_for_preview 的结果，滚轮来回滚动同一档位不重复重建
    （每次重建都要深拷贝 manifest + 新建 _ScaledFrames）。

依赖 pet_skin（Pillow），但不依赖 tkinter / work_timer。
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

DEFAULT_LIMIT = 6                 # 默认保留的预览档位数（50%–400% 常用几档）


def _base_id(base_skin: Any) -> Any:
    """底图标识：内容指纹 + 底图自身档位（同指纹不同倍率的像素不同，不能共用）。"""
    try:
        zoom = float(getattr(base_skin, "zoom", 1.0) or 1.0)
    except (TypeError, ValueError):
        zoom = 1.0
    pct = int(round(zoom * 100.0))
    key = getattr(base_skin, "cache_key", None)
    return (key, pct) if key else ("id", id(base_skin), pct)


class PreviewCache:
    """缩放预览皮肤的 LRU 缓存；同一 (底图, 档位) 返回同一个 Skin 对象。"""

    def __init__(self, limit: int = DEFAULT_LIMIT):
        try:
            self._limit = max(1, int(limit))
        except (TypeError, ValueError):
            self._limit = DEFAULT_LIMIT
        self._items: "OrderedDict[tuple, Any]" = OrderedDict()

    def get(self, base_skin: Any, pct: int) -> Any:
        """取 base_skin 在 pct 百分比下的预览皮肤；未命中时调用 pet_skin 生成。"""
        import pet.pet_skin as pet_skin
        try:
            percent = int(pct)
        except (TypeError, ValueError):
            percent = 100
        key = (_base_id(base_skin), percent)
        hit = self._items.get(key)
        if hit is not None:
            self._items.move_to_end(key)
            return hit
        skin = pet_skin.scale_skin_for_preview(
            base_skin, pet_skin.percent_to_zoom(percent))
        self._items[key] = skin
        self._items.move_to_end(key)
        while len(self._items) > self._limit:
            self._items.popitem(last=False)
        return skin

    def clear(self) -> None:
        """清空全部预览缓存。"""
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)


__all__ = ["DEFAULT_LIMIT", "PreviewCache"]
