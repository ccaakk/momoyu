# -*- coding: utf-8 -*-
"""agent_confirm_layout 纯布局逻辑测试：尺寸常量、clamp 与屏幕内定位（不依赖 Tk）。"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent.agent_confirm_layout as layout  # noqa: E402


class LayoutConstantTests(unittest.TestCase):
    def test_default_size_matches_powershell_console(self):
        self.assertEqual(layout.PANEL_WIDTH, 640)
        self.assertGreaterEqual(layout.PANEL_MIN_HEIGHT, 430)

    def test_win_states(self):
        self.assertEqual(layout.WIN_STATES, ("normal", "maximized", "minimized"))
        self.assertGreater(layout.PANEL_GAP, 0)
        self.assertGreater(layout.PANEL_MARGIN, 0)

    def test_module_has_no_tkinter_import(self):
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "agent", "agent_confirm_layout.py")
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        self.assertNotIn("import tkinter", source)
        self.assertNotIn("from tkinter", source)


class ClampTests(unittest.TestCase):
    def test_clamps_between_bounds(self):
        self.assertEqual(layout.clamp(-5, 0, 10), 0)
        self.assertEqual(layout.clamp(15, 0, 10), 10)
        self.assertEqual(layout.clamp(5, 0, 10), 5)

    def test_invalid_range_returns_low(self):
        self.assertEqual(layout.clamp(5, 10, 0), 10)


class PanelPositionTests(unittest.TestCase):
    def test_right_of_pet_preferred(self):
        x, y = layout.panel_position(100, 100, 200, 200, 640, 430, 1920, 1080)
        self.assertEqual(x, 100 + 200 + layout.PANEL_GAP)
        self.assertLessEqual(x, 1920 - 640 - layout.PANEL_MARGIN)

    def test_left_side_when_right_overflows(self):
        x, _y = layout.panel_position(1700, 300, 200, 200, 640, 430, 1920, 1080)
        self.assertEqual(x, 1700 - layout.PANEL_GAP - 640)

    def test_above_or_below_when_neither_side_fits(self):
        x, y = layout.panel_position(250, 100, 100, 100, 640, 430, 700, 900)
        self.assertGreaterEqual(x, layout.PANEL_MARGIN)
        self.assertGreaterEqual(y, layout.PANEL_MARGIN)
        self.assertLessEqual(x + 640, 700 - layout.PANEL_MARGIN)
        self.assertLessEqual(y + 430, 900 - layout.PANEL_MARGIN)

    def test_clamped_into_screen(self):
        x, y = layout.panel_position(250, 200, 100, 100, 640, 430, 500, 400)
        self.assertEqual(x, layout.PANEL_MARGIN)
        self.assertEqual(y, layout.PANEL_MARGIN)

    def test_top_left_corner_is_clamped(self):
        x, y = layout.panel_position(0, 0, 100, 100, 640, 430, 1920, 1080)
        self.assertGreaterEqual(x, layout.PANEL_MARGIN)
        self.assertGreaterEqual(y, layout.PANEL_MARGIN)


class DragPositionTests(unittest.TestCase):
    def test_keeps_position_inside_screen(self):
        self.assertEqual(
            layout.drag_position(100, 120, 640, 30, 1920, 1080), (100, 120))

    def test_left_and_top_are_clamped_to_zero(self):
        self.assertEqual(
            layout.drag_position(-50, -10, 640, 30, 1920, 1080), (0, 0))

    def test_right_and_bottom_keep_panel_on_screen(self):
        self.assertEqual(
            layout.drag_position(5000, 5000, 640, 30, 1920, 1080),
            (1920 - 640, 1080 - 30))

    def test_panel_larger_than_screen_degrades_gracefully(self):
        self.assertEqual(
            layout.drag_position(10, 10, 2000, 50, 1000, 40), (0, 0))
        self.assertEqual(
            layout.drag_position(5, 99, 400, 100, 800, 50), (5, 0))


if __name__ == "__main__":
    unittest.main()