# -*- coding: utf-8 -*-
"""pet_icon.py —— 不加载整包皮肤，只读 manifest + 小图生成 20px 状态栏图标。

职责：
    load_mini_rgba：优先 manifest.mini 文件，其次 idle_0 头部裁剪
    render_icon：按 pet_skin.render_mini_icon 同规则缩放贴到底色方块

依赖 Pillow；不依赖 tkinter，可离线单测（返回 PIL.Image）。
rig / atlas-only 皮肤没有 mini 也没有 idle 帧文件时返回 None，不触发烘焙。
"""

from __future__ import annotations

from typing import Any

from PIL import Image

import pet.pet_skin as pet_skin  # 复用 manifest 读取 / 安全路径 / mini 裁剪

DEFAULT_BG = "#191e26"   # 与主窗卡片底色一致


def _rgb(hex_color: str) -> tuple[int, int, int]:
    """'#rrggbb' -> (r, g, b)；非法值回退默认底色。"""
    text = str(hex_color or DEFAULT_BG).lstrip("#")
    try:
        return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except (ValueError, IndexError):
        return 25, 30, 38


def _load_idle_frame(manifest: dict[str, Any],
                     skin_dir: str) -> Image.Image | None:
    """只读 idle_0 单张帧图（不加载其他帧）；缺失/损坏返回 None。"""
    frames = manifest.get("frames")
    if not isinstance(frames, dict):
        return None
    name = frames.get("idle_0")
    if not name:
        return None
    try:
        path = pet_skin._safe_join(skin_dir, name)
        with Image.open(path) as img:
            img.load()
            return img.convert("RGBA")
    except Exception:
        return None


def load_mini_rgba(skin_dir: str | None) -> Image.Image | None:
    """读取皮肤的小图标源图：优先 manifest.mini，其次 idle_0 头部裁剪。"""
    if not skin_dir:
        return None
    try:
        manifest = pet_skin._read_manifest(skin_dir)
    except Exception:
        return None
    mini = pet_skin._load_mini(manifest, skin_dir, {})
    if mini is not None:
        return mini
    idle = _load_idle_frame(manifest, skin_dir)
    if idle is None:
        return None
    try:
        return pet_skin._load_mini(manifest, skin_dir, {"idle_0": idle})
    except Exception:
        return None


def render_icon(skin_dir: str | None, size: int = 20,
                bg: str = DEFAULT_BG) -> Image.Image | None:
    """生成 size×size 的不透明图标；没有可用素材返回 None。"""
    src = load_mini_rgba(skin_dir)
    if src is None or src.width <= 0 or src.height <= 0:
        return None
    box = max(4, int(size) - 4)
    scale = min(box / src.width, box / src.height)
    thumb = src.resize(
        (max(1, round(src.width * scale)), max(1, round(src.height * scale))),
        Image.Resampling.LANCZOS)
    out = Image.new("RGB", (int(size), int(size)), _rgb(bg))
    out.paste(thumb.convert("RGB"),
              ((int(size) - thumb.width) // 2, (int(size) - thumb.height) // 2),
              thumb)
    return out


__all__ = ["DEFAULT_BG", "load_mini_rgba", "render_icon"]
