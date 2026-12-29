# -*- coding: utf-8 -*-
"""pet_zoom 纯逻辑（百分比 / 滚轮 / 锚点几何 / 钩子）离线测试。"""

import json
import math
import os
import tempfile
import unittest
from unittest import mock

import pet.pet_zoom as pet_zoom


class PercentTests(unittest.TestCase):
    def test_default_and_invalid_values_return_100(self):
        for value in (None, "", "bad", True, False, math.nan, math.inf):
            with self.subTest(value=value):
                self.assertEqual(pet_zoom.normalize_percent(value), 100)

    def test_clamp_and_snap_to_step(self):
        cases = {10: 50, 44: 50, 50: 50, 95: 100, 100: 100, 133: 130,
                 185: 190, 195: 200, 200: 200, 250: 250, 400: 400,
                 999: 400, "150": 150}
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(pet_zoom.normalize_percent(raw), expected)

    def test_step_percent_clamps_at_bounds(self):
        self.assertEqual(pet_zoom.step_percent(100, 1), 110)
        self.assertEqual(pet_zoom.step_percent(400, 1), 400)
        self.assertEqual(pet_zoom.step_percent(200, 1), 210)
        self.assertEqual(pet_zoom.step_percent(50, -1), 50)
        self.assertEqual(pet_zoom.step_percent(120, -3), 90)
        self.assertEqual(pet_zoom.step_percent(100, 0), 100)

    def test_zoom_conversions_round_trip(self):
        for pct in (50, 70, 100, 150, 200, 400):
            with self.subTest(pct=pct):
                self.assertAlmostEqual(pet_zoom.percent_to_zoom(pct), pct / 100.0)
                self.assertEqual(pet_zoom.zoom_to_percent(pct / 100.0), pct)

    def test_clamp_zoom_bounds_and_bad_values(self):
        self.assertEqual(pet_zoom.clamp_zoom(0.1), 0.5)
        self.assertEqual(pet_zoom.clamp_zoom(9.0), 4.0)
        self.assertEqual(pet_zoom.clamp_zoom("bad"), 1.0)
        self.assertEqual(pet_zoom.clamp_zoom(1.3), 1.3)
        self.assertEqual(pet_zoom.clamp_zoom(2.5), 2.5)


class WheelAndGeometryTests(unittest.TestCase):
    def test_wheel_notches_accumulates_small_deltas(self):
        self.assertEqual(pet_zoom.wheel_notches(120), (1, 0))
        self.assertEqual(pet_zoom.wheel_notches(-120), (-1, 0))
        self.assertEqual(pet_zoom.wheel_notches(240), (2, 0))
        self.assertEqual(pet_zoom.wheel_notches(60), (0, 60))
        self.assertEqual(pet_zoom.wheel_notches(60, 60), (1, 0))
        self.assertEqual(pet_zoom.wheel_notches(-60, -60), (-1, 0))
        self.assertEqual(pet_zoom.wheel_notches(0, 30), (0, 30))
        self.assertEqual(pet_zoom.wheel_notches("bad", 10), (0, 10))

    def test_point_in_rect_edges(self):
        rect = (10, 20, 110, 220)
        self.assertTrue(pet_zoom.point_in_rect(10, 20, rect))
        self.assertTrue(pet_zoom.point_in_rect(109, 219, rect))
        self.assertFalse(pet_zoom.point_in_rect(110, 20, rect))
        self.assertFalse(pet_zoom.point_in_rect(10, 220, rect))
        self.assertFalse(pet_zoom.point_in_rect(0, 0, rect))
        self.assertFalse(pet_zoom.point_in_rect(0, 0, None))

    def test_scaled_window_rounds_and_clamps(self):
        self.assertEqual(pet_zoom.scaled_window((240, 320), 0.5), (120, 160))
        self.assertEqual(pet_zoom.scaled_window((240, 320), 2.0), (480, 640))
        self.assertEqual(pet_zoom.scaled_window((241, 321), 1.0), (241, 321))
        self.assertEqual(pet_zoom.scaled_window((240, 320), 0.1), (120, 160))

    def test_anchor_bottom_center_preserved_when_not_clamped(self):
        x, y = pet_zoom.anchored_position(100, 200, 240, 320, 480, 640, None)
        self.assertEqual((x, y), (-20, -120))
        self.assertEqual(x + 480 / 2, 100 + 240 / 2)
        self.assertEqual(y + 640, 200 + 320)

    def test_anchor_clamps_to_left_top_right_and_bottom(self):
        bounds = (0, 0, 1920, 1080)
        x, y = pet_zoom.anchored_position(1600, 700, 240, 320, 480, 640, bounds)
        self.assertEqual((x, y), (1440, 380))
        x, y = pet_zoom.anchored_position(-200, -100, 240, 320, 480, 640, bounds)
        self.assertEqual((x, y), (0, 0))

    def test_negative_secondary_monitor_bounds_are_honored(self):
        bounds = (-1920, 0, 0, 1080)
        x, y = pet_zoom.anchored_position(-500, 100, 240, 320, 288, 384, bounds)
        self.assertEqual((x, y), (-524, 36))
        self.assertLessEqual(x + 288, 0)
        self.assertGreaterEqual(x, -1920)

    def test_window_larger_than_workarea_pins_to_top_left(self):
        x, y = pet_zoom.anchored_position(100, 100, 240, 320, 1000, 800,
                                          (0, 0, 800, 600))
        self.assertEqual((x, y), (0, 0))

    def test_clamp_window_rect_large_overshoot(self):
        self.assertEqual(pet_zoom.clamp_window_rect(5000, 5000, 240, 320,
                                                    (0, 0, 1920, 1080)),
                         (1680, 760))
        self.assertEqual(pet_zoom.clamp_window_rect(-50, -50, 240, 320, None),
                         (-50, -50))


class WheelGestureTests(unittest.TestCase):
    def test_hit_inside_pet_rect_latches_gesture(self):
        gesture = pet_zoom.WheelGesture(timeout_ms=800)
        self.assertTrue(gesture.hit(100, 100, (0, 0, 200, 300), 1000))
        # 桌宠缩小后指针落在新矩形之外，但在手势起始矩形内 → 继续消费
        self.assertTrue(gesture.hit(100, 20, (54, 105, 146, 225), 1400))
        # 手势矩形之外不消费
        self.assertFalse(gesture.hit(500, 500, (54, 105, 146, 225), 1450))

    def test_latch_expires_after_timeout(self):
        gesture = pet_zoom.WheelGesture(timeout_ms=500)
        self.assertTrue(gesture.hit(100, 100, (0, 0, 200, 300), 1000))
        self.assertTrue(gesture.hit(100, 20, (54, 105, 146, 225), 1400))
        self.assertFalse(gesture.hit(100, 20, (54, 105, 146, 225), 1901))
        # 过期后重新在桌宠上滚动会重新锁存当前矩形
        self.assertTrue(gesture.hit(100, 120, (54, 105, 146, 225), 1902))
        self.assertFalse(gesture.hit(100, 20, (54, 105, 146, 225), 1950))

    def test_latch_rect_not_replaced_while_active(self):
        gesture = pet_zoom.WheelGesture(timeout_ms=800)
        self.assertTrue(gesture.hit(100, 100, (0, 0, 200, 300), 1000))
        # 在新（更小）矩形内滚动一次续期，但锁存矩形仍是起始的大矩形
        self.assertTrue(gesture.hit(100, 120, (54, 105, 146, 225), 1050))
        self.assertTrue(gesture.hit(100, 20, (54, 105, 146, 225), 1100))

    def test_outside_rect_without_latch_does_not_consume(self):
        gesture = pet_zoom.WheelGesture()
        self.assertFalse(gesture.hit(5, 5, (10, 10, 100, 100), 100))
        self.assertFalse(gesture.hit(5, 5, None, 100))

    def test_reset_clears_latched_rect(self):
        gesture = pet_zoom.WheelGesture()
        self.assertTrue(gesture.hit(100, 100, (0, 0, 200, 300), 1000))
        gesture.reset()
        self.assertFalse(gesture.hit(100, 20, (54, 105, 146, 225), 1100))


class MinWindowPercentTests(unittest.TestCase):
    def test_normal_window_floor_is_min_percent(self):
        self.assertEqual(pet_zoom.min_percent_for_window(240, 320), 50)
        self.assertEqual(pet_zoom.min_percent_for_window(80, 80), 50)

    def test_small_window_floor_keeps_size_guard(self):
        self.assertEqual(pet_zoom.min_percent_for_window(70, 90), 60)
        self.assertEqual(pet_zoom.min_percent_for_window(40, 40), 100)
        self.assertEqual(pet_zoom.min_percent_for_window(30, 30), 140)

    def test_invalid_size_falls_back_to_min(self):
        for args in ((None, None), ("bad", 10), (0, 100), (-5, 10)):
            with self.subTest(args=args):
                self.assertEqual(
                    pet_zoom.min_percent_for_window(*args), pet_zoom.PET_SCALE_MIN)

    def test_floor_always_satisfies_window_size_guard(self):
        for w in range(40, 130, 7):
            for h in range(40, 130, 11):
                with self.subTest(w=w, h=h):
                    floor = pet_zoom.min_percent_for_window(w, h)
                    win = pet_zoom.scaled_window((w, h), floor / 100.0)
                    self.assertGreaterEqual(win[0], 40)
                    self.assertGreaterEqual(win[1], 40)
                    if floor > pet_zoom.PET_SCALE_MIN:
                        prev = pet_zoom.scaled_window(
                            (w, h), (floor - pet_zoom.PET_SCALE_STEP) / 100.0)
                        self.assertTrue(prev[0] < 40 or prev[1] < 40)


class ZoomResultStatusTests(unittest.TestCase):
    def test_accept_requires_matching_target_and_final(self):
        self.assertEqual(pet_zoom.zoom_result_status(120, 120, 120, failed=False),
                         "accept")
        self.assertEqual(pet_zoom.zoom_result_status(120, 130, 120, failed=False),
                         "discard")
        self.assertEqual(pet_zoom.zoom_result_status(120, 120, 130, failed=False),
                         "discard")

    def test_failed_current_target_reverts_and_stale_discards(self):
        self.assertEqual(pet_zoom.zoom_result_status(120, 120, 120, failed=True),
                         "revert")
        self.assertEqual(pet_zoom.zoom_result_status(120, 130, 120, failed=True),
                         "discard")
        self.assertEqual(pet_zoom.zoom_result_status(120, 120, 130, failed=True),
                         "revert")


class WheelZoomHookTests(unittest.TestCase):
    def test_close_is_idempotent_without_install(self):
        pending = []
        hook = pet_zoom.WheelZoomHook(lambda: (0, 0, 100, 100), pending)
        self.assertFalse(hook.installed)
        hook.close()
        hook.close()
        self.assertFalse(hook.installed)
        self.assertEqual(pending, [])


class PetScaleConfigTests(unittest.TestCase):
    def _load(self, data=None):
        import work_timer
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "worktimer_config.json")
            if data is not None:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f)
            with mock.patch.object(work_timer, "CONFIG_PATH", path):
                return work_timer.load_config()

    def test_default_config_pet_scale_is_100(self):
        import work_timer
        self.assertEqual(work_timer.DEFAULT_CONFIG["pet_scale"], 100)
        self.assertEqual(self._load()["pet_scale"], 100)

    def test_load_config_normalizes_pet_scale(self):
        cases = {999: 400, 10: 50, 133: 130, "bad": 100, "150": 150,
                 None: 100}
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(
                    self._load({"pet_scale": raw})["pet_scale"], expected)

    def test_load_config_missing_pet_scale_uses_default(self):
        cfg = self._load({"chat_theme": "light"})
        self.assertEqual(cfg["pet_scale"], 100)
        self.assertEqual(cfg["chat_theme"], "light")

    def test_save_load_round_trips_pet_scale(self):
        import work_timer
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "worktimer_config.json")
            with mock.patch.object(work_timer, "CONFIG_PATH", path):
                cfg = work_timer.load_config()
                cfg["pet_scale"] = 150
                self.assertTrue(work_timer.save_config(cfg))
                again = work_timer.load_config()
        self.assertEqual(again["pet_scale"], 150)


if __name__ == "__main__":
    unittest.main()