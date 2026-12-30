# -*- coding: utf-8 -*-
"""agent_confirm_ui 测试：定位纯函数 + 真实 Tk 面板冒烟（无显示环境自动跳过）。"""

from __future__ import annotations

import gc
import json
import os
import shutil
import tempfile
import time
import tkinter as tk
import unittest
from types import SimpleNamespace

import agent.agent_confirm_theme as ps
import agent.agent_confirm_ui as ui
import agent.agent_permission as agent_permission
from agent.agent_confirm_controller import ConfirmController


class PanelPositionTests(unittest.TestCase):
    def test_right_side_preferred(self):
        pos = ui._panel_position(100, 100, 200, 200, 380, 300, 1920, 1080)
        self.assertEqual(pos, (312, 50))

    def test_left_side_when_right_does_not_fit(self):
        pos = ui._panel_position(1700, 100, 200, 200, 380, 300, 1920, 1080)
        self.assertEqual(pos, (1308, 50))

    def test_above_when_neither_side_fits(self):
        pos = ui._panel_position(250, 400, 100, 100, 380, 300, 700, 900)
        self.assertEqual(pos, (110, 88))

    def test_below_when_above_does_not_fit(self):
        pos = ui._panel_position(250, 100, 100, 100, 380, 300, 700, 900)
        self.assertEqual(pos, (110, 212))

    def test_clamped_into_screen(self):
        pos = ui._panel_position(250, 200, 100, 100, 380, 300, 500, 400)
        self.assertEqual(pos, (112, 92))

    def test_top_left_corner_is_clamped(self):
        pos = ui._panel_position(0, 0, 100, 100, 380, 300, 1920, 1080)
        self.assertEqual(pos, (112, 8))


class FakeTaskbar:
    """记录确认面板的任务栏登记（claim/release）。"""

    def __init__(self):
        self.claimed = None
        self.claims = []
        self.released = []

    def claim(self, owner, *, title="", activate=None, close=None):
        self.claimed = SimpleNamespace(
            owner=owner, title=title, activate=activate, close=close)
        self.claims.append(self.claimed)
        return len(self.claims)

    def release(self, owner):
        if self.claimed is not None and self.claimed.owner is owner:
            self.claimed = None
        self.released.append(owner)
        return True


class TkPanelSmokeTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.tmp = tempfile.mkdtemp(prefix="momoyu-cui-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.inbox = agent_permission.AgentInbox(self.tmp)
        self.pet = tk.Toplevel(self.root)
        self.pet.geometry("200x150+300+300")
        self.pet.update()
        self.addCleanup(self._destroy_widget, self.pet)
        self.responded: list[tuple] = []
        self.always_calls: list[tuple[str, bool]] = []
        self.respond_ok = True

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()  # 主线程回收残留 Tk 引用环，避免其他线程 GC 触发 Tcl_AsyncDelete

    @staticmethod
    def _destroy_widget(widget):
        try:
            widget.destroy()
        except Exception:
            pass

    def _put_request(self, req_id: str = "r_12345678-abcd-ef01",
                     offset: float = -2.0, **extra) -> dict:
        now = time.time()
        req = {
            "v": 1, "id": req_id,
            "nonce": "0123456789abcdef0123456789abcdef",
            "created_ts": now + offset, "expires_ts": now + 300.0,
            "session": "abcdefgh-1234", "project": "proj-a",
            "tool_name": "Bash", "tool_use_id": "t1",
            "summary": "Bash · npm test", "detail": "npm test",
        }
        req.update(extra)
        directory = self.inbox.requests_dir()
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, req_id + ".json"), "w",
                  encoding="utf-8") as fh:
            json.dump(req, fh)
        return req

    def _put_plan(self, req_id: str = "r_plan0000-1", offset: float = -2.0) -> dict:
        return self._put_request(
            req_id, offset=offset, kind="plan", tool_name="ExitPlanMode",
            summary="ExitPlanMode · plan.md",
            detail="# 计划\n1. 改 A\n2. 改 B",
            plan="# 计划\n1. 改 A\n2. 改 B", planFilePath="/tmp/plan.md")

    @staticmethod
    def _question_defs() -> list[dict]:
        return [
            {"question": "选哪个方案？", "header": "方案", "multi_select": False,
             "options": [
                 {"label": "方案 A", "description": "先改 A"},
                 {"label": "方案 B", "description": "先改 B"},
             ]},
            {"question": "要哪些功能？", "header": "功能", "multi_select": True,
             "options": [
                 {"label": "甲", "description": ""},
                 {"label": "乙", "description": ""},
                 {"label": "丙", "description": ""},
             ]},
        ]

    def _put_question(self, req_id: str = "r_quest000-1",
                      offset: float = -2.0) -> dict:
        return self._put_request(
            req_id, offset=offset, kind="question", tool_name="AskUserQuestion",
            summary="AskUserQuestion · 2 个问题", detail="2 个问题",
            questions=self._question_defs())

    def _controller(self, respond=None, style_getter=None, taskbar=None):
        # always 与真实 AgentWatcher.respond_request 一致为 keyword-only：
        # 控制器若按位置传 always 会在这里抛 TypeError，挡住回归
        def default_respond(req, decision, answers=None, *, always=False):
            self.responded.append((req["id"], decision, answers))
            self.always_calls.append((req["id"], bool(always)))
            if not self.respond_ok:
                return False
            return self.inbox.respond(req, decision, answers, always=always)

        ctrl = ConfirmController(
            self.root, lambda: self.pet, self.inbox.pending,
            respond or default_respond, tick_ms=60, style_getter=style_getter,
            taskbar=taskbar)
        self.addCleanup(ctrl.destroy)
        return ctrl

    def _response(self, req_id: str) -> dict | None:
        path = self.inbox.response_path(req_id)
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def test_panel_shown_near_pet_and_allow_writes_response(self):
        ctrl = self._controller()
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertIsNotNone(panel)
        self.assertTrue(panel.exists())
        expected = ui._panel_position(
            self.pet.winfo_rootx(), self.pet.winfo_rooty(),
            self.pet.winfo_width(), self.pet.winfo_height(),
            panel.WIDTH, panel.layout_height(),
            self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self.assertLessEqual(abs(panel.winfo_x() - expected[0]), 2)
        self.assertLessEqual(abs(panel.winfo_y() - expected[1]), 2)
        self.assertIn("第 1 / 1 个", panel._queue_lbl.cget("text"))
        self.assertIn("proj-a", panel._sub_lbl.cget("text"))
        self.assertIn("abcdefgh", panel._sub_lbl.cget("text"))
        self.assertIn("Bash", panel._tool_lbl.cget("text"))
        self.assertIn("npm test", panel._summary_lbl.get("1.0", "end-1c"))
        self.assertEqual(panel._detail.get("1.0", "end-1c"), "npm test")
        panel._allow_btn.invoke()
        self.root.update()
        self.assertEqual(self.responded, [(req["id"], "allow", None)])
        self.assertEqual(self.always_calls, [(req["id"], False)])
        self.assertEqual(self._response(req["id"])["decision"], "allow")
        self.assertNotIn("answers", self._response(req["id"]))
        self.assertNotIn("always", self._response(req["id"]))
        self.assertIsNone(ctrl.current)
        self.assertIsNone(ctrl.panel)

    def test_escape_and_close_defer(self):
        ctrl = self._controller()
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertTrue(panel.bind("<Escape>"))
        panel.focus_force()
        self.root.update()
        panel.event_generate("<Escape>", when="now")
        self.root.update()
        self.assertEqual(self._response(req["id"])["decision"], "defer")
        self.assertIsNone(ctrl.panel)

    def test_deny_and_defer_buttons(self):
        ctrl = self._controller()
        req1 = self._put_request("r_deny0000-1")
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        ctrl.panel._deny_btn.invoke()
        self.root.update()
        self.assertEqual(self._response(req1["id"])["decision"], "deny")
        req2 = self._put_request("r_defer000-2")
        ctrl.refresh()
        self.root.update()
        ctrl.panel._defer_btn.invoke()
        self.root.update()
        self.assertEqual(self._response(req2["id"])["decision"], "defer")

    def test_write_failure_keeps_item_and_shows_error(self):
        ctrl = self._controller()
        self.respond_ok = False
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        panel._allow_btn.invoke()
        self.root.update()
        self.assertIsNotNone(ctrl.current)
        self.assertEqual(ctrl.current["id"], req["id"])
        self.assertTrue(panel.exists())
        self.assertIn("失败", panel._error_lbl.cget("text"))
        self.assertEqual(str(panel._allow_btn.cget("state")), "normal")
        self.assertIsNone(self._response(req["id"]))

    def test_pet_close_suspends_defers_and_destroys_panel(self):
        ctrl = self._controller()
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        self.assertIsNotNone(ctrl.panel)
        self.pet.destroy()
        ctrl._tick()
        self.root.update()
        self.assertEqual(self._response(req["id"])["decision"], "defer")
        self.assertIsNone(ctrl.panel)
        self.assertFalse(ctrl.active)

    def test_modal_grab_uses_grab_window_as_master(self):
        modal = tk.Toplevel(self.root)
        modal.geometry("300x200+50+50")
        modal.update()
        self.addCleanup(self._destroy_widget, modal)
        modal.grab_set()
        self.root.update()
        ctrl = self._controller()
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertIsNotNone(panel)
        self.assertIs(panel.master, modal)
        panel._allow_btn.invoke()
        self.root.update()
        self.assertEqual(self._response(req["id"])["decision"], "allow")
        try:
            modal.grab_release()
        except tk.TclError:
            pass

    def test_queue_fifo_and_badge(self):
        ctrl = self._controller()
        req1 = self._put_request("r_first000-1", offset=-5.0)
        req2 = self._put_request("r_second00-2", offset=-1.0)
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        self.assertEqual(ctrl.current["id"], req1["id"])
        self.assertIn("第 1 / 2 个", ctrl.panel._queue_lbl.cget("text"))
        ctrl.panel._allow_btn.invoke()
        self.root.update()
        self.assertEqual(ctrl.current["id"], req2["id"])
        self.assertIn("第 1 / 1 个", ctrl.panel._queue_lbl.cget("text"))
        ctrl.destroy()
        self.assertEqual(self._response(req2["id"])["decision"], "defer")
        self.assertIsNone(ctrl.panel)

    def test_disappeared_request_auto_advances(self):
        ctrl = self._controller()
        req1 = self._put_request("r_gone0000-1", offset=-5.0)
        req2 = self._put_request("r_alive000-2", offset=-1.0)
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        self.assertEqual(ctrl.current["id"], req1["id"])
        os.unlink(self.inbox.request_path(req1["id"]))
        ctrl.refresh()
        self.root.update()
        self.assertEqual(ctrl.current["id"], req2["id"])
        self.assertEqual(self._response(req1["id"])["decision"], "defer")
        self.assertIsNotNone(ctrl.panel)
        ctrl.destroy()

    def test_plan_panel_approve_writes_allow(self):
        ctrl = self._controller()
        req = self._put_plan()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertIsNotNone(panel)
        self.assertEqual(panel._title_lbl.cget("text"), ui.TITLE_PLAN_TEXT)
        self.assertIsNone(panel._allow_btn)
        self.assertIsNone(panel._always_btn)
        self.assertIsNotNone(panel._plan_body)
        panel._approve_btn.invoke()
        self.root.update()
        self.assertEqual(self.responded, [(req["id"], "allow", None)])
        data = self._response(req["id"])
        self.assertEqual(data["decision"], "allow")
        self.assertNotIn("answers", data)
        self.assertIsNone(ctrl.current)

    def test_plan_panel_reject_and_defer(self):
        ctrl = self._controller()
        req1 = self._put_plan("r_planrej-1")
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        ctrl.panel._reject_btn.invoke()
        self.root.update()
        self.assertEqual(self._response(req1["id"])["decision"], "deny")
        req2 = self._put_plan("r_plandef-2")
        ctrl.refresh()
        self.root.update()
        ctrl.panel._defer_btn.invoke()
        self.root.update()
        self.assertEqual(self._response(req2["id"])["decision"], "defer")

    def test_question_panel_requires_all_answers_then_submits(self):
        ctrl = self._controller()
        req = self._put_question()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertIsNotNone(panel)
        self.assertEqual(panel._title_lbl.cget("text"), ui.TITLE_QUESTION_TEXT)
        self.assertEqual(str(panel._submit_btn.cget("state")), "disabled")
        panel._submit_btn.invoke()
        self.root.update()
        self.assertEqual(self.responded, [])
        self.assertIsNone(self._response(req["id"]))
        body = panel._question_body
        states = body._states
        states[0]["var"].set("方案 B")
        body._notify()
        self.root.update()
        self.assertEqual(str(panel._submit_btn.cget("state")), "disabled")
        for label, var in states[1]["items"]:
            var.set(label in ("丙", "甲"))
        body._notify()
        self.root.update()
        self.assertEqual(str(panel._submit_btn.cget("state")), "normal")
        panel._submit_btn.invoke()
        self.root.update()
        expected = {"选哪个方案？": "方案 B", "要哪些功能？": "甲, 丙"}
        self.assertEqual(self.responded, [(req["id"], "allow", expected)])
        data = self._response(req["id"])
        self.assertEqual(data["decision"], "allow")
        self.assertEqual(data["answers"], expected)
        self.assertIsNone(ctrl.current)

    def test_question_panel_escape_and_defer_button_defer_without_answers(self):
        ctrl = self._controller()
        req1 = self._put_question("r_qesc000-1")
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        panel.focus_force()
        self.root.update()
        panel.event_generate("<Escape>", when="now")
        self.root.update()
        data = self._response(req1["id"])
        self.assertEqual(data["decision"], "defer")
        self.assertNotIn("answers", data)
        req2 = self._put_question("r_qdef000-2")
        ctrl.refresh()
        self.root.update()
        ctrl.panel._defer_btn.invoke()
        self.root.update()
        self.assertEqual(self._response(req2["id"])["decision"], "defer")

    def test_summary_renders_inline_markdown_but_detail_stays_raw(self):
        ctrl = self._controller()
        self._put_request(
            "r_md00000-1",
            summary="Bash · **npm test** 运行 `npm test`",
            detail="run `npm test` **raw** # not heading")
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        summary = panel._summary_lbl.get("1.0", "end-1c")
        self.assertIn("npm test", summary)
        self.assertNotIn("**", summary)
        self.assertNotIn("`", summary)
        ranges = panel._summary_lbl.tag_ranges("bold")
        self.assertTrue(ranges)
        self.assertTrue(panel._summary_lbl.tag_ranges("code"))
        self.assertEqual(panel._detail.get("1.0", "end-1c"),
                         "run `npm test` **raw** # not heading")

    def test_plan_renders_markdown_without_markers(self):
        ctrl = self._controller()
        self._put_request(
            "r_planmd-1", kind="plan", tool_name="ExitPlanMode",
            summary="ExitPlanMode · plan.md", detail="计划原文",
            plan="# 计划\n\n1. 改 A\n2. 改 B\n\n```python\nprint(1)\n```")
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        text = ctrl.panel._plan_body._text
        content = text.get("1.0", "end-1c")
        self.assertIn("计划", content)
        self.assertIn("改 A", content)
        self.assertNotIn("# ", content)
        self.assertNotIn("```", content)
        self.assertTrue(text.tag_ranges("h1"))
        self.assertTrue(text.tag_ranges("list0"))
        self.assertTrue(text.tag_ranges("codeblock"))

    def test_powershell_style_shell_and_buttons(self):
        ctrl = self._controller()
        self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertEqual(panel._prompt_lbl.cget("text"), "PS>")
        titles = [w.cget("text") for w in panel._titlebar.winfo_children()
                  if hasattr(w, "cget")]
        self.assertIn("Windows PowerShell", titles)
        self.assertEqual(panel._title_lbl.cget("text"), ui.TITLE_TEXT)
        self.assertEqual(panel._allow_btn.cget("text"), "[ 允许一次 ]")
        self.assertEqual(panel._deny_btn.cget("text"), "[ 拒绝 ]")
        self.assertIsNone(panel._always_btn)
        self.assertIs(panel._defer_btn.master, panel._btns2)
        self.assertEqual(set(panel._title_btns),
                         {"close", "minimize", "maximize"})

    def test_panel_styles_dark_light_and_invalid_fallback(self):
        for style, expected in (("dark", "dark"), ("light", "light"),
                                ("bogus", "powershell"), (None, "powershell")):
            panel = ui.PermissionConfirmPanel(
                self.root, lambda *a: None, style=style)
            self.addCleanup(self._destroy_widget, panel)
            pal = ps.get_palette(expected)
            self.assertEqual(panel._style, expected)
            self.assertEqual(panel._pal, pal)
            self.assertEqual(panel._prompt_lbl.cget("text"), pal.prompt_text)
            self.assertEqual(str(panel._prompt_lbl.cget("bg")), pal.bg)
            self.assertEqual(str(panel._error_lbl.cget("fg")), pal.error)
            titles = [w.cget("text") for w in panel._titlebar.winfo_children()
                      if hasattr(w, "cget")]
            self.assertIn(pal.title_text, titles)

    def test_controller_rebuilds_panel_when_style_changes(self):
        style = ["powershell"]
        ctrl = self._controller(style_getter=lambda: style[0])
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertEqual(panel._style, "powershell")
        style[0] = "dark"
        ctrl.refresh()
        self.root.update()
        self.assertIsNotNone(ctrl.panel)
        self.assertIsNot(ctrl.panel, panel)
        self.assertEqual(ctrl.panel._style, "dark")
        self.assertFalse(panel.exists())
        self.assertEqual(ctrl.current["id"], req["id"])
        style[0] = "nope"
        ctrl.refresh()
        self.root.update()
        self.assertEqual(ctrl.panel._style, "powershell")

    def test_default_size_matches_powershell_console(self):
        ctrl = self._controller()
        self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertEqual(panel.WIDTH, ui.PANEL_WIDTH)
        self.assertGreaterEqual(panel.WIDTH, 600)
        self.assertGreaterEqual(panel.layout_height(), ui.PANEL_MIN_HEIGHT)
        self.assertGreaterEqual(int(panel.winfo_height()), ui.PANEL_MIN_HEIGHT - 2)

    def test_maximize_fills_screen_and_restores(self):
        ctrl = self._controller()
        self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        panel._toggle_maximize()
        self.root.update()
        self.assertEqual(panel._win_state, "maximized")
        self.assertEqual(panel._title_btns["maximize"].cget("text"),
                         ui.agent_confirm_chrome.GLYPH_RESTORE)
        geo = panel.geometry()
        width, _, rest = geo.partition("x")
        self.assertEqual(int(width), int(self.root.winfo_screenwidth()))
        ctrl._position_panel()
        self.root.update()
        self.assertEqual(int(panel.geometry().partition("x")[0]),
                         int(self.root.winfo_screenwidth()))
        panel._toggle_maximize()
        self.root.update()
        self.assertEqual(panel._win_state, "normal")
        self.assertEqual(panel._title_btns["maximize"].cget("text"),
                         ui.agent_confirm_chrome.GLYPH_MAXIMIZE)
        ctrl._position_panel()
        self.root.update()
        self.assertEqual(int(panel.geometry().partition("x")[0]),
                         ui.PANEL_WIDTH)

    def test_minimize_collapses_to_titlebar_and_restores(self):
        ctrl = self._controller()
        self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        panel._toggle_minimize()
        self.root.update()
        self.assertEqual(panel._win_state, "minimized")
        self.assertEqual(panel._body.winfo_manager(), "")
        self.assertEqual(panel.layout_height(), panel._titlebar_height())
        ctrl._position_panel()
        self.root.update()
        self.assertEqual(int(panel.geometry().partition("x")[2].partition("+")[0]),
                         panel._titlebar_height())
        panel._toggle_minimize()
        self.root.update()
        self.assertEqual(panel._win_state, "normal")
        self.assertEqual(panel._body.winfo_manager(), "pack")
        ctrl._position_panel()
        self.root.update()
        self.assertGreaterEqual(int(panel.winfo_height()), ui.PANEL_MIN_HEIGHT - 2)

    def test_titlebar_close_button_defers(self):
        ctrl = self._controller()
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        panel._title_btns["close"].event_generate("<Button-1>", when="now")
        self.root.update()
        self.assertEqual(self._response(req["id"])["decision"], "defer")
        self.assertIsNone(ctrl.panel)

    def test_new_request_restores_minimized_panel(self):
        ctrl = self._controller()
        self._put_request("r_min0000-1", offset=-5.0)
        self._put_request("r_min0000-2", offset=-1.0)
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        panel._toggle_minimize()
        self.root.update()
        self.assertEqual(panel._win_state, "minimized")
        panel._deny_btn.invoke()
        self.root.update()
        self.assertEqual(panel._win_state, "normal")
        self.assertEqual(panel._body.winfo_manager(), "pack")
        self.assertEqual(ctrl.current["id"], "r_min0000-2")

    def test_always_allow_button_writes_always_true(self):
        suggestions = [{
            "type": "addRules",
            "rules": [{"toolName": "Bash", "ruleContent": "npm test"}],
            "behavior": "allow",
            "destination": "localSettings",
        }]
        ctrl = self._controller()
        req = self._put_request("r_always00-1", suggestions=suggestions)
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertIsNotNone(panel._always_btn)
        self.assertEqual(panel._always_btn.cget("text"), "[ 总是允许 ]")
        panel._always_btn.invoke()
        self.root.update()
        self.assertEqual(self.responded, [(req["id"], "allow", None)])
        self.assertEqual(self.always_calls, [(req["id"], True)])
        data = self._response(req["id"])
        self.assertEqual(data["decision"], "allow")
        self.assertTrue(data["always"])
        self.assertIsNone(ctrl.current)

    def test_question_panel_hides_always_button(self):
        ctrl = self._controller()
        self._put_question()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        self.assertIsNone(ctrl.panel._always_btn)

    def test_refresh_without_pending_creates_no_panel(self):
        ctrl = self._controller()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        self.assertIsNone(ctrl.panel)
        self.assertIsNone(ctrl.current)

    def test_idle_tick_does_not_scan_pending(self):
        scans = []
        ctrl = ConfirmController(
            self.root, lambda: self.pet,
            lambda: scans.append(1) or [], lambda r, d, a=None, *, w=False: True,
            tick_ms=60)
        self.addCleanup(ctrl.destroy)
        ctrl.resume()
        ctrl._tick()
        self.root.update()
        self.assertEqual(scans, [])
        self.assertIsNone(ctrl.panel)

    def test_panel_tick_refreshes_at_most_once_per_refresh_ms(self):
        scans = []
        now = [1000.0]

        def pending_getter():
            scans.append(1)
            return self.inbox.pending()

        self._put_request()
        ctrl = ConfirmController(
            self.root, lambda: self.pet, pending_getter,
            lambda r, d, a=None, *, w=False: self.inbox.respond(r, d, a, always=w),
            clock=lambda: now[0], tick_ms=60, refresh_ms=1000)
        self.addCleanup(ctrl.destroy)
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        self.assertIsNotNone(ctrl.panel)
        before = len(scans)
        self.assertGreaterEqual(before, 1)
        ctrl._tick()
        self.root.update()
        self.assertEqual(len(scans), before)  # 未到间隔：只重新定位
        self.assertIsNotNone(ctrl.panel)
        now[0] += 1000.0
        ctrl._tick()
        self.root.update()
        self.assertEqual(len(scans), before + 1)  # 到期才重新扫描
        self.assertIsNotNone(ctrl.panel)

    def test_taskbar_claim_and_reveal_keeps_custom_minimized_state(self):
        taskbar = FakeTaskbar()
        ctrl = self._controller(taskbar=taskbar)
        self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertIsNotNone(panel)
        self.assertIs(taskbar.claimed.owner, panel)
        self.assertEqual(taskbar.claimed.title, ui.TASKBAR_TITLES["permission"])
        self.assertEqual(panel.title(), ui.TASKBAR_TITLES["permission"])
        panel._toggle_minimize()
        self.root.update()
        self.assertEqual(panel._win_state, "minimized")
        taskbar.claimed.activate()
        self.root.update()
        self.assertTrue(panel.exists())
        self.assertEqual(panel._win_state, "minimized")
        self.assertIs(taskbar.claimed.owner, panel)

    def test_taskbar_close_defers_and_releases_claim(self):
        taskbar = FakeTaskbar()
        ctrl = self._controller(taskbar=taskbar)
        req = self._put_request()
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertIsNotNone(panel)
        taskbar.claimed.close()
        self.root.update()
        self.assertEqual(self._response(req["id"])["decision"], "defer")
        self.assertIsNone(ctrl.panel)
        self.assertIsNone(taskbar.claimed)
        self.assertIn(panel, taskbar.released)

    def test_taskbar_close_failure_keeps_panel_and_claim(self):
        taskbar = FakeTaskbar()
        ctrl = self._controller(taskbar=taskbar)
        self._put_request()
        self.respond_ok = False
        ctrl.resume()
        ctrl.refresh()
        self.root.update()
        panel = ctrl.panel
        self.assertIsNotNone(panel)
        taskbar.claimed.close()
        self.root.update()
        self.assertTrue(panel.exists())
        self.assertIs(taskbar.claimed.owner, panel)
        self.assertEqual(taskbar.released, [])
        self.assertIn("失败", panel._error_lbl.cget("text"))


if __name__ == "__main__":
    unittest.main()
