# -*- coding: utf-8 -*-
"""rig_model.py —— 2.5D 骨骼桌宠纯逻辑（不依赖 Tk / Pillow）

职责：
    校验 rig.json + template.json 的结构与扁平文件名
    -> 骨骼局部/世界仿射矩阵
    -> 动作 clip 关键帧采样（smoothstep 插值、循环取模、单次夹紧）
    -> 表情眼部视线/眨眼变换
    -> 把 render 描述展开成待烘焙帧计划（动作名、步进、采样时刻、眨眼帧）

供 rig_render（Pillow 合成）、rig_pet（加载/懒烘焙表情）和离线测试复用。
"""

from __future__ import annotations

import math
from typing import Any

DEG = math.pi / 180.0
DEFAULT_BONE_POSE = {"rot": 0.0, "x": 0.0, "y": 0.0, "sx": 1.0, "sy": 1.0}
POSE_PROPS = ("rot", "x", "y", "sx", "sy")
EYE_KEYS = ("left", "right")
DEFAULT_IDLE_STEP_MS = 260
DEFAULT_ACTION_STEP_MS = 140


class RigError(Exception):
    """2.5D 骨骼数据缺失或非法。"""


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def smooth(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def is_flat_name(name: Any) -> bool:
    """单层文件名：不含路径分隔符/盘符，不以点开头。"""
    if not isinstance(name, str) or not name or len(name) > 120:
        return False
    if name in (".", "..") or name.startswith("."):
        return False
    return all(ch.isalnum() or ch in "._-" for ch in name)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _pair(value: Any) -> tuple[float, float] | None:
    if (isinstance(value, (list, tuple)) and len(value) == 2
            and all(_is_number(v) for v in value)):
        return float(value[0]), float(value[1])
    return None


def mat_mul(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
    """2D 仿射矩阵 [a,b,c,d,e,f]，列向量约定：x' = a*x + c*y + e。"""
    return (
        a[0] * b[0] + a[2] * b[1],
        a[1] * b[0] + a[3] * b[1],
        a[0] * b[2] + a[2] * b[3],
        a[1] * b[2] + a[3] * b[3],
        a[0] * b[4] + a[2] * b[5] + a[4],
        a[1] * b[4] + a[3] * b[5] + a[5],
    )


def around(pivot: tuple[float, float], rot: float, tx: float, ty: float,
           sx: float = 1.0, sy: float = 1.0) -> tuple[float, ...]:
    """绕 pivot 旋转/缩放，再平移 (tx,ty)。"""
    cos = math.cos(rot)
    sin = math.sin(rot)
    a = cos * sx
    b = sin * sx
    c = -sin * sy
    d = cos * sy
    return (
        a, b, c, d,
        pivot[0] + tx - (a * pivot[0] + c * pivot[1]),
        pivot[1] + ty - (b * pivot[0] + d * pivot[1]),
    )


def invert_affine(m: tuple[float, ...]) -> tuple[float, ...]:
    """[a,b,c,d,e,f] 的逆矩阵（给 Pillow Image.transform 做输出→输入采样）。"""
    det = m[0] * m[3] - m[1] * m[2]
    if abs(det) < 1e-12:
        return (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    ia = m[3] / det
    ib = -m[1] / det
    ic = -m[2] / det
    id_ = m[0] / det
    ie = (m[2] * m[5] - m[3] * m[4]) / det
    if_ = (m[1] * m[4] - m[0] * m[5]) / det
    return (ia, ib, ic, id_, ie, if_)


def build_bones(template: dict, rig: dict, *,
                scale: float = 1.0,
                offset: tuple[float, float] = (0.0, 0.0)) -> dict[str, dict]:
    """模板骨骼 + rig 关节坐标 → {id: {id, parent, pivot}}；pivot 换算到窗口坐标。"""
    canvas = template.get("canvas") or {}
    cw = float(canvas.get("w", 480))
    ch = float(canvas.get("h", 640))
    pivots = rig.get("pivots") if isinstance(rig.get("pivots"), dict) else {}
    ox, oy = offset
    bones: dict[str, dict] = {}
    for bone in template.get("bones") or []:
        bone_id = str(bone["id"])
        raw = _pair(pivots.get(bone_id))
        if raw is None:
            at = _pair(bone.get("at")) or (0.5, 0.5)
            raw = (at[0] * cw, at[1] * ch)
        parent = bone.get("parent")
        bones[bone_id] = {
            "id": bone_id,
            "parent": str(parent) if parent else None,
            "pivot": (raw[0] * scale + ox, raw[1] * scale + oy),
        }
    return bones


def sort_parts(template: dict) -> list[dict]:
    return sorted(template.get("parts") or [], key=lambda part: float(part.get("z", 0)))


def empty_pose(bones: dict[str, dict]) -> dict[str, dict[str, float]]:
    return {bone_id: dict(DEFAULT_BONE_POSE) for bone_id in bones}


def sample_keys(keys: Any, t: float, loop: bool, duration: float) -> float:
    if not keys:
        return 0.0
    if duration <= 0:
        duration = float(keys[-1][0]) or 1.0
    if loop:
        t = ((t % duration) + duration) % duration
    else:
        t = clamp(t, 0.0, duration)
    if t <= keys[0][0]:
        return float(keys[0][1])
    last = keys[-1]
    if t >= last[0]:
        return float(last[1])
    for i in range(len(keys) - 1):
        t0, v0 = keys[i][0], keys[i][1]
        t1, v1 = keys[i + 1][0], keys[i + 1][1]
        if t0 <= t <= t1:
            if t1 == t0:
                return float(v1)
            return float(v0 + (v1 - v0) * smooth((t - t0) / (t1 - t0)))
    return float(last[1])


def sample_clip(template: dict, bones: dict[str, dict], name: str,
                t: float, *, scale: float = 1.0) -> dict[str, dict[str, float]]:
    """采样动作 clip；平移量（x/y）按画布→窗口的 scale 缩放，旋转/缩放不变。"""
    pose = empty_pose(bones)
    clip = (template.get("actions") or {}).get(name)
    if not isinstance(clip, dict):
        return pose
    duration = float(clip.get("duration", 1) or 1)
    loop = bool(clip.get("loop"))
    tracks = clip.get("tracks") if isinstance(clip.get("tracks"), dict) else {}
    for bone_id, bone_tracks in tracks.items():
        target = pose.get(bone_id)
        if target is None or not isinstance(bone_tracks, dict):
            continue
        for prop, keys in bone_tracks.items():
            if prop not in target:
                continue
            value = sample_keys(keys, t, loop, duration)
            if prop in ("x", "y"):
                value *= scale
            target[prop] = value
    return pose


def world_transforms(bones: dict[str, dict],
                     pose: dict[str, dict[str, float]]) -> dict[str, tuple[float, ...]]:
    world: dict[str, tuple[float, ...]] = {}
    for bone_id, bone in bones.items():
        bp = pose.get(bone_id) or DEFAULT_BONE_POSE
        local = around(
            bone["pivot"],
            float(bp.get("rot", 0.0)) * DEG,
            float(bp.get("x", 0.0)),
            float(bp.get("y", 0.0)),
            float(bp.get("sx", 1.0)),
            float(bp.get("sy", 1.0)),
        )
        parent = bone.get("parent")
        world[bone_id] = (mat_mul(world[parent], local)
                          if parent and parent in world else local)
    return world


def face_spec(rig: dict, template: dict, eye: str) -> dict | None:
    specs = rig.get("face") or template.get("face") or {}
    if not isinstance(specs, dict):
        return None
    spec = specs.get("eye_left" if eye == "left" else "eye_right")
    return spec if isinstance(spec, dict) else None


def eye_transform(spec: dict | None, canvas: tuple[float, float], *,
                  blink_amount: float = 0.0,
                  gaze: tuple[float, float] = (0.0, 0.0),
                  scale: float = 1.0,
                  offset: tuple[float, float] = (0.0, 0.0)) -> dict:
    """眼部贴图变换：中心点（窗口坐标）、视线位移、眨眼纵向缩放。"""
    if not isinstance(spec, dict):
        center = (canvas[0] * 0.5 * scale + offset[0],
                  canvas[1] * 0.5 * scale + offset[1])
        return {"center": center, "dx": 0.0, "dy": 0.0, "scale_y": 1.0}
    raw_center = _pair(spec.get("center")) or (0.5, 0.5)
    gaze_max = _pair(spec.get("gaze_max")) or (0.0, 0.0)
    blink_scale = spec.get("blink_scale", 0.1)
    if not _is_number(blink_scale):
        blink_scale = 0.1
    gx = clamp(float(gaze[0]), -1.0, 1.0)
    gy = clamp(float(gaze[1]), -1.0, 1.0)
    blink = clamp(float(blink_amount), 0.0, 1.0)
    return {
        "center": (raw_center[0] * canvas[0] * scale + offset[0],
                   raw_center[1] * canvas[1] * scale + offset[1]),
        "dx": gaze_max[0] * gx * scale,
        "dy": gaze_max[1] * gy * scale,
        "scale_y": 1.0 - (1.0 - float(blink_scale)) * blink,
    }


def expression_names(rig: dict) -> tuple[str, ...]:
    raw = rig.get("expressions")
    return tuple(raw.keys()) if isinstance(raw, dict) else ()


def normalize_expression(rig: dict, name: Any) -> str:
    return str(name) if name in expression_names(rig) else "neutral"


def validate_rig(rig: Any, template: Any) -> None:
    """校验 rig.json 与 template.json，任何结构问题抛 RigError。"""
    if not isinstance(rig, dict):
        raise RigError("rig.json 顶层必须是对象")
    if not isinstance(template, dict):
        raise RigError("template.json 顶层必须是对象")
    canvas = template.get("canvas")
    if not isinstance(canvas, dict):
        raise RigError("template.json 缺少 canvas")
    for dim in ("w", "h", "baseline_y"):
        if not _is_number(canvas.get(dim)) or float(canvas[dim]) <= 0:
            raise RigError(f"template.canvas.{dim} 非法")
    bones = template.get("bones")
    if not isinstance(bones, list) or not bones:
        raise RigError("template.json 缺少 bones")
    bone_ids: set[str] = set()
    for bone in bones:
        if not isinstance(bone, dict) or not isinstance(bone.get("id"), str) or not bone["id"]:
            raise RigError("template.bones 条目非法")
        if bone["id"] in bone_ids:
            raise RigError(f"template.bones 重复：{bone['id']}")
        if _pair(bone.get("at")) is None:
            raise RigError(f"template.bones.{bone['id']}.at 非法")
        bone_ids.add(bone["id"])
    for bone in bones:
        parent = bone.get("parent")
        if parent is not None:
            if not isinstance(parent, str) or parent not in bone_ids or parent == bone["id"]:
                raise RigError(f"template.bones.{bone['id']}.parent 非法")
            seen = {bone["id"]}
            cur = parent
            lookup = {b["id"]: b.get("parent") for b in bones}
            while cur:
                if cur in seen:
                    raise RigError("template.bones 存在循环依赖")
                seen.add(cur)
                cur = lookup.get(cur)
    parts = template.get("parts")
    if not isinstance(parts, list) or not parts:
        raise RigError("template.json 缺少 parts")
    for part in parts:
        if not isinstance(part, dict) or not isinstance(part.get("id"), str) or not part["id"]:
            raise RigError("template.parts 条目非法")
        if part.get("bone") not in bone_ids:
            raise RigError(f"template.parts.{part['id']}.bone 非法")
        if not _is_number(part.get("z")):
            raise RigError(f"template.parts.{part['id']}.z 非法")
        if part.get("eye") is not None and part.get("eye") not in EYE_KEYS:
            raise RigError(f"template.parts.{part['id']}.eye 非法")
    actions = template.get("actions")
    if not isinstance(actions, dict) or not isinstance(actions.get("idle"), dict):
        raise RigError("template.json 缺少 idle 动作")
    for name, clip in actions.items():
        if not isinstance(name, str) or not isinstance(clip, dict):
            raise RigError("template.actions 条目非法")
        if not _is_number(clip.get("duration")) or float(clip["duration"]) <= 0:
            raise RigError(f"template.actions.{name}.duration 非法")
        tracks = clip.get("tracks")
        if tracks is not None and not isinstance(tracks, dict):
            raise RigError(f"template.actions.{name}.tracks 非法")
        for bone_id, bone_tracks in (tracks or {}).items():
            if bone_id not in bone_ids or not isinstance(bone_tracks, dict):
                raise RigError(f"template.actions.{name}.tracks.{bone_id} 非法")
            for prop, keys in bone_tracks.items():
                if prop not in POSE_PROPS or not isinstance(keys, list) or not keys:
                    raise RigError(f"template.actions.{name}.tracks.{bone_id}.{prop} 非法")
                for pair in keys:
                    if _pair(pair) is None:
                        raise RigError(f"template.actions.{name} 关键帧非法")
    textures = rig.get("textures")
    if not isinstance(textures, dict) or not textures:
        raise RigError("rig.json 缺少 textures")
    for part_id, fname in textures.items():
        if not isinstance(part_id, str) or not part_id or not is_flat_name(fname):
            raise RigError(f"rig.textures.{part_id} 文件名非法")
    pivots = rig.get("pivots")
    if pivots is not None:
        if not isinstance(pivots, dict):
            raise RigError("rig.pivots 必须是对象")
        for bone_id, xy in pivots.items():
            if bone_id not in bone_ids or _pair(xy) is None:
                raise RigError(f"rig.pivots.{bone_id} 非法")
    face = rig.get("face")
    if face is not None:
        if not isinstance(face, dict):
            raise RigError("rig.face 必须是对象")
        for key in ("eye_left", "eye_right"):
            spec = face.get(key)
            if spec is None:
                continue
            if not isinstance(spec, dict) or _pair(spec.get("center")) is None:
                raise RigError(f"rig.face.{key} 非法")
            if spec.get("gaze_max") is not None and _pair(spec.get("gaze_max")) is None:
                raise RigError(f"rig.face.{key}.gaze_max 非法")
    expressions = rig.get("expressions")
    if expressions is not None:
        if not isinstance(expressions, dict):
            raise RigError("rig.expressions 必须是对象")
        for name, spec in expressions.items():
            if not is_flat_name(name):
                raise RigError(f"rig.expressions 名称非法：{name}")
            if not isinstance(spec, dict) or not isinstance(spec.get("textures"), dict):
                raise RigError(f"rig.expressions.{name} 缺少 textures")
            for part_id, fname in spec["textures"].items():
                if not isinstance(part_id, str) or not is_flat_name(fname):
                    raise RigError(f"rig.expressions.{name}.{part_id} 文件名非法")


def bake_plan(render: dict, template: dict) -> list[dict]:
    """把 render 描述展开成烘焙计划：[{name, step_ms, loop, times, blink_frames}]。"""
    raw_actions = render.get("actions")
    if isinstance(raw_actions, list) and raw_actions:
        names = [str(name) for name in raw_actions if str(name) in template["actions"]]
    else:
        names = list(template["actions"].keys())
    if "idle" in template["actions"] and "idle" not in names:
        names.insert(0, "idle")
    ordered = ["idle"] + [name for name in names if name != "idle"]
    steps = render.get("action_steps_ms") if isinstance(render.get("action_steps_ms"), dict) else {}
    plan: list[dict] = []
    for name in ordered:
        clip = template["actions"].get(name)
        if not isinstance(clip, dict):
            continue
        raw_step = render.get("idle_step_ms") if name == "idle" else steps.get(name)
        if not _is_number(raw_step) or float(raw_step) <= 0:
            raw_step = DEFAULT_IDLE_STEP_MS if name == "idle" else DEFAULT_ACTION_STEP_MS
        step = max(40, min(1000, int(raw_step)))
        duration = float(clip["duration"])
        count = max(1, int(math.ceil(duration / step - 1e-6)))
        loop = bool(clip.get("loop"))
        blink_frames: set[int] = set()
        if name == "idle" and loop and count >= 6:
            blink_frames.add(int(round(count * 0.72)) % count)
        plan.append({
            "name": name,
            "step_ms": step,
            "loop": loop,
            "times": [i * step for i in range(count)],
            "blink_frames": blink_frames,
        })
    return plan
