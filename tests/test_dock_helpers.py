# -*- coding: utf-8 -*-
"""悬浮窗贴边逻辑的纯函数单测：不创建 Tk、不读全局常量。"""

import unittest

from work_timer import (
    clamp_window_pos,
    collapsed_geometry,
    expanded_x,
    snap_edge,
    validate_dock_edge,
)


class SnapEdgeTests(unittest.TestCase):
    def test_left_edge_within_threshold(self):
        self.assertEqual(snap_edge(5, 340, 1920, 20), "left")
        self.assertEqual(snap_edge(-100, 340, 1920, 20), "left")

    def test_right_edge_within_threshold(self):
        self.assertEqual(snap_edge(1575, 340, 1920, 20), "right")

    def test_middle_returns_none(self):
        self.assertIsNone(snap_edge(800, 340, 1920, 20))

    def test_just_outside_threshold(self):
        self.assertIsNone(snap_edge(21, 340, 1920, 20))
        self.assertIsNone(snap_edge(1559, 340, 1920, 20))

    def test_prefers_nearer_edge(self):
        # 窗口比屏幕还宽时两侧都可能“越界”，取更近的一边
        self.assertEqual(snap_edge(10, 340, 340, 50), "right")
        self.assertEqual(snap_edge(-10, 340, 340, 50), "left")


class CollapsedGeometryTests(unittest.TestCase):
    def test_left_and_right_x(self):
        self.assertEqual(
            collapsed_geometry("left", 100, 340, 258, 1920, 1080, 6, 40),
            (-334, 100))
        self.assertEqual(
            collapsed_geometry("right", 100, 340, 258, 1920, 1080, 6, 40),
            (1914, 100))

    def test_y_clamped_to_screen(self):
        self.assertEqual(
            collapsed_geometry("right", -50, 340, 258, 1920, 1080, 6, 40),
            (1914, 0))
        self.assertEqual(
            collapsed_geometry("right", 5000, 340, 258, 1920, 1080, 6, 40),
            (1914, 1040))

    def test_missing_y_defaults_to_zero(self):
        self.assertEqual(
            collapsed_geometry("left", None, 340, 258, 1920, 1080, 6, 40),
            (-334, 0))


class ExpandedXTests(unittest.TestCase):
    def test_edges(self):
        self.assertEqual(expanded_x("left", 1920, 340), 0)
        self.assertEqual(expanded_x("right", 1920, 340), 1580)


class ClampWindowPosTests(unittest.TestCase):
    def test_inside_screen_untouched(self):
        self.assertEqual(
            clamp_window_pos(100, 80, 340, 258, 1920, 1080), (100, 80))

    def test_negative_clamped_to_zero(self):
        self.assertEqual(
            clamp_window_pos(-50, -50, 340, 258, 1920, 1080), (0, 0))

    def test_large_clamped_with_overshoot(self):
        self.assertEqual(
            clamp_window_pos(5000, 5000, 340, 258, 1920, 1080),
            (1590, 832))

    def test_overshoot_parameter(self):
        self.assertEqual(
            clamp_window_pos(5000, 5000, 340, 258, 1920, 1080, overshoot=0),
            (1580, 822))


class ValidateDockEdgeTests(unittest.TestCase):
    def test_valid_values(self):
        for value in ("", "left", "right"):
            self.assertEqual(validate_dock_edge(value), value)

    def test_case_and_whitespace_normalized(self):
        self.assertEqual(validate_dock_edge(" LEFT "), "left")
        self.assertEqual(validate_dock_edge("Right"), "right")

    def test_invalid_falls_back_to_empty(self):
        for value in (None, "top", "bottom", 123, ["left"]):
            self.assertEqual(validate_dock_edge(value), "")


if __name__ == "__main__":
    unittest.main()
