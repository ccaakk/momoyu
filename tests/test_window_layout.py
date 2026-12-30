# -*- coding: utf-8 -*-
"""window_layout 测试：弹窗默认位置纯逻辑（居中、避让置顶宿主、坏输入回退；不依赖 Tk）。"""

from __future__ import annotations

import unittest

import core.window_layout as window_layout


def _overlaps(x, y, w, h, rect):
    """窗口矩形 (x, y, w, h) 与 rect 是否相交（面积 > 0）。"""
    return window_layout.overlap_area(x, y, w, h, rect) > 0


class CenterPositionTests(unittest.TestCase):
    def test_centers_even_and_odd(self):
        self.assertEqual(window_layout.center_position(200, 100, 1000, 800),
                         (400, 350))
        self.assertEqual(window_layout.center_position(201, 101, 1000, 800),
                         (399, 349))

    def test_window_larger_than_screen_clamps_to_origin(self):
        self.assertEqual(window_layout.center_position(1200, 900, 1000, 800),
                         (0, 0))

    def test_invalid_dimensions_are_safe(self):
        self.assertEqual(window_layout.center_position("bad", None, 1000, 800),
                         window_layout.center_position(0, 0, 1000, 800))
        self.assertEqual(window_layout.center_position(200, 100, 0, 800),
                         (0, 0))
        self.assertEqual(window_layout.center_position(200, 100, 1000, -5),
                         (0, 0))


class DialogPositionTests(unittest.TestCase):
    SW, SH = 1920, 1080
    WW, WH = 400, 300

    def _pos(self, avoid=(), gap=window_layout.AVOID_GAP):
        return window_layout.dialog_position(
            self.WW, self.WH, self.SW, self.SH, avoid, gap)

    def _assert_on_screen(self, pos):
        x, y = pos
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(x + self.WW, self.SW)
        self.assertLessEqual(y + self.WH, self.SH)

    def test_no_avoid_returns_center(self):
        self.assertEqual(self._pos(), window_layout.center_position(
            self.WW, self.WH, self.SW, self.SH))

    def test_avoid_far_away_keeps_center(self):
        host = (1600, 80, 1900, 338)   # 悬浮窗默认贴右，不在居中位置
        self.assertEqual(self._pos((host,)), self._pos())

    def test_avoid_overlapping_center_moves_off(self):
        host = (800, 400, 1000, 600)   # 悬浮窗被拖到屏幕中央
        pos = self._pos((host,))
        self._assert_on_screen(pos)
        self.assertNotEqual(pos, self._pos())
        expanded = window_layout.expand_rect(host, window_layout.AVOID_GAP)
        self.assertFalse(_overlaps(pos[0], pos[1], self.WW, self.WH, expanded))

    def test_gap_zero_allows_touching(self):
        host = (800, 400, 1000, 600)
        pos = self._pos((host,), gap=0)
        self._assert_on_screen(pos)
        self.assertFalse(_overlaps(pos[0], pos[1], self.WW, self.WH, host))

    def test_multiple_hosts_all_avoided(self):
        hosts = ((760, 390, 900, 500), (950, 500, 1160, 690))
        pos = self._pos(hosts)
        self._assert_on_screen(pos)
        for host in hosts:
            expanded = window_layout.expand_rect(host, window_layout.AVOID_GAP)
            self.assertFalse(
                _overlaps(pos[0], pos[1], self.WW, self.WH, expanded))

    def test_no_free_spot_picks_smallest_overlap(self):
        sw, sh, ww, wh = 800, 600, 700, 500
        host = (0, 0, 300, 600)
        base = window_layout.center_position(ww, wh, sw, sh)
        pos = window_layout.dialog_position(ww, wh, sw, sh, (host,))
        self.assertNotEqual(pos, base)
        self.assertGreaterEqual(pos[0], 0)
        self.assertLessEqual(pos[0] + ww, sw)
        self.assertLessEqual(pos[1] + wh, sh)
        self.assertLess(window_layout.overlap_area(pos[0], pos[1], ww, wh, host),
                        window_layout.overlap_area(base[0], base[1], ww, wh, host))

    def test_malformed_rects_are_ignored(self):
        base = self._pos()
        bad = (None, "bad", (5, 5, 5, 5), (10, 10), (0, 0, 1), (1, 2, 3, 4, 5))
        self.assertEqual(self._pos(bad), base)
        self.assertEqual(self._pos("not-iterable"), base)

    def test_offscreen_rects_are_ignored(self):
        base = self._pos()
        self.assertEqual(self._pos(((2000, 100, 2300, 300),)), base)   # 副屏
        self.assertEqual(self._pos(((1900, 100, 2240, 358),)), base)   # 贴边收起边条

    def test_invalid_sizes_are_safe(self):
        self.assertEqual(window_layout.dialog_position(0, 0, 0, 0), (0, 0))
        pos = window_layout.dialog_position("bad", None, 1920, 1080)
        self.assertEqual(pos, window_layout.center_position(1, 1, 1920, 1080))


class RectHelpersTests(unittest.TestCase):
    def test_clip_rect(self):
        self.assertEqual(window_layout.clip_rect((10, 20, 30, 40), 100, 100),
                         (10, 20, 30, 40))
        self.assertEqual(window_layout.clip_rect((-5, -5, 50, 50), 100, 100),
                         (0, 0, 50, 50))
        self.assertEqual(window_layout.clip_rect((90, 90, 120, 120), 100, 100),
                         (90, 90, 100, 100))
        self.assertIsNone(window_layout.clip_rect((200, 0, 300, 50), 100, 100))
        self.assertIsNone(window_layout.clip_rect((5, 5, 5, 50), 100, 100))
        self.assertIsNone(window_layout.clip_rect("bad", 100, 100))
        self.assertIsNone(window_layout.clip_rect((1, 2, 3), 100, 100))

    def test_expand_rect(self):
        self.assertEqual(window_layout.expand_rect((10, 10, 20, 20), 5),
                         (5, 5, 25, 25))
        self.assertEqual(window_layout.expand_rect((10, 10, 20, 20), -3),
                         (10, 10, 20, 20))
        self.assertEqual(window_layout.expand_rect((10, 10, 20, 20), "bad"),
                         (10, 10, 20, 20))

    def test_overlap_area(self):
        self.assertEqual(window_layout.overlap_area(0, 0, 10, 10, (5, 5, 15, 15)),
                         25)
        self.assertEqual(window_layout.overlap_area(0, 0, 10, 10, (10, 0, 20, 10)),
                         0)
        self.assertEqual(window_layout.overlap_area(0, 0, 10, 10, (20, 20, 30, 30)),
                         0)


if __name__ == "__main__":
    unittest.main()