# -*- coding: utf-8 -*-
"""proc_frames.py —— 程序化动作的虚拟帧（Pillow，不依赖 tkinter）。

职责：
    ProceduralFrames(Mapping)：在基础帧表上叠加虚拟帧 proc_<action>_<i>，
        首次访问时把源帧还原 RGBA -> 以脚底为 pivot 仿射变换（缩放/旋转/平移）
        -> 重新压平到透明色键 MAGIC 并修补色键洞（保持软边不混色键）
    prepare(skin, skin_dir)：给 skins_root() 下的平铺位图安装皮肤追加程序化动作（幂等）
    should_add(skin, skin_dir)：排除内置小鲸娘 / 鱼兜底 / degraded / 非安装目录皮肤

只服务试衣间 / 桌宠库安装皮肤；真实动作帧与程序化动作同名时真实帧优先。
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from PIL import Image, ImageChops

import pet.pet_actions as pet_actions
from pet.fish_art import MAGIC, OUTLINE, flatten_on_magic
from pet.frame_memory import ByteLRU, MIB

SX_RANGE = (0.8, 1.2)          # 水平缩放允许范围（防非法规格把形象压坏）
SY_RANGE = (0.8, 1.2)          # 垂直缩放允许范围
ROT_LIMIT = 10.0               # 旋转角度上限（度）
SHIFT_LIMIT = 0.3              # 平移比例上限（窗口宽/高）
DEFAULT_THRESHOLD = 130        # 压平 alpha 阈值缺省值
DEFAULT_GROW = 1               # 描边外扩像素缺省值
DEFAULT_BOTTOM_RATIO = 0.92    # 清单缺 anchor 时的脚底 pivot 近似位置
PROC_FRAME_CACHE_MAX = 128
PROC_FRAME_CACHE_MAX_BYTES = 24 * MIB


def _rgb(hex_color: str) -> tuple[int, int, int]:
    """#RRGGBB -> (r, g, b)；非法颜色回退描边色。"""
    text = str(hex_color or "").lstrip("#")
    if len(text) != 6:
        text = OUTLINE.lstrip("#")
    try:
        return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        text = OUTLINE.lstrip("#")
        return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _num(value: Any, default: float) -> float:
    """宽松数值转换；非法 / 非有限值返回 default。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def _clamp(value: Any, lo: float, hi: float, default: float) -> float:
    return max(lo, min(hi, _num(value, default)))


def _to_rgba(frame: Image.Image, outline_color: str) -> Image.Image:
    """把 MAGIC 压平的 RGB 帧还原成 RGBA（透明区填描边色，保留硬边 alpha）。"""
    rgb = frame.convert("RGB")
    magic = Image.new("RGB", rgb.size, _rgb(MAGIC))
    diff = ImageChops.difference(rgb, magic)
    r, g, b = diff.split()
    dmax = ImageChops.lighter(ImageChops.lighter(r, g), b)
    alpha = dmax.point(lambda v: 255 if v else 0)
    colored = Image.composite(
        rgb, Image.new("RGB", rgb.size, _rgb(outline_color)), alpha)
    rgba = colored.convert("RGBA")
    rgba.putalpha(alpha)
    return rgba


def _seal_holes(frame: Image.Image, alpha: Image.Image, threshold: int,
                outline_color: str) -> Image.Image:
    """把“可见但被混色成 MAGIC 色键”的像素改成描边色，避免透明色键小洞。"""
    magic = Image.new("RGB", frame.size, _rgb(MAGIC))
    holes = ImageChops.difference(frame, magic).convert("L").point(
        lambda v: 255 if v == 0 else 0)
    holes = ImageChops.multiply(holes, alpha.point(
        lambda v: 255 if v >= threshold else 0))
    if holes.getbbox() is None:
        return frame
    return Image.composite(Image.new("RGB", frame.size, _rgb(outline_color)),
                           frame, holes)


def _affine_coeffs(sx: float, sy: float, rot: float, pivot: tuple[float, float],
                   tx: float, ty: float) -> tuple[float, float, float,
                                                   float, float, float]:
    """输出 -> 输入的仿射系数：绕 pivot 缩放/旋转再平移 (tx, ty) 的逆变换。"""
    rad = math.radians(rot)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    a, b = cos_a / sx, sin_a / sx
    d, e = -sin_a / sy, cos_a / sy
    px, py = pivot
    ox, oy = px + tx, py + ty
    c = px - a * ox - b * oy
    f = py - d * ox - e * oy
    return (a, b, c, d, e, f)


def render_step(frame: Image.Image, step: pet_actions.ProcStep,
                manifest: Any, size: tuple[int, int]) -> Image.Image:
    """把一张已压平的 MAGIC 帧按步骤做仿射变换并重新压平回 MAGIC 背景。"""
    outline = manifest.get("outline") if isinstance(manifest, dict) else None
    outline = outline if isinstance(outline, dict) else {}
    color = str(outline.get("color") or OUTLINE)
    threshold = int(_clamp(outline.get("threshold"), 1, 254, DEFAULT_THRESHOLD))
    grow = int(_clamp(outline.get("grow"), 0, 4, DEFAULT_GROW))
    anchor = manifest.get("anchor") if isinstance(manifest, dict) else None
    bottom = anchor.get("bottom_y") if isinstance(anchor, dict) else None

    rgba = _to_rgba(frame, color)
    w, h = rgba.size
    pivot_y = _clamp(bottom, 1, h, h * DEFAULT_BOTTOM_RATIO)
    pivot = (w / 2.0, pivot_y)
    sx = _clamp(step.sx, SX_RANGE[0], SX_RANGE[1], 1.0)
    sy = _clamp(step.sy, SY_RANGE[0], SY_RANGE[1], 1.0)
    rot = _clamp(step.rot, -ROT_LIMIT, ROT_LIMIT, 0.0)
    tx = _clamp(step.dx, -SHIFT_LIMIT, SHIFT_LIMIT, 0.0) * w
    ty = -_clamp(step.dy, -SHIFT_LIMIT, SHIFT_LIMIT, 0.0) * h
    coeffs = _affine_coeffs(sx, sy, rot, pivot, tx, ty)
    moved = rgba.transform(rgba.size, Image.Transform.AFFINE, coeffs,
                           resample=Image.Resampling.BICUBIC)
    flat = flatten_on_magic(moved, magic=MAGIC, outline=color,
                            threshold=threshold, grow=grow)
    return _seal_holes(flat, moved.getchannel("A"), threshold, color)


class ProceduralFrames(Mapping):
    """基础帧 + 程序化虚拟帧的组合帧表；虚拟帧首次访问才渲染并缓存。"""

    def __init__(self, base_frames: Mapping, virtual: dict,
                 manifest: Any, size: tuple[int, int]):
        self._base = base_frames
        self._virtual = virtual          # {虚拟帧键: (源帧键, ProcStep)}
        self._manifest = manifest
        self._size = (int(size[0]), int(size[1]))
        self._cache = ByteLRU(PROC_FRAME_CACHE_MAX, PROC_FRAME_CACHE_MAX_BYTES)

    def memory_bytes(self) -> int:
        return self._cache.memory_bytes()

    def __len__(self) -> int:
        return len(self._base) + len(self._virtual)

    def __iter__(self):
        yield from self._base
        yield from self._virtual

    def __contains__(self, key) -> bool:
        return key in self._virtual or key in self._base

    def __getitem__(self, key: str) -> Image.Image:
        if key in self._base:
            return self._base[key]
        entry = self._virtual.get(key)
        if entry is None:
            raise KeyError(key)
        img = self._cache.get(key)
        if img is None:
            src_key, step = entry
            img = render_step(self._base[src_key], step, self._manifest,
                              self._size)
            self._cache.put(key, img)
        return img


def should_add(skin: Any, skin_dir: Any) -> bool:
    """是否该给这只皮肤追加程序化动作：非 degraded、已安装平铺皮肤且有 idle_0。"""
    if skin is None or getattr(skin, "degraded", False):
        return False
    frames = getattr(skin, "frames", None)
    if frames is None or isinstance(frames, ProceduralFrames):
        return False
    if "idle_0" not in frames:
        return False
    if not isinstance(skin_dir, str) or not skin_dir:
        return False
    try:
        import pet.pet_skin as pet_skin
        root = os.path.realpath(pet_skin.skins_root())
        path = os.path.realpath(skin_dir)
        if os.path.commonpath([root, path]) != root:
            return False
    except Exception:
        return False
    return True


def _plan(skin: Any) -> tuple[dict, dict, dict]:
    """生成虚拟帧表与动作表；已有同名真实动作 / 缺源帧的动作跳过。"""
    frames = skin.frames
    existing = dict(getattr(skin, "actions", {}) or {})
    virtual: dict[str, tuple[str, pet_actions.ProcStep]] = {}
    actions: dict[str, tuple[str, ...]] = {}
    steps: dict[str, int] = {}
    for act in pet_actions.PROC_ACTIONS:
        if act.name in existing:
            continue
        keys: list[str] = []
        for i, step in enumerate(act.steps):
            src = step.src if step.src in frames else "idle_0"
            if src not in frames:
                continue
            key = pet_actions.proc_frame_keys(act.name)[i]
            virtual[key] = (src, step)
            keys.append(key)
        if keys:
            actions[act.name] = tuple(keys)
            steps[act.name] = act.step_ms
    return virtual, actions, steps


def prepare(skin: Any, skin_dir: Any) -> Any:
    """给皮肤追加程序化动作并返回新 Skin；不适用 / 已增强时原样返回。"""
    if not should_add(skin, skin_dir):
        return skin
    try:
        virtual, actions, steps = _plan(skin)
        if not virtual:
            return skin
        frames = ProceduralFrames(skin.frames, virtual, skin.manifest,
                                  skin.size)
        merged_actions = {**actions, **dict(getattr(skin, "actions", {}) or {})}
        merged_steps = {**steps,
                        **dict(getattr(skin, "action_steps_ms", {}) or {})}
        return replace(skin, frames=frames, actions=merged_actions,
                       action_steps_ms=merged_steps)
    except Exception:
        return skin


__all__ = [
    "SX_RANGE", "SY_RANGE", "ROT_LIMIT", "SHIFT_LIMIT", "ProceduralFrames",
    "render_step", "should_add", "prepare",
]