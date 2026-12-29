# -*- coding: utf-8 -*-
"""pet_motion 桌面物理控制器（甩抛 / 弹弓 / 趴着 / 打瞌睡 / 位置记忆）离线测试。"""

import re
import unittest
from types import SimpleNamespace
from unittest import mock

import pet.pet_motion as pet_motion
import pet.pet_physics as pet_physics
import pet.pet_zoom as pet_zoom

_GEOM = re.compile(r"^(?:(\d+)x(\d+))?\+(-?\d+)\+(-?\d+)$")
_WORKAREA = (0, 0, 1000, 800)


class _Clock:
    """可手动推进的假时钟（秒）。"""

    def __init__(self, t=100.0):
        self.t = float(t)

    def __call__(self):
        return self.t


class _FakePet:
    """鸭子类型桌宠：解析 geometry、记录动画调用，定时器进虚拟队列。"""

    def __init__(self, clock, *, cfg=None, x=100, y=300, w=100, h=100,
                 zoom=1.0, actions=None, frames=None,
                 screen=(1920, 1080), idle_key="idle_0"):
        self._clock = clock
        self.app = SimpleNamespace(cfg=cfg)
        self._x, self._y = x, y
        self.W, self.H = w, h
        self.zoom = zoom
        self._screen = screen
        self._closed = False
        self._drag = None
        self._anim = "idle"
        self._active_action = None
        self._jump_y = 0
        self._anim_token = 0
        self.skin = SimpleNamespace(actions=actions or {},
                                    frames=frames or {})
        self.queue = []            # [(due_s, fn)]
        self.geometry_calls = []
        self.frames_set = []
        self.begins = []
        self.actions_played = []
        self.effects = []          # _press_effect 的 on_done 回调
        self.fx = []
        self.stops = 0
        self.zoom_rects = []
        self.allow_actions = True
        self.fail_geometry = False
        self._idle_key_name = idle_key

    # ---- Tk 接口 ----
    def winfo_x(self):
        return self._x

    def winfo_y(self):
        return self._y

    def winfo_screenwidth(self):
        return self._screen[0]

    def winfo_screenheight(self):
        return self._screen[1]

    def geometry(self, spec):
        if self.fail_geometry:
            raise RuntimeError("bad window")
        self.geometry_calls.append(spec)
        m = _GEOM.match(spec)
        if m:
            if m.group(1):
                self.W, self.H = int(m.group(1)), int(m.group(2))
            self._x, self._y = int(m.group(3)), int(m.group(4))

    def _schedule(self, ms, fn):
        self.queue.append((self._clock.t + int(ms) / 1000.0, fn))

    # ---- 桌宠动画接口 ----
    def _begin(self, kind):
        self._anim = kind
        if kind != "action":
            self._active_action = None
        self._anim_token += 1
        self.begins.append(kind)
        return self._anim_token

    def _set_frame(self, key):
        self.frames_set.append(key)

    def _idle_key(self):
        return self._idle_key_name

    def _play_action(self, name, *, repeat=1, loop=False, force=False,
                     on_done=None, say_quote=False):
        if not self.allow_actions or name not in self.skin.actions:
            return False
        if self._drag is not None and name not in ("run_left", "run_right"):
            return False
        if not force and self._anim in ("press", "jump"):
            return False
        self._begin("action")
        self._active_action = name
        self.actions_played.append(name)
        return True

    def _stop_action(self):
        self.stops += 1
        if self._anim == "action":
            self._begin("idle")
            self._set_frame(self._idle_key())

    def _press_effect(self, on_done=None):
        self.effects.append(on_done)

    def _emit_fx(self, kind=None):
        self.fx.append(kind)

    def _update_zoom_rect(self, x=None, y=None):
        self.zoom_rects.append((x, y))

    def _apply_pos(self):
        pass

    # ---- 测试辅助 ----
    def finish_effects(self):
        """模拟落地压扁动画播完：调用最近一次 on_done。"""
        while self.effects:
            done = self.effects.pop(0)
            if done is not None:
                done()


def _advance(pet, clock, seconds):
    """把虚拟时钟向前推进 seconds 秒，期间按到期顺序执行定时器。"""
    end = clock.t + seconds
    while True:
        pet.queue.sort(key=lambda item: item[0])
        if not pet.queue or pet.queue[0][0] > end:
            break
        due, fn = pet.queue.pop(0)
        clock.t = max(clock.t, due)
        fn()
    clock.t = end


def _run_until(pet, clock, cond, max_s=30.0, step=0.016):
    """按帧推进虚拟时钟直到 cond() 为真；超时返回 False。"""
    deadline = clock.t + max_s
    while clock.t <= deadline:
        if cond():
            return True
        _advance(pet, clock, step)
    return bool(cond())


class _MotionCase(unittest.TestCase):
    """公共 fixture：固定工作区 (0, 0, 1000, 800)、假时钟、记录保存回调。"""

    def setUp(self):
        patcher = mock.patch.object(
            pet_zoom, "monitor_workarea", return_value=_WORKAREA)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = _Clock()
        self.saves = []
        self.saved_cfg = None

    def make(self, *, x=100, y=300, w=100, h=100, zoom=1.0, actions=None,
             frames=None, rand=0.0, save=True, cfg=None):
        if frames is None:
            frames = {"jump_land": object(), "idle_0": object()}
        if cfg is None:
            cfg = {"pet_x": None, "pet_y": None}

        def save_cb():
            self.saves.append(dict(self.pet.app.cfg))

        pet = _FakePet(self.clock, cfg=cfg, x=x, y=y, w=w, h=h, zoom=zoom,
                       actions=actions, frames=frames)
        self.pet = pet
        motion = pet_motion.PetMotion(
            pet, save=save_cb if save else None, clock=self.clock,
            rand=lambda: rand)
        self.motion = motion
        return pet, motion

    def drag_release(self, points, step_s=0.05):
        """按住并在各点拖拽后松手；points 为 [(x, y), ...]，返回 end_drag 结果。"""
        pet, motion = self.pet, self.motion
        motion.begin_drag()
        for px, py in points:
            self.clock.t += step_s
            pet._x, pet._y = px, py
            motion.sample(px, py)
        return motion.end_drag()


class InitialPositionTests(_MotionCase):
    def test_default_places_left_of_main_window(self):
        pos = pet_motion.initial_position(
            {}, 400, 200, 120, 100, 100, (1920, 1080))
        self.assertEqual(pos, (290, 220))

    def test_flips_right_when_no_room_on_left(self):
        pos = pet_motion.initial_position(
            {}, 50, 200, 120, 100, 100, (1920, 1080))
        self.assertEqual(pos, (180, 220))

    def test_uses_saved_position_when_present(self):
        cfg = {"pet_x": 500, "pet_y": 300}
        self.assertEqual(
            pet_motion.initial_position(cfg, 400, 200, 120, 100, 100,
                                        (1920, 1080)),
            (500, 300))

    def test_saved_position_clamped_into_workarea(self):
        cfg = {"pet_x": 5000, "pet_y": 5000}
        self.assertEqual(
            pet_motion.initial_position(cfg, 400, 200, 120, 100, 100,
                                        (1920, 1080)),
            (900, 700))

    def test_saved_position_on_left_secondary_monitor(self):
        cfg = {"pet_x": -1900, "pet_y": 100}
        with mock.patch.object(pet_zoom, "monitor_workarea",
                               return_value=(-1920, 0, 0, 1080)):
            pos = pet_motion.initial_position(
                cfg, 400, 200, 120, 100, 100, (1920, 1080))
        self.assertEqual(pos, (-1900, 100))

    def test_invalid_saved_position_falls_back_to_default(self):
        for cfg in ({"pet_x": "bad", "pet_y": "bad"},
                    {"pet_x": None, "pet_y": None},
                    {"pet_x": True, "pet_y": 5}, {}):
            with self.subTest(cfg=cfg):
                self.assertEqual(
                    pet_motion.initial_position(cfg, 400, 200, 120, 100, 100,
                                                (1920, 1080)),
                    (290, 220))

    def test_fallback_without_workarea_uses_screen(self):
        with mock.patch.object(pet_zoom, "monitor_workarea",
                               return_value=None):
            self.assertEqual(
                pet_motion.initial_position({}, 400, 200, 120, 100, 100,
                                            (1920, 1080)),
                (290, 220))
            self.assertEqual(
                pet_motion.initial_position({}, 400, 1000, 120, 100, 100,
                                            (1920, 1080)),
                (290, 940))
            self.assertEqual(
                pet_motion.initial_position(
                    {"pet_x": 5000, "pet_y": 5000}, 400, 200, 120, 100, 100,
                    (1920, 1080)),
                (1820, 980))

    def test_rest_key_priority(self):
        skin = SimpleNamespace(
            actions={"waiting": ("wait_0", "wait_1")},
            frames={"wait_1": 1, "jump_land": 2})
        self.assertEqual(pet_motion.rest_key(skin), "wait_1")
        skin = SimpleNamespace(actions={"waiting": ("missing",)},
                               frames={"jump_land": 2})
        self.assertEqual(pet_motion.rest_key(skin), "jump_land")
        skin = SimpleNamespace(actions={}, frames={"idle_0": 1})
        self.assertIsNone(pet_motion.rest_key(skin))
        self.assertIsNone(pet_motion.rest_key(None))


class DragTests(_MotionCase):
    def test_fast_release_throws_and_lands_resting(self):
        pet, motion = self.make(x=100, y=300)
        result = self.drag_release([(130, 300), (160, 300)])
        self.assertEqual(result, "throw")
        self.assertEqual(pet._anim, "fly")
        self.assertTrue(motion._flying)
        self.assertEqual(pet.begins[-1], "fly")
        # 推进到落地（_press_effect 被调用），再模拟压扁动画完成
        self.assertTrue(_run_until(pet, self.clock, lambda: pet.effects))
        pet.finish_effects()
        self.assertEqual(pet._anim, "rest")
        self.assertEqual(pet.frames_set[-1], "jump_land")
        self.assertEqual(pet._y, 700)
        self.assertGreaterEqual(pet._x, 0)
        self.assertLessEqual(pet._x, 900)
        cfg = pet.app.cfg
        self.assertEqual((cfg["pet_x"], cfg["pet_y"]), (pet._x, pet._y))
        self.assertTrue(self.saves)
        self.assertEqual(self.saves[-1]["pet_x"], pet._x)

    def test_slow_release_drops_in_place(self):
        pet, motion = self.make(x=100, y=300)
        result = self.drag_release([(105, 300)])
        self.assertEqual(result, "drop")
        self.assertEqual(pet._anim, "idle")
        self.assertFalse(motion._flying)
        self.assertEqual((pet._x, pet._y), (105, 300))  # 轻放停在松手处
        self.assertEqual(pet.app.cfg["pet_x"], 105)
        self.assertEqual(pet.app.cfg["pet_y"], 300)
        self.assertEqual(len(self.saves), 1)

    def test_release_near_floor_rests_on_waiting_frame(self):
        frames = {"wait_0": object(), "wait_1": object(), "idle_0": object()}
        pet, motion = self.make(x=200, y=680, frames=frames,
                                actions={"waiting": ("wait_0", "wait_1")})
        result = self.drag_release([(200, 680)])
        self.assertEqual(result, "rest")
        self.assertEqual(pet._y, 700)
        self.assertEqual(pet._anim, "rest")
        self.assertEqual(pet.frames_set[-1], "wait_0")
        self.assertTrue(motion._resting)
        self.assertEqual(pet.app.cfg["pet_y"], 700)

    def test_release_near_floor_without_waiting_uses_jump_land(self):
        pet, motion = self.make(x=950, y=690)
        result = self.drag_release([(950, 690)])
        self.assertEqual(result, "rest")
        self.assertEqual(pet._x, 900)   # x 同时 clamp 回工作区
        self.assertEqual(pet.frames_set[-1], "jump_land")

    def test_release_near_floor_without_special_frames_uses_idle(self):
        pet, motion = self.make(x=100, y=680, frames={"idle_0": object()})
        result = self.drag_release([(100, 680)])
        self.assertEqual(result, "rest")
        self.assertEqual(pet.frames_set[-1], "idle_0")

    def test_drop_outside_workarea_clamps_back(self):
        pet, motion = self.make(x=100, y=300)
        result = self.drag_release([(1200, -40)], step_s=0.2)
        self.assertEqual(result, "drop")
        self.assertEqual((pet._x, pet._y), (900, 0))

    def test_sample_ignored_when_not_dragging(self):
        pet, motion = self.make()
        motion.sample(500, 500)
        self.assertEqual(motion._samples, [])

    def test_samples_pruned_to_keep_window(self):
        pet, motion = self.make()
        motion.begin_drag()
        for i in range(30):
            self.clock.t += 0.05
            motion.sample(100 + i, 300)
        self.assertLessEqual(len(motion._samples), 8)
        self.assertGreaterEqual(motion._samples[0][0],
                                self.clock.t - pet_motion.SAMPLE_KEEP_S - 0.05)


class FlightTests(_MotionCase):
    def _throw(self, **kw):
        pet, motion = self.make(**kw)
        self.drag_release([(130, 300), (160, 300)])
        self.assertEqual(motion._flying, True)
        return pet, motion

    def test_flight_moves_each_tick_and_lands_resting(self):
        pet, motion = self._throw()
        start_y = pet._y
        _advance(pet, self.clock, 0.016)
        self.assertNotEqual(pet._y, start_y)
        self.assertTrue(_run_until(pet, self.clock, lambda: pet.effects))
        pet.finish_effects()
        self.assertEqual(pet._y, 700)
        self.assertEqual(pet._anim, "rest")
        self.assertFalse(motion._flying)

    def test_flight_stops_when_grabbed(self):
        pet, motion = self._throw()
        _advance(pet, self.clock, 0.032)
        motion.begin_drag()          # 飞行中被按住：wake -> 立即贴地趴着
        self.assertFalse(motion._flying)
        self.assertTrue(motion._resting)
        self.assertEqual(pet._y, 700)
        self.assertEqual(pet._anim, "rest")
        self.assertEqual(self.saves[-1]["pet_y"], 700)
        before = (pet._x, pet._y)
        _advance(pet, self.clock, 1.0)
        self.assertEqual((pet._x, pet._y), before)

    def test_flight_stops_when_closed(self):
        pet, motion = self._throw()
        _advance(pet, self.clock, 0.032)
        pet._closed = True
        before = (pet._x, pet._y)
        _advance(pet, self.clock, 1.0)
        self.assertEqual((pet._x, pet._y), before)
        self.assertFalse(pet.effects)

    def test_cancel_lands_immediately(self):
        pet, motion = self._throw()
        _advance(pet, self.clock, 0.032)
        motion.cancel()
        self.assertFalse(motion._flying)
        self.assertEqual(pet._y, 700)
        self.assertEqual(pet._anim, "rest")
        self.assertEqual(self.saves[-1]["pet_y"], 700)

    def test_flight_timeout_snaps_to_floor(self):
        pet, motion = self.make(x=100, y=300)
        motion.begin_drag()
        self.clock.t += 0.05
        pet._x, pet._y = 160, 300
        motion.sample(160, 300)
        with mock.patch.object(pet_physics, "MAX_FLIGHT_S", 0.05):
            self.assertEqual(motion.end_drag(), "throw")
            self.assertTrue(_run_until(pet, self.clock,
                                       lambda: pet.effects, max_s=1.0))
        pet.finish_effects()
        self.assertEqual(pet._y, 700)
        self.assertEqual(pet._anim, "rest")
        self.assertFalse(motion._flying)

    def test_geometry_failure_does_not_crash(self):
        pet, motion = self.make()
        pet.fail_geometry = True
        self.drag_release([(130, 300), (160, 300)])
        self.assertTrue(_run_until(pet, self.clock, lambda: pet.effects))
        pet.finish_effects()
        self.assertEqual(pet._anim, "rest")

    def test_press_effect_missing_falls_back_to_after_land(self):
        pet, motion = self.make()
        pet._press_effect = None
        self.drag_release([(130, 300), (160, 300)])
        self.assertTrue(_run_until(
            pet, self.clock, lambda: not motion._flying, max_s=10.0))
        self.assertEqual(pet._anim, "rest")

    def test_slingshot_launches_up_toward_center(self):
        pet, motion = self.make(x=100, y=300)
        self.assertTrue(motion.slingshot())
        self.assertTrue(motion._flying)
        self.assertEqual(pet._anim, "fly")
        self.assertLess(motion._body[3], 0.0)   # 竖直向上
        self.assertGreater(motion._body[2], 0.0)  # 位于左侧 → 朝中心向右
        self.assertTrue(_run_until(pet, self.clock, lambda: pet.effects))
        pet.finish_effects()
        self.assertEqual(pet._y, 700)
        self.assertEqual(pet._anim, "rest")

    def test_slingshot_from_right_side_launches_left(self):
        pet, motion = self.make(x=800, y=300)
        self.assertTrue(motion.slingshot())
        self.assertLess(motion._body[2], 0.0)
        self.assertLess(motion._body[3], 0.0)

    def test_slingshot_from_center_uses_rand(self):
        pet, motion = self.make(x=450, y=300, rand=0.9)
        self.assertTrue(motion.slingshot())
        self.assertLess(motion._body[2], 0.0)

    def test_slingshot_rejects_closed_or_unknown_position(self):
        pet, motion = self.make()
        pet._closed = True
        self.assertFalse(motion.slingshot())
        pet._closed = False
        pet.winfo_x = lambda: (_ for _ in ()).throw(RuntimeError("gone"))
        self.assertFalse(motion.slingshot())
        self.assertFalse(motion._flying)


class RestAndSleepTests(_MotionCase):
    def _rest(self, **kw):
        pet, motion = self.make(x=200, y=680, **kw)
        self.assertEqual(self.drag_release([(200, 680)]), "rest")
        self.assertTrue(motion._resting)
        return pet, motion

    def _sleep(self, actions=None, **kw):
        frames = {"wait_0": object(), "jump_land": object(),
                  "idle_0": object()}
        pet, motion = self.make(actions=actions, frames=frames, **kw)
        self.assertFalse(motion.asleep)
        self.clock.t += 0.0
        self.assertTrue(_run_until(
            pet, self.clock, lambda: motion.asleep, max_s=200.0))
        return pet, motion

    def test_wake_stands_up_from_rest(self):
        pet, motion = self._rest()
        self.assertEqual(pet._anim, "rest")
        motion.wake()
        self.assertFalse(motion._resting)
        self.assertEqual(pet._anim, "idle")
        self.assertEqual(pet.frames_set[-1], "idle_0")

    def test_begin_drag_wakes_from_rest(self):
        pet, motion = self._rest()
        motion.begin_drag()
        self.assertFalse(motion._resting)
        self.assertEqual(pet._anim, "idle")
        self.assertTrue(motion._dragging)
        motion.abort_drag()
        self.assertFalse(motion._dragging)
        self.assertEqual(motion._samples, [])

    def test_idle_sleeps_playing_waiting_loop_and_zzz(self):
        pet, motion = self._sleep(actions={"waiting": ("wait_0",)})
        self.assertEqual(pet._anim, "action")
        self.assertEqual(pet._active_action, "waiting")
        self.assertIn("waiting", pet.actions_played)
        self.assertEqual(pet.fx.count("zzz"), 1)   # 进入时立刻冒一次
        _advance(pet, self.clock, 3.6)             # rand=0 -> 最小间隔 3.5s
        self.assertEqual(pet.fx.count("zzz"), 2)

    def test_idle_sleeps_without_waiting_uses_sleep_pose(self):
        pet, motion = self._sleep(actions={})
        self.assertEqual(pet._anim, "sleep")
        self.assertEqual(pet.frames_set[-1], "jump_land")
        self.assertEqual(pet.fx.count("zzz"), 1)

    def test_wake_leaves_sleep_and_stops_zzz(self):
        pet, motion = self._sleep(actions={"waiting": ("wait_0",)})
        motion.wake()
        self.assertFalse(motion.asleep)
        self.assertEqual(pet._anim, "idle")
        self.assertEqual(pet.stops, 1)
        count = pet.fx.count("zzz")
        _advance(pet, self.clock, 10.0)
        self.assertEqual(pet.fx.count("zzz"), count)
        self.assertFalse(motion.asleep)

    def test_wake_leaves_static_sleep_pose(self):
        pet, motion = self._sleep(actions={})
        motion.wake()
        self.assertFalse(motion.asleep)
        self.assertEqual(pet._anim, "idle")
        self.assertEqual(pet.frames_set[-1], "idle_0")

    def test_no_sleep_while_dragging(self):
        pet, motion = self.make(x=100, y=300)
        motion.begin_drag()
        _advance(pet, self.clock, pet_motion.IDLE_SLEEP_S + 40.0)
        self.assertFalse(motion.asleep)
        motion.abort_drag()

    def test_no_sleep_while_flying(self):
        pet, motion = self.make(x=100, y=300)
        self.drag_release([(130, 300), (160, 300)])
        self.assertTrue(motion._flying)
        motion._last_interaction -= pet_motion.IDLE_SLEEP_S + 10
        motion._maybe_sleep()
        self.assertFalse(motion.asleep)

    def test_wake_resets_idle_timer(self):
        pet, motion = self.make()
        _advance(pet, self.clock, 150.0)
        motion.wake()
        _advance(pet, self.clock, 100.0)
        self.assertFalse(motion.asleep)   # 距最后一次交互仅 100s
        self.assertTrue(_run_until(
            pet, self.clock, lambda: motion.asleep, max_s=120.0))

    def test_flight_interrupted_by_wake_lands_resting(self):
        pet, motion = self.make(x=100, y=300)
        self.drag_release([(130, 300), (160, 300)])
        _advance(pet, self.clock, 0.05)
        motion.wake()
        self.assertFalse(motion._flying)
        self.assertEqual(pet._y, 700)
        self.assertEqual(pet._anim, "rest")


class SkinAndDestroyTests(_MotionCase):
    def test_on_skin_changed_restores_rest_pose_on_new_skin(self):
        pet, motion = self.make(x=200, y=680, actions={},
                                frames={"jump_land": object(),
                                        "idle_0": object()})
        self.assertEqual(self.drag_release([(200, 680)]), "rest")
        self.assertEqual(pet.frames_set[-1], "jump_land")
        pet.skin = SimpleNamespace(
            actions={"waiting": ("w_new",)},
            frames={"w_new": object(), "idle_0": object()})
        motion.on_skin_changed()
        self.assertEqual(pet._anim, "rest")
        self.assertEqual(pet.frames_set[-1], "w_new")
        self.assertTrue(motion._resting)

    def test_on_skin_changed_restores_sleep_on_new_skin(self):
        pet, motion = self.make(
            actions={}, frames={"wait_0": object(), "idle_0": object()})
        self.assertTrue(_run_until(
            pet, self.clock, lambda: motion.asleep, max_s=200.0))
        self.assertEqual(pet._anim, "sleep")
        pet.skin = SimpleNamespace(
            actions={"waiting": ("w_new",)},
            frames={"w_new": object(), "idle_0": object()})
        motion.on_skin_changed()
        self.assertEqual(pet._anim, "action")
        self.assertEqual(pet._active_action, "waiting")
        self.assertEqual(pet.actions_played[-1], "waiting")

    def test_on_skin_changed_lands_flight(self):
        pet, motion = self.make(x=100, y=300)
        self.drag_release([(130, 300), (160, 300)])
        _advance(pet, self.clock, 0.032)
        motion.on_skin_changed()
        self.assertFalse(motion._flying)
        self.assertEqual(pet._y, 700)
        self.assertEqual(pet._anim, "rest")

    def test_on_destroy_saves_position_once(self):
        pet, motion = self.make(x=321, y=123)
        motion.on_destroy()
        self.assertEqual((pet.app.cfg["pet_x"], pet.app.cfg["pet_y"]),
                         (321, 123))
        self.assertEqual(len(self.saves), 1)
        motion.on_destroy()
        self.assertEqual(len(self.saves), 1)   # 位置未变不重复保存
        pet._x, pet._y = 50, 60
        motion.on_destroy()
        self.assertEqual(len(self.saves), 2)
        self.assertEqual((pet.app.cfg["pet_x"], pet.app.cfg["pet_y"]),
                         (50, 60))

    def test_save_failures_are_swallowed(self):
        pet, motion = self.make(x=100, y=300, save=False)
        pet.app.cfg = None
        self.assertEqual(self.drag_release([(105, 300)]), "drop")
        pet.app.cfg = {}
        soft = pet_motion.PetMotion(
            pet, save=lambda: (_ for _ in ()).throw(OSError("disk")),
            clock=self.clock)
        soft._save_position(11, 22)
        self.assertEqual((pet.app.cfg["pet_x"], pet.app.cfg["pet_y"]),
                         (11, 22))


if __name__ == "__main__":
    unittest.main()