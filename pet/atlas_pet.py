# -*- coding: utf-8 -*-
"""atlas_pet.py —— 把动作图集皮肤加载成普通 Skin（Pillow 切格）

职责：
    读取 render.manifest（atlas.json）与 render.atlas（spritesheet.webp/png）
    -> atlas_model 校验版本、轨道与 8×9 网格
    -> 按轨道切格，按服务端 frame-layout 同款公式贴回 480×640 透明画布
    -> 复用 pet_skin 的归一化与色键压平，返回 pet_skin.Skin

仅在皮肤没有预拆 frames 时由 pet_render 分派调用；安装校验用 validate_atlas。
不依赖 tkinter。
"""

from __future__ import annotations

import json
import os
from typing import Any

from PIL import Image

import pet.atlas_model as atlas_model
from pet.atlas_model import AtlasError


def _read_json(path: str, what: str) -> Any:
    """读取 JSON；缺失/损坏统一转成 AtlasError。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError as exc:
        raise AtlasError(f"缺少 {what}") from exc
    except (OSError, ValueError) as exc:
        raise AtlasError(f"{what} 无法解析：{exc}") from exc


def _atlas_paths(skin_dir: str, manifest: dict[str, Any]) -> tuple[str, str, dict]:
    """校验 render 描述并返回 (atlas.json 路径, 图集图片路径, render)。"""
    import pet.pet_skin as pet_skin
    render = manifest.get("render")
    if not isinstance(render, dict) or render.get("kind") != "atlas":
        raise pet_skin.SkinError("缺少动作图集渲染描述")
    files = render.get("files")
    names = {str(n) for n in files} if isinstance(files, list) else set()
    paths: list[str] = []
    for key in ("manifest", "atlas"):
        name = render.get(key)
        if (not isinstance(name, str) or not pet_skin._is_flat_name(name)
                or name not in names):
            raise pet_skin.SkinError(f"图集 render.{key} 引用非法")
        paths.append(pet_skin._safe_join(skin_dir, name))
    return paths[0], paths[1], render


def _load_plan(skin_dir: str, manifest: dict[str, Any]):
    """读取并校验 atlas.json 与图集图片。

    返回 (tracks, warnings, sheet, cell_w, cell_h)；任何问题抛 SkinError。
    """
    import pet.pet_skin as pet_skin
    manifest_path, sheet_path, render = _atlas_paths(skin_dir, manifest)
    data = _read_json(manifest_path, os.path.basename(manifest_path))
    if not isinstance(data, dict):
        raise pet_skin.SkinError("atlas.json 顶层必须是对象")
    sprite_path = data.get("spritesheetPath")
    if (not isinstance(sprite_path, str)
            or not pet_skin._is_flat_name(sprite_path)
            or sprite_path != render.get("atlas")):
        raise pet_skin.SkinError(
            f"atlas.json 的 spritesheetPath 与 render.atlas 不一致：{sprite_path!r}")
    try:
        tracks, warnings = atlas_model.parse_atlas_manifest(data)
    except AtlasError as exc:
        raise pet_skin.SkinError(f"图集清单非法：{exc}") from exc
    try:
        with Image.open(sheet_path) as img:
            img.load()
            sheet = img.convert("RGBA")
    except (OSError, ValueError) as exc:
        raise pet_skin.SkinError(f"图集图片无法解码：{exc}") from exc
    try:
        cell_w, cell_h = atlas_model.sheet_grid(sheet.width, sheet.height)
    except AtlasError as exc:
        raise pet_skin.SkinError(str(exc)) from exc
    rows = sheet.height // cell_h
    for track in tracks:
        if track.row >= rows:
            raise pet_skin.SkinError(
                f"图集轨道 {track.name} 的行号 {track.row} 超出实际行数 {rows}")
    return tracks, warnings, sheet, cell_w, cell_h


def _slice_cells(sheet: Image.Image, tracks: list[atlas_model.AtlasTrack],
                 cell_w: int, cell_h: int) -> dict[str, tuple[Any, Image.Image]]:
    """按轨道切格，返回 {帧键: (可见外接框或 None, 单格 RGBA 图)}。"""
    cells: dict[str, tuple[Any, Image.Image]] = {}
    for track in tracks:
        for index in range(track.frames):
            rect = atlas_model.cell_rect(track.row, index, cell_w, cell_h)
            cell = sheet.crop(rect)
            cells[track.keys[index]] = (cell.getchannel("A").getbbox(), cell)
    return cells


def _layout_for(boxes: list[Any], baseline_box: Any,
                manifest: dict[str, Any]):
    """按全部单格可见外接框计算共用贴图布局；失败抛 SkinError。"""
    import pet.pet_skin as pet_skin
    canvas = manifest.get("canvas") or {}
    cw, ch = int(canvas.get("w", 480)), int(canvas.get("h", 640))
    baseline_y = float(canvas.get("baseline_y", ch))
    try:
        return atlas_model.frame_layout(
            boxes, baseline_box=baseline_box, canvas_w=cw, canvas_h=ch,
            baseline_y=baseline_y,
            top_pad=max(1, round(baseline_y / 15)))
    except AtlasError as exc:
        raise pet_skin.SkinError(f"图集布局失败：{exc}") from exc


def _compose_cell(cell: Image.Image, layout: Any,
                  manifest: dict[str, Any]) -> Image.Image:
    """把单格按布局贴回透明画布（RGBA）。"""
    canvas = manifest.get("canvas") or {}
    cw, ch = int(canvas.get("w", 480)), int(canvas.get("h", 640))
    piece = cell.crop(layout.crop)
    if (piece.width, piece.height) != (layout.out_w, layout.out_h):
        piece = piece.resize((layout.out_w, layout.out_h),
                             Image.Resampling.LANCZOS)
    frame = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    frame.alpha_composite(piece, (layout.left, layout.top))
    return frame


def _compose_canvas(cells: dict[str, tuple[Any, Image.Image]], idle_key: str,
                    manifest: dict[str, Any]) -> dict[str, Image.Image]:
    """把每格可见内容按共用布局贴回 480×640 透明画布。"""
    boxes = [bbox for bbox, _cell in cells.values()]
    baseline_box = cells[idle_key][0] if idle_key in cells else None
    layout = _layout_for(boxes, baseline_box, manifest)
    return {key: _compose_cell(cell, layout, manifest)
            for key, (_bbox, cell) in cells.items()}


def _normalize_frames(canvas_frames: dict[str, Image.Image],
                      manifest: dict[str, Any],
                      win: tuple[int, int]) -> dict[str, Image.Image]:
    """480×640 画布帧 -> 窗口尺寸 RGBA（与帧图路径同一套 _normalize_frame）。"""
    import pet.pet_skin as pet_skin
    return {key: pet_skin._normalize_frame(img, manifest, win)
            for key, img in canvas_frames.items()}


def _flatten_frames(aligned: dict[str, Image.Image],
                    manifest: dict[str, Any]) -> dict[str, Image.Image]:
    """按 manifest.outline 压平到透明色键（与帧图路径同规则）。"""
    import pet.pet_skin as pet_skin
    outline = manifest.get("outline") or {}
    threshold = int(outline.get("threshold", 130))
    grow = int(outline.get("grow", 1))
    color = str(outline.get("color", pet_skin.OUTLINE))
    frames: dict[str, Image.Image] = {}
    for key, img in aligned.items():
        flat = pet_skin.flatten_on_magic(img, magic=pet_skin.MAGIC,
                                         outline=color, threshold=threshold,
                                         grow=grow)
        frames[key] = pet_skin._seal_magic_holes(
            flat, img.getchannel("A"), threshold, color)
    return frames


def _build_skin(skin_dir: str, base_manifest: dict[str, Any],
                manifest: dict[str, Any], win: tuple[int, int], zoom: float,
                tracks: list[atlas_model.AtlasTrack], warnings: list[str],
                frames: dict[str, Image.Image],
                aligned: dict[str, Image.Image],
                fingerprint: tuple | None = None):
    """组装 pet_skin.Skin：idle 轨进 idle_keys，其余轨进 actions。"""
    import pet.pet_skin as pet_skin
    idle_track = next(t for t in tracks if t.key == "idle")
    idle_keys = tuple(k for k in idle_track.keys if k in frames)
    actions: dict[str, tuple[str, ...]] = {}
    action_steps: dict[str, int] = {}
    for track in tracks:
        if track.key == "idle":
            continue
        keys = tuple(k for k in track.keys if k in frames)
        if keys:
            actions[track.key] = keys
            action_steps[track.key] = track.step_ms
    motion = manifest.get("motion") or {}
    default_step = pet_skin._clamp_step(motion.get("action_step_ms"),
                                        pet_skin.DEFAULT_ACTION_STEP_MS)
    fx = manifest.get("fx") or {}
    idle_rgba = aligned.get(idle_keys[0]) if idle_keys else None
    mini = pet_skin._load_mini(
        manifest, skin_dir,
        {"idle_0": idle_rgba} if idle_rgba is not None else {})
    return pet_skin.Skin(
        frames=frames,
        size=(int(win[0]), int(win[1])),
        manifest=manifest,
        head_box=tuple(int(v) for v in manifest["head_box"]),
        mouth_point=tuple(int(v) for v in manifest.get(
            "mouth_point", [win[0] // 2, win[1] // 2])),
        bubble_top=int((manifest.get("bubble") or {}).get("top", 6)),
        bubble_pad=int((manifest.get("bubble") or {}).get("pad", 14)),
        bubble_max_width=int((manifest.get("bubble") or {}).get(
            "max_width", win[0] - 44)),
        fx_kind=str(fx.get("kind", "hearts")),
        fx_colors=tuple(fx.get("colors", ["#FF9DB3"])),
        fx_count=tuple(fx.get("count", [2, 4])),
        has_blink=False,
        mini_rgba=mini,
        cache_key=fingerprint or pet_skin._fingerprint(skin_dir, manifest),
        warning="; ".join(warnings),
        idle_keys=idle_keys,
        idle_step_ms=max(80, min(1000, int(idle_track.step_ms))),
        actions=actions,
        action_steps_ms=action_steps,
        action_step_ms=default_step,
        zoom=float(zoom),
        base_manifest=base_manifest,
    )


def validate_atlas(skin_dir: str, manifest: dict[str, Any]) -> None:
    """安装时校验图集：atlas.json 可解析、轨道合法、图片可解码且非全透明。"""
    import pet.pet_skin as pet_skin
    tracks, _warnings, sheet, cell_w, cell_h = _load_plan(skin_dir, manifest)
    cells = _slice_cells(sheet, tracks, cell_w, cell_h)
    if all(bbox is None for bbox, _cell in cells.values()):
        raise pet_skin.SkinError("图集内容为空（全部透明）")


def load_atlas_skin(skin_dir: str, base_manifest: dict[str, Any],
                    win: tuple[int, int], *, zoom: float = 1.0,
                    fingerprint: tuple | None = None):
    """加载动作图集皮肤并返回 pet_skin.Skin；任何结构/素材问题抛 SkinError。"""
    import pet.pet_skin as pet_skin
    manifest = pet_skin.scale_manifest(base_manifest, zoom, win=win)
    tracks, warnings, sheet, cell_w, cell_h = _load_plan(skin_dir, manifest)
    idle_track = next(t for t in tracks if t.key == "idle")
    idle_first = idle_track.keys[0] if idle_track.keys else None

    # 第一遍：只取每格可见外接框，裁剪出的单格立即丢弃
    bboxes: dict[str, Any] = {}
    boxes: list[Any] = []
    for track in tracks:
        for index in range(track.frames):
            rect = atlas_model.cell_rect(track.row, index, cell_w, cell_h)
            cell = sheet.crop(rect)
            bbox = cell.getchannel("A").getbbox()
            del cell
            key = track.keys[index]
            bboxes[key] = bbox
            boxes.append(bbox)
    layout = _layout_for(boxes, bboxes.get(idle_first), manifest)

    outline = manifest.get("outline") or {}
    threshold = int(outline.get("threshold", 130))
    grow = int(outline.get("grow", 1))
    color = str(outline.get("color", pet_skin.OUTLINE))

    # 第二遍：逐格裁剪 -> 合成画布 -> 归一化 -> 压平，丢弃所有中间图
    frames: dict[str, Image.Image] = {}
    mini_source: Image.Image | None = None
    for track in tracks:
        for index in range(track.frames):
            key = track.keys[index]
            rect = atlas_model.cell_rect(track.row, index, cell_w, cell_h)
            cell = sheet.crop(rect)
            canvas_frame = _compose_cell(cell, layout, manifest)
            del cell
            aligned_img = pet_skin._normalize_frame(canvas_frame, manifest, win)
            del canvas_frame
            # 清单没有自带 mini 图时，仅 idle 首帧的 RGBA 需要留到组装阶段
            if not manifest.get("mini") and key == idle_first:
                mini_source = aligned_img
            flat = pet_skin.flatten_on_magic(
                aligned_img, magic=pet_skin.MAGIC, outline=color,
                threshold=threshold, grow=grow)
            frames[key] = pet_skin._seal_magic_holes(
                flat, aligned_img.getchannel("A"), threshold, color)
            del flat, aligned_img
    del sheet
    mini_aligned = ({idle_first: mini_source}
                    if mini_source is not None else {})
    return _build_skin(skin_dir, base_manifest, manifest, win, zoom,
                       tracks, warnings, frames, mini_aligned, fingerprint)


__all__ = ["validate_atlas", "load_atlas_skin"]
