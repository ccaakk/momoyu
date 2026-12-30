# -*- coding: utf-8 -*-
"""photo_cache.py —— 桌宠 Tk PhotoImage 的有界 LRU（不依赖 tkinter，可离线测试）。

职责：
    photo_bytes：按 宽 × 高 × 4 估算 Tk 图片内存
    PhotoCache.get：按 key 复用 PhotoImage；未命中用 factory 创建后按字节/条数淘汰
        旧项；protected 中的 key（当前画布正在显示的帧）不会被淘汰；
        超出预算的新图仍返回给调用方，但不留在缓存里
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

from pet.frame_memory import MIB

DEFAULT_PHOTO_CACHE_MAX_BYTES = 64 * MIB
DEFAULT_PHOTO_CACHE_MAX_ENTRIES = 1024


def photo_bytes(photo: Any) -> int:
    """估算 Tk PhotoImage 字节数（Tk 内部每像素 4 字节）；失败返回 0。"""
    if photo is None:
        return 0
    try:
        width_fn = getattr(photo, "width", None)
        height_fn = getattr(photo, "height", None)
        width = width_fn() if callable(width_fn) else int(width_fn or 0)
        height = height_fn() if callable(height_fn) else int(height_fn or 0)
        return max(0, int(width)) * max(0, int(height)) * 4
    except Exception:
        return 0


class PhotoCache:
    """条数 + 字节双上限的 PhotoImage LRU，支持保护当前显示帧。"""

    def __init__(self, max_bytes: int = DEFAULT_PHOTO_CACHE_MAX_BYTES,
                 max_entries: int = DEFAULT_PHOTO_CACHE_MAX_ENTRIES, *,
                 sizer: Any = photo_bytes):
        self._max_bytes = max(0, int(max_bytes))
        self._max_entries = max(0, int(max_entries))
        self._sizer = sizer
        self._items: "OrderedDict[Any, tuple[Any, int]]" = OrderedDict()
        self._bytes = 0

    def get(self, key, factory, *, protected=()):
        """取 key 对应的图；未命中时调用 factory() 并尝试入缓存（返回新图）。"""
        hit = self._items.get(key)
        if hit is not None:
            self._items.move_to_end(key)
            return hit[0]
        photo = factory()
        self._store(key, photo, protected)
        return photo

    def _store(self, key, photo, protected) -> bool:
        try:
            size = max(0, int(self._sizer(photo)))
        except Exception:
            size = 0
        if key in self._items:
            _old, old_size = self._items.pop(key)
            self._bytes -= old_size
        if self._max_entries <= 0 or size > self._max_bytes:
            return False
        keep = {key, *protected}
        while self._items and (
                len(self._items) >= self._max_entries
                or self._bytes + size > self._max_bytes):
            victim = next((k for k in self._items if k not in keep), None)
            if victim is None:
                return False
            _value, old_size = self._items.pop(victim)
            self._bytes -= old_size
        self._items[key] = (photo, size)
        self._bytes += size
        return True

    def __contains__(self, key) -> bool:
        return key in self._items

    def __len__(self) -> int:
        return len(self._items)

    def memory_bytes(self) -> int:
        return self._bytes

    def clear(self) -> None:
        self._items.clear()
        self._bytes = 0


__all__ = [
    "DEFAULT_PHOTO_CACHE_MAX_BYTES", "DEFAULT_PHOTO_CACHE_MAX_ENTRIES",
    "photo_bytes", "PhotoCache",
]