# -*- coding: utf-8 -*-
"""agent_hooks 单元测试：钩子安装 / 卸载与脚本安全断言。

全部使用临时目录与临时 settings.json，绝不触碰真实 ~/.claude/settings.json。
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import agent.agent_hooks as agent_hooks
import agent.agent_state as agent_state


class HookInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="momoyu-ah-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.data)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": ""})
        env.start()
        self.addCleanup(env.stop)
        self.settings = os.path.join(self.home, ".claude", "settings.json")
        p1 = mock.patch.object(agent_hooks, "find_node",
                               return_value=r"C:\nodejs\node.exe")
        p1.start()
        self.addCleanup(p1.stop)

    def _read(self, path: str) -> dict:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def _write_settings(self, data) -> None:
        os.makedirs(os.path.dirname(self.settings), exist_ok=True)
        with open(self.settings, "w", encoding="utf-8") as fh:
            if isinstance(data, str):
                fh.write(data)
            else:
                json.dump(data, fh)

    def test_install_from_scratch(self):
        self.assertFalse(agent_hooks.hooks_installed(self.settings))
        ok, msg = agent_hooks.install_hooks(self.settings, self.data)
        self.assertTrue(ok, msg)
        self.assertTrue(agent_hooks.hooks_installed(self.settings))
        data = self._read(self.settings)
        confirm_dir = os.path.join(self.data, "agent_confirm")
        for event in agent_state.INSTALLED_HOOK_EVENTS:
            entries = data["hooks"][event]
            self.assertEqual(len(entries), 1)
            hook = entries[0]["hooks"][0]
            cmd = hook["command"]
            self.assertIn(agent_state.HOOK_MARKER, cmd)
            self.assertIn(f'"{event}"', cmd)
            self.assertIn(agent_hooks.EVENTS_FILE_NAME, cmd)
            self.assertEqual(hook["timeout"],
                             agent_state.HOOK_EVENT_TIMEOUTS[event])
            if event in agent_hooks.CONFIRM_HOOK_EVENTS:
                self.assertIn(f'"{confirm_dir}"', cmd)
                self.assertTrue(cmd.endswith('"540"'), event)
                self.assertEqual(hook["timeout"], 600, event)
            else:
                self.assertNotIn("agent_confirm", cmd)
                self.assertEqual(hook["timeout"], 5)
            if event == "PreToolUse":
                self.assertEqual(entries[0].get("matcher"),
                                 agent_hooks.PRETOOL_MATCHER)
            else:
                self.assertNotIn("matcher", entries[0])
        script = os.path.join(self.data, agent_state.HOOK_MARKER)
        with open(script, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), agent_hooks.HOOK_SCRIPT)
        # 新建场景不产生备份文件
        self.assertFalse(os.path.exists(self.settings + ".momoyu.bak"))

    def test_first_backup_and_preserves_other_settings(self):
        original = {"model": "opus", "permissions": {"allow": ["Bash"]},
                    "hooks": {"PreToolUse": [{"hooks": [
                        {"type": "command", "command": "echo pre"}]}]}}
        self._write_settings(original)
        with open(self.settings, "rb") as fh:
            before = fh.read()
        ok, msg = agent_hooks.install_hooks(self.settings, self.data)
        self.assertTrue(ok, msg)
        with open(self.settings + ".momoyu.bak", "rb") as fh:
            self.assertEqual(fh.read(), before)
        data = self._read(self.settings)
        self.assertEqual(data["model"], "opus")
        self.assertEqual(data["permissions"], {"allow": ["Bash"]})
        pre_entries = data["hooks"]["PreToolUse"]
        self.assertIn(original["hooks"]["PreToolUse"][0], pre_entries)
        self.assertEqual(len(pre_entries), 2)

    def test_install_is_idempotent(self):
        agent_hooks.install_hooks(self.settings, self.data)
        with open(self.settings, "rb") as fh:
            first = fh.read()
        agent_hooks.install_hooks(self.settings, self.data)
        with open(self.settings, "rb") as fh:
            second = fh.read()
        self.assertEqual(first, second)
        data = self._read(self.settings)
        for event in agent_state.INSTALLED_HOOK_EVENTS:
            self.assertEqual(len(data["hooks"][event]), 1)

    def test_install_keeps_foreign_command_in_same_event(self):
        foreign = {"type": "command", "command": "echo foreign"}
        self._write_settings({"hooks": {
            "Notification": [{"hooks": [foreign]}]}})
        agent_hooks.install_hooks(self.settings, self.data)
        entries = self._read(self.settings)["hooks"]["Notification"]
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["hooks"][0], foreign)

    def test_install_keeps_backup_when_already_exists(self):
        self._write_settings({"model": "a"})
        with open(self.settings + ".momoyu.bak", "w", encoding="utf-8") as fh:
            fh.write("keep-me")
        agent_hooks.install_hooks(self.settings, self.data)
        with open(self.settings + ".momoyu.bak", encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "keep-me")

    def test_corrupt_settings_not_overwritten(self):
        self._write_settings("{broken json")
        ok, msg = agent_hooks.install_hooks(self.settings, self.data)
        self.assertFalse(ok)
        self.assertIn("无法解析", msg)
        with open(self.settings, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{broken json")

    def test_non_dict_settings_and_hooks_rejected(self):
        self._write_settings([1, 2, 3])
        ok, msg = agent_hooks.install_hooks(self.settings, self.data)
        self.assertFalse(ok)
        self.assertIn("JSON 对象", msg)
        self._write_settings({"hooks": ["bad"]})
        ok, msg = agent_hooks.install_hooks(self.settings, self.data)
        self.assertFalse(ok)
        self.assertIn("hooks", msg)
        self.assertEqual(self._read(self.settings), {"hooks": ["bad"]})

    def test_missing_node_refuses_without_touching_file(self):
        self._write_settings({"model": "a"})
        with mock.patch.object(agent_hooks, "find_node", return_value=None):
            ok, msg = agent_hooks.install_hooks(self.settings, self.data)
        self.assertFalse(ok)
        self.assertIn("Node.js", msg)
        self.assertEqual(self._read(self.settings), {"model": "a"})
        self.assertFalse(os.path.exists(
            os.path.join(self.data, agent_state.HOOK_MARKER)))

    def test_uninstall_restores_original_settings(self):
        original = {"model": "opus", "hooks": {"PreToolUse": [{"hooks": [
            {"type": "command", "command": "echo pre"}]}]}}
        self._write_settings(original)
        agent_hooks.install_hooks(self.settings, self.data)
        ok, msg = agent_hooks.uninstall_hooks(self.settings)
        self.assertTrue(ok, msg)
        self.assertFalse(agent_hooks.hooks_installed(self.settings))
        self.assertEqual(self._read(self.settings), original)

    def test_uninstall_removes_empty_hooks_key(self):
        agent_hooks.install_hooks(self.settings, self.data)
        ok, _msg = agent_hooks.uninstall_hooks(self.settings)
        self.assertTrue(ok)
        self.assertEqual(self._read(self.settings), {})

    def test_uninstall_keeps_foreign_commands(self):
        foreign = {"type": "command", "command": "echo foreign"}
        self._write_settings({"hooks": {"Stop": [{"hooks": [foreign]}]}})
        agent_hooks.install_hooks(self.settings, self.data)
        data = self._read(self.settings)
        self.assertEqual(len(data["hooks"]["Stop"]), 2)
        ok, _msg = agent_hooks.uninstall_hooks(self.settings)
        self.assertTrue(ok)
        data = self._read(self.settings)
        self.assertEqual(data["hooks"], {"Stop": [{"hooks": [foreign]}]})

    def test_uninstall_shares_group_keeps_foreign_item(self):
        self._write_settings({})
        agent_hooks.install_hooks(self.settings, self.data)
        data = self._read(self.settings)
        foreign = {"type": "command", "command": "echo foreign"}
        data["hooks"]["Stop"][0]["hooks"].append(foreign)
        self._write_settings(data)
        agent_hooks.uninstall_hooks(self.settings)
        data = self._read(self.settings)
        self.assertEqual(data["hooks"]["Stop"], [{"hooks": [foreign]}])

    def test_uninstall_noop_cases(self):
        ok, msg = agent_hooks.uninstall_hooks(self.settings)
        self.assertTrue(ok)
        self.assertIn("无需卸载", msg)
        self._write_settings({"model": "a"})
        ok, msg = agent_hooks.uninstall_hooks(self.settings)
        self.assertTrue(ok)
        self.assertIn("没有安装过", msg)
        self.assertEqual(self._read(self.settings), {"model": "a"})

    def test_hooks_installed_partial_is_false(self):
        agent_hooks.install_hooks(self.settings, self.data)
        data = self._read(self.settings)
        data["hooks"].pop("Stop")
        self._write_settings(data)
        self.assertFalse(agent_hooks.hooks_installed(self.settings))
        self.assertTrue(agent_hooks.partial_hooks_present(self.settings))

    def test_pretool_without_matcher_is_incomplete(self):
        agent_hooks.install_hooks(self.settings, self.data)
        data = self._read(self.settings)
        data["hooks"]["PreToolUse"][0].pop("matcher")
        self._write_settings(data)
        self.assertFalse(agent_hooks.hooks_installed(self.settings))
        self.assertTrue(agent_hooks.partial_hooks_present(self.settings))
        ok, msg = agent_hooks.install_hooks(self.settings, self.data)
        self.assertTrue(ok, msg)
        self.assertTrue(agent_hooks.hooks_installed(self.settings))
        self.assertEqual(
            self._read(self.settings)["hooks"]["PreToolUse"][0]["matcher"],
            agent_hooks.PRETOOL_MATCHER)

    def test_old_pretool_matcher_is_incomplete_and_upgrades(self):
        agent_hooks.install_hooks(self.settings, self.data)
        data = self._read(self.settings)
        data["hooks"]["PreToolUse"][0]["matcher"] = "AskUserQuestion|ExitPlanMode"
        self._write_settings(data)
        self.assertFalse(agent_hooks.hooks_installed(self.settings))
        self.assertTrue(agent_hooks.partial_hooks_present(self.settings))
        ok, msg = agent_hooks.install_hooks(self.settings, self.data)
        self.assertTrue(ok, msg)
        self.assertTrue(agent_hooks.hooks_installed(self.settings))
        entries = self._read(self.settings)["hooks"]["PreToolUse"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["matcher"], "AskUserQuestion")

    def test_partial_hooks_present_false_when_clean_or_foreign_only(self):
        self.assertFalse(agent_hooks.partial_hooks_present(self.settings))
        self._write_settings({"hooks": {"PreToolUse": [{"hooks": [
            {"type": "command", "command": "echo foreign"}]}]}})
        self.assertFalse(agent_hooks.partial_hooks_present(self.settings))
        self.assertFalse(agent_hooks.hooks_installed(self.settings))

    def test_old_three_event_install_is_incomplete_and_upgrades(self):
        marker = agent_state.HOOK_MARKER
        old_hooks = {}
        for event in ("UserPromptSubmit", "Notification", "Stop"):
            cmd = f'"node" "C:\\d\\{marker}" "{event}" "C:\\d\\e.jsonl"'
            old_hooks[event] = [{"hooks": [
                {"type": "command", "command": cmd, "timeout": 5}]}]
        self._write_settings({"model": "opus", "hooks": old_hooks})
        self.assertFalse(agent_hooks.hooks_installed(self.settings))
        ok, msg = agent_hooks.install_hooks(self.settings, self.data)
        self.assertTrue(ok, msg)
        self.assertTrue(agent_hooks.hooks_installed(self.settings))
        data = self._read(self.settings)
        self.assertEqual(data["model"], "opus")
        for event in agent_state.INSTALLED_HOOK_EVENTS:
            self.assertEqual(len(data["hooks"][event]), 1)
            cmd = data["hooks"][event][0]["hooks"][0]["command"]
            self.assertIn(f'"{event}"', cmd)
        # 首次修改前备份的是升级前的旧内容
        backup = self._read(self.settings + ".momoyu.bak")
        self.assertEqual(backup["hooks"], old_hooks)

    def test_hook_command_quotes_every_argument(self):
        cmd = agent_hooks.hook_command(
            r"C:\Program Files\node\node.exe",
            r"D:\my data\momoyu-agent-hook.mjs",
            "Stop", r"D:\my data\events.jsonl")
        self.assertEqual(
            cmd,
            r'"C:\Program Files\node\node.exe" "D:\my data\momoyu-agent-hook.mjs"'
            r' "Stop" "D:\my data\events.jsonl"')
        cmd = agent_hooks.hook_command(
            "node", "hook.mjs", "PermissionRequest", "events.jsonl",
            confirm_dir=r"D:\my data\agent_confirm")
        self.assertEqual(
            cmd,
            '"node" "hook.mjs" "PermissionRequest" "events.jsonl" '
            r'"D:\my data\agent_confirm" "540"')
        cmd = agent_hooks.hook_command(
            "node", "hook.mjs", "PermissionRequest", "events.jsonl",
            confirm_dir="c", wait_s=30)
        self.assertTrue(cmd.endswith('"30"'))
        cmd = agent_hooks.hook_command(
            "node", "hook.mjs", "PreToolUse", "events.jsonl",
            confirm_dir=r"D:\my data\agent_confirm")
        self.assertIn('"PreToolUse"', cmd)
        self.assertTrue(cmd.endswith('"540"'))

    def test_no_temp_files_left_behind(self):
        self._write_settings({"model": "a"})
        agent_hooks.install_hooks(self.settings, self.data)
        agent_hooks.uninstall_hooks(self.settings)
        leftovers = [n for n in os.listdir(os.path.dirname(self.settings))
                     if n.startswith(".momoyu-")]
        self.assertEqual(leftovers, [])

    def test_script_uses_only_builtin_modules_and_no_console(self):
        script = agent_hooks.HOOK_SCRIPT
        for token in ("node:fs", "node:path", "node:crypto",
                      "process.exit(0)", "writeSync(1",
                      "hookSpecificOutput", "PermissionRequest",
                      "PermissionResolved", "PreToolUse", "updatedInput",
                      "permissionDecision", "permissionDecisionReason",
                      "permission_suggestions", "updatedPermissions",
                      "AskUserQuestion", "ExitPlanMode",
                      "***", "Bearer ***"):
            self.assertIn(token, script)
        for forbidden in ("console.log", "console.error",
                          "node:http", "node:https", "node:net", "fetch(",
                          "require("):
            self.assertNotIn(forbidden, script)


if __name__ == "__main__":
    unittest.main()
