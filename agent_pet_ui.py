# -*- coding: utf-8 -*-
"""桌宠 Agent 状态表现（Tk UI）：常驻状态气泡与等待确认时的窗口抖动提醒。

设计目标：
- 只操作桌宠对象（BigFishPet）已有接口：cv / _say / _clear_bubble / _schedule /
  geometry / winfo_x / winfo_y / winfo_viewable / winfo_screenwidth / W / H / zoom /
  _drag / _motion / _closed；不 import work_timer，不做任何网络请求。
- 常驻气泡复用桌宠的 _say 气泡系统：标签含 "agent"、优先级 2（高于普通台词 / 闲聊 /
  进入台词，低于健康提醒 3），24 小时不自动消失；文案变化才重绘，被更高优先级顶掉
  或换皮清空后由下一轮 sync 补回。
- 抖动仅在桌宠静止（未拖拽 / 未飞行 / 未关闭 / 可见）时执行，最后一步回到原位，
  不写配置、不触发位置保存。
- 所有 Tk / 属性异常一律吞掉，由桥接层记录 ui_error，不影响状态推导。
"""

from __future__ import annotations

import tkinter as tk

# 常驻气泡：不自动消失的时长（毫秒）与优先级（健康提醒=3 > Agent=2 > 普通=0/1）
AGENT_BUBBLE_MS = 24 * 3600 * 1000
AGENT_BUBBLE_PRIORITY = 2
# 抖动：幅度基准（像素，按缩放倍率换算）、步长（毫秒）与偏移序列（最后一步回到原位）
SHAKE_AMPLITUDE = 10
SHAKE_STEP_MS = 35
SHAKE_OFFSETS = (-1.0, 1.0, -0.75, 0.75, -0.5, 0.5, 0.0)


class AgentPetUI:
    """单个桌宠窗口的 Agent 状态表现：常驻气泡 + 抖动提醒。"""

    def __init__(self, pet):
        self._pet = pet
        self._last_text = ""
        self._shaking = False

    def sync(self, text: str, alert: bool = False) -> None:
        """按当前状态文案更新常驻气泡；alert 为 True 时触发一次窗口抖动。"""
        pet = self._pet
        if pet is None or getattr(pet, "_closed", False):
            return
        self._sync_bubble(pet, str(text or ""))
        if alert:
            self._shake(pet)

    # ---- 常驻气泡 ----
    def _sync_bubble(self, pet, text: str) -> None:
        """文案非空则常驻显示（变化或缺失时重绘），为空则只清除自己的气泡。"""
        try:
            cv = pet.cv
            shown = bool(cv.find_withtag("agent"))
        except (AttributeError, tk.TclError):
            return
        if not text:
            if shown:
                try:
                    pet._clear_bubble()
                except (AttributeError, tk.TclError):
                    pass
            self._last_text = ""
            return
        if shown and text == self._last_text:
            return
        try:
            ok = bool(pet._say(text, kind="agent",
                               priority=AGENT_BUBBLE_PRIORITY,
                               duration_ms=AGENT_BUBBLE_MS))
        except (AttributeError, tk.TclError):
            ok = False
        if ok:
            self._last_text = text

    # ---- 抖动提醒 ----
    def _can_shake(self, pet) -> bool:
        """桌宠静止且可见时才允许抖动（拖拽 / 飞行 / 关闭中跳过）。"""
        if getattr(pet, "_closed", False):
            return False
        if getattr(pet, "_drag", None) is not None:
            return False
        motion = getattr(pet, "_motion", None)
        if motion is not None and (getattr(motion, "_flying", False)
                                   or getattr(motion, "_dragging", False)):
            return False
        viewable = getattr(pet, "winfo_viewable", None)
        if callable(viewable):
            try:
                if not viewable():
                    return False
            except tk.TclError:
                return False
        return callable(getattr(pet, "_schedule", None))

    def _shake(self, pet) -> None:
        """按 SHAKE_OFFSETS 水平抖动窗口并回到原位；正在抖动时不叠加。"""
        if self._shaking or not self._can_shake(pet):
            return
        try:
            x0 = int(pet.winfo_x())
            y0 = int(pet.winfo_y())
            width = int(pet.W)
            screen_w = int(pet.winfo_screenwidth())
            zoom = float(getattr(pet, "zoom", 1.0) or 1.0)
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return
        amp = max(4, int(round(SHAKE_AMPLITUDE * zoom)))
        max_x = max(0, screen_w - width)
        self._shaking = True

        def restore() -> None:
            try:
                pet.geometry(f"+{x0}+{y0}")
            except tk.TclError:
                pass

        def step(index: int = 0) -> None:
            if getattr(pet, "_closed", False):
                self._shaking = False
                return
            dx = int(round(SHAKE_OFFSETS[index] * amp))
            x = max(0, min(max_x, x0 + dx))
            try:
                pet.geometry(f"+{x}+{y0}")
            except tk.TclError:
                self._shaking = False
                return
            if index + 1 >= len(SHAKE_OFFSETS):
                self._shaking = False
                return
            try:
                pet._schedule(SHAKE_STEP_MS, lambda: step(index + 1))
            except Exception:
                self._shaking = False
                restore()

        step(0)


__all__ = [
    "AGENT_BUBBLE_MS",
    "AGENT_BUBBLE_PRIORITY",
    "SHAKE_AMPLITUDE",
    "SHAKE_STEP_MS",
    "SHAKE_OFFSETS",
    "AgentPetUI",
]
