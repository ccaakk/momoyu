# -*- coding: utf-8 -*-
"""等待确认提醒节奏（纯逻辑）：进入 waiting 时提醒一次，持续等待时周期性再提醒。

设计目标：
- 不依赖 tkinter / Pillow，也不 import work_timer，可离线单测。
- 只决定「这一轮 poll 要不要抖桌宠」：确认面板可见时由面板弹窗提醒，不额外抖动并刷新计时；
  离开 waiting 立即复位，再次进入重新触发。
- 非法间隔 / 时钟异常一律安全回退，不抛异常。
"""

from __future__ import annotations

import math
import time

# 持续等待时重复提醒的间隔（秒）
WAIT_REMIND_S = 20.0


def _normalize_remind(value: object) -> float:
    """提醒间隔归一化：有限正数原样返回，其余（含 bool / NaN / inf）回退 WAIT_REMIND_S。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return WAIT_REMIND_S
    num = float(value)
    if not math.isfinite(num) or num <= 0.0:
        return WAIT_REMIND_S
    return num


class WaitingAlert:
    """等待确认提醒节奏：update() 返回本轮是否应触发一次桌宠抖动提醒。"""

    def __init__(self, clock=time.time, remind_s: float = WAIT_REMIND_S):
        self._clock = clock
        self._remind_s = _normalize_remind(remind_s)
        self._waiting = False
        self._last: float | None = None

    @property
    def remind_s(self) -> float:
        """实际生效的重复提醒间隔（秒）。"""
        return self._remind_s

    def reset(self) -> None:
        """复位等待状态（关闭联动 / 桌宠重建时调用）。"""
        self._waiting = False
        self._last = None

    def update(self, state: object, now: object = None,
               *, panel_visible: bool = False) -> bool:
        """更新状态并返回本轮是否应触发抖动提醒。

        - state 不是 "waiting"：复位并返回 False。
        - 首次进入 waiting：记录时间；panel_visible 为 True（面板本身是弹窗）返回 False，
          否则返回 True。
        - 持续 waiting：panel_visible 为 True 时不抖并刷新计时；否则每 remind_s 秒返回一次 True。
        - now 非法或时钟异常时按到期处理，保证等待提醒不丢失。
        """
        if state != "waiting":
            self.reset()
            return False
        ts = self._now(now)
        if not self._waiting:
            self._waiting = True
            self._last = ts
            return not panel_visible
        if panel_visible:
            self._last = ts
            return False
        if ts is None or self._last is None:
            self._last = ts
            return True
        elapsed = ts - self._last
        if elapsed < 0.0 or elapsed >= self._remind_s:
            self._last = ts
            return True
        return False

    def _now(self, now: object) -> float | None:
        """把 now 或时钟读数转成有限 float；非法返回 None。"""
        if now is None:
            try:
                now = self._clock()
            except Exception:
                return None
        if isinstance(now, bool):
            return None
        try:
            num = float(now)
        except (TypeError, ValueError):
            return None
        return num if math.isfinite(num) else None


__all__ = [
    "WAIT_REMIND_S",
    "WaitingAlert",
]
