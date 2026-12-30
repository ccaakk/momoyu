# -*- coding: utf-8 -*-
"""taskbar_progress 测试：进度归一化、ITaskbarList3 状态/数值调用、清除、闪烁与降级。

COM 用假 api 注入，不依赖 Windows 或真实任务栏；不验证任务栏实际显示效果。
"""

from __future__ import annotations

import unittest

import core.taskbar_progress as tp


class FakeProgressApi:
    """记录 set_state / set_value 调用的假 ITaskbarList3。"""

    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def _maybe_fail(self):
        if self.fail:
            raise OSError("boom")

    def set_state(self, hwnd, state):
        self._maybe_fail()
        self.calls.append(("state", hwnd, state))

    def set_value(self, hwnd, done, total):
        self._maybe_fail()
        self.calls.append(("value", hwnd, done, total))


class NormalizeProgressTests(unittest.TestCase):
    def test_valid_fractions_scale_to_thousandths(self):
        self.assertEqual(tp.normalize_progress(0.0), (0, 1000))
        self.assertEqual(tp.normalize_progress(0.5), (500, 1000))
        self.assertEqual(tp.normalize_progress(1), (1000, 1000))
        self.assertEqual(tp.normalize_progress("0.25"), (250, 1000))

    def test_out_of_range_is_clamped(self):
        self.assertEqual(tp.normalize_progress(-3), (0, 1000))
        self.assertEqual(tp.normalize_progress(9.9), (1000, 1000))

    def test_invalid_values_return_none(self):
        for bad in (None, True, False, "abc", object(), float("nan"),
                    float("inf"), float("-inf")):
            self.assertIsNone(tp.normalize_progress(bad), bad)


class TaskbarProgressTests(unittest.TestCase):
    def test_show_fraction_sets_normal_and_value(self):
        api = FakeProgressApi()
        bar = tp.TaskbarProgress(api=api, platform="win32")
        self.assertTrue(bar.show(0x1234, 0.5))
        self.assertEqual(api.calls, [
            ("state", 0x1234, tp.TBPF_NORMAL),
            ("value", 0x1234, 500, 1000),
        ])

    def test_show_none_sets_indeterminate_only(self):
        api = FakeProgressApi()
        bar = tp.TaskbarProgress(api=api, platform="win32")
        self.assertTrue(bar.show(0x1234, None))
        self.assertEqual(api.calls, [("state", 0x1234, tp.TBPF_INDETERMINATE)])

    def test_clear_sets_noprogress(self):
        api = FakeProgressApi()
        bar = tp.TaskbarProgress(api=api, platform="win32")
        self.assertTrue(bar.clear(0x1234))
        self.assertEqual(api.calls, [("state", 0x1234, tp.TBPF_NOPROGRESS)])

    def test_invalid_hwnd_is_noop(self):
        api = FakeProgressApi()
        bar = tp.TaskbarProgress(api=api, platform="win32")
        for bad in (0, -5, None, "abc", True):
            self.assertFalse(bar.show(bad, 0.5))
            self.assertFalse(bar.clear(bad))
        self.assertEqual(api.calls, [])

    def test_non_windows_without_api_is_noop(self):
        bar = tp.TaskbarProgress(platform="linux")
        self.assertFalse(bar.show(0x1234, 0.5))
        self.assertFalse(bar.clear(0x1234))

    def test_api_failure_returns_false(self):
        bar = tp.TaskbarProgress(api=FakeProgressApi(fail=True), platform="win32")
        self.assertFalse(bar.show(0x1234, 0.5))
        self.assertFalse(bar.clear(0x1234))

    def test_injected_api_used_even_on_other_platform(self):
        api = FakeProgressApi()
        bar = tp.TaskbarProgress(api=api, platform="linux")
        self.assertTrue(bar.show(7, 1.0))
        self.assertEqual(api.calls[-1], ("value", 7, 1000, 1000))


class FlashTests(unittest.TestCase):
    def test_flash_passes_hwnd_count_and_timeout(self):
        calls = []

        def fake(hwnd, count, timeout_ms):
            calls.append((hwnd, count, timeout_ms))
            return True

        self.assertTrue(tp.flash(0x2222, api=fake, platform="win32",
                                 count=4, timeout_ms=120))
        self.assertEqual(calls, [(0x2222, 4, 120)])

    def test_flash_skips_invalid_inputs(self):
        calls = []

        def fake(hwnd, count, timeout_ms):
            calls.append(hwnd)
            return True

        self.assertFalse(tp.flash(0, api=fake, platform="win32"))
        self.assertFalse(tp.flash(0x10, api=fake, platform="linux"))
        self.assertFalse(tp.flash(None, api=fake, platform="win32"))
        self.assertEqual(calls, [])

    def test_flash_api_error_returns_false(self):
        def boom(hwnd, count, timeout_ms):
            raise OSError("boom")

        self.assertFalse(tp.flash(0x10, api=boom, platform="win32"))


if __name__ == "__main__":
    unittest.main()