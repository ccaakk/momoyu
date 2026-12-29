# -*- coding: utf-8 -*-
"""pet_motion.py —— 桌宠桌面物理与位置记忆控制器（甩抛 / 弹弓 / 趴着 / 打瞌睡）。

职责：
    打开桌宠时决定初始位置：优先恢复配置里的保存位置并 clamp 回工作区，
    没有保存值时沿用默认算法（主窗左侧 10px，放不下翻到右侧）
    拖拽采样与松手分流：快速甩出 -> 飞行；底部松手 -> 趴着；轻放 -> 原地停住
    飞行循环：重力 / 左右与顶部反弹 / 底部反弹与贴地滑行，落地压扁后趴着或回待机
    空闲 3 分钟自动打瞌睡（Z 粒子），点一下 / 拖动 / 聊天 / 切时段等唤醒
    位置变化（松手 / 落地 / 趴着 / 关闭）时写回配置 pet_x / pet_y

通过鸭子类型调用桌宠（同 pet_open.py / skin_switch.py），不 import tkinter /
work_timer / Pillow，可离线单测。
"""

from __future__ import annotations

import random
import time
from typing import Any, Callable

import pet.pet_physics as pet_physics   # 甩抛 / 弹弓 / 飞行积分 / 位置读写（纯数学）
import pet.pet_zoom as pet_zoom      # 缩放倍率归一化与显示器工作区查询

SLEEP_CHECK_MS = 15000         # 空闲打瞌睡检查间隔（毫秒）
IDLE_SLEEP_S = 180.0           # 距上次交互超过该秒数自动打瞌睡
ZZZ_MIN_MS = 3500              # 睡眠 Z 粒子最小间隔（毫秒）
ZZZ_MAX_MS = 6500              # 睡眠 Z 粒子最大间隔（毫秒）
SAMPLE_KEEP_S = 0.3            # 拖拽速度采样保留窗口（秒）
DEFAULT_SCREEN = (1920, 1080)  # 取不到真实屏幕尺寸时的兜底


def initial_position(cfg: Any, root_x: Any, root_y: Any, root_w: Any,
                     w: Any, h: Any, screen: Any = None) -> tuple[int, int]:
    """桌宠打开时的初始位置。

    有保存位置（pet_x / pet_y）先恢复并 clamp 回所在显示器工作区；
    没有保存值或非法时沿用默认算法：主窗左侧 10px，放不下翻右侧，
    y = 主窗顶部 + 20；取不到工作区时按 screen 夹取。
    """
    saved = pet_physics.read_saved_position(cfg)
    if saved is not None:
        bounds = _bounds_at(saved[0], saved[1], w, h, screen)
        pos = pet_physics.restore_position(saved, w, h, bounds)
        if pos is not None:
            return pos
    rx, ry, rw = int(root_x), int(root_y), int(root_w)
    w_i, h_i = int(w), int(h)
    bounds = pet_zoom.monitor_workarea(rx + rw // 2, ry + 20)
    x = rx - w_i - 10
    if x < (bounds[0] if bounds else 0) + 8:
        x = rx + rw + 10
    y = ry + 20
    if bounds:
        return pet_zoom.clamp_window_rect(x, y, w_i, h_i, bounds)
    sw, sh = screen or DEFAULT_SCREEN
    return (max(0, min(x, int(sw) - w_i)),
            max(0, min(y, int(sh) - h_i - 40)))


def rest_key(skin: Any) -> str | None:
    """趴着 / 睡姿的静止帧：优先 waiting 动作首帧，其次 jump_land，否则 None。"""
    actions = getattr(skin, "actions", None) or {}
    frames = getattr(skin, "frames", None) or {}
    for key in actions.get("waiting") or ():
        if key in frames:
            return key
    if "jump_land" in frames:
        return "jump_land"
    return None


def _bounds_at(x: Any, y: Any, w: Any, h: Any, screen: Any = None
               ) -> tuple[int, int, int, int]:
    """返回包含窗口中心点的显示器工作区；取不到时回退到 (0, 0, 屏宽, 屏高)。"""
    try:
        bounds = pet_zoom.monitor_workarea(
            int(x) + int(w) // 2, int(y) + int(h) // 2)
    except Exception:
        bounds = None
    if bounds:
        return bounds
    sw, sh = screen or DEFAULT_SCREEN
    return (0, 0, int(sw), int(sh))


class _PetAccess:
    """鸭子类型桌宠的带守卫访问器：所有 pet 调用都在这里吞异常/走降级。

    pet 需提供 app.cfg / skin / zoom / W / H / winfo_x / winfo_y / geometry /
    _schedule / _begin / _set_frame / _idle_key / _play_action / _stop_action /
    _press_effect / _emit_fx / _update_zoom_rect / _apply_pos 等属性或方法。
    """

    def __init__(self, pet: Any, *, save: Callable[[], Any] | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 rand: Callable[[], float] = random.random):
        self._pet = pet
        self._save = save
        self._clock = clock
        self._rand = rand
        self._saved_pos = pet_physics.read_saved_position(self._cfg())

    def _cfg(self) -> Any:
        app = getattr(self._pet, "app", None)
        return getattr(app, "cfg", None)

    def _now(self) -> float:
        try:
            return float(self._clock())
        except Exception:
            return 0.0

    def _closed(self) -> bool:
        return bool(getattr(self._pet, "_closed", False))

    def _scale(self) -> float:
        return pet_physics.physics_scale(getattr(self._pet, "zoom", 1.0))

    def _size(self) -> tuple[int, int]:
        try:
            return int(self._pet.W), int(self._pet.H)
        except Exception:
            return (0, 0)

    def _pos(self) -> tuple[int, int] | None:
        try:
            return int(self._pet.winfo_x()), int(self._pet.winfo_y())
        except Exception:
            return None

    def _bounds_for(self, x: int, y: int) -> tuple[int, int, int, int]:
        w, h = self._size()
        try:
            screen = (int(self._pet.winfo_screenwidth()),
                      int(self._pet.winfo_screenheight()))
        except Exception:
            screen = None
        return _bounds_at(x, y, w, h, screen)

    def _schedule(self, ms: int, fn: Callable[[], Any]) -> None:
        try:
            self._pet._schedule(ms, fn)
        except Exception:
            pass

    def _call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        """带异常守卫地调用桌宠方法；方法缺失或抛异常返回 None。"""
        fn = getattr(self._pet, name, None)
        if not callable(fn):
            return None
        try:
            return fn(*args, **kwargs)
        except Exception:
            return None

    def _move_to(self, x: Any, y: Any) -> bool:
        try:
            self._pet.geometry(f"+{int(x)}+{int(y)}")
        except Exception:
            return False
        self._call("_update_zoom_rect", int(x), int(y))
        return True

    def _set_frame(self, key: Any) -> None:
        if key:
            self._call("_set_frame", key)

    def _idle_key(self) -> Any:
        return self._call("_idle_key")

    def _rest_frame(self) -> Any:
        skin = getattr(self._pet, "skin", None)
        key = rest_key(skin) if skin is not None else None
        return key or self._idle_key()

    def _flight_frame(self, step: Any) -> None:
        """飞行帧：上升拉伸、触地/贴地压扁、下落用待机帧。"""
        if step.vy < 0:
            self._set_frame("jump_stretch")
        elif step.landed or step.vy == 0.0:
            self._set_frame("jump_land")
        else:
            self._set_frame(self._idle_key())

    def _zzz_delay(self) -> int:
        """下一颗 Z 粒子的随机间隔（毫秒）；rand 异常时取中值。"""
        try:
            pick = float(self._rand())
        except Exception:
            pick = 0.5
        pick = max(0.0, min(1.0, pick))
        return int(ZZZ_MIN_MS + (ZZZ_MAX_MS - ZZZ_MIN_MS) * pick)

    def _save_position(self, x: Any, y: Any) -> bool:
        """位置有变化时写配置 pet_x / pet_y 并调用保存回调；失败返回 False。"""
        pos = (int(x), int(y))
        if pos == self._saved_pos:
            return False
        if not pet_physics.write_saved_position(self._cfg(), pos[0], pos[1]):
            return False
        self._saved_pos = pos
        if self._save is not None:
            try:
                self._save()
            except Exception:
                pass
        return True


class PetMotion(_PetAccess):
    """桌宠桌面物理与位置记忆控制器：拖拽甩抛 / 弹弓 / 趴着 / 打瞌睡 / 位置保存。

    缺失或抛异常时走降级分支，不让桌宠崩溃；不依赖 Tk，可离线单测。
    """

    def __init__(self, pet: Any, *, save: Callable[[], Any] | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 rand: Callable[[], float] = random.random):
        super().__init__(pet, save=save, clock=clock, rand=rand)
        self.asleep = False        # 是否正在打瞌睡
        self._resting = False      # 是否趴在底部
        self._flying = False       # 是否在飞行
        self._dragging = False     # 是否按住拖拽中
        self._samples: list[tuple[float, int, int]] = []
        self._last_interaction = self._now()
        self._flight_token = 0
        self._zzz_token = 0
        self._body: list[Any] | None = None   # [x, y, vx, vy, bounds]
        self._flight_started = 0.0
        self._last_tick = 0.0
        self._schedule(SLEEP_CHECK_MS, self._sleep_check_tick)

    # ---- 拖拽 ----
    def begin_drag(self) -> None:
        """左键按下：唤醒并清空采样，记录按下时的窗口位置。"""
        self.wake()
        self._dragging = True
        self._samples = []
        pos = self._pos()
        if pos is not None:
            self._samples.append((self._now(), pos[0], pos[1]))

    def sample(self, x: Any, y: Any) -> None:
        """拖拽移动：记录 (t, x, y) 采样并裁掉 SAMPLE_KEEP_S 之前的旧点。"""
        if not self._dragging:
            return
        now = self._now()
        self._samples.append((now, int(x), int(y)))
        cutoff = now - SAMPLE_KEEP_S
        while len(self._samples) > 2 and self._samples[0][0] < cutoff:
            self._samples.pop(0)

    def abort_drag(self) -> None:
        """未移动的按下-松开（单击 / 双击）：退出拖拽态，不产生物理效果。"""
        self._dragging = False
        self._samples = []

    def end_drag(self) -> str:
        """松手分流：'throw' 甩抛 / 'rest' 底部趴着 / 'drop' 原地轻放。"""
        self._dragging = False
        samples, self._samples = self._samples, []
        pos = self._pos()
        if pos is None:
            return "drop"
        x, y = pos
        w, h = self._size()
        bounds = self._bounds_for(x, y)
        scale = self._scale()
        vx, vy = pet_physics.throw_velocity(samples, self._now(), scale)
        if vx != 0.0 or vy != 0.0:
            self._start_flight(x, y, vx, vy, bounds)
            return "throw"
        if pet_physics.resting_on_floor(y, h, bounds, scale):
            sx, sy = pet_physics.snap_to_floor(x, y, w, h, bounds)
            self._move_to(sx, sy)
            self._enter_rest_pose()
            self._save_position(sx, sy)
            return "rest"
        cx, cy = pet_physics.restore_position((x, y), w, h, bounds)
        if (cx, cy) != (x, y):
            self._move_to(cx, cy)
        self._save_position(cx, cy)
        self._stand_up()
        return "drop"

    # ---- 飞行 / 弹弓 ----
    def slingshot(self) -> bool:
        """双击弹弓：从当前位置向上斜抛；已关闭或位置未知返回 False。"""
        self.abort_drag()
        if self._closed():
            return False
        pos = self._pos()
        if pos is None:
            return False
        x, y = pos
        w, _h = self._size()
        bounds = self._bounds_for(x, y)
        vx, vy = pet_physics.slingshot_velocity(
            x, w, bounds, self._scale(), self._rand)
        self._start_flight(x, y, vx, vy, bounds)
        return True

    def cancel(self) -> None:
        """取消飞行循环；正在飞则立即贴地趴着并保存位置。"""
        if self._flying:
            self._land_now()

    def _start_flight(self, x: Any, y: Any, vx: float, vy: float,
                      bounds: Any) -> None:
        self._resting = False
        self._call("_begin", "fly")
        if getattr(self._pet, "_jump_y", 0):
            try:
                self._pet._jump_y = 0
                self._pet._apply_pos()
            except Exception:
                pass
        self._flying = True
        self._flight_token += 1
        token = self._flight_token
        self._body = [float(x), float(y), float(vx), float(vy), bounds]
        self._last_tick = self._now()
        self._flight_started = self._last_tick
        self._move_to(x, y)
        self._schedule(pet_physics.FRAME_MS, lambda: self._flight_tick(token))

    def _flight_tick(self, token: int) -> None:
        if (token != self._flight_token or not self._flying
                or self._closed()
                or getattr(self._pet, "_drag", None) is not None):
            return
        body = self._body
        if body is None:
            self._flying = False
            return
        now = self._now()
        dt = now - self._last_tick
        self._last_tick = now
        w, h = self._size()
        scale = self._scale()
        step = pet_physics.step_flight(
            body[0], body[1], body[2], body[3], w, h, dt, body[4], scale)
        body[0], body[1], body[2], body[3] = (
            step.x, step.y, step.vx, step.vy)
        self._move_to(step.x, step.y)
        self._flight_frame(step)
        if now - self._flight_started >= pet_physics.MAX_FLIGHT_S * scale:
            x, y = pet_physics.snap_to_floor(step.x, step.y, w, h, body[4])
            self._move_to(x, y)
            self._settle(x, y)
        elif step.settled:
            self._settle(step.x, step.y)
        else:
            self._schedule(pet_physics.FRAME_MS,
                           lambda: self._flight_tick(token))

    def _settle(self, x: Any, y: Any) -> None:
        """落地：判定是否趴在底部、保存位置，压扁动画后趴着或回待机。"""
        self._flying = False
        self._flight_token += 1
        bounds = self._body[4] if self._body else None
        self._body = None
        w, h = self._size()
        resting = pet_physics.resting_on_floor(y, h, bounds, self._scale())
        self._resting = resting
        self._save_position(x, y)
        if self._closed():
            return
        done = lambda: self._after_land(resting)
        effect = getattr(self._pet, "_press_effect", None)
        if callable(effect):
            try:
                effect(on_done=done)
                return
            except Exception:
                pass
        done()

    def _after_land(self, resting: bool) -> None:
        if self._closed():
            return
        if resting:
            self._enter_rest_pose()
        else:
            self._call("_begin", "idle")
            self._set_frame(self._idle_key())

    def _land_now(self) -> None:
        """飞行被打断（唤醒 / 缩放 / 换皮 / 右键）：直接贴地趴着并保存位置。"""
        self._flying = False
        self._flight_token += 1
        self._body = None
        pos = self._pos()
        if pos is not None:
            x, y = pos
            w, h = self._size()
            x, y = pet_physics.snap_to_floor(
                x, y, w, h, self._bounds_for(x, y))
            self._move_to(x, y)
            self._save_position(x, y)
        if not self._closed():
            self._enter_rest_pose()

    # ---- 趴着 / 睡眠 ----
    def wake(self) -> None:
        """交互唤醒：重置空闲计时；飞行落地趴着、睡觉醒来、趴着站起。"""
        self._last_interaction = self._now()
        if self._flying:
            self._land_now()
            return
        if self.asleep:
            self._leave_sleep()
        if self._resting:
            self._stand_up()

    def _enter_rest_pose(self) -> None:
        self._resting = True
        self._call("_begin", "rest")
        self._set_frame(self._rest_frame())

    def _stand_up(self) -> None:
        was = self._resting
        self._resting = False
        if was or getattr(self._pet, "_anim", None) == "rest":
            self._call("_begin", "idle")
            self._set_frame(self._idle_key())

    def _sleep_check_tick(self) -> None:
        if self._closed():
            return
        self._maybe_sleep()
        self._schedule(SLEEP_CHECK_MS, self._sleep_check_tick)

    def _maybe_sleep(self) -> None:
        if (self.asleep or self._dragging or self._flying
                or getattr(self._pet, "_drag", None) is not None):
            return
        if self._now() - self._last_interaction < IDLE_SLEEP_S:
            return
        self._enter_sleep()

    def _enter_sleep(self) -> None:
        """进入打瞌睡：有 waiting 动作就循环播放，否则静止睡姿 + Z 粒子。"""
        self.asleep = True
        self._resting = False
        self._apply_sleep_pose()
        self._zzz_token += 1
        token = self._zzz_token
        self._call("_emit_fx", kind="zzz")
        self._schedule(self._zzz_delay(), lambda: self._zzz_tick(token))

    def _apply_sleep_pose(self) -> None:
        if self._call("_play_action", "waiting", loop=True, force=True):
            return
        self._call("_begin", "sleep")
        self._set_frame(self._rest_frame())

    def _zzz_tick(self, token: int) -> None:
        if token != self._zzz_token or not self.asleep or self._closed():
            return
        self._call("_emit_fx", kind="zzz")
        self._schedule(self._zzz_delay(), lambda: self._zzz_tick(token))

    def _leave_sleep(self) -> None:
        self.asleep = False
        self._zzz_token += 1
        if getattr(self._pet, "_active_action", None) == "waiting":
            self._call("_stop_action")
        elif getattr(self._pet, "_anim", None) == "sleep":
            self._call("_begin", "idle")
            self._set_frame(self._idle_key())

    # ---- 换皮 / 关闭 ----
    def on_skin_changed(self) -> None:
        """换皮 / 缩放后：飞行立即落地；睡或趴着在新皮肤上重铺姿势。"""
        self.cancel()
        if self._closed():
            return
        if self.asleep:
            self._apply_sleep_pose()
        elif self._resting:
            self._enter_rest_pose()

    def on_destroy(self) -> None:
        """桌宠关闭：停掉飞行 / Z 定时器并保存当前位置。"""
        self._flying = False
        self._flight_token += 1
        self._zzz_token += 1
        self._dragging = False
        self._body = None
        pos = self._pos()
        if pos is not None:
            self._save_position(pos[0], pos[1])


__all__ = [
    "SLEEP_CHECK_MS", "IDLE_SLEEP_S", "ZZZ_MIN_MS", "ZZZ_MAX_MS",
    "SAMPLE_KEEP_S", "DEFAULT_SCREEN", "initial_position", "rest_key",
    "PetMotion",
]