# -*- coding: utf-8 -*-
"""agent_watch 单元测试（无 Tk / 无网络，只用临时目录）。"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import agent_state
import agent_watch

EPOCH = agent_state.parse_iso_ts("2026-12-29T05:33:10Z")


def _ts(offset: float = 0.0) -> str:
    dt = datetime.fromtimestamp(EPOCH + offset, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _user_line(offset: float = 0.0) -> str:
    return json.dumps({"type": "user", "timestamp": _ts(offset),
                       "message": {"role": "user", "content": "hi"}})


def _tool_line(offset: float = 0.0) -> str:
    return json.dumps({
        "type": "assistant", "timestamp": _ts(offset),
        "message": {"role": "assistant", "stop_reason": "tool_use",
                    "content": [{"type": "tool_use", "name": "Bash"}]}})


def _end_line(offset: float = 0.0) -> str:
    return json.dumps({
        "type": "assistant", "timestamp": _ts(offset),
        "message": {"role": "assistant", "stop_reason": "end_turn",
                    "content": [{"type": "text"}]}})


def _hook_line(offset: float = 0.0, event: str = "Notification") -> str:
    return json.dumps({"ts": EPOCH + offset, "event": event, "session": "s"})


class CleanConfigTests(unittest.TestCase):
    def test_valid_and_invalid(self):
        self.assertEqual(agent_watch.clean_config({"enabled": True}),
                         {"enabled": True})
        self.assertEqual(agent_watch.clean_config(
            {"enabled": False, "extra": 1}), {"enabled": False})
        for bad in (None, "x", [], {}, {"enabled": "yes"}, {"enabled": 1}):
            self.assertEqual(agent_watch.clean_config(bad), {"enabled": False})
        self.assertEqual(agent_watch.DEFAULT_CONFIG, {"enabled": False})


class PathTests(unittest.TestCase):
    def test_default_and_env_claude_dir(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": ""}):
            self.assertEqual(agent_watch.claude_dir(r"C:\h"), r"C:\h\.claude")
            self.assertEqual(agent_watch.claude_settings_path(r"C:\h"),
                             r"C:\h\.claude\settings.json")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": r"D:\cfg"}):
            self.assertEqual(agent_watch.claude_dir(r"C:\h"), r"D:\cfg")
            self.assertEqual(agent_watch.claude_settings_path(r"C:\h"),
                             r"D:\cfg\settings.json")

    def test_transcript_paths(self):
        tmp = tempfile.mkdtemp(prefix="momoyu-aw-")
        self.addCleanup(shutil.rmtree, tmp, True)
        home = os.path.join(tmp, "home")
        top = os.path.join(home, ".claude", "projects", "p1", "s1.jsonl")
        sub = os.path.join(home, ".claude", "projects", "p1", "s1",
                           "subagents", "agent-1.jsonl")
        other = os.path.join(home, ".claude", "projects", "p1", "note.txt")
        for path in (top, sub, other):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{}\n")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": ""}):
            found = agent_watch.transcript_paths(home)
        self.assertIn(top, found)
        self.assertIn(sub, found)
        self.assertNotIn(other, found)

    def test_transcript_paths_missing_dir_is_empty(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": ""}):
            self.assertEqual(
                agent_watch.transcript_paths(os.path.join(tempfile.gettempdir(),
                                                          "no-such-home-xyz")), [])


class ReadTailTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="momoyu-aw-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_small_file_all_lines(self):
        path = os.path.join(self.tmp, "a.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("line-1\nline-2\nline-3\n")
        self.assertEqual(agent_watch.read_tail(path), ["line-1", "line-2", "line-3"])

    def test_truncated_drops_partial_first_line(self):
        path = os.path.join(self.tmp, "a.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("aaaa\nbbbb\ncccc\n")
        # 从末尾 10 字节读："bbbb\ncccc\n" 的首行残片 bbbb 应被丢弃
        self.assertEqual(agent_watch.read_tail(path, max_bytes=10), ["cccc"])

    def test_empty_and_missing(self):
        path = os.path.join(self.tmp, "empty.jsonl")
        open(path, "w", encoding="utf-8").close()
        self.assertEqual(agent_watch.read_tail(path), [])
        with self.assertRaises(OSError):
            agent_watch.read_tail(os.path.join(self.tmp, "missing.jsonl"))


class ReadLastEventTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="momoyu-aw-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_skips_invalid_trailing_lines(self):
        path = os.path.join(self.tmp, "e.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(_hook_line(0, "Stop") + "\n{bad\n" + json.dumps(
                {"ts": EPOCH + 3, "event": "Unknown"}) + "\n")
        self.assertEqual(agent_watch.read_last_event(path), ("done", EPOCH))

    def test_missing_or_all_invalid(self):
        self.assertIsNone(agent_watch.read_last_event(
            os.path.join(self.tmp, "missing.jsonl")))
        path = os.path.join(self.tmp, "bad.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("not json\n{}\n")
        self.assertIsNone(agent_watch.read_last_event(path))


class _WatcherBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="momoyu-aw-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.data = os.path.join(self.tmp, "data")
        self.proj = os.path.join(self.home, ".claude", "projects", "proj-a")
        os.makedirs(self.data)
        os.makedirs(self.proj)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": ""})
        env.start()
        self.addCleanup(env.stop)
        self.now = EPOCH + 5.0

    def _watcher(self, cfg):
        return agent_watch.AgentWatcher(
            self.data, cfg=cfg, home=self.home, clock=lambda: self.now)

    def _write(self, name: str, lines: list[str], mode: str = "w") -> str:
        path = os.path.join(self.proj, name)
        with open(path, mode, encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in lines))
        return path

    def _events(self, lines: list[str]) -> str:
        path = os.path.join(self.data, agent_watch.EVENTS_FILE_NAME)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in lines))
        return path


class AgentWatcherTests(_WatcherBase):
    def test_disabled_returns_empty(self):
        self._write("s1.jsonl", [_user_line()])
        w = self._watcher({"enabled": False})
        self.assertEqual(w.poll(), "")
        self.assertEqual(w.state, "")
        self.assertEqual(w.status()["enabled"], False)

    def test_callable_config_enables_at_runtime(self):
        self._write("s1.jsonl", [_user_line()])
        cfg = {"enabled": False}
        w = self._watcher(lambda: cfg)
        self.assertEqual(w.poll(), "")
        cfg["enabled"] = True
        self.assertEqual(w.poll(), "thinking")
        cfg["enabled"] = False
        self.assertEqual(w.poll(), "")
        self.assertEqual(w.state, "")

    def test_transcript_states_sequence(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_user_line(0)])
        self.assertEqual(w.poll(), "thinking")
        self.assertEqual(w.source, "transcript")
        self.assertEqual(w.status()["file"], os.path.join(self.proj, "s1.jsonl"))
        self._write("s1.jsonl", [_tool_line(1)], mode="a")
        self.assertEqual(w.poll(), "working")
        self._write("s1.jsonl", [_end_line(2)], mode="a")
        self.assertEqual(w.poll(), "done")
        self.assertAlmostEqual(w.age_s, 3.0, places=3)

    def test_incremental_offset_advances(self):
        w = self._watcher({"enabled": True})
        path = self._write("s1.jsonl", [_user_line(0)])
        self.assertEqual(w.poll(), "thinking")
        self.assertEqual(w._tr["offset"], os.path.getsize(path))
        self._write("s1.jsonl", [_tool_line(1)], mode="a")
        self.assertEqual(w.poll(), "working")
        self.assertEqual(w._tr["offset"], os.path.getsize(path))

    def test_partial_trailing_line_waits_for_newline(self):
        w = self._watcher({"enabled": True})
        path = os.path.join(self.proj, "s1.jsonl")
        line = _user_line(0)
        half = len(line) // 2
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(line[:half])
        self.assertEqual(w.poll(), "")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line[half:] + "\n")
        self.assertEqual(w.poll(), "thinking")

    def test_file_shrinks_resets_and_rereads(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_user_line(0), _tool_line(1), _end_line(2)])
        self.assertEqual(w.poll(), "done")
        self._write("s1.jsonl", [_user_line(3)])
        self.assertEqual(w.poll(), "thinking")

    def test_newest_file_wins(self):
        w = self._watcher({"enabled": True})
        old = self._write("old.jsonl", [_end_line(0)])
        new = self._write("new.jsonl", [_user_line(1)])
        os.utime(old, (1000, 1000))
        os.utime(new, (2000, 2000))
        self.assertEqual(w.poll(), "thinking")
        self.assertEqual(w.file, new)
        os.utime(old, (3000, 3000))
        self.assertEqual(w.poll(), "done")

    def test_ttl_expiry(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_end_line(0)])
        self.assertEqual(w.poll(), "done")
        self.now = EPOCH + agent_state.DONE_TTL_S + 10
        self.assertEqual(w.poll(), "")
        self.assertEqual(w.source, "")
        self.assertIsNone(w.age_s)

    def test_future_transcript_ts_rejected(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_user_line(120)])
        self.assertEqual(w.poll(), "")

    def test_hook_event_used(self):
        w = self._watcher({"enabled": True})
        self._events([_hook_line(0, "Notification")])
        self.assertEqual(w.poll(), "waiting")
        self.assertEqual(w.source, "hook")

    def test_newer_hook_wins_and_older_transcript_still_fresh(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_tool_line(0)])
        self._events([_hook_line(2, "Stop")])
        self.assertEqual(w.poll(), "done")
        self.assertEqual(w.source, "hook")
        # 钩子事件过期后回到仍在 TTL 内的 transcript 状态
        self.now = EPOCH + agent_state.DONE_TTL_S + 5
        self.assertEqual(w.poll(), "working")
        self.assertEqual(w.source, "transcript")

    def test_corrupt_lines_tolerated(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", ["not json", "[]", "{}", _user_line(0)])
        self.assertEqual(w.poll(), "thinking")
        self.assertEqual(w.error, "")

    def test_events_file_truncated(self):
        w = self._watcher({"enabled": True})
        lines = [_hook_line(0, "Stop")] * 120
        self._events(lines)
        with mock.patch.object(agent_watch, "EVENTS_MAX_BYTES", 4096), \
                mock.patch.object(agent_watch, "EVENTS_KEEP_LINES", 20):
            self.assertEqual(w.poll(), "done")
        kept = agent_watch.read_tail(os.path.join(self.data,
                                                  agent_watch.EVENTS_FILE_NAME))
        self.assertEqual(len(kept), 20)

    def test_no_files_returns_empty(self):
        w = self._watcher({"enabled": True})
        self.assertEqual(w.poll(), "")
        self.assertEqual(w.status()["state"], "")

    def test_poll_never_raises(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_user_line(0)])

        def boom():
            raise RuntimeError("clock broke")

        w._clock = boom
        self.assertEqual(w.poll(), "")
        self.assertIn("RuntimeError", w.error)
        self.assertEqual(w.state, "")

    def test_status_dict(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_user_line(0)])
        w.poll()
        st = w.status()
        self.assertEqual(st["enabled"], True)
        self.assertEqual(st["state"], "thinking")
        self.assertEqual(st["source"], "transcript")
        self.assertAlmostEqual(st["age_s"], 5.0, places=3)
        self.assertEqual(st["error"], "")
        self.assertEqual(w.events_path(),
                         os.path.join(self.data, agent_watch.EVENTS_FILE_NAME))
        self.assertTrue(w.script_path().endswith(agent_state.HOOK_MARKER))


class HookInstallTests(_WatcherBase):
    def setUp(self):
        super().setUp()
        self.settings = agent_watch.claude_settings_path(self.home)
        p1 = mock.patch.object(agent_watch, "find_node",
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
        self.assertFalse(agent_watch.hooks_installed(self.settings))
        ok, msg = agent_watch.install_hooks(self.settings, self.data)
        self.assertTrue(ok, msg)
        self.assertTrue(agent_watch.hooks_installed(self.settings))
        data = self._read(self.settings)
        for event in agent_state.HOOK_EVENTS:
            entries = data["hooks"][event]
            self.assertEqual(len(entries), 1)
            cmd = entries[0]["hooks"][0]["command"]
            self.assertIn(agent_state.HOOK_MARKER, cmd)
            self.assertIn(event, cmd)
            self.assertIn(agent_watch.EVENTS_FILE_NAME, cmd)
        script = os.path.join(self.data, agent_state.HOOK_MARKER)
        with open(script, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), agent_watch.HOOK_SCRIPT)
        # 新建场景不产生备份文件
        self.assertFalse(os.path.exists(self.settings + ".momoyu.bak"))

    def test_first_backup_and_preserves_other_settings(self):
        original = {"model": "opus", "permissions": {"allow": ["Bash"]},
                    "hooks": {"PreToolUse": [{"hooks": [
                        {"type": "command", "command": "echo pre"}]}]}}
        self._write_settings(original)
        with open(self.settings, "rb") as fh:
            before = fh.read()
        ok, msg = agent_watch.install_hooks(self.settings, self.data)
        self.assertTrue(ok, msg)
        with open(self.settings + ".momoyu.bak", "rb") as fh:
            self.assertEqual(fh.read(), before)
        data = self._read(self.settings)
        self.assertEqual(data["model"], "opus")
        self.assertEqual(data["permissions"], {"allow": ["Bash"]})
        self.assertEqual(data["hooks"]["PreToolUse"],
                         original["hooks"]["PreToolUse"])

    def test_install_is_idempotent(self):
        agent_watch.install_hooks(self.settings, self.data)
        with open(self.settings, "rb") as fh:
            first = fh.read()
        agent_watch.install_hooks(self.settings, self.data)
        with open(self.settings, "rb") as fh:
            second = fh.read()
        self.assertEqual(first, second)
        data = self._read(self.settings)
        for event in agent_state.HOOK_EVENTS:
            self.assertEqual(len(data["hooks"][event]), 1)

    def test_install_keeps_foreign_command_in_same_event(self):
        foreign = {"type": "command", "command": "echo foreign"}
        self._write_settings({"hooks": {
            "Notification": [{"hooks": [foreign]}]}})
        agent_watch.install_hooks(self.settings, self.data)
        entries = self._read(self.settings)["hooks"]["Notification"]
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["hooks"][0], foreign)

    def test_install_keeps_backup_when_already_exists(self):
        self._write_settings({"model": "a"})
        with open(self.settings + ".momoyu.bak", "w", encoding="utf-8") as fh:
            fh.write("keep-me")
        agent_watch.install_hooks(self.settings, self.data)
        with open(self.settings + ".momoyu.bak", encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "keep-me")

    def test_corrupt_settings_not_overwritten(self):
        self._write_settings("{broken json")
        ok, msg = agent_watch.install_hooks(self.settings, self.data)
        self.assertFalse(ok)
        self.assertIn("无法解析", msg)
        with open(self.settings, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{broken json")

    def test_non_dict_settings_and_hooks_rejected(self):
        self._write_settings([1, 2, 3])
        ok, msg = agent_watch.install_hooks(self.settings, self.data)
        self.assertFalse(ok)
        self.assertIn("JSON 对象", msg)
        self._write_settings({"hooks": ["bad"]})
        ok, msg = agent_watch.install_hooks(self.settings, self.data)
        self.assertFalse(ok)
        self.assertIn("hooks", msg)
        self.assertEqual(self._read(self.settings), {"hooks": ["bad"]})

    def test_missing_node_refuses_without_touching_file(self):
        self._write_settings({"model": "a"})
        with mock.patch.object(agent_watch, "find_node", return_value=None):
            ok, msg = agent_watch.install_hooks(self.settings, self.data)
        self.assertFalse(ok)
        self.assertIn("Node.js", msg)
        self.assertEqual(self._read(self.settings), {"model": "a"})
        self.assertFalse(os.path.exists(
            os.path.join(self.data, agent_state.HOOK_MARKER)))

    def test_uninstall_restores_original_settings(self):
        original = {"model": "opus", "hooks": {"PreToolUse": [{"hooks": [
            {"type": "command", "command": "echo pre"}]}]}}
        self._write_settings(original)
        agent_watch.install_hooks(self.settings, self.data)
        ok, msg = agent_watch.uninstall_hooks(self.settings)
        self.assertTrue(ok, msg)
        self.assertFalse(agent_watch.hooks_installed(self.settings))
        self.assertEqual(self._read(self.settings), original)

    def test_uninstall_removes_empty_hooks_key(self):
        agent_watch.install_hooks(self.settings, self.data)
        ok, _msg = agent_watch.uninstall_hooks(self.settings)
        self.assertTrue(ok)
        self.assertEqual(self._read(self.settings), {})

    def test_uninstall_keeps_foreign_commands(self):
        foreign = {"type": "command", "command": "echo foreign"}
        self._write_settings({"hooks": {"Stop": [{"hooks": [foreign]}]}})
        agent_watch.install_hooks(self.settings, self.data)
        data = self._read(self.settings)
        self.assertEqual(len(data["hooks"]["Stop"]), 2)
        ok, _msg = agent_watch.uninstall_hooks(self.settings)
        self.assertTrue(ok)
        data = self._read(self.settings)
        self.assertEqual(data["hooks"], {"Stop": [{"hooks": [foreign]}]})

    def test_uninstall_shares_group_keeps_foreign_item(self):
        self._write_settings({})
        agent_watch.install_hooks(self.settings, self.data)
        data = self._read(self.settings)
        foreign = {"type": "command", "command": "echo foreign"}
        data["hooks"]["Stop"][0]["hooks"].append(foreign)
        self._write_settings(data)
        agent_watch.uninstall_hooks(self.settings)
        data = self._read(self.settings)
        self.assertEqual(data["hooks"]["Stop"], [{"hooks": [foreign]}])

    def test_uninstall_noop_cases(self):
        ok, msg = agent_watch.uninstall_hooks(self.settings)
        self.assertTrue(ok)
        self.assertIn("无需卸载", msg)
        self._write_settings({"model": "a"})
        ok, msg = agent_watch.uninstall_hooks(self.settings)
        self.assertTrue(ok)
        self.assertIn("没有安装过", msg)
        self.assertEqual(self._read(self.settings), {"model": "a"})

    def test_hooks_installed_partial_is_false(self):
        agent_watch.install_hooks(self.settings, self.data)
        data = self._read(self.settings)
        data["hooks"].pop("Stop")
        self._write_settings(data)
        self.assertFalse(agent_watch.hooks_installed(self.settings))

    def test_hook_command_quotes_every_argument(self):
        cmd = agent_watch.hook_command(r"C:\Program Files\node\node.exe",
                                       r"D:\my data\momoyu-agent-hook.mjs",
                                       "Stop", r"D:\my data\events.jsonl")
        self.assertEqual(
            cmd,
            r'"C:\Program Files\node\node.exe" "D:\my data\momoyu-agent-hook.mjs"'
            r' "Stop" "D:\my data\events.jsonl"')

    def test_no_temp_files_left_behind(self):
        self._write_settings({"model": "a"})
        agent_watch.install_hooks(self.settings, self.data)
        agent_watch.uninstall_hooks(self.settings)
        leftovers = [n for n in os.listdir(os.path.dirname(self.settings))
                     if n.startswith(".momoyu-")]
        self.assertEqual(leftovers, [])

    def test_hook_script_contains_marker_usage(self):
        self.assertIn("node:fs", agent_watch.HOOK_SCRIPT)
        self.assertIn("process.exit(0)", agent_watch.HOOK_SCRIPT)
        self.assertIn("JSON.stringify", agent_watch.HOOK_SCRIPT)


if __name__ == "__main__":
    unittest.main()