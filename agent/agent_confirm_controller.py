# -*- coding: utf-8 -*-
"""确认面板控制器（Tk 定时器 + 队列编排）：维护待确认队列、写回决定、跟随桌宠与切换样式。

设计目标：
- 依赖 tkinter（root.after 定时跟随）与 agent_confirm_ui（PermissionConfirmPanel / 定位常量）；
  不 import settings_theme / work_timer，不做网络请求；由 agent_bridge 懒创建并驱动。
- 队列：(created_ts, id) FIFO；当前展示项不被新请求替换；过期 / 消失自动切下一条并尽力 defer。
- 跟随桌宠：普通状态每 250ms 重新定位到桌宠旁；最大化时不再跟随；用户拖动过面板后
  面板自行保持位置（update_position 忽略传入坐标），桌宠关闭 / 不可见时挂起
  （当前请求 defer）并销毁面板。
- 模态兼容：应用内有 Toplevel 持 grab（如设置窗口 grab_set）时，面板以该窗口为 master、
  退回普通层（不置顶）并把它抬回最前；模态打开 / 关闭在 250ms tick 内重建面板恢复对应层级。
- 样式：style_getter 每次同步读取当前样式名（powershell / dark / light）；样式变化时重建面板，
  非法 / 缺省 / getter 异常回退 PowerShell 蓝。
- 写回：respond 一律以 `always=` 关键字调用（agent_watch.respond_request 的 always 为
  keyword-only；按位置传会抛 TypeError 导致面板无法关闭）。
"""
from __future__ import annotations

import time
import tkinter as tk

import agent.agent_confirm_theme as ps  # 样式名规范化 / 默认样式
import agent.agent_confirm_ui as ui  # 确认面板与定位常量
import agent.agent_permission as agent_permission  # DECISIONS
import core.window_policy as window_policy  # 模态判断（Toplevel grab）

# 跟随桌宠 / 刷新队列的间隔（毫秒）：有面板时 250ms 跟随，空闲时 1s 慢续约；
# 队列扫描最多每 REFRESH_MS 一次（无面板时完全交给桥的每秒 poll；模态 grab 变化会额外扫一次）
TICK_MS = 250
IDLE_TICK_MS = 1000
REFRESH_MS = 1000
DECISIONS = agent_permission.DECISIONS


class ConfirmController:
    """确认面板控制器：维护队列与当前请求、写回决定、跟随桌宠与挂起清理。"""

    def __init__(self, root: tk.Misc, pet_getter, pending_getter, respond, *,
                 clock=time.time, tick_ms: int = TICK_MS,
                 refresh_ms: int = REFRESH_MS, style_getter=None,
                 taskbar=None):
        self._root = root
        self._pet_getter = pet_getter
        self._pending_getter = pending_getter
        self._respond = respond
        self._clock = clock
        self._tick_ms = tick_ms
        self._refresh_ms = max(1, int(refresh_ms))
        self._style_getter = style_getter
        self._taskbar = taskbar
        self._claimed_panel = None
        self._claimed_title = None
        self._last_refresh_ts: float | None = None
        self._panel: ui.PermissionConfirmPanel | None = None
        self._current: dict | None = None
        self._pending: list[dict] = []
        self._handled: set[str] = set()
        self._shown_key = None
        self._suspended = True
        self._destroyed = False
        self._busy = False
        self._tick_id = None
        self._error = ""

    # ---- 状态 ----
    @property
    def active(self) -> bool:
        """是否处于附着状态（已 resume 且未 suspend）。"""
        return not self._suspended

    @property
    def current(self) -> dict | None:
        """当前展示的请求（没有则为 None）。"""
        return self._current

    @property
    def panel(self) -> ui.PermissionConfirmPanel | None:
        """当前面板（挂起 / 无请求时为 None）。"""
        return self._panel

    @property
    def error(self) -> str:
        """最近一次写入失败 / UI 异常信息。"""
        return self._error

    # ---- 生命周期 ----
    def resume(self) -> None:
        """开始附着（桥接层确认条件满足时调用）；重复调用无副作用。"""
        if self._destroyed or not self._suspended:
            return
        self._suspended = False
        self._schedule_tick()

    def suspend(self, reason: str = "") -> None:
        """挂起：当前请求尽力 defer、销毁面板并停止跟随定时器。"""
        self._cancel_tick()
        if self._current is not None:
            self._defer_current()
        self._pending = []
        self._last_refresh_ts = None
        self._destroy_panel()
        self._suspended = True

    def destroy(self) -> None:
        """永久销毁控制器（退出程序时调用）。"""
        self.suspend("destroy")
        self._destroyed = True

    def refresh(self, pending: list[dict] | None = None) -> None:
        """刷新待确认队列（不传则从 pending_getter 重新读取）并同步面板。"""
        if self._destroyed or self._suspended:
            return
        if pending is None:
            try:
                pending = self._pending_getter() or []
            except Exception:
                pending = []
        self._pending = [
            r for r in pending
            if isinstance(r, dict) and isinstance(r.get("id"), str)]
        ids = {r["id"] for r in self._pending}
        self._handled &= ids
        try:
            self._last_refresh_ts = float(self._clock())
        except Exception:
            self._last_refresh_ts = None
        self._sync()

    # ---- 队列同步 ----
    def _sync(self) -> None:
        visible = [r for r in self._pending if r["id"] not in self._handled]
        if self._current is not None:
            still = any(
                r["id"] == self._current["id"]
                and r.get("nonce") == self._current.get("nonce")
                for r in visible)
            if not still:
                self._respond_quiet(self._current, "defer")
                self._handled.add(self._current["id"])
                self._current = None
                self._shown_key = None
        if self._current is None:
            if not visible:
                self._destroy_panel()
                return
            self._current = visible[0]
        if not self._ensure_panel():
            return
        index = 1
        for pos, req in enumerate(visible, 1):
            if req["id"] == self._current["id"]:
                index = pos
                break
        total = max(1, len(visible))
        key = (self._current["id"], self._current.get("nonce"), index, total)
        if key != self._shown_key:
            self._shown_key = key
            self._panel.show(self._current, index, total)
        self._position_panel()
        self._claim_taskbar()

    def _style_name(self) -> str:
        """当前样式名（由 style_getter 读取；异常 / 缺省回退 PowerShell 蓝）。"""
        if self._style_getter is None:
            return ps.DEFAULT_STYLE
        try:
            return ps.normalize_style_name(self._style_getter())
        except Exception:
            return ps.DEFAULT_STYLE

    def _modal_master(self):
        """面板应挂的 master：应用内有 Toplevel 持 grab（如设置窗）时取它（保证可点击），
        否则取 root；面板自身不算模态。"""
        return window_policy.modal_toplevel(self._root, exclude=self._panel) or self._root

    def _ensure_panel(self) -> bool:
        """确保面板存在且样式与当前模态 master 一致（样式或 grab 窗口变化时重建）。"""
        style = self._style_name()
        master = self._modal_master()
        if self._panel is not None and self._panel.exists():
            if (getattr(self._panel, "_style", ps.DEFAULT_STYLE) == style
                    and self._panel.master is master):
                return True
            self._destroy_panel()
        self._panel = None
        self._shown_key = None
        try:
            self._panel = ui.PermissionConfirmPanel(
                master, self._on_decision, style=style)
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            self._panel = None
            return False
        return True

    def _position_panel(self) -> None:
        panel, pet = self._panel, self._pet()
        if panel is None or not self._pet_alive(pet):
            return
        try:
            pet_x = int(pet.winfo_rootx())
            pet_y = int(pet.winfo_rooty())
            pet_w = int(pet.winfo_width())
            pet_h = int(pet.winfo_height())
            screen_w = int(self._root.winfo_screenwidth())
            screen_h = int(self._root.winfo_screenheight())
            panel.update_idletasks()
            if hasattr(panel, "layout_height"):
                panel_h = max(int(panel.layout_height()), 1)
            else:
                panel_h = max(int(panel.winfo_reqheight()), 1)
            x, y = ui._panel_position(pet_x, pet_y, pet_w, pet_h,
                                      panel.WIDTH, panel_h, screen_w, screen_h)
            panel.update_position(x, y, panel_h)
        except Exception:
            pass

    # ---- 决定 ----
    def _on_decision(self, decision: str, answers: dict | None = None,
                     always: bool = False) -> None:
        if self._busy or self._destroyed or self._current is None:
            return
        if decision not in DECISIONS:
            return
        req = self._current
        always = (bool(always) and decision == "allow"
                  and req.get("kind", "permission") == "permission")
        self._busy = True
        if self._panel is not None and self._panel.exists():
            self._panel.set_busy(True)
        try:
            ok = bool(self._respond(req, decision, answers, always=always))
            err = ""
        except Exception as exc:
            ok, err = False, f"{type(exc).__name__}: {exc}"
        finally:
            self._busy = False
        if ok:
            self._error = ""
            self._handled.add(req["id"])
            self._current = None
            self._shown_key = None
            if self._panel is not None and self._panel.exists():
                self._panel.set_busy(False)
            try:
                self.refresh()
            except Exception as exc:
                self._error = f"{type(exc).__name__}: {exc}"
            return
        self._error = err or "写入决定失败，请重试或交给 Claude Code 原生确认框"
        if self._panel is not None and self._panel.exists():
            self._panel.set_busy(False)
            self._panel.set_error(self._error)

    def _defer_current(self) -> None:
        req, self._current = self._current, None
        self._shown_key = None
        if req is not None and self._respond_quiet(req, "defer"):
            self._handled.add(req["id"])

    def _respond_quiet(self, req: dict, decision: str) -> bool:
        try:
            return bool(self._respond(req, decision, None, always=False))
        except Exception:
            return False

    # ---- 定时跟随 ----
    def _schedule_tick(self, delay_ms: int | None = None) -> None:
        if self._destroyed or self._suspended:
            return
        delay = self._tick_ms if delay_ms is None else delay_ms
        try:
            self._tick_id = self._root.after(max(1, int(delay)), self._tick)
        except Exception:
            self._tick_id = None

    def _cancel_tick(self) -> None:
        if self._tick_id is None:
            return
        try:
            self._root.after_cancel(self._tick_id)
        except Exception:
            pass
        self._tick_id = None

    def _refresh_due(self) -> bool:
        """距上次刷新是否已到 REFRESH_MS（时钟异常时按到期处理）。"""
        if self._last_refresh_ts is None:
            return True
        try:
            elapsed = float(self._clock()) - self._last_refresh_ts
        except Exception:
            return True
        return elapsed < 0.0 or elapsed >= self._refresh_ms

    def _tick(self) -> None:
        self._cancel_tick()
        if self._destroyed or self._suspended:
            return
        if not self._pet_alive(self._pet()):
            self.suspend("pet_closed")
            return
        has_panel = self._panel is not None and self._panel.exists()
        if not has_panel and self._current is None:
            # 无面板时队列由桥的每秒 poll 刷新，这里只慢速续约，避免高频 listdir
            self._schedule_tick(IDLE_TICK_MS)
            return
        try:
            modal_changed = has_panel and self._panel.master is not self._modal_master()
            if not has_panel or modal_changed or self._refresh_due():
                self.refresh()
            else:
                self._position_panel()
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
        self._schedule_tick(TICK_MS)

    # ---- 工具 ----
    def _pet(self):
        try:
            return self._pet_getter()
        except Exception:
            return None

    @staticmethod
    def _pet_alive(pet) -> bool:
        if pet is None or getattr(pet, "_closed", False):
            return False
        try:
            return bool(pet.winfo_exists()) and bool(pet.winfo_viewable())
        except Exception:
            return False

    def _destroy_panel(self) -> None:
        panel, self._panel = self._panel, None
        self._shown_key = None
        self._release_taskbar()
        if panel is not None:
            try:
                panel.close()
            except Exception:
                pass

    # ---- 任务栏按钮登记 ----
    def _claim_taskbar(self) -> None:
        """把当前面板登记到任务栏占位按钮（点击唤出、右键关闭交还原生框）。"""
        taskbar, panel = self._taskbar, self._panel
        claim = getattr(taskbar, "claim", None)
        if panel is None or not callable(claim):
            return
        try:
            title = str(panel.taskbar_title())
        except Exception:
            title = ""
        if self._claimed_panel is panel and self._claimed_title == title:
            return
        try:
            claim(panel, title=title,
                  activate=panel.reveal_from_taskbar,
                  close=panel.defer_from_taskbar)
        except Exception:
            return
        self._claimed_panel = panel
        self._claimed_title = title

    def _release_taskbar(self) -> None:
        owner, self._claimed_panel = self._claimed_panel, None
        self._claimed_title = None
        release = getattr(self._taskbar, "release", None)
        if owner is None or not callable(release):
            return
        try:
            release(owner)
        except Exception:
            pass


__all__ = [
    "TICK_MS",
    "IDLE_TICK_MS",
    "REFRESH_MS",
    "DECISIONS",
    "ConfirmController",
]