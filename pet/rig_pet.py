# -*- coding: utf-8 -*-
"""rig_pet.py —— 把 2.5D 骨骼皮肤加载成普通 Skin

加载时用 Pillow 把模板里的 idle / waving / jumping / click / run_left /
run_right 烘焙成离散帧，并写入皮肤目录下 .rig-cache/（按素材指纹 + 缩放档
缓存，二次加载直接解码 PNG，不构造 RigRenderer）；表情帧首次使用时按当前
帧懒烘焙并写穿缓存，通过 Skin.expression_resolver 提供给 BigFishPet。
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable

from PIL import Image

import pet.rig_cache as rig_cache
from pet.rig_model import (
    RigError,
    bake_plan,
    expression_names,
    is_flat_name,
    normalize_expression,
    sample_clip,
    validate_rig,
)
from pet.rig_render import RigRenderer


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


def _read_rig_docs(skin_dir: str, render: dict[str, Any]) -> tuple[dict, dict]:
    """读取并校验 rig.json / template.json；RigError 转成 SkinError。"""
    import pet.pet_skin as pet_skin
    try:
        rig = _read_json(skin_dir, render.get("rig") or "rig.json", "rig.json")
        template = _read_json(
            skin_dir, render.get("template") or "template.json",
            "template.json")
        validate_rig(rig, template)
        return rig, template
    except RigError as exc:
        raise pet_skin.SkinError(f"2.5D 皮肤数据非法：{exc}") from exc


def _make_renderer(skin_dir: str, rig: dict, template: dict,
                   manifest: dict, win: tuple[int, int]) -> RigRenderer:
    """按需构造 RigRenderer（加载/缩放全部部件 PNG，较慢）。"""
    import pet.pet_skin as pet_skin
    try:
        return RigRenderer(skin_dir, rig, template, manifest, win)
    except RigError as exc:
        raise pet_skin.SkinError(f"2.5D 皮肤数据非法：{exc}") from exc


def _plan_frames(plan: list[dict]):
    """把烘焙计划展开成帧元数据：返回 idle_keys/actions/action_steps/frame_meta。"""
    frame_meta: dict[str, tuple[str, float, float]] = {}
    idle_keys: list[str] = []
    actions: dict[str, tuple[str, ...]] = {}
    action_steps: dict[str, int] = {}
    for spec in plan:
        name = str(spec["name"])
        keys: list[str] = []
        for index, t in enumerate(spec["times"]):
            blink = 1.0 if index in spec["blink_frames"] else 0.0
            key = f"rig_{name}_{index}"
            frame_meta[key] = (name, float(t), blink)
            keys.append(key)
        if name == "idle":
            idle_keys = keys
        else:
            actions[name] = tuple(keys)
            action_steps[name] = int(spec["step_ms"])
    return idle_keys, actions, action_steps, frame_meta


def _bake_frame(renderer: RigRenderer, template: dict, name: str, t: float,
                blink: float, expression: str | None = None) -> Image.Image:
    """渲染单帧：sample_clip 取姿态后交给 RigRenderer.render_frame。"""
    pose = sample_clip(template, renderer.bones, name, t,
                       scale=renderer.factor)
    if expression is None:
        return renderer.render_frame(pose, blink=blink)
    return renderer.render_frame(pose, expression=expression, blink=blink)


def _bake_all(renderer: RigRenderer, template: dict,
              frame_meta: dict[str, tuple[str, float, float]]
              ) -> dict[str, Image.Image]:
    """按帧元数据顺序烘焙全部基础帧；渲染失败转 SkinError。"""
    import pet.pet_skin as pet_skin
    frames: dict[str, Image.Image] = {}
    for key, (name, t, blink) in frame_meta.items():
        try:
            frames[key] = _bake_frame(renderer, template, name, t, blink)
        except (OSError, ValueError, RigError) as exc:
            raise pet_skin.SkinError(
                f"2.5D 帧渲染失败 {key}：{exc}") from exc
    return frames


def _make_resolver(skin_dir: str, fingerprint: Any, zoom_pct: int,
                   win: tuple[int, int], rig: dict, template: dict,
                   manifest: dict,
                   frame_meta: dict[str, tuple[str, float, float]],
                   frames: dict[str, Image.Image],
                   holder: dict[str, Any]) -> Callable[[str, str], str]:
    """表情解析器：查内存帧 → 查磁盘缓存 → 懒建 renderer 烘焙并写盘。"""

    def get_renderer() -> RigRenderer:
        if holder.get("renderer") is None:
            holder["renderer"] = _make_renderer(
                skin_dir, rig, template, manifest, win)
        return holder["renderer"]

    def resolver(base_key: str, expression: str) -> str:
        expr = normalize_expression(rig, expression)
        if expr == "neutral" or base_key not in frame_meta:
            return base_key
        expr_key = f"e_{expr}_{base_key}"
        if expr_key in frames:
            return expr_key
        cached = rig_cache.load_frame(skin_dir, fingerprint, zoom_pct,
                                      expr_key, win)
        if cached is not None:
            frames[expr_key] = cached
            return expr_key
        name, t, blink = frame_meta[base_key]
        try:
            frame = _bake_frame(get_renderer(), template, name, t, blink, expr)
        except Exception:  # 任何渲染失败都退回基础帧
            return base_key
        frames[expr_key] = frame
        rig_cache.save_frame(skin_dir, fingerprint, zoom_pct, expr_key, frame)
        return expr_key

    return resolver


def _build_skin(skin_dir: str, base_manifest: dict, manifest: dict,
                win: tuple[int, int], zoom: float, render: dict, rig: dict,
                frames: dict[str, Image.Image], idle_keys: list[str],
                actions: dict[str, tuple[str, ...]],
                action_steps: dict[str, int],
                resolver: Callable[[str, str], str], fingerprint: Any):
    """组装 pet_skin.Skin（字段与拆分前一致）。"""
    import pet.pet_skin as pet_skin
    motion = manifest.get("motion") or {}
    default_action_step = pet_skin._clamp_step(
        motion.get("action_step_ms"), pet_skin.DEFAULT_ACTION_STEP_MS)
    idle_step = pet_skin._clamp_step(
        render.get("idle_step_ms", motion.get("idle_step_ms", 200)), 200)
    fx = manifest.get("fx") or {}
    return pet_skin.Skin(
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
        cache_key=fingerprint,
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


def load_rig_skin(skin_dir: str, manifest: dict[str, Any],
                  win: tuple[int, int], *, zoom: float = 1.0,
                  fingerprint: Any = None):
    """加载 2.5D rig 皮肤并返回 pet_skin.Skin；命中磁盘缓存时不构造渲染器。"""
    import pet.pet_skin as pet_skin

    render = manifest.get("render")
    if not isinstance(render, dict) or render.get("kind") != "rig":
        raise pet_skin.SkinError("缺少 2.5D 渲染描述")
    base_manifest = manifest
    manifest = pet_skin.scale_manifest(base_manifest, zoom, win=win)
    rig, template = _read_rig_docs(skin_dir, render)
    try:
        plan = bake_plan(render, template)
    except RigError as exc:
        raise pet_skin.SkinError(f"2.5D 皮肤数据非法：{exc}") from exc
    if not plan:
        raise pet_skin.SkinError("2.5D 模板没有可烘焙动作")
    idle_keys, actions, action_steps, frame_meta = _plan_frames(plan)
    if not idle_keys:
        raise pet_skin.SkinError("2.5D 模板缺少 idle 帧")
    fp = fingerprint or pet_skin._fingerprint(skin_dir, base_manifest)
    pct = pet_skin.zoom_to_percent(zoom)
    keys = list(frame_meta)
    frames = rig_cache.load_frames(skin_dir, fp, pct, win, keys)
    holder: dict[str, Any] = {"renderer": None}
    if frames is None:
        renderer = _make_renderer(skin_dir, rig, template, manifest, win)
        holder["renderer"] = renderer
        frames = _bake_all(renderer, template, frame_meta)
        rig_cache.save_frames(skin_dir, fp, pct, win, frames, keys)
    resolver = _make_resolver(skin_dir, fp, pct, win, rig, template,
                              manifest, frame_meta, frames, holder)
    return _build_skin(skin_dir, base_manifest, manifest, win, zoom, render,
                       rig, frames, idle_keys, actions, action_steps,
                       resolver, fp)


def cache_ready(skin_dir: str, manifest: dict[str, Any], zoom: float) -> bool:
    """磁盘缓存是否已备齐该皮肤在 zoom 下的全部基础帧（供打开桌宠前判断）。"""
    import pet.pet_skin as pet_skin
    render = manifest.get("render")
    if not isinstance(render, dict) or render.get("kind") != "rig":
        return False
    try:
        _rig, template = _read_rig_docs(skin_dir, render)
        plan = bake_plan(render, template)
        if not plan:
            return False
        idle_keys, _actions, _steps, frame_meta = _plan_frames(plan)
        if not idle_keys:
            return False
        base_win = (int(manifest["window"]["w"]),
                    int(manifest["window"]["h"]))
        win = pet_skin.scaled_window(base_win, pet_skin.clamp_zoom(zoom))
        fp = pet_skin._fingerprint(skin_dir, manifest)
        pct = pet_skin.zoom_to_percent(zoom)
        return rig_cache.has_frames(skin_dir, fp, pct, win, list(frame_meta))
    except Exception:
        return False


__all__ = ["load_rig_skin", "cache_ready"]
