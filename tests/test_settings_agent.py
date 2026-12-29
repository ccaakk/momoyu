# -*- coding: utf-8 -*-
"""settings_agent 测试：Agent 联动页只保留配置（开关 + 钩子），不设定时器、不展示实时状态。

真实 Tk 冒烟，无显示环境自动跳过；钩子状态相关函数全部 mock，绝不读写真实 ~/.claude/settings.json。
"""

from __future__ import annotations

import gc
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

import settings.settings_agent as settings_agent
import settings.settings_theme as theme


class _FakeDlg:
    """只提供 app 与标签容器；不提供 after，若页面尝试设定时器会直接报错。"""

    def __init__(self, app):
        self.app = app


class TkSettingsAgentTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无可用显示：{exc}")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        theme.setup_styles(self.root)
        self.frame = tk.Frame(self.root)
        self.frame.pack()
        patchers = {
            "find_node": mock.patch.object(
                settings_agent.agent_watch, "find_node",
                return_value="C:/node/node.exe"),
            "claude_settings_path": mock.patch.object(
                settings_agent.agent_watch, "claude_settings_path",
                return_value="C:/tmp/claude/settings.json"),
            "hooks_installed": mock.patch.object(
                settings_agent.agent_watch, "hooks_installed",
                return_value=False),
            "legacy_hooks_present": mock.patch.object(
                settings_agent.agent_watch, "legacy_hooks_present",
                return_value=False),
            "partial_hooks_present": mock.patch.object(
                settings_agent.agent_watch, "partial_hooks_present",
                return_value=False),
        }
        self.mocks = {}
        for key, patcher in patchers.items():
            self.mocks[key] = patcher.start()
            self.addCleanup(patcher.stop)

    def _destroy_root(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        gc.collect()  # 主线程回收残留 Tk 引用环，避免其他线程 GC 触发 Tcl_AsyncDelete

    def _make_dlg(self, cfg=None):
        app = SimpleNamespace(
            cfg=cfg if cfg is not None
            else {"agent_watch": {"enabled": True, "confirm": False}})
        dlg = _FakeDlg(app)
        settings_agent.build_agent_page(dlg, self.frame)
        return dlg

    def test_build_page_only_has_config_and_hooks(self):
        dlg = self._make_dlg()
        self.assertTrue(dlg.agent_enabled_var.get())
        self.assertFalse(dlg.agent_confirm_var.get())
        self.assertEqual(dlg.agent_style_var.get(), "powershell")
        for name in ("agent_state_lbl", "agent_source_lbl", "agent_age_lbl",
                     "agent_file_lbl", "agent_sessions_lbl",
                     "agent_session_list_lbl"):
            self.assertFalse(hasattr(dlg, name), name)
        self.assertTrue(hasattr(dlg, "agent_install_btn"))
        self.assertTrue(hasattr(dlg, "agent_uninstall_btn"))
        self.assertFalse(hasattr(settings_agent, "start_status_refresh"))
        self.assertFalse(hasattr(settings_agent, "refresh_agent_status"))
        self.assertFalse(hasattr(dlg, "after"))

    def test_build_page_defaults_when_cfg_missing(self):
        dlg = self._make_dlg(cfg={})
        self.assertFalse(dlg.agent_enabled_var.get())
        self.assertFalse(dlg.agent_confirm_var.get())
        self.assertEqual(dlg.agent_style_var.get(), "powershell")

    def test_style_var_reads_cfg_and_collect_fields_includes_style(self):
        dlg = self._make_dlg(cfg={"agent_watch": {
            "enabled": True, "confirm": True, "style": "dark"}})
        self.assertEqual(dlg.agent_style_var.get(), "dark")
        dlg.agent_style_var.set("light")
        self.assertEqual(dlg.agent_style_var.get(), "light")
        # 非法配置值也回退 PowerShell 蓝
        dlg2 = self._make_dlg(cfg={"agent_watch": {"style": "neon"}})
        self.assertEqual(dlg2.agent_style_var.get(), "powershell")

    def test_refresh_hooks_installed_state(self):
        dlg = self._make_dlg()
        self.mocks["hooks_installed"].return_value = True
        settings_agent.refresh_agent_hooks(dlg)
        self.assertIn("已安装", dlg.agent_hook_lbl.cget("text"))
        self.assertIn("PreToolUse", dlg.agent_hook_lbl.cget("text"))
        self.assertIn("六个事件", dlg.agent_hook_lbl.cget("text"))
        self.assertEqual(str(dlg.agent_install_btn.cget("state")), "disabled")
        self.assertEqual(str(dlg.agent_uninstall_btn.cget("state")), "normal")
        self.assertEqual(dlg.agent_settings_lbl.cget("text"),
                         "C:/tmp/claude/settings.json")
        self.assertIn("C:/node/node.exe", dlg.agent_node_lbl.cget("text"))

    def test_refresh_hooks_legacy_state(self):
        dlg = self._make_dlg()
        self.mocks["legacy_hooks_present"].return_value = True
        settings_agent.refresh_agent_hooks(dlg)
        self.assertIn("旧版 3 事件钩子", dlg.agent_hook_lbl.cget("text"))
        self.assertIn("6 个事件", dlg.agent_hook_lbl.cget("text"))
        self.assertEqual(str(dlg.agent_install_btn.cget("state")), "normal")
        self.assertEqual(str(dlg.agent_uninstall_btn.cget("state")), "normal")

    def test_refresh_hooks_partial_five_event_state(self):
        dlg = self._make_dlg()
        self.mocks["partial_hooks_present"].return_value = True
        settings_agent.refresh_agent_hooks(dlg)
        text = dlg.agent_hook_lbl.cget("text")
        self.assertIn("旧版钩子", text)
        self.assertIn("PreToolUse", text)
        self.assertEqual(str(dlg.agent_install_btn.cget("state")), "normal")
        self.assertEqual(str(dlg.agent_uninstall_btn.cget("state")), "normal")

    def test_page_hint_mentions_plan_and_question(self):
        dlg = self._make_dlg()
        hints = []
        stack = [self.frame]
        while stack:
            widget = stack.pop()
            stack.extend(widget.winfo_children())
            try:
                text = widget.cget("text")
            except (tk.TclError, AttributeError):
                continue
            if isinstance(text, str):
                hints.append(text)
        joined = "\n".join(hints)
        self.assertIn("ExitPlanMode", joined)
        self.assertIn("AskUserQuestion", joined)
        self.assertIn("允许一次", joined)
        self.assertIn("总是允许", joined)
        self.assertIn("PowerShell", joined)
        self.assertNotIn("始终走原生界面", joined)

    def test_refresh_hooks_not_installed_without_node(self):
        dlg = self._make_dlg()
        self.mocks["find_node"].return_value = ""
        settings_agent.refresh_agent_hooks(dlg)
        self.assertIn("未找到 Node.js", dlg.agent_node_lbl.cget("text"))
        self.assertIn("未安装（可选）", dlg.agent_hook_lbl.cget("text"))
        self.assertEqual(str(dlg.agent_install_btn.cget("state")), "disabled")
        self.assertEqual(str(dlg.agent_uninstall_btn.cget("state")), "disabled")

    def test_refresh_hooks_tolerates_destroyed_widgets(self):
        dlg = self._make_dlg()
        self.frame.destroy()
        settings_agent.refresh_agent_hooks(dlg)

    def test_collect_fields_includes_agent_style(self):
        import settings.settings_dialog as settings_dialog

        class _Var:
            def __init__(self, value=""):
                self._value = value

            def get(self):
                return self._value

        class _CollectDlg:
            def __init__(self):
                self.weekend_var = _Var("双休")
                self.mode_var = _Var("月薪")
                self.agent_enabled_var = _Var(True)
                self.agent_confirm_var = _Var(True)
                self.agent_style_var = _Var("light")

            def __getattr__(self, _name):
                return _Var("")

        fields = settings_dialog.collect_fields(_CollectDlg())
        self.assertEqual(fields["agent_watch"],
                         {"enabled": True, "confirm": True, "style": "light"})


if __name__ == "__main__":
    unittest.main()
