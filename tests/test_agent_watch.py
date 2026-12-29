# -*- coding: utf-8 -*-
"""agent_watch 单元测试：多会话轮询、状态持续规则、心跳与权限请求（无 Tk / 无网络）。"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import agent.agent_hooks as agent_hooks
import agent.agent_permission as agent_permission
import agent.agent_state as agent_state
import agent.agent_watch as agent_watch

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


def _hook_event(offset: float = 0.0, event: str = "Notification",
                session: str = "s1", **extra) -> str:
    obj = {"v": 1, "ts": EPOCH + offset, "event": event, "session": session}
    obj.update(extra)
    return json.dumps(obj)


class CleanConfigTests(unittest.TestCase):
    def test_defaults_and_valid(self):
        self.assertEqual(agent_watch.DEFAULT_CONFIG,
                         {"enabled": False, "confirm": False,
                          "style": "powershell"})
        self.assertEqual(agent_watch.clean_config(
            {"enabled": True, "confirm": True}),
            {"enabled": True, "confirm": True, "style": "powershell"})
        self.assertEqual(agent_watch.clean_config({"enabled": True}),
                         {"enabled": True, "confirm": False,
                          "style": "powershell"})
        self.assertEqual(agent_watch.clean_config(
            {"enabled": False, "confirm": True, "extra": 1}),
            {"enabled": False, "confirm": True, "style": "powershell"})
        for style in ("powershell", "dark", "light", " Dark "):
            expected = style.strip().lower()
            self.assertEqual(
                agent_watch.clean_config({"style": style})["style"],
                expected, style)

    def test_invalid_values(self):
        for bad in (None, "x", [], {}, {"enabled": "yes", "confirm": 1},
                    {"enabled": 1, "confirm": "true"}):
            self.assertEqual(agent_watch.clean_config(bad),
                             {"enabled": False, "confirm": False,
                              "style": "powershell"}, bad)
        for bad_style in (None, "", 1, [], "neon"):
            self.assertEqual(
                agent_watch.clean_config({"style": bad_style})["style"],
                "powershell", bad_style)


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
                agent_watch.transcript_paths(
                    os.path.join(tempfile.gettempdir(), "no-such-home-xyz")),
                [])

    def test_scan_transcripts_returns_mtime_and_path(self):
        tmp = tempfile.mkdtemp(prefix="momoyu-aw-")
        self.addCleanup(shutil.rmtree, tmp, True)
        home = os.path.join(tmp, "home")
        top = os.path.join(home, ".claude", "projects", "p1", "s1.jsonl")
        sub = os.path.join(home, ".claude", "projects", "p1", "s1",
                           "subagents", "agent-1.jsonl")
        for path in (top, sub):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{}\n")
            os.utime(path, (1000.0, 1000.0))
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": ""}):
            entries = dict((path, mtime)
                           for mtime, path in agent_watch.scan_transcripts(home))
        self.assertAlmostEqual(entries[top], 1000.0, places=2)
        self.assertAlmostEqual(entries[sub], 1000.0, places=2)


class ReadTailTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="momoyu-aw-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_small_file_all_lines(self):
        path = os.path.join(self.tmp, "a.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("line-1\nline-2\nline-3\n")
        self.assertEqual(agent_watch.read_tail(path),
                         ["line-1", "line-2", "line-3"])

    def test_truncated_drops_partial_first_line(self):
        path = os.path.join(self.tmp, "a.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("aaaa\nbbbb\ncccc\n")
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
            fh.write(_hook_event(0, "Stop") + "\n{bad\n" + json.dumps(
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

    def _touch(self, path: str, mtime: float | None = None) -> None:
        stamp = self.now if mtime is None else mtime
        os.utime(path, (stamp, stamp))

    def _write(self, name: str, lines: list[str], mode: str = "w",
               mtime: float | None = None) -> str:
        path = os.path.join(self.proj, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, mode, encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in lines))
        self._touch(path, mtime)
        return path

    def _events(self, lines: list[str]) -> str:
        path = os.path.join(self.data, agent_watch.EVENTS_FILE_NAME)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in lines))
        return path

    def _put_request(self, req_id: str = "r_12345678-abcd-ef01",
                     **overrides) -> dict:
        req = {
            "v": 1, "id": req_id,
            "nonce": "0123456789abcdef0123456789abcdef",
            "created_ts": self.now - 1.0, "expires_ts": self.now + 300.0,
            "session": "s1", "project": "proj-a", "tool_name": "Bash",
            "tool_use_id": "toolu_1", "summary": "Bash · npm test",
            "detail": "npm test",
        }
        req.update(overrides)
        directory = os.path.join(self.data, "agent_confirm", "requests")
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, req_id + ".json"), "w",
                  encoding="utf-8") as fh:
            json.dump(req, fh)
        return req


class AgentWatcherTests(_WatcherBase):
    def test_disabled_returns_empty(self):
        self._write("s1.jsonl", [_user_line()])
        w = self._watcher({"enabled": False})
        self.assertEqual(w.poll(), "")
        self.assertEqual(w.state, "")
        st = w.status()
        self.assertEqual(st["enabled"], False)
        self.assertEqual(st["confirm"], False)
        self.assertEqual(st["active_count"], 0)
        self.assertFalse(os.path.exists(w.inbox().heartbeat_path()))

    def test_callable_config_enables_at_runtime(self):
        self._write("s1.jsonl", [_user_line()])
        cfg = {"enabled": False, "confirm": False}
        w = self._watcher(lambda: cfg)
        self.assertEqual(w.poll(), "")
        cfg["enabled"] = True
        self.assertEqual(w.poll(), "thinking")
        cfg["enabled"] = False
        self.assertEqual(w.poll(), "")
        self.assertEqual(w.state, "")

    def test_transcript_states_sequence(self):
        w = self._watcher({"enabled": True})
        path = self._write("s1.jsonl", [_user_line(0)])
        self.assertEqual(w.poll(), "thinking")
        self.assertEqual(w.source, "transcript")
        self.assertEqual(w.status()["file"], path)
        self._write("s1.jsonl", [_tool_line(1)], mode="a")
        self.assertEqual(w.poll(), "working")
        self._write("s1.jsonl", [_end_line(2)], mode="a")
        self.assertEqual(w.poll(), "done")
        self.assertAlmostEqual(w.age_s, 3.0, places=3)

    def test_incremental_offset_advances(self):
        w = self._watcher({"enabled": True})
        path = self._write("s1.jsonl", [_user_line(0)])
        self.assertEqual(w.poll(), "thinking")
        self.assertEqual(w._cursors[path]["offset"], os.path.getsize(path))
        self._write("s1.jsonl", [_tool_line(1)], mode="a")
        self.assertEqual(w.poll(), "working")
        self.assertEqual(w._cursors[path]["offset"], os.path.getsize(path))

    def test_partial_trailing_line_waits_for_newline(self):
        w = self._watcher({"enabled": True})
        path = os.path.join(self.proj, "s1.jsonl")
        line = _user_line(0)
        half = len(line) // 2
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(line[:half])
        self._touch(path)
        self.assertEqual(w.poll(), "")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line[half:] + "\n")
        self._touch(path)
        self.assertEqual(w.poll(), "thinking")

    def test_file_shrinks_resets_and_rereads(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_user_line(0), _tool_line(1), _end_line(2)])
        self.assertEqual(w.poll(), "done")
        self._write("s1.jsonl", [_user_line(3)])
        self.assertEqual(w.poll(), "thinking")

    def test_multi_session_priority_and_status(self):
        w = self._watcher({"enabled": True, "confirm": False})
        self._write("s1.jsonl", [_user_line(0)])
        self._write("s2.jsonl", [_tool_line(1)])
        self.assertEqual(w.poll(), "working")
        st = w.status()
        self.assertEqual(st["active_count"], 2)
        self.assertEqual(st["counts"],
                         {"waiting": 0, "working": 1, "thinking": 1, "done": 0})
        self.assertEqual(st["summary"], "2 个活跃会话：1 忙碌 · 1 思考")
        self.assertEqual([r["id"] for r in st["sessions"]], ["s2", "s1"])
        first = st["sessions"][0]
        self.assertEqual(first["short_id"], "s2")
        self.assertEqual(first["label"], "proj-a · s2")
        self.assertEqual(first["state_label"], "忙碌")
        self.assertEqual(first["source_label"], "会话文件")
        self.assertEqual(first["project"], "proj-a")
        self.assertTrue(first["file"].endswith("s2.jsonl"))

    def test_subagent_belongs_to_parent_session(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_user_line(0)])
        self._write(os.path.join("s1", "subagents", "agent-1.jsonl"),
                    [_tool_line(1)])
        self.assertEqual(w.poll(), "working")
        st = w.status()
        self.assertEqual(st["active_count"], 1)
        self.assertEqual(st["sessions"][0]["id"], "s1")

    def test_old_transcript_files_are_skipped(self):
        w = self._watcher({"enabled": True})
        old = self.now - agent_watch.TRANSCRIPT_FRESH_S - 10
        self._write("old.jsonl", [_user_line(0)], mtime=old)
        self.assertEqual(w.poll(), "")
        self.assertEqual(w.status()["active_count"], 0)

    def test_max_transcript_files_cap(self):
        w = self._watcher({"enabled": True})
        self._write("a.jsonl", [_tool_line(0)], mtime=self.now - 30)
        self._write("b.jsonl", [_user_line(1)], mtime=self.now - 20)
        self._write("c.jsonl", [_end_line(2)], mtime=self.now - 10)
        with mock.patch.object(agent_watch, "MAX_TRANSCRIPT_FILES", 2):
            self.assertEqual(w.poll(), "thinking")
        ids = sorted(r["id"] for r in w.status()["sessions"])
        self.assertEqual(ids, ["b", "c"])

    def test_states_persist_past_old_ttls(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_tool_line(0)])
        self.assertEqual(w.poll(), "working")
        self.now = EPOCH + 700
        self.assertEqual(w.poll(), "working")
        self.now = EPOCH + 5 + agent_state.SESSION_IDLE_S + 1
        self.assertEqual(w.poll(), "")
        self.assertEqual(w.source, "")
        self.assertIsNone(w.age_s)

    def test_waiting_persists_until_resolved_or_ended(self):
        w = self._watcher({"enabled": True})
        self._events([_hook_event(1, "PermissionRequest")])
        self.assertEqual(w.poll(), "waiting")
        self.now = EPOCH + 3600
        self.assertEqual(w.poll(), "waiting")
        self._events([_hook_event(3601, "PermissionResolved",
                                  decision="allow")])
        self.assertEqual(w.poll(), "working")
        self.assertEqual(w.source, "resolved")
        self._events([_hook_event(3602, "PermissionRequest")])
        self.assertEqual(w.poll(), "waiting")
        self._events([_hook_event(3603, "SessionEnd")])
        self.assertEqual(w.poll(), "")

    def test_done_disappears_after_twenty_seconds(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_end_line(0)])
        self.assertEqual(w.poll(), "done")
        self.now = EPOCH + agent_state.DONE_TTL_S + 5
        self.assertEqual(w.poll(), "")
        self.assertEqual(w.source, "")
        self.assertIsNone(w.age_s)

    def test_notification_type_filter(self):
        w = self._watcher({"enabled": True})
        self._events([_hook_event(0, "Notification", type="auth_success")])
        self.assertEqual(w.poll(), "")
        self._events([_hook_event(1, "Notification",
                                  type="permission_prompt")])
        self.assertEqual(w.poll(), "waiting")
        self._events([_hook_event(2, "Notification", type="idle_prompt")])
        self.assertEqual(w.poll(), "waiting")
        self._events([json.dumps({"ts": EPOCH + 3, "event": "Notification",
                                  "session": "s9"})])
        self.assertEqual(w.poll(), "waiting")

    def test_all_new_hook_lines_applied_in_one_poll(self):
        w = self._watcher({"enabled": True})
        self._events([_hook_event(1, "UserPromptSubmit"),
                      _hook_event(2, "Stop")])
        self.assertEqual(w.poll(), "done")
        self._events([_hook_event(3, "Stop"),
                      _hook_event(4, "UserPromptSubmit")])
        self.assertEqual(w.poll(), "thinking")

    def test_hook_events_for_two_sessions(self):
        w = self._watcher({"enabled": True})
        self._events([_hook_event(1, "PermissionRequest", session="sA"),
                      _hook_event(2, "UserPromptSubmit", session="sB")])
        self.assertEqual(w.poll(), "waiting")
        st = w.status()
        self.assertEqual(st["active_count"], 2)
        self.assertEqual(st["sessions"][0]["id"], "sA")
        self.assertEqual(st["sessions"][0]["source_label"], "权限请求")
        self.assertEqual(st["sessions"][1]["id"], "sB")

    def test_hook_event_inherits_project_from_transcript(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_user_line(0)])
        self._events([_hook_event(2, "Notification", session="s1",
                                  type="permission_prompt")])
        self.assertEqual(w.poll(), "waiting")
        row = w.status()["sessions"][0]
        self.assertEqual(row["project"], "proj-a")
        self.assertEqual(row["label"], "proj-a · s1")

    def test_legacy_hook_line_without_session(self):
        w = self._watcher({"enabled": True})
        self._events([json.dumps({"ts": EPOCH + 1, "event": "Notification"})])
        self.assertEqual(w.poll(), "waiting")
        self.assertEqual(w.source, "hook")
        self.assertEqual(w.status()["sessions"][0]["id"], "")

    def test_session_end_only_clears_that_session(self):
        w = self._watcher({"enabled": True})
        self._events([_hook_event(1, "PermissionRequest", session="sA"),
                      _hook_event(1, "UserPromptSubmit", session="sB"),
                      _hook_event(2, "SessionEnd", session="sA")])
        self.assertEqual(w.poll(), "thinking")
        st = w.status()
        self.assertEqual([r["id"] for r in st["sessions"]], ["sB"])

    def test_corrupt_lines_tolerated(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", ["not json", "[]", "{}", _user_line(0)])
        self._events(["{bad", "[]", _hook_event(1, "Stop", session="s1")])
        self.assertEqual(w.poll(), "done")
        self.assertEqual(w.error, "")

    def test_events_file_truncated(self):
        w = self._watcher({"enabled": True})
        lines = [_hook_event(0, "Stop")] * 120
        self._events(lines)
        with mock.patch.object(agent_watch, "EVENTS_MAX_BYTES", 4096), \
                mock.patch.object(agent_watch, "EVENTS_KEEP_LINES", 20):
            self.assertEqual(w.poll(), "done")
        kept = agent_watch.read_tail(os.path.join(
            self.data, agent_watch.EVENTS_FILE_NAME))
        self.assertEqual(len(kept), 20)

    def test_future_transcript_ts_rejected(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_user_line(120)])
        self.assertEqual(w.poll(), "")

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
        w = self._watcher({"enabled": True, "confirm": True})
        self._write("s1.jsonl", [_user_line(0)])
        w.poll()
        st = w.status()
        self.assertEqual(st["enabled"], True)
        self.assertEqual(st["confirm"], True)
        self.assertEqual(st["state"], "thinking")
        self.assertEqual(st["source"], "transcript")
        self.assertAlmostEqual(st["age_s"], 5.0, places=3)
        self.assertEqual(st["error"], "")
        self.assertEqual(st["ui_attached"], False)
        self.assertEqual(st["summary"], "1 个活跃会话：1 思考")
        self.assertEqual(st["pending"], 0)
        self.assertEqual(w.events_path(),
                         os.path.join(self.data, agent_watch.EVENTS_FILE_NAME))
        self.assertTrue(w.script_path().endswith(agent_state.HOOK_MARKER))


class HeartbeatAndRequestTests(_WatcherBase):
    def test_heartbeat_follows_ui_attached_and_confirm(self):
        w = self._watcher({"enabled": True, "confirm": True})
        w.poll()
        self.assertFalse(os.path.exists(w.inbox().heartbeat_path()))
        w.set_ui_attached(True)
        w.poll()
        self.assertTrue(w.inbox().heartbeat_fresh())
        self.assertTrue(w.status()["ui_attached"])
        w.set_ui_attached(False)
        w.poll()
        self.assertFalse(os.path.exists(w.inbox().heartbeat_path()))
        w2 = self._watcher({"enabled": True, "confirm": False})
        w2.set_ui_attached(True)
        w2.poll()
        self.assertFalse(os.path.exists(w2.inbox().heartbeat_path()))

    def test_heartbeat_removed_when_disabled(self):
        cfg = {"enabled": True, "confirm": True}
        w = self._watcher(lambda: cfg)
        w.set_ui_attached(True)
        w.poll()
        self.assertTrue(w.inbox().heartbeat_fresh())
        cfg["enabled"] = False
        w.poll()
        self.assertFalse(os.path.exists(w.inbox().heartbeat_path()))

    def test_pending_and_respond_request(self):
        w = self._watcher({"enabled": True, "confirm": True})
        req = self._put_request()
        pending = w.pending_requests()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["id"], req["id"])
        self.assertEqual(w.status()["pending"], 1)
        self.assertTrue(w.respond_request(req, "allow"))
        resp_path = w.inbox().response_path(req["id"])
        with open(resp_path, encoding="utf-8") as fh:
            resp = json.load(fh)
        self.assertEqual(resp["decision"], "allow")
        self.assertEqual(resp["nonce"], req["nonce"])
        self.assertFalse(w.respond_request(req, "bogus"))

    def test_respond_request_passes_question_answers(self):
        w = self._watcher({"enabled": True, "confirm": True})
        req = self._put_request(
            "r_question-1", kind="question", tool_name="AskUserQuestion",
            questions=[{"question": "Q?", "header": "", "multi_select": False,
                        "options": [{"label": "A"}, {"label": "B"}]}])
        self.assertFalse(w.respond_request(req, "allow"))
        self.assertFalse(w.respond_request(req, "allow", {"Q?": "  "}))
        self.assertTrue(w.respond_request(req, "allow", {"Q?": "B"}))
        with open(w.inbox().response_path(req["id"]), encoding="utf-8") as fh:
            resp = json.load(fh)
        self.assertEqual(resp["decision"], "allow")
        self.assertEqual(resp["answers"], {"Q?": "B"})
        # 「Type something」自定义文本也可作为答案
        req2 = self._put_request(
            "r_question-2", kind="question", tool_name="AskUserQuestion",
            questions=[{"question": "Q?", "header": "", "multi_select": False,
                        "options": [{"label": "A"}, {"label": "B"}]}])
        self.assertTrue(w.respond_request(req2, "allow", {"Q?": "我自己写"}))
        with open(w.inbox().response_path(req2["id"]), encoding="utf-8") as fh:
            resp = json.load(fh)
        self.assertEqual(resp["answers"], {"Q?": "我自己写"})

    def test_respond_request_passes_always_flag(self):
        w = self._watcher({"enabled": True, "confirm": True})
        suggestions = [{
            "type": "addRules",
            "rules": [{"toolName": "Bash", "ruleContent": "npm test"}],
            "behavior": "allow",
            "destination": "localSettings",
        }]
        plain = self._put_request("r_always00-1")
        self.assertFalse(w.respond_request(plain, "allow", always=True))
        req = self._put_request("r_always01-1", suggestions=suggestions)
        self.assertTrue(w.respond_request(req, "allow", always=True))
        with open(w.inbox().response_path(req["id"]), encoding="utf-8") as fh:
            resp = json.load(fh)
        self.assertTrue(resp["always"])

    def test_pending_and_respond_require_confirm(self):
        w = self._watcher({"enabled": True, "confirm": False})
        req = self._put_request()
        self.assertEqual(w.pending_requests(), [])
        self.assertFalse(w.respond_request(req, "allow"))
        self.assertFalse(os.path.exists(w.inbox().response_path(req["id"])))
        w2 = self._watcher({"enabled": False, "confirm": True})
        self.assertEqual(w2.pending_requests(), [])
        self.assertFalse(w2.respond_request(req, "deny"))

    def test_pending_and_respond_clock_failure(self):
        w = self._watcher({"enabled": True, "confirm": True})
        req = self._put_request()
        w._clock = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        self.assertEqual(w.pending_requests(), [])
        self.assertFalse(w.respond_request(req, "allow"))

    def test_hook_functions_reexported(self):
        self.assertEqual(agent_watch.HOOK_SCRIPT, agent_hooks.HOOK_SCRIPT)
        self.assertIs(agent_watch.install_hooks, agent_hooks.install_hooks)
        self.assertIs(agent_watch.uninstall_hooks, agent_hooks.uninstall_hooks)
        self.assertIs(agent_watch.hooks_installed, agent_hooks.hooks_installed)
        self.assertIs(agent_watch.find_node, agent_hooks.find_node)
        self.assertIs(agent_watch.hook_command, agent_hooks.hook_command)


class PollThrottleTests(_WatcherBase):
    def test_disabled_polls_do_no_work_after_first(self):
        w = self._watcher({"enabled": False})
        with mock.patch.object(agent_watch, "scan_transcripts",
                               wraps=agent_watch.scan_transcripts) as scan, \
                mock.patch.object(w._inbox, "cleanup",
                                  wraps=w._inbox.cleanup) as cleanup:
            self.assertEqual(w.poll(), "")
            self.assertEqual(scan.call_count, 0)
            self.assertEqual(cleanup.call_count, 1)
            for _ in range(5):
                self.assertEqual(w.poll(), "")
            self.assertEqual(scan.call_count, 0)
            self.assertEqual(cleanup.call_count, 1)
            self.now += agent_watch.CLEANUP_INTERVAL_S
            self.assertEqual(w.poll(), "")
            self.assertEqual(cleanup.call_count, 2)

    def test_disabled_reset_removes_heartbeat_and_clears_state(self):
        cfg = {"enabled": True, "confirm": True}
        w = self._watcher(lambda: cfg)
        w.set_ui_attached(True)
        self._write("s1.jsonl", [_user_line(0)])
        self.assertEqual(w.poll(), "thinking")
        self.assertTrue(w.inbox().heartbeat_fresh())
        cfg["enabled"] = False
        self.assertEqual(w.poll(), "")
        self.assertFalse(os.path.exists(w.inbox().heartbeat_path()))
        self.assertEqual(w.active_count, 0)
        self.assertEqual(w.counts, {"waiting": 0, "working": 0,
                                    "thinking": 0, "done": 0})

    def test_scan_throttled_new_file_waits_for_rescan(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_user_line(0)])
        self.assertEqual(w.poll(), "thinking")
        # 已选中文件追加内容：节流期间仍立即读到
        self._write("s1.jsonl", [_tool_line(1)], mode="a")
        self.assertEqual(w.poll(), "working")
        # 新建会话文件：节流期间不重扫目录，2s 后才被发现
        self._write("s2.jsonl", [_tool_line(2)], mtime=self.now - 1)
        self.now += 0.5
        self.assertEqual(w.poll(), "working")
        ids = [r["id"] for r in w.status()["sessions"]]
        self.assertEqual(ids, ["s1"])
        self.now = EPOCH + 5.0 + agent_watch.TRANSCRIPT_SCAN_S
        self.assertEqual(w.poll(), "working")
        ids = sorted(r["id"] for r in w.status()["sessions"])
        self.assertEqual(ids, ["s1", "s2"])

    def test_heartbeat_write_throttled(self):
        w = self._watcher({"enabled": True, "confirm": True})
        w.set_ui_attached(True)
        with mock.patch.object(w._inbox, "heartbeat",
                               wraps=w._inbox.heartbeat) as hb:
            w.poll()
            self.assertEqual(hb.call_count, 1)
            self.assertTrue(w.inbox().heartbeat_fresh())
            self.now += 1.0
            w.poll()
            self.assertEqual(hb.call_count, 1)
            self.assertTrue(w.inbox().heartbeat_fresh())
            self.now += agent_watch.HEARTBEAT_WRITE_S
            w.poll()
            self.assertEqual(hb.call_count, 2)
        w.set_ui_attached(False)
        w.poll()
        self.assertFalse(os.path.exists(w.inbox().heartbeat_path()))

    def test_offline_unlink_only_once_when_not_attached(self):
        w = self._watcher({"enabled": True, "confirm": False})
        with mock.patch.object(w._inbox, "offline",
                               wraps=w._inbox.offline) as off:
            w.poll()
            w.poll()
            w.poll()
            self.assertEqual(off.call_count, 1)

    def test_cleanup_throttled_when_enabled(self):
        w = self._watcher({"enabled": True})
        with mock.patch.object(w._inbox, "cleanup",
                               wraps=w._inbox.cleanup) as cl:
            w.poll()
            self.assertEqual(cl.call_count, 1)
            self.now += 5.0
            w.poll()
            self.assertEqual(cl.call_count, 1)
            self.now += agent_watch.CLEANUP_INTERVAL_S
            w.poll()
            self.assertEqual(cl.call_count, 2)

    def test_disable_enable_does_not_replay_old_events(self):
        cfg = {"enabled": True, "confirm": False}
        w = self._watcher(lambda: cfg)
        self.assertEqual(w.poll(), "")
        cfg["enabled"] = False
        self.assertEqual(w.poll(), "")
        self._events([_hook_event(1, "Stop", session="old")])
        self.assertEqual(w.poll(), "")
        cfg["enabled"] = True
        self.assertEqual(w.poll(), "")
        self._events([_hook_event(2, "UserPromptSubmit", session="new")])
        self.assertEqual(w.poll(), "thinking")

    def test_counts_cached_on_poll(self):
        w = self._watcher({"enabled": True})
        self._write("s1.jsonl", [_user_line(0)])
        self._write("s2.jsonl", [_tool_line(1)])
        self.assertEqual(w.poll(), "working")
        self.assertEqual(w.counts, {"waiting": 0, "working": 1,
                                    "thinking": 1, "done": 0})
        self.assertEqual(w.active_count, 2)
        self.now = EPOCH + 5 + agent_state.SESSION_IDLE_S + 1
        self.assertEqual(w.poll(), "")
        self.assertEqual(w.active_count, 0)


if __name__ == "__main__":
    unittest.main()
