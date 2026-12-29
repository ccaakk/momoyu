# -*- coding: utf-8 -*-
"""agent_alert 纯逻辑单元测试：等待确认提醒节奏（无 Tk / 无网络）。"""

from __future__ import annotations

import unittest

import agent.agent_alert as agent_alert


class WaitingAlertTests(unittest.TestCase):
    def _alert(self, **kwargs):
        kwargs.setdefault("clock", lambda: 0.0)
        return agent_alert.WaitingAlert(**kwargs)

    def test_first_waiting_alerts_then_repeats(self):
        alert = self._alert()
        self.assertTrue(alert.update("waiting", 100.0))
        self.assertFalse(alert.update("waiting", 101.0))
        self.assertFalse(alert.update("waiting", 119.9))
        self.assertTrue(alert.update("waiting", 120.0))
        self.assertFalse(alert.update("waiting", 125.0))
        self.assertTrue(alert.update("waiting", 140.0))

    def test_non_waiting_resets_and_reenter_alerts(self):
        alert = self._alert()
        self.assertTrue(alert.update("waiting", 0.0))
        self.assertFalse(alert.update("working", 1.0))
        self.assertTrue(alert.update("waiting", 2.0))
        for state in ("", "thinking", "done", None, "bogus", 3):
            self.assertFalse(alert.update(state, 3.0), state)

    def test_panel_visible_suppresses_and_refreshes_timer(self):
        alert = self._alert()
        self.assertFalse(alert.update("waiting", 0.0, panel_visible=True))
        self.assertFalse(alert.update("waiting", 15.0, panel_visible=True))
        # 面板刚消失：从 15s 起重新计 20s
        self.assertFalse(alert.update("waiting", 20.0))
        self.assertTrue(alert.update("waiting", 35.0))
        self.assertFalse(alert.update("waiting", 40.0, panel_visible=True))
        self.assertFalse(alert.update("waiting", 55.0))
        self.assertTrue(alert.update("waiting", 60.0))

    def test_custom_and_invalid_remind_interval(self):
        self.assertEqual(agent_alert.WaitingAlert(remind_s=5).remind_s, 5.0)
        for bad in (0, -3, float("nan"), float("inf"), "x", None, True):
            self.assertEqual(agent_alert.WaitingAlert(remind_s=bad).remind_s,
                             agent_alert.WAIT_REMIND_S, bad)
        alert = agent_alert.WaitingAlert(remind_s=5)
        self.assertTrue(alert.update("waiting", 0.0))
        self.assertFalse(alert.update("waiting", 4.0))
        self.assertTrue(alert.update("waiting", 5.0))

    def test_clock_fallback_and_reset(self):
        now = [10.0]
        alert = agent_alert.WaitingAlert(clock=lambda: now[0])
        self.assertTrue(alert.update("waiting"))
        now[0] += 19.0
        self.assertFalse(alert.update("waiting"))
        now[0] += 1.0
        self.assertTrue(alert.update("waiting"))
        alert.reset()
        self.assertTrue(alert.update("waiting"))

    def test_invalid_or_broken_clock_fails_open(self):
        alert = self._alert()
        self.assertTrue(alert.update("waiting", 0.0))
        self.assertTrue(alert.update("waiting", float("nan")))
        self.assertTrue(alert.update("waiting", 1.0))
        broken = agent_alert.WaitingAlert(
            clock=lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        self.assertTrue(broken.update("waiting"))
        self.assertTrue(broken.update("waiting"))


if __name__ == "__main__":
    unittest.main()
