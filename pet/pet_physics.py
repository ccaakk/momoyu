# -*- coding: utf-8 -*-
"""pet_physics.py —— 桌宠甩抛 / 弹弓 / 落地 / 位置记忆的纯数学与配置校验。

职责：
    拖拽速度采样与松手初速度（含最小/最大速度限制）
    双击弹弓起跳初速度
    重力 + 屏幕左右/顶部反弹 + 地面反弹 + 贴地摩擦滑行的逐帧积分
    拖到屏幕底部「趴着」判定与吸附
    桌宠位置配置读写与恢复（clamp 回工作区）

速度 / 重力 / 阈值均按 100% 基准定义，调用方传入 scale（通常为缩放倍率）
后线性缩放，各缩放档位手感一致。
不依赖 tkinter / Pillow / work_timer，可离线单测。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Iterable

import pet.pet_zoom as pet_zoom   # 工作区 clamp 与缩放倍率归一化（纯标准库）

FRAME_MS = 16                 # 飞行循环帧间隔（毫秒，约 60fps）
MAX_DT = 0.05                 # 单帧最大积分步长（秒），卡顿时不穿墙/穿地
VELOCITY_WINDOW_S = 0.12      # 松手速度采样窗口（秒）
THROW_MIN_SPEED = 140.0       # 低于该速度视为轻放（像素/秒，100% 基准）
THROW_MAX_SPEED = 2400.0      # 甩抛初速度上限（像素/秒，100% 基准）
GRAVITY = 2600.0              # 重力加速度（像素/秒²，100% 基准）
RESTITUTION = 0.5             # 地面反弹能量保留系数
WALL_RESTITUTION = 0.55       # 左右 / 顶部反弹能量保留系数
GROUND_FRICTION = 0.8         # 每次触地后的水平速度折减
SLIDE_DRAG = 6.0              # 贴地滑行时的水平阻尼（1/秒）
BOUNCE_MIN_VY = 160.0         # 向下撞地速度低于该值不再反弹（100% 基准）
STOP_SPEED = 24.0             # 速度低于该值归零并判定静止（100% 基准）
SLINGSHOT_VY = 1700.0         # 双击弹弓竖直初速度（向上，100% 基准）
SLINGSHOT_VX = 380.0          # 双击弹弓水平初速度（100% 基准）
REST_MARGIN_PX = 36.0         # 松手时底边距工作区底边多近算「拖到底部」（100% 基准）
MAX_FLIGHT_S = 8.0            # 单次飞行超时兜底（秒，100% 基准）
SAVED_POS_LIMIT = 100000      # 配置里合法坐标的绝对值上限


def physics_scale(zoom: Any) -> float:
    """把缩放倍率整理成物理缩放系数（与 pet_zoom.clamp_zoom 同范围）。"""
    return pet_zoom.clamp_zoom(zoom)


def sample_velocity(samples: Iterable[Any], now: Any,
                    window: float = VELOCITY_WINDOW_S) -> tuple[float, float]:
    """用最近 window 秒内的 (t, x, y) 采样差分出速度（像素/秒）。

    窗口内不足两点、时间差 <= 0 或采样非法时返回 (0.0, 0.0)，
    因此拖动中途停住再松手（旧采样已滑出窗口）会得到 0 速度。
    """
    now_f = _num(now)
    span = max(0.0, _num(window, VELOCITY_WINDOW_S))
    recent: list[tuple[float, float, float]] = []
    for item in samples or ():
        try:
            t, x, y = item
        except (TypeError, ValueError):
            continue
        t_f = _num(t, float("nan"))
        if not math.isfinite(t_f):
            continue
        if now_f - span <= t_f <= now_f:
            recent.append((t_f, _num(x), _num(y)))
    if len(recent) < 2:
        return (0.0, 0.0)
    t0, x0, y0 = recent[0]
    t1, x1, y1 = recent[-1]
    dt = t1 - t0
    if dt <= 0:
        return (0.0, 0.0)
    return ((x1 - x0) / dt, (y1 - y0) / dt)


def throw_velocity(samples: Iterable[Any], now: Any, scale: Any = 1.0,
                   window: float = VELOCITY_WINDOW_S) -> tuple[float, float]:
    """松手甩抛初速度：低于最小速度返回 (0, 0)，超过上限按模长截断。"""
    s = pet_zoom.clamp_zoom(scale)
    vx, vy = sample_velocity(samples, now, window)
    speed = math.hypot(vx, vy)
    if speed < THROW_MIN_SPEED * s:
        return (0.0, 0.0)
    limit = THROW_MAX_SPEED * s
    if speed > limit and speed > 0:
        ratio = limit / speed
        vx *= ratio
        vy *= ratio
    return (vx, vy)


def slingshot_velocity(x: Any, w: Any, bounds: Any, scale: Any = 1.0,
                       rand: Callable[[], float] | None = None
                       ) -> tuple[float, float]:
    """双击弹弓初速度：向上斜抛，水平朝工作区中心；在中心附近由 rand 定方向。"""
    s = pet_zoom.clamp_zoom(scale)
    direction = 1.0
    rect = _valid_bounds(bounds)
    if rect is not None:
        left, _, right, _ = rect
        center = (left + right) / 2.0
        own = _num(x) + _num(w) / 2.0
        span = max(1.0, (right - left) * 0.05)
        if own < center - span:
            direction = 1.0
        elif own > center + span:
            direction = -1.0
        else:
            pick = _num(rand(), 0.0) if callable(rand) else 0.0
            direction = 1.0 if pick < 0.5 else -1.0
    return (direction * SLINGSHOT_VX * s, -SLINGSHOT_VY * s)


def step_flight(x: Any, y: Any, vx: Any, vy: Any, w: Any, h: Any, dt: Any,
                bounds: Any, scale: Any = 1.0) -> FlightStep:
    """单帧飞行积分：重力、左右/顶部反弹、落地反弹与贴地滑行摩擦。

    bounds 为工作区 (left, top, right, bottom)；窗口尺寸 w/h 为像素。
    dt 会被限制在 [0, MAX_DT]，非法数值按 0 处理。位置全程不越出工作区。
    """
    s = pet_zoom.clamp_zoom(scale)
    step_dt = max(0.0, min(_num(dt), MAX_DT))
    px, py = _num(x), _num(y)
    vx, vy = _num(vx), _num(vy)
    w_f, h_f = max(1.0, _num(w, 1.0)), max(1.0, _num(h, 1.0))
    rect = _valid_bounds(bounds)
    min_speed = STOP_SPEED * s
    landed = False
    on_floor = False
    if rect is not None:
        left, top, right, bottom = rect
        grounded = (py + h_f >= bottom - 1e-6) and vy >= 0.0
        if step_dt > 0 and not grounded:
            vy += GRAVITY * s * step_dt
        if step_dt > 0:
            px += vx * step_dt
            py += vy * step_dt
        px, vx = _hit_wall(px, vx, w_f, left, right, min_speed)
        if py < top:
            py = top
            vy = _bounce(vy, WALL_RESTITUTION, min_speed)
        if py + h_f >= bottom:
            py = bottom - h_f
            if vy > 0:
                landed = True
                if vy > BOUNCE_MIN_VY * s:
                    vy = -vy * RESTITUTION
                    vx *= GROUND_FRICTION
                else:
                    vy = 0.0
            if py < top:
                py = top
        on_floor = (py + h_f >= bottom - 1e-6) and vy == 0.0
    elif step_dt > 0:
        vy += GRAVITY * s * step_dt
        px += vx * step_dt
        py += vy * step_dt
    if on_floor:
        if step_dt > 0:
            vx *= math.exp(-SLIDE_DRAG * step_dt)
        if abs(vx) < min_speed:
            vx = 0.0
    settled = on_floor and vx == 0.0 and vy == 0.0
    return FlightStep(int(round(px)), int(round(py)), vx, vy, landed, settled)


def resting_on_floor(y: Any, h: Any, bounds: Any, scale: Any = 1.0) -> bool:
    """窗口底边是否已贴近工作区底边（松手即「趴着」）。"""
    rect = _valid_bounds(bounds)
    if rect is None:
        return False
    s = pet_zoom.clamp_zoom(scale)
    return _num(y) + _num(h) >= rect[3] - REST_MARGIN_PX * s


def snap_to_floor(x: Any, y: Any, w: Any, h: Any, bounds: Any) -> tuple[int, int]:
    """把窗口吸附到工作区底部（x 同时 clamp 进工作区）；bounds 非法时原样返回。"""
    rect = _valid_bounds(bounds)
    cx, cy = int(_num(x)), int(_num(y))
    if rect is None:
        return (cx, cy)
    return pet_zoom.clamp_window_rect(cx, rect[3] - int(_num(h)),
                                      int(_num(w)), int(_num(h)), rect)


def read_saved_position(cfg: Any) -> tuple[int, int] | None:
    """读取配置里的桌宠位置 (pet_x, pet_y)；缺失或非法返回 None。"""
    if not isinstance(cfg, dict):
        return None
    x = _coord(cfg.get("pet_x"))
    y = _coord(cfg.get("pet_y"))
    if x is None or y is None:
        return None
    return (x, y)


def write_saved_position(cfg: Any, x: Any, y: Any) -> bool:
    """把桌宠位置写入配置字典（int）；cfg 不可写或坐标非法返回 False。"""
    if not isinstance(cfg, dict):
        return False
    cx, cy = _coord(x), _coord(y)
    if cx is None or cy is None:
        return False
    try:
        cfg["pet_x"] = cx
        cfg["pet_y"] = cy
    except Exception:
        return False
    return True


def restore_position(saved: Any, w: Any, h: Any,
                     bounds: Any) -> tuple[int, int] | None:
    """把保存的位置 clamp 回工作区；saved 为 None 透传 None。"""
    if saved is None:
        return None
    try:
        sx, sy = int(saved[0]), int(saved[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    rect = _valid_bounds(bounds)
    if rect is None:
        return (sx, sy)
    return pet_zoom.clamp_window_rect(sx, sy, int(_num(w, 1)), int(_num(h, 1)),
                                      rect)


# ---------------------------------------------------------------- 私有辅助

def _num(value: Any, default: float = 0.0) -> float:
    """把外部数值转成有限 float；非法 / bool / 非有限值返回 default。"""
    if isinstance(value, bool):
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def _coord(value: Any) -> int | None:
    """校验单个配置坐标：非 bool 有限数值且在 ±SAVED_POS_LIMIT 内。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or abs(num) > SAVED_POS_LIMIT:
        return None
    return int(round(num))


def _valid_bounds(bounds: Any) -> tuple[int, int, int, int] | None:
    """校验工作区 (left, top, right, bottom)；长度/类型/宽高非法返回 None。"""
    if not bounds:
        return None
    try:
        left, top, right, bottom = (int(v) for v in bounds)
    except (TypeError, ValueError):
        return None
    if right <= left or bottom <= top:
        return None
    return (left, top, right, bottom)


def _bounce(speed: float, restitution: float, min_speed: float) -> float:
    """反弹后的速度；反弹结果低于最小速度则归零。"""
    out = -speed * restitution
    return out if abs(out) >= min_speed else 0.0


def _hit_wall(px: float, vx: float, w: float, left: int, right: int,
              min_speed: float) -> tuple[float, float]:
    """左右边界碰撞：越界则贴边并反向减速；窗口比工作区宽时贴左边。"""
    if px < left:
        px = left
        vx = _bounce(vx, WALL_RESTITUTION, min_speed)
    elif px + w > right:
        px = right - w
        vx = _bounce(vx, WALL_RESTITUTION, min_speed)
    if px < left:
        px = left
    return px, vx


@dataclass(frozen=True)
class FlightStep:
    """飞行积分一帧的结果。"""

    x: int              # 窗口左上角 x
    y: int              # 窗口左上角 y
    vx: float           # 本帧结束后的水平速度
    vy: float           # 本帧结束后的竖直速度
    landed: bool        # 本帧是否向下撞到地面（反弹或贴地）
    settled: bool       # 是否已贴地且水平/竖直速度都归零


__all__ = [
    "FRAME_MS", "MAX_DT", "VELOCITY_WINDOW_S", "THROW_MIN_SPEED",
    "THROW_MAX_SPEED", "GRAVITY", "RESTITUTION", "WALL_RESTITUTION",
    "GROUND_FRICTION", "SLIDE_DRAG", "BOUNCE_MIN_VY", "STOP_SPEED",
    "SLINGSHOT_VY", "SLINGSHOT_VX", "REST_MARGIN_PX", "MAX_FLIGHT_S",
    "SAVED_POS_LIMIT",
    "physics_scale", "FlightStep", "sample_velocity", "throw_velocity",
    "slingshot_velocity", "step_flight", "resting_on_floor", "snap_to_floor",
    "read_saved_position", "write_saved_position", "restore_position",
]
