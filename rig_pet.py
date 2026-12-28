# -*- coding: utf-8 -*-
"""rig_pet.py —— 把 2.5D 骨骼皮肤加载成普通 Skin

加载时用 Pillow 把模板里的 idle / waving / jumping / click / run_left /
run_right 烘焙成离散帧，复用 BigFishPet 现有帧播放、定时器、气泡与 FX；
表情帧首次使用时再按当前帧懒烘焙，并写入 Skin.expression_resolver。
"""

from __future__ import annotations

import json
import os
from typing import Any

from PIL import Image

from rig_model import (
    RigError,
    bake_plan,
    expression_names,
    is_flat_name,
    normalize_expression,
    sample_clip,
    validate_rig,
)
from rig_render import RigRenderer


def _read_json(skin_dir: str, name: Any, what: str) -> Any:
    if not is_flat_name(name):
        raise RigError(f"{what} 文件名非法：{name}")
    path = os.path.join(skin_dir, str(name))
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError as exc:
        raise RigError(f"缺少 {name}") from exc
    except (OSError, ValueError) as exc:
        raise RigError(f"{what} 无法解析：{exc}") from exc


def load_rig_skin(skin_dir: str, manifest: dict[str, Any],
                  win: tuple[int, int], *, zoom: float = 1.0):
    """加载 2.5D rig 皮肤并返回 pet_skin.Skin；任何结构/素材问题抛 SkinError。"""
    import pet_skin

    render = manifest.get("render")
    if not isinstance(render, dict) or render.get("kind") != "rig":
        raise pet_skin.SkinError("缺少 2.5D 渲染描述")
    base_manifest = manifest
    manifest = pet_skin.scale_manifest(base_manifest, zoom, win=win)
    try:
        rig = _read_json(skin_dir, render.get("rig") or "rig.json", "rig.json")
        template = _read_json(
            skin_dir, render.get("template") or "template.json",
            "template.json")
        validate_rig(rig, template)
        renderer = RigRenderer(skin_dir, rig, template, manifest, win)
        plan = bake_plan(render, template)
    except RigError as exc:
        raise pet_skin.SkinError(f"2.5D 皮肤数据非法：{exc}") from exc
    if not plan:
        raise pet_skin.SkinError("2.5D 模板没有可烘焙动作")

    frames: dict[str, Image.Image] = {}
    frame_meta: dict[str, tuple[str, float, float]] = {}
    idle_keys: list[str] = []
    actions: dict[str, tuple[str, ...]] = {}
    action_steps: dict[str, int] = {}

    for spec in plan:
        name = str(spec["name"])
        keys: list[str] = []
        for index, t in enumerate(spec["times"]):
            blink = 1.0 if index in spec["blink_frames"] else 0.0
            pose = sample_clip(template, renderer.bones, name, t,
                               scale=renderer.factor)
            key = f"rig_{name}_{index}"
            try:
                frames[key] = renderer.render_frame(pose, blink=blink)
            except (OSError, ValueError, RigError) as exc:
                raise pet_skin.SkinError(
                    f"2.5D 帧渲染失败 {key}：{exc}") from exc
            frame_meta[key] = (name, float(t), blink)
            keys.append(key)
        if name == "idle":
            idle_keys = keys
        else:
            actions[name] = tuple(keys)
            action_steps[name] = int(spec["step_ms"])

    if not idle_keys:
        raise pet_skin.SkinError("2.5D 模板缺少 idle 帧")

    def resolver(base_key: str, expression: str) -> str:
        expr = normalize_expression(rig, expression)
        if expr == "neutral" or base_key not in frame_meta:
            return base_key
        expr_key = f"e_{expr}_{base_key}"
        if expr_key in frames:
            return expr_key
        name, t, blink = frame_meta[base_key]
        try:
            pose = sample_clip(template, renderer.bones, name, t,
                               scale=renderer.factor)
            frames[expr_key] = renderer.render_frame(
                pose, expression=expr, blink=blink)
        except (OSError, ValueError, RigError):
            return base_key
        return expr_key

    motion = manifest.get("motion") or {}
    default_action_step = pet_skin._clamp_step(
        motion.get("action_step_ms"), pet_skin.DEFAULT_ACTION_STEP_MS)
    idle_step = pet_skin._clamp_step(
        render.get("idle_step_ms", motion.get("idle_step_ms", 200)), 200)
    fx = manifest.get("fx") or {}
    skin = pet_skin.Skin(
        frames=frames,
        size=(int(win[0]), int(win[1])),
        manifest=manifest,
        head_box=tuple(int(v) for v in manifest["head_box"]),  # type: ignore[arg-type]
        mouth_point=tuple(int(v) for v in manifest.get(
            "mouth_point", [win[0] // 2, win[1] // 2])),  # type: ignore[arg-type]
        bubble_top=int((manifest.get("bubble") or {}).get("top", 6)),
        bubble_pad=int((manifest.get("bubble") or {}).get("pad", 14)),
        bubble_max_width=int((manifest.get("bubble") or {}).get(
            "max_width", win[0] - 44)),
        fx_kind=str(fx.get("kind", "hearts")),
        fx_colors=tuple(fx.get("colors", ["#FF9DB3"])),
        fx_count=tuple(fx.get("count", [2, 4])),  # type: ignore[arg-type]
        has_blink=False,
        mini_rgba=pet_skin._load_mini(manifest, skin_dir, {}),
        cache_key=pet_skin._fingerprint(skin_dir, manifest),
        warning="",
        idle_keys=tuple(idle_keys),
        idle_step_ms=idle_step,
        actions=actions,
        action_steps_ms=action_steps,
        action_step_ms=default_action_step,
        expressions=expression_names(rig),
        expression_resolver=resolver,
        zoom=float(zoom),
        base_manifest=base_manifest,
    )
    return skin
