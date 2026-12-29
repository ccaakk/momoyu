# -*- coding: utf-8 -*-
"""pet_physics 纯逻辑（速度采样 / 甩抛 / 弹弓 / 飞行积分 / 位置读写）离线测试。"""

import math
import unittest

import pet.pet_physics as pet_physics


def _sample_throw(vx, vy, seconds=0.1, start=1.0, x=0.0, y=0.0):
    """把一次匀速位移拆成首尾两个采样点，返回 samples 与松手时刻。"""
    return [(start, x, y),
            (start + seconds, x + vx * seconds, y + vy * seconds)], \
        start + seconds


def _run_flight(x, y, vx, vy, w, h, bounds, max_steps=2000, dt=0.016,
                scale=1.0):
    """按固定帧长跑完整个飞行，返回 (最后一帧, 是否 settled, 帧数, 全程轨迹)。"""
    trail = []
    step = None
    for i in range(max_steps):
        step = pet_physics.step_flight(x, y, vx, vy, w, h, dt, bounds, scale)
        x, y, vx, vy = step.x, step.y, step.vx, step.vy
        trail.append(step)
        if step.settled:
            return step, True, i + 1, trail
    return step, False, max_steps, trail


class VelocitySamplingTests(unittest.TestCase):
    def test_empty_or_single_sample_returns_zero(self):
        self.assertEqual(pet_physics.sample_velocity([], 1.0), (0.0, 0.0))
        self.assertEqual(
            pet_physics.sample_velocity([(0.99, 10, 20)], 1.0), (0.0, 0.0))
        self.assertEqual(pet_physics.sample_velocity(None, 1.0), (0.0, 0.0))

    def test_samples_outside_window_are_ignored(self):
        old = [(0.0, 0, 0), (0.5, 100, 0)]
        self.assertEqual(pet_physics.sample_velocity(old, 1.0), (0.0, 0.0))

    def test_velocity_uses_first_and_last_inside_window(self):
        samples = [(0.90, 0, 0), (0.92, 10, 0), (0.94, 30, 0)]
        vx, vy = pet_physics.sample_velocity(samples, 0.95)
        self.assertAlmostEqual(vx, 30 / 0.04)
        self.assertAlmostEqual(vy, 0.0)

    def test_same_timestamp_or_invalid_values_return_zero(self):
        self.assertEqual(
            pet_physics.sample_velocity([(1.0, 0, 0), (1.0, 5, 5)], 1.0),
            (0.0, 0.0))
        nan = float("nan")
        samples = [(nan, 0, 0), (0.95, 0, 0), (0.96, 50, 0)]
        vx, vy = pet_physics.sample_velocity(samples, 1.0)
        self.assertAlmostEqual(vx, 50 / 0.01)
        # 坏条目被跳过；非数值坐标按 0 处理
        vx, vy = pet_physics.sample_velocity(
            [("bad", 1, 1), (0.95, 0, 0), (1.0, "x", None)], 1.0)
        self.assertEqual((vx, vy), (0.0, 0.0))

    def test_invalid_now_and_window_use_defaults(self):
        samples = [(0.0, 0, 0), (0.1, 10, 0)]
        self.assertEqual(
            pet_physics.sample_velocity(samples, "bad"), (0.0, 0.0))
        vx, _vy = pet_physics.sample_velocity(samples, 0.1, window="bad")
        self.assertAlmostEqual(vx, 100.0)
        vx, _vy = pet_physics.sample_velocity(samples, 0.1, window=-1)
        self.assertEqual(vx, 0.0)  # 负窗口归一成 0 → 只剩同一时刻


class ThrowVelocityTests(unittest.TestCase):
    def test_slow_throw_returns_zero(self):
        samples, now = _sample_throw(50.0, 0.0)
        self.assertEqual(pet_physics.throw_velocity(samples, now), (0.0, 0.0))

    def test_fast_throw_keeps_velocity(self):
        samples, now = _sample_throw(800.0, -300.0)
        vx, vy = pet_physics.throw_velocity(samples, now)
        self.assertAlmostEqual(vx, 800.0)
        self.assertAlmostEqual(vy, -300.0)

    def test_speed_is_capped_by_max(self):
        samples, now = _sample_throw(10000.0, 0.0)
        vx, vy = pet_physics.throw_velocity(samples, now)
        self.assertAlmostEqual(math.hypot(vx, vy),
                               pet_physics.THROW_MAX_SPEED)
        self.assertGreater(vx, 0)

    def test_scale_scales_threshold_and_cap(self):
        samples, now = _sample_throw(200.0, 0.0)
        self.assertEqual(pet_physics.throw_velocity(samples, now, 2.0),
                         (0.0, 0.0))  # 200 < 140*2
        samples, now = _sample_throw(300.0, 0.0)
        vx, _vy = pet_physics.throw_velocity(samples, now, 2.0)
        self.assertAlmostEqual(vx, 300.0)
        samples, now = _sample_throw(9000.0, 0.0)
        vx, _vy = pet_physics.throw_velocity(samples, now, 2.0)
        self.assertAlmostEqual(vx, pet_physics.THROW_MAX_SPEED * 2.0)

    def test_invalid_scale_defaults_to_one(self):
        samples, now = _sample_throw(800.0, 0.0)
        vx, _vy = pet_physics.throw_velocity(samples, now, "bad")
        self.assertAlmostEqual(vx, 800.0)


class SlingshotTests(unittest.TestCase):
    BOUNDS = (0, 0, 1000, 800)

    def test_left_of_center_launches_right(self):
        vx, vy = pet_physics.slingshot_velocity(100, 100, self.BOUNDS)
        self.assertEqual(vx, pet_physics.SLINGSHOT_VX)
        self.assertEqual(vy, -pet_physics.SLINGSHOT_VY)

    def test_right_of_center_launches_left(self):
        vx, vy = pet_physics.slingshot_velocity(800, 100, self.BOUNDS)
        self.assertEqual(vx, -pet_physics.SLINGSHOT_VX)
        self.assertEqual(vy, -pet_physics.SLINGSHOT_VY)

    def test_near_center_uses_rand_for_direction(self):
        vx, _vy = pet_physics.slingshot_velocity(
            450, 100, self.BOUNDS, rand=lambda: 0.2)
        self.assertGreater(vx, 0)
        vx, _vy = pet_physics.slingshot_velocity(
            450, 100, self.BOUNDS, rand=lambda: 0.8)
        self.assertLess(vx, 0)

    def test_scale_scales_speed(self):
        vx, vy = pet_physics.slingshot_velocity(
            100, 100, self.BOUNDS, scale=2.0)
        self.assertEqual(vx, pet_physics.SLINGSHOT_VX * 2.0)
        self.assertEqual(vy, -pet_physics.SLINGSHOT_VY * 2.0)

    def test_invalid_bounds_defaults_to_right(self):
        vx, vy = pet_physics.slingshot_velocity(100, 100, None)
        self.assertEqual(vx, pet_physics.SLINGSHOT_VX)
        self.assertEqual(vy, -pet_physics.SLINGSHOT_VY)
        vx, _vy = pet_physics.slingshot_velocity(100, 100, (10, 0, 5, 5))
        self.assertGreater(vx, 0)


class FlightStepTests(unittest.TestCase):
    BOUNDS = (0, 0, 1000, 800)

    def test_free_fall_hits_floor_and_bounces(self):
        step = None
        y, vy = 0.0, 0.0
        for _ in range(200):
            step = pet_physics.step_flight(
                100, y, 0, vy, 100, 100, 0.016, self.BOUNDS)
            y, vy = step.y, step.vy
            if step.landed:
                break
        self.assertTrue(step.landed)
        self.assertEqual(step.y, 800 - 100)
        self.assertLess(step.vy, 0.0)  # 向下撞地速度够大 → 反弹

    def test_bounce_loses_energy_and_settles(self):
        step, settled, frames, trail = _run_flight(
            100, 0, 0, 0, 100, 100, self.BOUNDS)
        self.assertTrue(settled)
        self.assertLess(frames, 600)
        self.assertEqual((step.x, step.y), (100, 700))
        self.assertEqual((step.vx, step.vy), (0.0, 0.0))
        landings = [s for s in trail if s.landed]
        self.assertGreater(len(landings), 1)
        self.assertLess(landings[0].vy, 0.0)    # 撞地后反弹（速度反向）
        self.assertEqual(landings[-1].vy, 0.0)  # 能量耗尽后贴地

    def test_wall_bounce_reverses_vx(self):
        step = pet_physics.step_flight(
            880, 0, 500, 0, 100, 100, 0.05, self.BOUNDS)
        self.assertEqual(step.x, 900)
        self.assertLess(step.vx, 0.0)
        self.assertAlmostEqual(step.vx, -500 * pet_physics.WALL_RESTITUTION)

    def test_left_wall_bounce(self):
        step = pet_physics.step_flight(
            5, 0, -200, 0, 100, 100, 0.05, self.BOUNDS)
        self.assertEqual(step.x, 0)
        self.assertGreater(step.vx, 0.0)

    def test_top_wall_bounce(self):
        step = pet_physics.step_flight(
            100, 5, 0, -500, 100, 100, 0.05, self.BOUNDS)
        self.assertEqual(step.y, 0)
        self.assertGreater(step.vy, 0.0)

    def test_large_dt_is_clamped(self):
        step = pet_physics.step_flight(
            100, 600, 0, 0, 100, 100, 10.0, self.BOUNDS)
        self.assertFalse(step.landed)
        self.assertLess(step.y, 700)  # 未被卡顿 dt 一步穿地

    def test_ground_slide_slows_and_settles(self):
        step, settled, frames, _trail = _run_flight(
            100, 700, 300, 0, 100, 100, self.BOUNDS)
        self.assertTrue(settled)
        self.assertLess(frames, 300)
        self.assertEqual(step.y, 700)
        self.assertEqual(step.vx, 0.0)

    def test_hard_throw_stays_inside_bounds_every_frame(self):
        step, settled, _frames, trail = _run_flight(
            50, 50, 9000, -9000, 100, 100, self.BOUNDS)
        self.assertTrue(settled)
        for s in trail:
            self.assertGreaterEqual(s.x, 0)
            self.assertLessEqual(s.x, 900)
            self.assertGreaterEqual(s.y, 0)
            self.assertLessEqual(s.y, 700)

    def test_window_taller_than_bounds_pins_top(self):
        step = pet_physics.step_flight(
            0, 0, 0, 0, 100, 900, 0.016, self.BOUNDS)
        self.assertEqual(step.y, 0)
        self.assertTrue(step.settled)

    def test_invalid_bounds_and_dt_do_not_crash(self):
        step = pet_physics.step_flight(10, 20, 100, 0, 50, 50, 0.05, None)
        self.assertGreater(step.y, 20)   # 无工作区也照常受重力下落
        step = pet_physics.step_flight(10, 20, 100, 0, 50, 50, "bad",
                                       self.BOUNDS)
        self.assertEqual((step.x, step.y), (10, 20))
        self.assertFalse(step.settled)
        step = pet_physics.step_flight("bad", None, None, None, None, None,
                                       0.016, self.BOUNDS)
        self.assertIsInstance(step.x, int)

    def test_invalid_scale_defaults_to_one(self):
        step = pet_physics.step_flight(
            100, 700, 300, 0, 100, 100, 0.016, self.BOUNDS, scale="bad")
        self.assertLess(step.vx, 300.0)


class FloorTests(unittest.TestCase):
    BOUNDS = (0, 0, 1000, 800)

    def test_resting_on_floor(self):
        self.assertTrue(pet_physics.resting_on_floor(
            680, 100, self.BOUNDS))
        self.assertFalse(pet_physics.resting_on_floor(
            600, 100, self.BOUNDS))
        self.assertFalse(pet_physics.resting_on_floor(
            680, 100, None))
        self.assertTrue(pet_physics.resting_on_floor(
            682, 100, self.BOUNDS, scale=0.5))

    def test_snap_to_floor_clamps(self):
        self.assertEqual(
            pet_physics.snap_to_floor(100, 300, 100, 100, self.BOUNDS),
            (100, 700))
        self.assertEqual(
            pet_physics.snap_to_floor(-500, 0, 100, 100, self.BOUNDS),
            (0, 700))
        self.assertEqual(
            pet_physics.snap_to_floor(950, 0, 100, 100, self.BOUNDS),
            (900, 700))
        self.assertEqual(
            pet_physics.snap_to_floor(110.6, 20.4, 100, 100, None),
            (110, 20))

    def test_physics_scale(self):
        self.assertEqual(pet_physics.physics_scale(2.0), 2.0)
        self.assertEqual(pet_physics.physics_scale(0.1), 0.5)
        self.assertEqual(pet_physics.physics_scale(99), 4.0)
        self.assertEqual(pet_physics.physics_scale("bad"), 1.0)


class PositionConfigTests(unittest.TestCase):
    def test_write_read_round_trip(self):
        cfg = {}
        self.assertTrue(pet_physics.write_saved_position(cfg, 120, 340))
        self.assertEqual(cfg["pet_x"], 120)
        self.assertEqual(cfg["pet_y"], 340)
        self.assertEqual(pet_physics.read_saved_position(cfg), (120, 340))

    def test_negative_and_limit_coordinates_are_valid(self):
        cfg = {}
        self.assertTrue(pet_physics.write_saved_position(cfg, -1920, 50))
        self.assertEqual(pet_physics.read_saved_position(cfg), (-1920, 50))
        self.assertTrue(pet_physics.write_saved_position(
            cfg, pet_physics.SAVED_POS_LIMIT, -pet_physics.SAVED_POS_LIMIT))
        self.assertEqual(
            pet_physics.read_saved_position(cfg),
            (pet_physics.SAVED_POS_LIMIT, -pet_physics.SAVED_POS_LIMIT))

    def test_write_rejects_invalid(self):
        for bad_cfg in (None, [], "x", 3):
            self.assertFalse(pet_physics.write_saved_position(bad_cfg, 1, 2))
        nan = float("nan")
        for x, y in ((True, 1), (1, False), ("bad", 1), (nan, 1),
                     (math.inf, 1), (pet_physics.SAVED_POS_LIMIT + 1, 0),
                     (0, -pet_physics.SAVED_POS_LIMIT - 1)):
            cfg = {}
            self.assertFalse(pet_physics.write_saved_position(cfg, x, y))
            self.assertNotIn("pet_x", cfg)

    def test_float_and_numeric_string_coords_are_rounded(self):
        cfg = {"pet_x": 12.6, "pet_y": "34"}
        self.assertEqual(pet_physics.read_saved_position(cfg), (13, 34))

    def test_read_invalid_values_return_none(self):
        for cfg in (None, [], "x", {}, {"pet_x": 1}, {"pet_y": 1},
                    {"pet_x": None, "pet_y": None},
                    {"pet_x": True, "pet_y": 1}, {"pet_x": 1, "pet_y": False},
                    {"pet_x": "bad", "pet_y": 1},
                    {"pet_x": 1, "pet_y": "bad"},
                    {"pet_x": float("nan"), "pet_y": 1},
                    {"pet_x": 1, "pet_y": math.inf},
                    {"pet_x": pet_physics.SAVED_POS_LIMIT + 1, "pet_y": 1}):
            with self.subTest(cfg=cfg):
                self.assertIsNone(pet_physics.read_saved_position(cfg))

    def test_restore_position_passthrough_and_clamp(self):
        bounds = (0, 0, 1000, 800)
        self.assertIsNone(pet_physics.restore_position(None, 100, 100, bounds))
        self.assertEqual(
            pet_physics.restore_position((100, 100), 100, 100, bounds),
            (100, 100))
        self.assertEqual(
            pet_physics.restore_position((5000, 5000), 100, 100, bounds),
            (900, 700))
        self.assertEqual(
            pet_physics.restore_position((-50, -50), 100, 100, bounds),
            (0, 0))
        self.assertEqual(
            pet_physics.restore_position((-1900, 100), 100, 100,
                                         (-1920, 0, 0, 1080)),
            (-1900, 100))

    def test_restore_position_big_window_and_bad_input(self):
        bounds = (0, 0, 1000, 800)
        self.assertEqual(
            pet_physics.restore_position((0, 0), 2000, 1000, bounds),
            (0, 0))
        self.assertEqual(
            pet_physics.restore_position((12, 34), 100, 100, None),
            (12, 34))
        self.assertIsNone(
            pet_physics.restore_position(("a", 1), 100, 100, bounds))
        self.assertIsNone(
            pet_physics.restore_position((1,), 100, 100, bounds))


if __name__ == "__main__":
    unittest.main()