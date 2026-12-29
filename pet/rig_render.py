# -*- coding: utf-8 -*-
"""rig_render.py —— 用 Pillow 把 2.5D 骨骼姿势合成成窗口帧

职责：
    读取 rig.json 的部件贴图并预缩放到窗口尺寸
    -> 按骨骼世界矩阵对每个部件做仿射变换（含眼部眨眼/视线变换）
    -> alpha 合成到透明画布
    -> 复用 fish_art.flatten_on_magic 转成 Tk 透明色键可用的 RGB 帧

坐标系：模板/rig 都是 480×640 画布坐标，这里统一按 manifest 的
canvas/window/anchor 换算到窗口坐标（默认正好 0.5 缩放 + 居中 + 基线对齐）。
"""

from __future__ import annotations

import os
from collections import OrderedDict
from typing import Any

from PIL import Image, ImageChops

from pet.fish_art import MAGIC, OUTLINE, flatten_on_magic
from pet.rig_model import (
    RigError,
    around,
    build_bones,
    eye_transform,
    face_spec,
    invert_affine,
    is_flat_name,
    mat_mul,
    sort_parts,
    world_transforms,
)

EXPRESSION_CACHE_LIMIT = 8


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _require_file(skin_dir: str, name: Any, what: str) -> str:
    if not is_flat_name(name):
        raise RigError(f"{what} 文件名非法：{name}")
    path = os.path.join(skin_dir, str(name))
    if not os.path.isfile(path):
        raise RigError(f"{what} 缺少文件：{name}")
    return path


class RigRenderer:
    """一个 2.5D 皮肤的渲染器：预缩放贴图 + 骨骼/部件布局 + 表情覆盖贴图缓存。"""

    def __init__(self, skin_dir: str, rig: dict, template: dict,
                 manifest: dict, win: tuple[int, int]):
        self.skin_dir = skin_dir
        self.rig = rig
        self.template = template
        self.manifest = manifest
        self.win = (int(win[0]), int(win[1]))
        canvas = template["canvas"]
        self.cw = float(canvas["w"])
        self.ch = float(canvas["h"])
        scale = manifest.get("scale", 1.0)
        try:
            scale = float(scale)
        except (TypeError, ValueError):
            scale = 1.0
        factor = min(self.win[0] / self.cw, self.win[1] / self.ch) * scale
        if factor <= 0:
            raise RigError("窗口缩放比例非法")
        self.factor = factor
        self.scaled_w = max(1, round(self.cw * factor))
        self.scaled_h = max(1, round(self.ch * factor))
        self.ox = (self.win[0] - self.scaled_w) // 2
        baseline_y = float((manifest.get("canvas") or {}).get("baseline_y", self.ch))
        bottom_y = float((manifest.get("anchor") or {}).get("bottom_y", self.win[1]))
        self.oy = int(round(bottom_y - baseline_y * factor))
        self.bones = build_bones(template, rig, scale=factor,
                                 offset=(float(self.ox), float(self.oy)))
        self.parts = sort_parts(template)
        self.textures: dict[str, Image.Image] = {}
        for part_id, fname in (rig.get("textures") or {}).items():
            self.textures[str(part_id)] = self._load_texture(fname, f"部件贴图 {part_id}")
        self._expression_cache: OrderedDict[str, dict[str, Image.Image]] = OrderedDict()
        outline = manifest.get("outline") or {}
        self.outline_color = str(outline.get("color", OUTLINE))
        self.outline_threshold = int(outline.get("threshold", 130))
        self.outline_grow = int(outline.get("grow", 0))

    def _load_texture(self, fname: Any, what: str) -> Image.Image:
        path = _require_file(self.skin_dir, fname, what)
        try:
            img = Image.open(path)
            img.load()
            img = img.convert("RGBA")
        except (OSError, ValueError) as exc:
            raise RigError(f"{what} 解码失败 {fname}: {exc}") from exc
        if img.size != (self.scaled_w, self.scaled_h):
            img = img.resize((self.scaled_w, self.scaled_h), Image.Resampling.LANCZOS)
        return img

    def expression_textures(self, expression: str) -> dict[str, Image.Image]:
        """表情覆盖贴图（只覆盖声明了替换贴图的部件）；按 LRU 缓存少量表情。"""
        raw = (self.rig.get("expressions") or {}).get(expression)
        if not isinstance(raw, dict):
            return {}
        cached = self._expression_cache.get(expression)
        if cached is not None:
            self._expression_cache.move_to_end(expression)
            return cached
        loaded: dict[str, Image.Image] = {}
        for part_id, fname in (raw.get("textures") or {}).items():
            loaded[str(part_id)] = self._load_texture(
                fname, f"表情 {expression} 贴图 {part_id}")
        self._expression_cache[expression] = loaded
        while len(self._expression_cache) > EXPRESSION_CACHE_LIMIT:
            self._expression_cache.popitem(last=False)
        return loaded

    def render_rgba(self, pose: dict, *, expression: str = "neutral",
                    blink: float = 0.0,
                    gaze: tuple[float, float] = (0.0, 0.0)) -> Image.Image:
        """按骨骼姿势合成一张窗口尺寸 RGBA 图。"""
        canvas = Image.new("RGBA", self.win, (0, 0, 0, 0))
        overrides = self.expression_textures(expression) if expression != "neutral" else {}
        world = world_transforms(self.bones, pose)
        for part in self.parts:
            part_id = str(part["id"])
            image = overrides.get(part_id) or self.textures.get(part_id)
            if image is None:
                continue
            matrix = world.get(str(part["bone"]))
            if matrix is None:
                continue
            if part.get("eye"):
                spec = face_spec(self.rig, self.template, str(part["eye"]))
                eye = eye_transform(
                    spec, (self.cw, self.ch), blink_amount=blink, gaze=gaze,
                    scale=self.factor, offset=(float(self.ox), float(self.oy)))
                matrix = mat_mul(matrix, around(
                    eye["center"], 0.0, eye["dx"], eye["dy"], 1.0, eye["scale_y"]))
            inv = invert_affine(matrix)
            layer = image.transform(
                self.win, Image.Transform.AFFINE,
                (inv[0], inv[2], inv[4], inv[1], inv[3], inv[5]),
                resample=Image.Resampling.BICUBIC,
            )
            canvas.alpha_composite(layer)
        return canvas

    def render_frame(self, pose: dict, *, expression: str = "neutral",
                     blink: float = 0.0,
                     gaze: tuple[float, float] = (0.0, 0.0)) -> Image.Image:
        """合成并压成不透明 RGB 帧（背景严格等于 MAGIC，可直接给 Tk 色键）。"""
        rgba = self.render_rgba(pose, expression=expression,
                                blink=blink, gaze=gaze)
        frame = flatten_on_magic(
            rgba, magic=MAGIC, outline=self.outline_color,
            threshold=self.outline_threshold, grow=self.outline_grow)
        return _seal_magic_holes(
            frame, rgba.getchannel("A"), self.outline_threshold,
            self.outline_color)


def _seal_magic_holes(frame: Image.Image, alpha: Image.Image,
                      threshold: int, outline_color: str) -> Image.Image:
    """把可见但被描边混色成 MAGIC 的像素补成描边色（与 pet_skin 同逻辑）。"""
    magic_rgb = Image.new("RGB", frame.size, _rgb(MAGIC))
    holes = ImageChops.difference(frame, magic_rgb).convert("L").point(
        lambda v: 255 if v == 0 else 0)
    holes = ImageChops.multiply(holes, alpha.point(
        lambda v: 255 if v >= threshold else 0))
    if holes.getbbox() is None:
        return frame
    return Image.composite(
        Image.new("RGB", frame.size, _rgb(outline_color)), frame, holes)
