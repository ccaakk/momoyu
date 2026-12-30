# -*- coding: utf-8 -*-
"""pet_skin.py —— 图片皮肤加载器（大肥鱼 -> 动漫小女孩）

职责：
    读取 assets/girl/pet.json
    -> 校验素材与路径
    -> 按固定画布缩放、脚底基线对齐
    -> 复用 fish_art.flatten_on_magic() 消除透明色键毛边
    -> 用仿射变换补齐缺失的呼吸/按压/跳跃帧
    -> 生成主窗 20px 图标素材
    -> 素材缺失/损坏时回退到程序化大肥鱼

对外只暴露 Skin 数据和 load_skin / load_or_fallback / render_mini_icon。
"""

from __future__ import annotations

import copy
import json
import os
import threading
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from PIL import Image, ImageChops

import core.app_paths as app_paths
from pet.fish_art import (
    FRAME_KEYS,
    MAGIC,
    OUTLINE,
    flatten_on_magic,
    render_fish_frames,
)
from pet.frame_memory import ByteLRU, MIB, skin_bytes
from pet.pet_zoom import clamp_zoom, percent_to_zoom, scaled_window, zoom_to_percent

SKIN_REL = os.path.join("assets", "girl")
ENV_SKIN_DIR = "WORKTIMER_SKIN_DIR"        # 旧的单皮肤覆盖（开发/测试用）
ENV_SKINS_DIR = "WORKTIMER_SKINS_DIR"      # 多皮肤根目录覆盖
SKINS_REL = os.path.join("assets", "pets")
DEFAULT_SIZE = (240, 320)
FISH_SIZE = (240, 200)
DEFAULT_ACTION_STEP_MS = 140

DEFAULT_MANIFEST: dict[str, Any] = {
    "schema": 1,
    "id": "whale_girl",
    "display_name": "小鲸娘",
    "window": {"w": 240, "h": 320},
    "canvas": {"w": 480, "h": 640, "baseline_y": 600, "center_x": 240, "align": "canvas"},
    "scale": 1.0,
    "anchor": {"bottom_y": 300},
    "head_box": [70, 60, 170, 160],
    "mouth_point": [120, 175],
    "bubble": {"top": 6, "pad": 14, "max_width": 196},
    "safe_margin": {"top": 28, "bottom": 4, "left": 8, "right": 8},
    "motion": {
        "breath_sy": 1.012,
        "bob_px": 2,
        "idle_step_ms": 260,
        "action_step_ms": 140,
        "press": {
            "squash1": [1.02, 0.97],
            "squash2": [1.03, 0.94],
            "rebound": [0.99, 1.02],
        },
        "jump": {
            "stretch": [0.99, 1.03],
            "lift_px": 16,
            "land": [1.015, 0.975],
        },
    },
    "outline": {"color": OUTLINE, "threshold": 130, "grow": 1},
    "fx": {
        "kind": "hearts",
        "count": [2, 4],
        "colors": ["#FF9DB3", "#FFD1DC", "#B9E6FF"],
    },
    "frames": {},
    "mini": None,
    "idle_cycle": [],
    "actions": {},
    "action_steps_ms": {},
}


FISH_MANIFEST: dict[str, Any] = {
    "schema": 1,
    "id": "fatfish",
    "display_name": "大肥鱼",
    "window": {"w": FISH_SIZE[0], "h": FISH_SIZE[1]},
    "canvas": {"w": FISH_SIZE[0], "h": FISH_SIZE[1], "baseline_y": 176,
               "center_x": 120, "align": "canvas"},
    "scale": 1.0,
    "anchor": {"bottom_y": 176},
    "head_box": [30, 58, 180, 150],
    "mouth_point": [56, 128],
    "bubble": {"top": 6, "pad": 14, "max_width": 196},
    "safe_margin": {"top": 20, "bottom": 4, "left": 8, "right": 8},
    "motion": {
        "breath_sy": 1.012,
        "bob_px": 2,
        "press": {
            "squash1": [1.030, 0.940],
            "squash2": [1.045, 0.900],
            "rebound": [0.985, 1.030],
        },
        "jump": {"stretch": [0.975, 1.050], "lift_px": 17, "land": [1.025, 0.950]},
    },
    "outline": {"color": OUTLINE, "threshold": 140, "grow": 1},
    "fx": {"kind": "bubbles", "count": [3, 5], "colors": ["#9ADCF9"]},
    "frames": {},
    "mini": None,
    "idle_cycle": [],
}


class SkinError(Exception):
    """素材缺失或清单非法。"""


@dataclass(frozen=True)
class Skin:
    frames: dict[str, Image.Image]
    size: tuple[int, int]
    manifest: dict[str, Any]
    head_box: tuple[int, int, int, int]
    mouth_point: tuple[int, int]
    bubble_top: int
    bubble_pad: int
    bubble_max_width: int
    fx_kind: str
    fx_colors: tuple[str, ...]
    fx_count: tuple[int, int]
    has_blink: bool
    mini_rgba: Image.Image | None
    cache_key: tuple
    degraded: bool = False
    warning: str = ""
    idle_keys: tuple[str, ...] = ()    # 待机循环帧（空 = 用呼吸形变）
    idle_step_ms: int = 260            # 待机循环步进间隔
    actions: dict[str, tuple[str, ...]] = field(default_factory=dict)
    action_steps_ms: dict[str, int] = field(default_factory=dict)
    action_step_ms: int = 140          # 动作默认步进间隔
    expressions: tuple[str, ...] = ()  # 2.5D 表情名（空 = 不支持表情）
    expression_resolver: Callable[[str, str], str] | None = None  # (帧key, 表情) -> 帧key
    zoom: float = 1.0                   # 当前缩放倍率（1.0 = 100%）
    base_manifest: dict[str, Any] | None = None  # 原始未缩放清单（预览缩放用）


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _app_dir() -> str:
    return app_paths.app_dir()


def _resource_dir() -> str:
    return app_paths.resource_dir()


def find_skin_dir() -> str | None:
    """皮肤目录查找顺序：环境变量 -> exe 旁 -> 打包内置。"""
    env = os.environ.get(ENV_SKIN_DIR)
    if env and os.path.isdir(env):
        return env
    seen = set()
    for base in (_app_dir(), _resource_dir()):
        path = os.path.join(base, SKIN_REL)
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        if os.path.isdir(path):
            return path
    return None


def skins_root() -> str:
    """已安装皮肤根目录（exe 旁 assets/pets）。onefile 的 _MEIPASS 是临时目录，
    退出即删，所以这里绝不用 _resource_dir()。"""
    env = os.environ.get(ENV_SKINS_DIR)
    return os.path.abspath(env or os.path.join(_app_dir(), SKINS_REL))


def sanitize_skin_name(name: str) -> str | None:
    """目录名清洗：仅 [A-Za-z0-9._-]，拒绝保留名与越界写法。"""
    import re
    if not name or not isinstance(name, str):
        return None
    name = name.strip()
    if os.sep in name or "/" in name or name in (".", ".."):
        return None
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-")
    if not name or len(name) > 80:
        return None
    reserved = {"con", "prn", "aux", "nul"} | {
        f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
    if name.split(".")[0].lower() in reserved:
        return None
    return name


def resolve_skin_dir(selected: str | None) -> str | None:
    """配置里的皮肤名 -> 实际目录。空/非法/不存在返回 None（调用方回退 girl/鱼）。"""
    name = sanitize_skin_name(selected or "")
    if not name:
        return None
    path = os.path.join(skins_root(), name)
    if os.path.isdir(path) and os.path.isfile(os.path.join(path, "pet.json")):
        return path
    return None


@dataclass(frozen=True)
class InstalledSkin:
    name: str          # 目录名（配置里存的就是它）
    path: str
    display_name: str
    author: str
    page: str
    error: str = ""


def list_installed_skins() -> list[InstalledSkin]:
    """列出 assets/pets 下可用的皮肤；损坏的清单也列出（带 error）。"""
    root = skins_root()
    out: list[InstalledSkin] = []
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if not os.path.isdir(path) or not os.path.isfile(os.path.join(path, "pet.json")):
            continue
        display, author, page, error = name, "", "", ""
        try:
            with open(os.path.join(path, "pet.json"), encoding="utf-8") as f:
                man = json.load(f) or {}
            display = str(man.get("display_name") or name)
            src = man.get("source") or {}
            author = str(src.get("author") or "")
            page = str(src.get("page") or "")
        except (OSError, ValueError) as exc:
            error = str(exc)
        out.append(InstalledSkin(name=name, path=path, display_name=display,
                                  author=author, page=page, error=error))
    return out


def idle_key_for_tick(idle_keys: tuple[str, ...], tick: int) -> str | None:
    """待机循环取帧；空序列返回 None。"""
    if not idle_keys:
        return None
    return idle_keys[tick % len(idle_keys)]


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _safe_join(root: str, name: str) -> str:
    root_real = os.path.realpath(root)
    path = os.path.realpath(os.path.join(root_real, name))
    try:
        common = os.path.commonpath([root_real, path])
    except ValueError as exc:
        raise SkinError(f"非法素材路径: {name}") from exc
    if os.path.normcase(common) != os.path.normcase(root_real):
        raise SkinError(f"素材路径越界: {name}")
    return path


def _read_manifest(skin_dir: str) -> dict[str, Any]:
    path = os.path.join(skin_dir, "pet.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError as exc:
        raise SkinError(f"缺少 {path}") from exc
    except (OSError, ValueError) as exc:
        raise SkinError(f"pet.json 无法解析: {exc}") from exc
    if not isinstance(raw, dict):
        raise SkinError("pet.json 顶层必须是对象")
    manifest = _deep_merge(DEFAULT_MANIFEST, raw)
    _validate_manifest(manifest)
    return manifest


def _is_flat_name(name: Any) -> bool:
    """单层扁平文件名：不含路径分隔符/盘符，不以点开头。"""
    if not isinstance(name, str) or not name or len(name) > 120:
        return False
    if name in (".", "..") or name.startswith("."):
        return False
    return all(ch.isalnum() or ch in "._-" for ch in name)


def _validate_render(render: Any) -> None:
    """校验 rig / atlas 渲染描述；动作表皮肤没有 render 字段。"""
    if render is None:
        return
    if not isinstance(render, dict):
        raise SkinError("render 必须是对象")
    kind = render.get("kind")
    if kind not in ("rig", "atlas"):
        raise SkinError(f"不支持的 render.kind：{kind}")
    if render.get("version") != 1:
        raise SkinError(f"仅支持 render.version=1 的 {kind} 皮肤")
    files = render.get("files")
    if not isinstance(files, list) or not files or len(files) > 512:
        raise SkinError("render.files 必须是非空文件列表")
    for name in files:
        if not _is_flat_name(name) or name == "pet.json":
            raise SkinError(f"render.files 文件名非法：{name}")
    if kind == "rig":
        for key in ("rig", "template"):
            name = render.get(key)
            if not _is_flat_name(name) or name == "pet.json":
                raise SkinError(f"render.{key} 文件名非法")
            if name not in files:
                raise SkinError(f"render.files 缺少 {key} 文件")
        for key in ("actions", "expressions"):
            value = render.get(key)
            if value is None:
                continue
            if (not isinstance(value, list)
                    or not all(isinstance(v, str) and v for v in value)):
                raise SkinError(f"render.{key} 必须是字符串列表")
    else:
        refs = (("manifest", (".json",)), ("atlas", (".webp", ".png")))
        for key, suffixes in refs:
            name = render.get(key)
            if not _is_flat_name(name) or name == "pet.json":
                raise SkinError(f"render.{key} 文件名非法")
            if name not in files:
                raise SkinError(f"render.files 缺少 {key} 文件")
            if not name.endswith(suffixes):
                raise SkinError(f"render.{key} 文件类型非法")
        value = render.get("actions")
        if value is not None and (not isinstance(value, list)
                                  or not all(isinstance(v, str) and v
                                             for v in value)):
            raise SkinError("render.actions 必须是字符串列表")
        tracks = render.get("tracks")
        if tracks is not None and not isinstance(tracks, dict):
            raise SkinError("render.tracks 必须是对象")
    for key in ("idle_step_ms",):
        value = render.get(key)
        if value is not None and not isinstance(value, (int, float)):
            raise SkinError(f"render.{key} 必须是数字")
    steps = render.get("action_steps_ms")
    if steps is not None:
        if not isinstance(steps, dict):
            raise SkinError("render.action_steps_ms 必须是对象")
        for name, value in steps.items():
            if not isinstance(value, (int, float)):
                raise SkinError(f"render.action_steps_ms.{name} 必须是数字")

def _validate_manifest(m: dict[str, Any]) -> None:
    if int(m.get("schema", 0)) != 1:
        raise SkinError("仅支持 schema=1 的素材清单")
    win, canvas = m.get("window", {}), m.get("canvas", {})
    for key, obj in (("window", win), ("canvas", canvas)):
        for dim in ("w", "h"):
            value = obj.get(dim)
            if not isinstance(value, (int, float)) or value <= 0:
                raise SkinError(f"{key}.{dim} 非法")
    if not 0 < float(m["canvas"].get("baseline_y", 0)) <= float(canvas["h"]):
        raise SkinError("canvas.baseline_y 非法")
    if not 0 < float(m.get("anchor", {}).get("bottom_y", 0)) <= float(win["h"]):
        raise SkinError("anchor.bottom_y 非法")
    head = m.get("head_box")
    if not (isinstance(head, (list, tuple)) and len(head) == 4):
        raise SkinError("head_box 必须是 4 个数字")
    if not isinstance(m.get("frames"), dict):
        raise SkinError("frames 必须是对象")
    cycle = m.get("idle_cycle")
    if cycle is not None:
        if (not isinstance(cycle, list) or len(cycle) > 24
                or not all(isinstance(k, str) and k for k in cycle)):
            raise SkinError("idle_cycle 必须是最多 24 个帧名的列表")
    step = m.get("motion", {}).get("idle_step_ms")
    if step is not None and not isinstance(step, (int, float)):
        raise SkinError("motion.idle_step_ms 必须是数字")
    action_step = m.get("motion", {}).get("action_step_ms")
    if action_step is not None and not isinstance(action_step, (int, float)):
        raise SkinError("motion.action_step_ms 必须是数字")

    actions = m.get("actions")
    if actions is not None:
        if not isinstance(actions, dict):
            raise SkinError("actions 必须是对象")
        if len(actions) > 24:
            raise SkinError("actions 动作数量过多")
        for name, keys in actions.items():
            if not isinstance(name, str) or not name or len(name) > 32:
                raise SkinError("actions 的动作名非法")
            if (not isinstance(keys, list) or len(keys) > 24
                    or not all(isinstance(k, str) and k for k in keys)):
                raise SkinError(f"actions.{name} 必须是最多 24 个帧名的列表")

    steps = m.get("action_steps_ms")
    if steps is not None:
        if not isinstance(steps, dict):
            raise SkinError("action_steps_ms 必须是对象")
        for name, value in steps.items():
            if not isinstance(value, (int, float)):
                raise SkinError(f"action_steps_ms.{name} 必须是数字")
    _validate_render(m.get("render"))


def _clamp_step(value: Any, default: int, lo: int = 40, hi: int = 1000) -> int:
    """把动作步进间隔 clamp 到合理范围；非法值回退默认。"""
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _fingerprint(skin_dir: str, manifest: dict[str, Any]) -> tuple:
    """目录 + 清单/帧文件 mtime，素材更新后缓存自动失效。"""
    parts: list[tuple] = [os.path.realpath(skin_dir)]
    mp = os.path.join(skin_dir, "pet.json")
    try:
        parts.append(("pet.json", os.path.getmtime(mp)))
    except OSError:
        parts.append(("pet.json", 0))
    for key, name in sorted(manifest.get("frames", {}).items()):
        if not name:
            continue
        try:
            parts.append((key, os.path.getmtime(_safe_join(skin_dir, name))))
        except (OSError, SkinError):
            parts.append((key, None))
    mini = manifest.get("mini")
    if mini:
        try:
            parts.append(("mini", os.path.getmtime(_safe_join(skin_dir, mini))))
        except (OSError, SkinError):
            parts.append(("mini", None))
    render = manifest.get("render")
    if isinstance(render, dict) and isinstance(render.get("files"), list):
        for name in sorted(str(n) for n in render["files"]):
            try:
                parts.append((f"render:{name}",
                              os.path.getmtime(_safe_join(skin_dir, name))))
            except (OSError, SkinError):
                parts.append((f"render:{name}", None))
    return tuple(parts)


def _seal_magic_holes(frame: Image.Image, alpha: Image.Image,
                      threshold: int, outline_color: str) -> Image.Image:
    """把"可见但被描边混色成 MAGIC 色键"的像素改成描边色。

    flatten_on_magic 会按原始 alpha 把边缘与 MAGIC 背景混合，软边素材
    （下载的 petdex 皮肤尤其明显）可能出现像素值恰好回到 #010203；
    这些像素在透明色键窗口上会变成小洞，这里统一补成描边色。
    """
    magic_rgb = Image.new("RGB", frame.size, _rgb(MAGIC))
    holes = ImageChops.difference(frame, magic_rgb).convert("L").point(
        lambda v: 255 if v == 0 else 0)
    holes = ImageChops.multiply(holes, alpha.point(
        lambda v: 255 if v >= threshold else 0))
    if holes.getbbox() is None:
        return frame
    return Image.composite(Image.new("RGB", frame.size, _rgb(outline_color)),
                           frame, holes)


def _scale_px(value: Any, zoom: float, *, minimum: int = 0,
              maximum: int | None = None) -> int:
    """把像素单位字段按缩放倍率取整；可选上下限。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        num = 0.0
    scaled = int(round(num * zoom))
    scaled = max(minimum, scaled)
    if maximum is not None:
        scaled = min(maximum, scaled)
    return scaled


def scale_manifest(manifest: dict[str, Any], zoom: float, *,
                   win: tuple[int, int] | None = None) -> dict[str, Any]:
    """按缩放倍率复制清单，只缩放像素单位字段；zoom == 1 原样返回。"""
    z = float(zoom)
    if z == 1.0:
        return manifest
    out = copy.deepcopy(manifest)
    base_win = manifest.get("window") or {}
    if win is None:
        win = scaled_window((int(base_win.get("w", 1)),
                             int(base_win.get("h", 1))), z)
    win = (int(win[0]), int(win[1]))
    window = out.get("window")
    if not isinstance(window, dict):
        window = {}
        out["window"] = window
    window["w"], window["h"] = win[0], win[1]
    anchor = out.get("anchor")
    if isinstance(anchor, dict):
        anchor["bottom_y"] = _scale_px(anchor.get("bottom_y", win[1]), z,
                                       minimum=1, maximum=win[1])
    head = out.get("head_box")
    if isinstance(head, (list, tuple)) and len(head) == 4:
        out["head_box"] = [_scale_px(v, z) for v in head]
    mouth = out.get("mouth_point")
    if isinstance(mouth, (list, tuple)) and len(mouth) == 2:
        out["mouth_point"] = [_scale_px(v, z) for v in mouth]
    bubble = out.get("bubble")
    if isinstance(bubble, dict):
        for key in ("top", "pad", "max_width"):
            if key in bubble:
                bubble[key] = _scale_px(bubble[key], z)
    margin = out.get("safe_margin")
    if isinstance(margin, dict):
        for key in ("top", "bottom", "left", "right"):
            if key in margin:
                margin[key] = _scale_px(margin[key], z)
    motion = out.get("motion")
    if isinstance(motion, dict):
        if "bob_px" in motion:
            motion["bob_px"] = _scale_px(motion["bob_px"], z)
        jump = motion.get("jump")
        if isinstance(jump, dict) and "lift_px" in jump:
            jump["lift_px"] = _scale_px(jump["lift_px"], z)
    return out


def _normalize_frame(img: Image.Image, manifest: dict[str, Any],
                     win: tuple[int, int]) -> Image.Image:
    cw, ch = int(manifest["canvas"]["w"]), int(manifest["canvas"]["h"])
    factor = min(win[0] / cw, win[1] / ch) * float(manifest.get("scale", 1.0))
    scaled = img.resize((max(1, round(cw * factor)), max(1, round(ch * factor))),
                        Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", win, (0, 0, 0, 0))
    x = (win[0] - scaled.width) // 2
    baseline_y = float(manifest["canvas"].get("baseline_y", ch))
    y = int(round(float(manifest["anchor"]["bottom_y"]) - baseline_y * factor))
    canvas.alpha_composite(scaled, (x, y))
    return canvas


def _affine_scale(img: Image.Image, sx: float, sy: float,
                  pivot: tuple[float, float]) -> Image.Image:
    w, h = img.size
    px, py = pivot
    a, e = 1.0 / sx, 1.0 / sy
    c = px * (1.0 - a)
    f = py * (1.0 - e)
    return img.transform((w, h), Image.Transform.AFFINE, (a, 0, c, 0, e, f),
                         resample=Image.Resampling.BICUBIC)


def _derive_frames(src: dict[str, Image.Image], manifest: dict[str, Any],
                   pivot: tuple[float, float]) -> tuple[dict[str, Image.Image], bool]:
    idle0 = src["idle_0"]
    motion = manifest.get("motion", {})
    breath = float(motion.get("breath_sy", 1.012))
    idle1 = src.get("idle_1") or _affine_scale(idle0, 1.0, breath, pivot)

    out: dict[str, Image.Image] = {
        "idle_t0_b0": idle0,
        "idle_t1_b0": src.get("idle_sway_l") or idle0,
        "idle_t2_b0": src.get("idle_sway_r") or idle0,
        "idle_t0_b1": idle1,
        "idle_t1_b1": idle1,
        "idle_t2_b1": idle1,
    }

    press = motion.get("press", {})
    for key, spec in (("press_squash1", "squash1"),
                      ("press_squash2", "squash2"),
                      ("press_rebound", "rebound")):
        sx, sy = press.get(spec, (1.02, 0.97))
        out[key] = src.get(key) or _affine_scale(idle0, float(sx), float(sy), pivot)

    jump = motion.get("jump", {})
    sx, sy = jump.get("stretch", (0.99, 1.03))
    out["jump_stretch"] = src.get("jump_stretch") or _affine_scale(
        idle0, float(sx), float(sy), pivot)
    sx, sy = jump.get("land", (1.015, 0.975))
    out["jump_land"] = src.get("jump_land") or _affine_scale(
        idle0, float(sx), float(sy), pivot)

    has_blink = "blink_half" in src and "blink_closed" in src
    if has_blink:
        out["blink_half"] = src["blink_half"]
        out["blink_closed"] = src["blink_closed"]
    return out, has_blink


def _load_mini(manifest: dict[str, Any], skin_dir: str,
               aligned: dict[str, Image.Image]) -> Image.Image | None:
    mini_name = manifest.get("mini")
    if mini_name:
        try:
            img = Image.open(_safe_join(skin_dir, mini_name))
            img.load()
            img = img.convert("RGBA")
            # 图标素材可以是任意尺寸，先保留完整内容
            return img
        except (OSError, SkinError, ValueError):
            pass
    idle = aligned.get("idle_0")
    if idle is None:
        return None
    x1, y1, x2, y2 = [int(v) for v in manifest["head_box"]]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(idle.width, x2), min(idle.height, y2)
    if x2 <= x1 or y2 <= y1:
        return None
    crop = idle.crop((x1, y1, x2, y2))
    bbox = crop.getbbox()
    if bbox:
        crop = crop.crop(bbox)
    return crop


_DERIVE_SOURCE_KEYS = frozenset((
    "idle_0", "idle_1", "idle_sway_l", "idle_sway_r",
    "press_squash1", "press_squash2", "press_rebound",
    "jump_stretch", "jump_land", "blink_half", "blink_closed",
))


def _flatten_frame(rgba: Image.Image, outline_color: str,
                   threshold: int, grow: int) -> tuple[Image.Image, bool]:
    """RGBA 源帧 -> MAGIC 压平 RGB 帧，并返回是否残留可见的透明色键洞。"""
    frame = flatten_on_magic(rgba, magic=MAGIC, outline=outline_color,
                             threshold=threshold, grow=grow)
    alpha = rgba.getchannel("A")
    # 先补掉可见像素撞透明色键的"洞"，再检查是否还有残留
    frame = _seal_magic_holes(frame, alpha, threshold, outline_color)
    mask = alpha.point(lambda v: 255 if v >= threshold else 0)
    diff = ImageChops.difference(frame, Image.new("RGB", frame.size, _rgb(MAGIC)))
    holes = ImageChops.multiply(
        diff.convert("L").point(lambda v: 255 if v == 0 else 0), mask)
    return frame, holes.getbbox() is not None


def load_skin(skin_dir: str, size: tuple[int, int] | None = None, *,
              zoom: float = 1.0, _manifest: dict | None = None,
              _fp: tuple | None = None) -> Skin:
    """加载并归一化皮肤；失败抛 SkinError。zoom 为缩放倍率（0.5~4.0）。"""
    if not os.path.isdir(skin_dir):
        raise SkinError(f"皮肤目录不存在: {skin_dir}")
    base_manifest = _manifest or _read_manifest(skin_dir)
    base_win = (int(base_manifest["window"]["w"]),
                int(base_manifest["window"]["h"]))
    if size is not None:
        # 兼容旧 size 参数：换算成等效倍率，保证元数据与帧一致缩放
        want = (int(size[0]), int(size[1]))
        zoom = clamp_zoom(min(want[0] / base_win[0], want[1] / base_win[1]))
    else:
        zoom = clamp_zoom(zoom)
    win = scaled_window(base_win, zoom)
    if win[0] < 40 or win[1] < 40:
        raise SkinError("窗口尺寸过小")
    manifest = scale_manifest(base_manifest, zoom, win=win)

    render = manifest.get("render")
    if isinstance(render, dict) and render.get("kind") in ("rig", "atlas"):
        import pet.pet_render as pet_render
        skin = pet_render.load_render_skin(render, skin_dir, base_manifest,
                                           win, zoom=zoom, fingerprint=_fp)
        if skin is not None:
            return skin

    cw, ch = int(manifest["canvas"]["w"]), int(manifest["canvas"]["h"])
    outline = manifest.get("outline", {})
    threshold = int(outline.get("threshold", 130))
    grow = int(outline.get("grow", 1))
    outline_color = str(outline.get("color", OUTLINE))

    cycle_spec = list(manifest.get("idle_cycle") or ())
    action_spec = manifest.get("actions") or {}
    needed_direct = set(cycle_spec)
    for keys in action_spec.values():
        needed_direct.update(keys)

    warnings: list[str] = []
    loaded_keys: set[str] = set()
    aligned_keep: dict[str, Image.Image] = {}          # 派生/mini 仍需的 RGBA 源帧
    direct_rgb: dict[str, tuple[Image.Image, bool]] = {}  # 直接进最终帧表的已压平 RGB
    for key, name in manifest.get("frames", {}).items():
        if not name:
            continue
        path = _safe_join(skin_dir, name)
        if not os.path.isfile(path):
            warnings.append(f"{key} 缺文件 {name}")
            continue
        try:
            img = Image.open(path)
            img.load()
            img = img.convert("RGBA")
        except (OSError, ValueError) as exc:
            warnings.append(f"{key} 解码失败 {name}: {exc}")
            continue
        if img.size != (cw, ch):
            warnings.append(f"{key} 尺寸 {img.width}x{img.height} != 画布 {cw}x{ch}，已居中补边")
            padded = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            padded.alpha_composite(img, ((cw - img.width) // 2, (ch - img.height) // 2))
            img = padded
        if img.getbbox() is None:
            warnings.append(f"{key} 完全透明，已忽略")
            continue
        if img.getchannel("A").getextrema()[0] > 250:
            warnings.append(f"{key} 没有透明背景，已忽略（请先抠图）")
            continue
        loaded_keys.add(key)
        if key in _DERIVE_SOURCE_KEYS:
            # 只保留派生/缩略图需要的 RGBA 小集合
            aligned_keep[key] = _normalize_frame(img, manifest, win)
        elif key in needed_direct:
            # 直接进最终帧表的其它帧立即压平，避免同时持有 RGBA 与 RGB
            direct_rgb[key] = _flatten_frame(
                _normalize_frame(img, manifest, win),
                outline_color, threshold, grow)
        # 其余帧已校验但不会进入最终帧表，中间图立即丢弃

    if "idle_0" not in aligned_keep:
        raise SkinError("缺少必需帧 idle_0.png（正面睁眼全身图）")

    pivot = (win[0] / 2.0, float(manifest["anchor"]["bottom_y"]))
    raw, has_blink = _derive_frames(aligned_keep, manifest, pivot)

    # 待机循环：清单指定的帧原样进最终帧表（按实际直接加载的 key 判断）
    cycle = [k for k in cycle_spec if k in loaded_keys]

    # 动作组：只保留真实加载到的帧；缺失的帧记 warning 后跳过
    action_groups: dict[str, tuple[str, ...]] = {}
    for name, keys in action_spec.items():
        valid = tuple(k for k in keys if k in loaded_keys)
        missing = [k for k in keys if k not in loaded_keys]
        if missing:
            warnings.append(f"动作 {name} 缺帧 {', '.join(missing)}")
        if valid:
            action_groups[name] = valid
    # actions.idle 仅作为 idle_cycle 为空时的兜底
    if not cycle and "idle" in action_groups:
        cycle = list(action_groups.pop("idle"))
    else:
        action_groups.pop("idle", None)

    override_keys = set(cycle)
    for keys in action_groups.values():
        override_keys.update(keys)

    # flatten 范围 = 固定帧键 + 循环帧 + 动作帧（不能改 fish_art.FRAME_KEYS）
    flatten_keys = list(FRAME_KEYS)
    for key in [*cycle, *(k for keys in action_groups.values() for k in keys)]:
        if key not in flatten_keys:
            flatten_keys.append(key)
    frames: dict[str, Image.Image] = {}
    flat_cache: dict[int, tuple[Image.Image, bool]] = {}  # 同一 RGBA 源只压平一次
    for key in flatten_keys:
        if key in override_keys:
            if key in aligned_keep:
                rgba = aligned_keep[key]
                cached = flat_cache.get(id(rgba))
                if cached is None:
                    cached = _flatten_frame(rgba, outline_color, threshold, grow)
                    flat_cache[id(rgba)] = cached
                frame, has_hole = cached
            elif key in direct_rgb:
                frame, has_hole = direct_rgb[key]
            else:
                continue
        else:
            rgba = raw.get(key)
            if rgba is None:
                continue
            cached = flat_cache.get(id(rgba))
            if cached is None:
                cached = _flatten_frame(rgba, outline_color, threshold, grow)
                flat_cache[id(rgba)] = cached
            frame, has_hole = cached
        if has_hole:
            warnings.append(f"{key} 可见像素含透明色键 {MAGIC}")
        frames[key] = frame

    default_action_step = _clamp_step(
        manifest.get("motion", {}).get("action_step_ms"),
        DEFAULT_ACTION_STEP_MS)
    override_steps = manifest.get("action_steps_ms") or {}
    per_action_steps = {
        name: _clamp_step(override_steps.get(name), default_action_step)
        for name in action_groups
    }

    fx = manifest.get("fx", {})
    skin = Skin(
        frames=frames,
        size=win,
        manifest=manifest,
        head_box=tuple(int(v) for v in manifest["head_box"]),  # type: ignore[arg-type]
        mouth_point=tuple(int(v) for v in manifest.get("mouth_point", [win[0] // 2, win[1] // 2])),  # type: ignore[arg-type]
        bubble_top=int(manifest.get("bubble", {}).get("top", 6)),
        bubble_pad=int(manifest.get("bubble", {}).get("pad", 14)),
        bubble_max_width=int(manifest.get("bubble", {}).get("max_width", win[0] - 44)),
        fx_kind=str(fx.get("kind", "hearts")),
        fx_colors=tuple(fx.get("colors", ["#FF9DB3"])),
        fx_count=tuple(fx.get("count", [2, 4])),  # type: ignore[arg-type]
        has_blink=has_blink,
        mini_rgba=_load_mini(manifest, skin_dir, aligned_keep),
        cache_key=_fp or _fingerprint(skin_dir, manifest),
        warning="; ".join(warnings),
        idle_keys=tuple(k for k in cycle if k in frames),
        idle_step_ms=max(80, min(1000, int(manifest.get("motion", {})
                                              .get("idle_step_ms", 260)))),
        actions={name: tuple(k for k in keys if k in frames)
                 for name, keys in action_groups.items()},
        action_steps_ms=per_action_steps,
        action_step_ms=default_action_step,
        zoom=zoom,
        base_manifest=base_manifest,
    )
    return skin


_SKIN_CACHE_LOCK = threading.RLock()
_SKIN_CACHE: "OrderedDict[tuple, Skin]" = OrderedDict()
_SKIN_CACHE_MAX = 3
_SKIN_CACHE_MAX_BYTES = 96 * MIB       # 整皮缓存字节上限；超限（如 400%）不长期保留
_FISH_BASE: Skin | None = None          # 100% 兜底常驻（程序化绘制最贵）
_FISH_CACHE: "OrderedDict[int, Skin]" = OrderedDict()
_FISH_CACHE_MAX = 3
_FISH_CACHE_MAX_BYTES = 32 * MIB
_PREVIEW_FRAME_CACHE_MAX = 128
_PREVIEW_FRAME_CACHE_MAX_BYTES = 24 * MIB


def _cache_get(cache, key):
    with _SKIN_CACHE_LOCK:
        item = cache.get(key)
        if item is not None:
            cache.move_to_end(key)
        return item


def _cache_put(cache, key, item, limit: int,
               max_bytes: int | None = None) -> bool:
    """按条数与字节双上限写入缓存；单项超预算时不入缓存（仍返回给调用方）。"""
    size = skin_bytes(item)
    with _SKIN_CACHE_LOCK:
        if max_bytes is not None and size > max_bytes:
            return False
        cache.pop(key, None)
        cache[key] = item
        cache.move_to_end(key)
        while len(cache) > limit or (
                max_bytes is not None
                and sum(skin_bytes(value) for value in cache.values()) > max_bytes):
            cache.popitem(last=False)
        return True


def clear_caches() -> None:
    """释放全局皮肤/缩放鱼缓存（桌宠关闭时调用）；正在使用的 Skin 引用不受影响。"""
    with _SKIN_CACHE_LOCK:
        _SKIN_CACHE.clear()
        _FISH_CACHE.clear()


def trim_skin_cache(keep_fingerprint=None, *, max_percent: int | None = None) -> int:
    """裁剪全局皮肤缓存：只保留指定指纹，可选丢弃高于 max_percent 的档位。

    返回被移除的条目数。未指定 keep_fingerprint 时仅执行预算裁剪。
    """
    with _SKIN_CACHE_LOCK:
        removed = 0
        for key in list(_SKIN_CACHE.keys()):
            fp, pct = key
            if keep_fingerprint is not None and fp != keep_fingerprint:
                _SKIN_CACHE.pop(key, None)
                removed += 1
            elif max_percent is not None and int(pct) > int(max_percent):
                _SKIN_CACHE.pop(key, None)
                removed += 1
        while (_SKIN_CACHE
               and sum(skin_bytes(value) for value in _SKIN_CACHE.values())
               > _SKIN_CACHE_MAX_BYTES):
            _SKIN_CACHE.popitem(last=False)
            removed += 1
        return removed


def load_skin_cached(skin_dir: str, *, zoom: float = 1.0) -> Skin:
    """按 (素材指纹, 缩放档位) 缓存加载；失败照常抛 SkinError。"""
    manifest = _read_manifest(skin_dir)
    fp = _fingerprint(skin_dir, manifest)
    pct = zoom_to_percent(zoom)
    key = (fp, pct)
    skin = _cache_get(_SKIN_CACHE, key)
    if skin is not None:
        return skin
    skin = load_skin(skin_dir, zoom=percent_to_zoom(pct), _manifest=manifest, _fp=fp)
    _cache_put(_SKIN_CACHE, key, skin, _SKIN_CACHE_MAX, _SKIN_CACHE_MAX_BYTES)
    return skin


def _fish_base() -> Skin:
    global _FISH_BASE
    with _SKIN_CACHE_LOCK:
        if _FISH_BASE is not None:
            return _FISH_BASE
        frames = render_fish_frames(FISH_SIZE)
        _FISH_BASE = Skin(
            frames=frames,
            size=FISH_SIZE,
            manifest=FISH_MANIFEST,
            head_box=(30, 58, 180, 150),
            mouth_point=(56, 128),
            bubble_top=6,
            bubble_pad=14,
            bubble_max_width=196,
            fx_kind="bubbles",
            fx_colors=("#9ADCF9",),
            fx_count=(3, 5),
            has_blink=True,
            mini_rgba=None,
            cache_key=("fish", FISH_SIZE),
            zoom=1.0,
            base_manifest=FISH_MANIFEST,
        )
        return _FISH_BASE


def _fish_skin(zoom: float = 1.0, degraded: bool = False,
               warning: str = "") -> Skin:
    pct = zoom_to_percent(zoom)
    z = percent_to_zoom(pct)
    base = _fish_base() if pct == 100 else _cache_get(_FISH_CACHE, pct)
    if base is None:
        # render_fish_frames 的绘制坐标固定按设计画布，不能直接换画布尺寸；
        # 缩放版由 100% 帧按 RGBA 安全路径缩放得到。
        source = _fish_base()
        win = scaled_window(FISH_SIZE, z)
        manifest = scale_manifest(FISH_MANIFEST, z, win=win)
        outline = manifest.get("outline", {})
        frames = _ScaledFrames(source.frames, win,
                               str(outline.get("color", OUTLINE)),
                               int(outline.get("threshold", 130)),
                               int(outline.get("grow", 1)))
        base = Skin(
            frames=frames,  # type: ignore[arg-type]
            size=win,
            manifest=manifest,
            head_box=tuple(int(v) for v in manifest["head_box"]),  # type: ignore[arg-type]
            mouth_point=tuple(int(v) for v in manifest.get(
                "mouth_point", [win[0] // 2, win[1] // 2])),  # type: ignore[arg-type]
            bubble_top=int(manifest.get("bubble", {}).get("top", 6)),
            bubble_pad=int(manifest.get("bubble", {}).get("pad", 14)),
            bubble_max_width=int(manifest.get("bubble", {}).get(
                "max_width", win[0] - 44)),
            fx_kind="bubbles",
            fx_colors=("#9ADCF9",),
            fx_count=(3, 5),
            has_blink=True,
            mini_rgba=None,
            cache_key=("fish", win),
            zoom=z,
            base_manifest=FISH_MANIFEST,
        )
        _cache_put(_FISH_CACHE, pct, base, _FISH_CACHE_MAX,
                   _FISH_CACHE_MAX_BYTES)
    if not degraded and base.warning == "":
        return base
    return replace(base, degraded=degraded, warning=warning)


def load_strict(skin_dir: str | None = None, *, zoom: float = 1.0) -> Skin:
    """严格加载缩放皮肤：仅在没有可用素材目录时回退鱼，加载失败抛 SkinError。"""
    target = skin_dir or find_skin_dir()
    if not target:
        return _fish_skin(zoom=zoom, degraded=True,
                          warning="未找到 assets/girl 素材目录")
    return load_skin_cached(target, zoom=zoom)


def load_or_fallback(skin_dir: str | None = None, *,
                     zoom: float = 1.0) -> Skin:
    """加载皮肤并在任何失败时回退到鱼（degraded=True），支持缩放。"""
    target = skin_dir or find_skin_dir()
    try:
        return load_strict(skin_dir, zoom=zoom)
    except Exception as exc:
        return _fish_skin(zoom=zoom, degraded=True, warning=f"{target}: {exc}")


def _flat_to_rgba(frame: Image.Image, outline_color: str) -> Image.Image:
    """把 MAGIC 压平的 RGB 帧还原成 RGBA（透明区填描边色防混色）。"""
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


def _scale_flat_frame(frame: Image.Image, size: tuple[int, int],
                      outline_color: str, threshold: int,
                      grow: int) -> Image.Image:
    """RGBA 安全缩放 MAGIC 压平帧，再按原规则重新压平。"""
    rgba = _flat_to_rgba(frame, outline_color)
    if rgba.size != size:
        rgba = rgba.resize(size, Image.Resampling.LANCZOS)
    flat = flatten_on_magic(rgba, magic=MAGIC, outline=outline_color,
                            threshold=threshold, grow=grow)
    return _seal_magic_holes(flat, rgba.getchannel("A"), threshold,
                             outline_color)


class _ScaledFrames(Mapping):
    """预览用惰性帧表：只缩放被访问到的帧，并按字节上限缓存。"""

    def __init__(self, base_frames: dict[str, Image.Image],
                 target_size: tuple[int, int], outline_color: str,
                 threshold: int, grow: int):
        self._base = base_frames
        self._size = target_size
        self._outline = outline_color
        self._threshold = threshold
        self._grow = grow
        self._cache = ByteLRU(_PREVIEW_FRAME_CACHE_MAX,
                              _PREVIEW_FRAME_CACHE_MAX_BYTES)

    def __len__(self) -> int:
        return len(self._base)

    def __iter__(self):
        return iter(self._base)

    def __contains__(self, key) -> bool:
        return key in self._base

    def memory_bytes(self) -> int:
        return self._cache.memory_bytes()

    def __getitem__(self, key):
        frame = self._cache.get(key)
        if frame is None:
            frame = _scale_flat_frame(self._base[key], self._size,
                                      self._outline, self._threshold,
                                      self._grow)
            self._cache.put(key, frame)
        return frame


def scale_skin_for_preview(skin: Skin, zoom: float) -> Skin:
    """基于现有 Skin 的帧做 RGBA 安全缩放，返回预览 Skin（帧惰性生成）。"""
    z = clamp_zoom(zoom)
    base_zoom = float(getattr(skin, "zoom", 1.0) or 1.0)
    if abs(z - base_zoom) < 1e-9:
        return skin
    base_manifest = getattr(skin, "base_manifest", None) or skin.manifest
    window = base_manifest.get("window") or {}
    win = scaled_window((int(window.get("w", skin.size[0])),
                         int(window.get("h", skin.size[1]))), z)
    manifest = scale_manifest(base_manifest, z, win=win)
    outline = manifest.get("outline", {})
    threshold = int(outline.get("threshold", 130))
    grow = int(outline.get("grow", 1))
    outline_color = str(outline.get("color", OUTLINE))
    frames = _ScaledFrames(skin.frames, win, outline_color,
                           threshold, grow)
    fx = manifest.get("fx", {})
    return Skin(
        frames=frames,  # type: ignore[arg-type]
        size=win,
        manifest=manifest,
        head_box=tuple(int(v) for v in manifest["head_box"]),  # type: ignore[arg-type]
        mouth_point=tuple(int(v) for v in manifest.get(
            "mouth_point", [win[0] // 2, win[1] // 2])),  # type: ignore[arg-type]
        bubble_top=int(manifest.get("bubble", {}).get("top", 6)),
        bubble_pad=int(manifest.get("bubble", {}).get("pad", 14)),
        bubble_max_width=int(manifest.get("bubble", {}).get(
            "max_width", win[0] - 44)),
        fx_kind=str(fx.get("kind", "hearts")),
        fx_colors=tuple(fx.get("colors", ["#FF9DB3"])),
        fx_count=tuple(fx.get("count", [2, 4])),  # type: ignore[arg-type]
        has_blink=skin.has_blink,
        mini_rgba=skin.mini_rgba,
        cache_key=skin.cache_key,
        degraded=skin.degraded,
        warning=skin.warning,
        idle_keys=skin.idle_keys,
        idle_step_ms=skin.idle_step_ms,
        actions=skin.actions,
        action_steps_ms=skin.action_steps_ms,
        action_step_ms=skin.action_step_ms,
        expressions=skin.expressions,
        expression_resolver=None,
        zoom=z,
        base_manifest=base_manifest,
    )


def render_mini_icon(skin: Skin, size: int = 20, bg: str = "#191e26") -> Image.Image | None:
    """把皮肤头部裁剪图压到不透明背景上；鱼兜底返回 None。"""
    src = skin.mini_rgba
    if src is None or src.width <= 0 or src.height <= 0:
        return None
    box = max(4, size - 4)
    scale = min(box / src.width, box / src.height)
    thumb = src.resize((max(1, round(src.width * scale)),
                        max(1, round(src.height * scale))),
                       Image.Resampling.LANCZOS)
    out = Image.new("RGB", (size, size), _rgb(bg))
    out.paste(thumb.convert("RGB"), ((size - thumb.width) // 2,
                                     (size - thumb.height) // 2), thumb)
    return out


__all__ = [
    "DEFAULT_SIZE", "FISH_SIZE", "Skin", "SkinError", "InstalledSkin",
    "find_skin_dir", "resolve_skin_dir", "sanitize_skin_name",
    "skins_root", "list_installed_skins", "idle_key_for_tick",
    "load_skin", "load_skin_cached", "load_strict", "load_or_fallback",
    "clear_caches", "trim_skin_cache",
    "scale_manifest", "scale_skin_for_preview", "render_mini_icon",
]
