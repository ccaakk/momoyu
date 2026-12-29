# -*- coding: utf-8 -*-
"""打字机节奏的纯逻辑单测：不碰 Tk、不联网。"""

import unittest

import chat.stream_pacing as stream_pacing
from chat.stream_pacing import next_delay_ms, typewriter_step


class TypewriterStepTests(unittest.TestCase):
    def test_zero_backlog_returns_zero(self):
        self.assertEqual(typewriter_step(50, 0, False), 0)
        self.assertEqual(typewriter_step(50, -3, True), 0)

    def test_step_scales_with_elapsed(self):
        slow = typewriter_step(50, 1000, False)
        fast = typewriter_step(100, 1000, False)
        self.assertGreater(fast, slow)

    def test_step_has_minimum_one_char(self):
        self.assertEqual(typewriter_step(0, 100, False), 1)

    def test_step_is_capped(self):
        self.assertLessEqual(typewriter_step(10000, 10000, False),
                             stream_pacing.MAX_STEP)
        self.assertLessEqual(typewriter_step(10000, 10000, True),
                             stream_pacing.MAX_STEP)

    def test_backlog_limits_step(self):
        self.assertEqual(typewriter_step(250, 2, False), 2)

    def test_done_is_faster_than_streaming(self):
        streaming = typewriter_step(100, 1000, False)
        done = typewriter_step(100, 1000, True)
        self.assertGreater(done, streaming)

    def test_elapsed_is_clamped(self):
        # 超过 MAX_ELAPSED_MS 后不再放大步长，避免长暂停后一次蹦一大段
        capped = typewriter_step(stream_pacing.MAX_ELAPSED_MS, 10000, False)
        self.assertEqual(typewriter_step(10000, 10000, False), capped)


class NextDelayTests(unittest.TestCase):
    def test_small_render_uses_base_interval(self):
        self.assertEqual(next_delay_ms(0), stream_pacing.BASE_INTERVAL_MS)
        self.assertEqual(next_delay_ms(10), stream_pacing.BASE_INTERVAL_MS)

    def test_delay_grows_with_render_cost(self):
        self.assertGreater(next_delay_ms(100), next_delay_ms(10))

    def test_delay_is_bounded(self):
        self.assertEqual(next_delay_ms(10000), stream_pacing.MAX_INTERVAL_MS)

    def test_negative_render_cost_treated_as_zero(self):
        self.assertEqual(next_delay_ms(-5), stream_pacing.BASE_INTERVAL_MS)


if __name__ == "__main__":
    unittest.main()
