# -*- coding: utf-8 -*-
"""win_dpi 离线测试：模式解析、WinAPI 调用顺序与回退、Tk scaling 固定。"""

import unittest

import core.win_dpi as win_dpi


class _Api:
    """假 WinAPI 适配器：记录调用，可按方法名注入失败。"""

    def __init__(self, fail=(), **kwargs):
        self.fail = set(fail)
        self.calls = []
        for name in kwargs:
            setattr(self, name, kwargs[name])

    def _record(self, name, *args):
        self.calls.append((name,) + args)
        if name in self.fail:
            raise OSError(f"{name} failed")

    def set_process_dpi_awareness(self, value):
        self._record("set_process_dpi_awareness", value)

    def set_dpi_awareness_context(self, value):
        self._record("set_dpi_awareness_context", value)

    def set_process_dpi_aware(self):
        self._record("set_process_dpi_aware")


class ResolveModeTests(unittest.TestCase):
    def test_default_is_off(self):
        self.assertEqual(win_dpi.resolve_mode({}), "off")

    def test_truthy_values_map_to_system(self):
        for raw in ("1", "system", "on", " SYSTEM "):
            self.assertEqual(win_dpi.resolve_mode(
                {"WORKTIMER_DPI_AWARE": raw}), "system")

    def test_per_monitor_values(self):
        for raw in ("2", "per_monitor", "per-monitor"):
            self.assertEqual(win_dpi.resolve_mode(
                {"WORKTIMER_DPI_AWARE": raw}), "per_monitor")

    def test_off_and_garbage_values(self):
        for raw in ("0", "off", "", "garbage", None):
            self.assertEqual(win_dpi.resolve_mode(
                {"WORKTIMER_DPI_AWARE": raw}), "off")


class EnableTests(unittest.TestCase):
    def test_off_or_non_windows_returns_off(self):
        api = _Api()
        self.assertEqual(win_dpi.enable("off", platform="win32", api=api), "off")
        self.assertEqual(win_dpi.enable("system", platform="linux", api=api),
                         "off")
        self.assertEqual(api.calls, [])

    def test_system_mode_prefers_shcore(self):
        api = _Api()
        self.assertEqual(win_dpi.enable("system", platform="win32", api=api),
                         "system")
        self.assertEqual(api.calls, [("set_process_dpi_awareness", 1)])

    def test_system_mode_falls_back_to_user32(self):
        api = _Api(fail={"set_process_dpi_awareness"})
        self.assertEqual(win_dpi.enable("system", platform="win32", api=api),
                         "system")
        self.assertEqual(api.calls[-1], ("set_process_dpi_aware",))

    def test_system_mode_all_fail_returns_off(self):
        api = _Api(fail={"set_process_dpi_awareness",
                         "set_process_dpi_aware"})
        self.assertEqual(win_dpi.enable("system", platform="win32", api=api),
                         "off")

    def test_per_monitor_prefers_context_v2(self):
        api = _Api()
        self.assertEqual(
            win_dpi.enable("per_monitor", platform="win32", api=api),
            "per_monitor")
        self.assertEqual(api.calls, [("set_dpi_awareness_context", -4)])

    def test_per_monitor_falls_back_to_awareness_two(self):
        api = _Api(fail={"set_dpi_awareness_context"})
        self.assertEqual(
            win_dpi.enable("per_monitor", platform="win32", api=api),
            "per_monitor")
        self.assertEqual(api.calls[-1], ("set_process_dpi_awareness", 2))


class PinTkScalingTests(unittest.TestCase):
    class _Root:
        def __init__(self):
            self.calls = []

            class _Tk:
                def __init__(self, outer):
                    self._outer = outer

                def call(self, *args):
                    self._outer.calls.append(args)

            self.tk = _Tk(self)

    def test_enabled_mode_pins_scaling(self):
        root = self._Root()
        self.assertTrue(win_dpi.pin_tk_scaling(root, "system"))
        self.assertEqual(root.calls, [("tk", "scaling", 96.0 / 72.0)])

    def test_off_mode_does_not_touch_scaling(self):
        root = self._Root()
        self.assertFalse(win_dpi.pin_tk_scaling(root, "off"))
        self.assertEqual(root.calls, [])

    def test_scaling_failure_is_ignored(self):
        class _BadRoot:
            class _Tk:
                def call(self, *args):
                    raise RuntimeError("no display")

            tk = _Tk()

        self.assertFalse(win_dpi.pin_tk_scaling(_BadRoot(), "system"))


if __name__ == "__main__":
    unittest.main()