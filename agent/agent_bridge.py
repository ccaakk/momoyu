# -*- coding: utf-8 -*-
"""AI Agent 桥接：把观察器状态接到桌宠窗口与权限确认面板（UI 编排层）。

每次 poll：
1. 判断确认功能是否可用（enabled && confirm && 桌宠存在、未关闭、可见）；
2. 更新观察器的 UI 附着标志（决定是否写心跳）；
3. 轮询状态（多会话 + 权限协议）；
4. 可用时懒创建 ConfirmController 并刷新待确认队列，把已结束会话的待确认请求补 defer；
5. 不可用时挂起面板（当前请求 defer）并立即撤销心跳；
6. 同步桌宠常驻状态气泡，并在需要用户操作（waiting）时触发抖动提醒。

依赖 tkinter（经 agent_confirm_controller / agent_confirm_ui / agent_pet_ui），不 import
work_timer；UI 异常只记录到 ui_error，不影响状态推导与心跳逻辑。
"""

from __future__ import annotations

import time

import agent.agent_alert as agent_alert  # 等待确认提醒节奏（纯逻辑）
import agent.agent_confirm_controller as agent_confirm_controller  # 权限确认面板控制器（Tk 定时器 + 队列）
import agent.agent_pet_ui as agent_pet_ui  # 桌宠常驻气泡与抖动（Tk）
import agent.agent_sessions as agent_sessions  # 气泡文案（单 / 多会话汇总）
import agent.agent_watch as agent_watch  # 观察器（多会话状态 + 确认协议）

# 配置归一化沿用观察器（enabled / confirm）
DEFAULT_CONFIG = agent_watch.DEFAULT_CONFIG
clean_config = agent_watch.clean_config


class AgentBridge(agent_watch.AgentWatcher):
    """在 AgentWatcher 之上接入桌宠可见性、确认面板与心跳联动。"""

    def __init__(self, app, data_dir: str, cfg=None, *, ui_factory=None,
                 pet_ui_factory=None, home: str | None = None, clock=time.time):
        super().__init__(data_dir, cfg=cfg, home=home, clock=clock)
        self._app = app
        self._ui_factory = ui_factory
        self._pet_ui_factory = pet_ui_factory
        self._controller = None
        self._ui_error = ""
        self._pet_ui_error = ""
        self._pending: list[dict] = []
        self._pet_ui = None
        self._pet_ui_pet = None
        self._alert = agent_alert.WaitingAlert(clock=clock)

    # ---- 查询 ----
    def controller(self):
        """当前确认面板控制器（尚未创建时为 None）。"""
        return self._controller

    def status(self) -> dict:
        """在观察器状态上补充面板附着与 UI 错误信息。"""
        st = super().status()
        st["ui_error"] = self._ui_error or self._pet_ui_error
        st["panel_active"] = bool(
            self._controller is not None and self._controller.active)
        return st

    # ---- 桌宠可见性 ----
    def _pet(self):
        return getattr(self._app, "pet", None)

    @staticmethod
    def _pet_ready(pet) -> bool:
        """桌宠是否存在、未关闭且窗口可见。"""
        if pet is None or getattr(pet, "_closed", False):
            return False
        try:
            return bool(pet.winfo_exists()) and bool(pet.winfo_viewable())
        except Exception:
            return False

    def _confirm_active(self) -> bool:
        try:
            cfg = clean_config(self._cfg())
        except Exception:
            return False
        if not cfg["enabled"] or not cfg["confirm"]:
            return False
        return self._pet_ready(self._pet())

    # ---- 轮询 ----
    def poll(self) -> str:
        """轮询状态并同步确认面板 / 心跳 / 桌宠气泡与提醒；永不抛异常。"""
        active = self._confirm_active()
        self.set_ui_attached(active)
        state = super().poll()
        try:
            self._sync_ui(active)
        except Exception as exc:
            self._ui_error = f"{type(exc).__name__}: {exc}"
        try:
            self._sync_pet_ui()
        except Exception as exc:
            self._pet_ui_error = f"{type(exc).__name__}: {exc}"
        return state

    def _sync_ui(self, active: bool) -> None:
        """按确认功能是否可用，刷新队列或挂起面板。"""
        if not active:
            self._pending = []
            if self._controller is not None:
                try:
                    self._controller.suspend("inactive")
                except Exception as exc:
                    self._ui_error = f"{type(exc).__name__}: {exc}"
            return
        if self._controller is None:
            self._controller = self._make_controller()
        ctrl = self._controller
        if ctrl is None:
            return
        try:
            pending = self.pending_requests()
        except Exception:
            pending = []
        pending = self._defer_ended_requests(pending)
        self._pending = pending
        ctrl.resume()
        ctrl.refresh(pending)
        self._ui_error = ""

    def _defer_ended_requests(self, pending: list[dict]) -> list[dict]:
        """把所属会话已 SessionEnd 的待确认请求尽力 defer，不再展示。"""
        try:
            ended = set(self._store.ended_sessions())
        except Exception:
            return pending
        if not ended or not pending:
            return pending
        kept: list[dict] = []
        for req in pending:
            if req.get("session") in ended:
                try:
                    self.respond_request(req, "defer")
                except Exception:
                    pass
            else:
                kept.append(req)
        return kept

    def _style_getter(self) -> str:
        """确认面板当前样式名（读取配置 agent_watch.style，非法回退 PowerShell 蓝）。"""
        return clean_config(self._cfg()).get("style") or self.DEFAULT_CONFIG["style"]

    def _make_controller(self):
        """懒创建面板控制器（测试可注入 ui_factory）。"""
        if self._ui_factory is not None:
            return self._ui_factory(
                root=self._app.root, pet_getter=self._pet,
                pending_getter=self.pending_requests,
                respond=self.respond_request, style_getter=self._style_getter)
        root = getattr(self._app, "root", None)
        if root is None:
            return None
        return agent_confirm_controller.ConfirmController(
            root, self._pet, self.pending_requests, self.respond_request,
            style_getter=self._style_getter,
            taskbar=getattr(self._app, "_taskbar_presence", None))

    # ---- 桌宠气泡与提醒 ----
    def _panel_visible(self) -> bool:
        """确认面板当前是否在屏幕上（面板本身就是等待操作时的弹窗提醒）。"""
        ctrl = self._controller
        if ctrl is None:
            return False
        panel = getattr(ctrl, "panel", None)
        if panel is None:
            return False
        exists = getattr(panel, "exists", None)
        try:
            return bool(exists()) if callable(exists) else bool(panel)
        except Exception:
            return False

    def _make_pet_ui(self, pet):
        """创建桌宠表现对象（测试可注入 pet_ui_factory）。"""
        if self._pet_ui_factory is not None:
            return self._pet_ui_factory(pet)
        return agent_pet_ui.AgentPetUI(pet)

    def _sync_pet_ui(self) -> None:
        """同步桌宠常驻状态气泡与等待确认抖动提醒；桌宠不可用时复位。"""
        pet = self._pet()
        if not self._pet_ready(pet):
            self._pet_ui = None
            self._pet_ui_pet = None
            self._alert.reset()
            self._pet_ui_error = ""
            return
        if self._pet_ui is None or pet is not self._pet_ui_pet:
            self._pet_ui = self._make_pet_ui(pet)
            self._pet_ui_pet = pet
            if self._pet_ui is None:
                return
        text = agent_sessions.bubble_text(self.state, self.counts)
        try:
            now = float(self._clock())
        except Exception:
            now = None
        try:
            alert = bool(self._alert.update(
                self.state, now, panel_visible=self._panel_visible()))
        except Exception:
            alert = False
        self._pet_ui.sync(text, alert=alert)
        self._pet_ui_error = ""


__all__ = [
    "DEFAULT_CONFIG",
    "clean_config",
    "AgentBridge",
]
