# -*- coding: utf-8 -*-
"""frame_memory.py —— 帧图像内存核算与字节上限 LRU（不依赖 tkinter / Pillow）。

职责：
    image_bytes：按尺寸 × 通道数估算单张图内存
    frames_bytes：估算帧表内存；懒映射提供 memory_bytes() 时直接采用，不遍历触发解码
    skin_bytes：估算 Skin 的帧 + mini 图内存（共享图只计一次）
    ByteLRU：同时受条数与字节上限约束的 LRU；超预算的新项不入缓存，但仍返回给调用方
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

MIB = 1024 * 1024

_BANDS_BY_MODE = {
    "1": 1, "L": 1, "P": 1, "LA": 2, "RGB": 3, "RGBA": 4,
    "CMYK": 4, "I": 4, "I;16": 2, "F": 4,
}


def image_bytes(image: Any, *, bands: int | None = None) -> int:
    """按宽 × 高 × 通道数估算图片占用的字节数；失败返回 0。"""
    if image is None:
        return 0
    try:
        width, height = image.size
        width, height = max(0, int(width)), max(0, int(height))
        if bands is None:
            getbands = getattr(image, "getbands", None)
            if callable(getbands):
                bands = len(getbands())
            else:
                mode = str(getattr(image, "mode", "") or "")
                bands = _BANDS_BY_MODE.get(mode, 4)
        return width * height * max(0, int(bands))
    except Exception:
        return 0


def frames_bytes(frames: Any) -> int:
    """估算帧表的字节数；懒帧表通过 memory_bytes() 上报已缓存部分，不遍历解码。"""
    if frames is None:
        return 0
    memory = getattr(frames, "memory_bytes", None)
    if callable(memory):
        try:
            return max(0, int(memory()))
        except Exception:
            return 0
    if not isinstance(frames, Mapping):
        return 0
    seen: set[int] = set()
    total = 0
    try:
        values = frames.values()
    except Exception:
        return 0
    for image in values:
        oid = id(image)
        if oid in seen:
            continue
        seen.add(oid)
        total += image_bytes(image)
    return total


def skin_bytes(skin: Any) -> int:
    """估算不会触发解码的 Skin 内存：帧 + mini 图。"""
    if skin is None:
        return 0
    memory = getattr(skin, "memory_bytes", None)
    if callable(memory):
        try:
            return max(0, int(memory()))
        except Exception:
            pass
    return (frames_bytes(getattr(skin, "frames", None))
            + image_bytes(getattr(skin, "mini_rgba", None)))


class ByteLRU:
    """条数 + 字节双上限 LRU；get 会刷新最近使用，超预算的 put 不缓存。"""

    def __init__(self, max_entries: int | None = None,
                 max_bytes: int | None = None, *,
                 sizer: Any = image_bytes):
        self._max_entries = (None if max_entries is None
                             else max(0, int(max_entries)))
        self._max_bytes = (None if max_bytes is None
                           else max(0, int(max_bytes)))
        self._sizer = sizer
        self._items: "OrderedDict[Any, tuple[Any, int]]" = OrderedDict()
        self._bytes = 0

    def get(self, key, default=None):
        entry = self._items.get(key)
        if entry is None:
            return default
        self._items.move_to_end(key)
        return entry[0]

    def __getitem__(self, key):
        entry = self._items[key]
        self._items.move_to_end(key)
        return entry[0]

    def __setitem__(self, key, value):
        self.put(key, value)

    def __contains__(self, key) -> bool:
        return key in self._items

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    def keys(self):
        return list(self._items.keys())

    def values(self):
        return [entry[0] for entry in self._items.values()]

    def items(self):
        return [(key, entry[0]) for key, entry in self._items.items()]

    def memory_bytes(self) -> int:
        return self._bytes

    def put(self, key, value, size: int | None = None) -> bool:
        """插入/更新；返回是否真正存入缓存（超预算返回 False）。"""
        if size is None:
            try:
                size = int(self._sizer(value))
            except Exception:
                size = 0
        size = max(0, int(size))
        if key in self._items:
            _old, old_size = self._items.pop(key)
            self._bytes -= old_size
        if self._max_entries is not None and self._max_entries <= 0:
            return False
        if self._max_bytes is not None and size > self._max_bytes:
            return False
        while self._items and (
                (self._max_entries is not None
                 and len(self._items) >= self._max_entries)
                or (self._max_bytes is not None
                    and self._bytes + size > self._max_bytes)):
            _key, (_value, old_size) = self._items.popitem(last=False)
            self._bytes -= old_size
        self._items[key] = (value, size)
        self._bytes += size
        return True

    def pop(self, key, default=None):
        entry = self._items.pop(key, None)
        if entry is None:
            return default
        self._bytes -= entry[1]
        return entry[0]

    def clear(self) -> None:
        self._items.clear()
        self._bytes = 0


__all__ = [
    "MIB", "image_bytes", "frames_bytes", "skin_bytes", "ByteLRU",
]