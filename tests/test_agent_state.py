# -*- coding: utf-8 -*-
"""agent_state 纯逻辑单元测试（无 Tk / 无网络）。"""

from __future__ import annotations

import json
import unittest

import agent.agent_state as agent_state

TS = "2026-12-29T05:33:10.468Z"
EPOCH = agent_state.parse_iso_ts(TS)


def _line(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


class NormalizeStateTests(unittest.TestCase):
    def test_valid_states(self):
        for state in agent_state.AGENT_STATES:
            self.assertEqual(agent_state.normalize_state(state), state)

    def test_invalid_states(self):
        for bad in (None, "", "idle", "Thinking", 1, [], {}):
            self.assertEqual(agent_state.normalize_state(bad), "")


class ParseIsoTsTests(unittest.TestCase):
    def test_zulu(self):
        self.assertAlmostEqual(agent_state.parse_iso_ts(TS), EPOCH, places=3)
        self.assertAlmostEqual(EPOCH, 1798522390.468, places=2)

    def test_offset_and_naive(self):
        same = "2026-12-29T13:33:10.468+08:00"
        self.assertAlmostEqual(agent_state.parse_iso_ts(same), EPOCH, places=3)
        naive = agent_state.parse_iso_ts("2026-12-29T05:33:10.468")
        self.assertAlmostEqual(naive, EPOCH, places=3)

    def test_invalid_values(self):
        for bad in (None, "", "   ", "not-a-time", 123, [], "2026-13-45T00:00:00Z"):
            self.assertIsNone(agent_state.parse_iso_ts(bad))


class ParseTranscriptLineTests(unittest.TestCase):
    def test_user_string_prompt_is_thinking(self):
        obj = {"type": "user", "timestamp": TS,
               "message": {"role": "user", "content": "hi"}}
        self.assertEqual(agent_state.parse_transcript_line(_line(obj)),
                         ("thinking", EPOCH))

    def test_user_tool_result_list_is_thinking(self):
        obj = {"type": "user", "timestamp": TS,
               "message": {"role": "user", "content": [
                   {"type": "tool_result", "tool_use_id": "t1"}]}}
        self.assertEqual(agent_state.parse_transcript_line(_line(obj)),
                         ("thinking", EPOCH))

    def test_user_text_block_list_is_thinking(self):
        obj = {"type": "user", "timestamp": TS,
               "message": {"role": "user", "content": [{"type": "text"}]}}
        self.assertEqual(agent_state.parse_transcript_line(_line(obj)),
                         ("thinking", EPOCH))

    def test_user_content_image_only_is_ignored(self):
        obj = {"type": "user", "timestamp": TS,
               "message": {"role": "user", "content": [{"type": "image"}]}}
        self.assertIsNone(agent_state.parse_transcript_line(_line(obj)))

    def test_assistant_tool_use_is_working(self):
        obj = {"type": "assistant", "timestamp": TS,
               "message": {"role": "assistant", "stop_reason": "tool_use",
                           "content": [{"type": "thinking"},
                                       {"type": "tool_use", "name": "Bash"}]}}
        self.assertEqual(agent_state.parse_transcript_line(_line(obj)),
                         ("working", EPOCH))

    def test_assistant_tool_use_by_stop_reason_only(self):
        obj = {"type": "assistant", "timestamp": TS,
               "message": {"role": "assistant", "stop_reason": "tool_use",
                           "content": "string content"}}
        self.assertEqual(agent_state.parse_transcript_line(_line(obj)),
                         ("working", EPOCH))

    def test_assistant_end_turn_is_done(self):
        for reason in ("end_turn", "stop_sequence"):
            obj = {"type": "assistant", "timestamp": TS,
                   "message": {"role": "assistant", "stop_reason": reason,
                               "content": [{"type": "text"}]}}
            self.assertEqual(agent_state.parse_transcript_line(_line(obj)),
                             ("done", EPOCH))

    def test_assistant_only_text_without_end_is_ignored(self):
        obj = {"type": "assistant", "timestamp": TS,
               "message": {"role": "assistant", "stop_reason": None,
                           "content": [{"type": "text"}]}}
        self.assertIsNone(agent_state.parse_transcript_line(_line(obj)))

    def test_system_turn_duration_is_done(self):
        obj = {"type": "system", "subtype": "turn_duration", "timestamp": TS}
        self.assertEqual(agent_state.parse_transcript_line(_line(obj)),
                         ("done", EPOCH))

    def test_metadata_lines_are_ignored(self):
        for obj in ({"type": "mode", "mode": "normal", "timestamp": TS},
                    {"type": "ai-title", "aiTitle": "x", "timestamp": TS},
                    {"type": "attachment", "timestamp": TS},
                    {"type": "file-history-snapshot", "timestamp": TS},
                    {"type": "last-prompt", "timestamp": TS}):
            self.assertIsNone(agent_state.parse_transcript_line(_line(obj)))

    def test_missing_timestamp_is_ignored(self):
        obj = {"type": "user", "message": {"role": "user", "content": "hi"}}
        self.assertIsNone(agent_state.parse_transcript_line(_line(obj)))

    def test_invalid_inputs(self):
        for bad in ("", "{not json", "[]", "123", None, 42):
            self.assertIsNone(agent_state.parse_transcript_line(bad))


class ParseHookLineTests(unittest.TestCase):
    def test_all_hook_events(self):
        for event, state in (("UserPromptSubmit", "thinking"),
                             ("Notification", "waiting"),
                             ("Stop", "done")):
            line = _line({"ts": 1000.0, "event": event, "session": "s"})
            self.assertEqual(agent_state.parse_hook_line(line), (state, 1000.0))

    def test_unknown_event_and_bad_ts(self):
        self.assertIsNone(agent_state.parse_hook_line(
            _line({"ts": 1.0, "event": "PreToolUse"})))
        for ts in ("1000", None, True, float("nan"), [], {}):
            self.assertIsNone(agent_state.parse_hook_line(
                _line({"ts": ts, "event": "Stop"})))

    def test_invalid_inputs(self):
        for bad in ("", "oops", "[]", None, 3):
            self.assertIsNone(agent_state.parse_hook_line(bad))


class ParseHookEventTests(unittest.TestCase):
    def _parse(self, **obj):
        return agent_state.parse_hook_event(_line(obj))

    def test_basic_events_with_session(self):
        for event, effect in (("UserPromptSubmit", "thinking"),
                              ("Notification", "waiting"),
                              ("Stop", "done"),
                              ("SessionEnd", "clear"),
                              ("PermissionRequest", "waiting")):
            ev = self._parse(ts=1000.0, event=event, session="sess-1")
            self.assertIsNotNone(ev, event)
            self.assertEqual(ev.effect, effect)
            self.assertEqual(ev.ts, 1000.0)
            self.assertEqual(ev.session, "sess-1")
            self.assertEqual(ev.event, event)
            self.assertEqual(ev.decision, "")
            self.assertEqual(ev.notification_type, "")

    def test_missing_session_and_type_legacy(self):
        ev = self._parse(ts=5, event="Notification")
        self.assertEqual(ev.effect, "waiting")
        self.assertEqual(ev.session, "")
        self.assertEqual(ev.notification_type, "")
        ev = self._parse(ts=5, event="Notification", type="")
        self.assertEqual(ev.effect, "waiting")
        self.assertEqual(ev.notification_type, "")

    def test_notification_type_whitelist(self):
        for ntype in ("permission_prompt", "idle_prompt",
                      "agent_needs_input", "elicitation_dialog"):
            ev = self._parse(ts=5, event="Notification", type=ntype)
            self.assertIsNotNone(ev, ntype)
            self.assertEqual(ev.effect, "waiting")
            self.assertEqual(ev.notification_type, ntype)
        for ntype in ("auth_success", "agent_completed", "other", 123):
            self.assertIsNone(self._parse(ts=5, event="Notification", type=ntype),
                              ntype)

    def test_permission_resolved(self):
        ev = self._parse(ts=7, event="PermissionResolved", decision="allow",
                         session="s")
        self.assertEqual(ev.effect, "working")
        self.assertEqual(ev.decision, "allow")
        ev = self._parse(ts=7, event="PermissionResolved", decision="deny")
        self.assertEqual(ev.effect, "thinking")
        self.assertEqual(ev.decision, "deny")
        for bad in ("defer", "", None, "ALLOW", 1):
            self.assertIsNone(self._parse(ts=7, event="PermissionResolved",
                                          decision=bad), bad)

    def test_session_cleaning(self):
        ev = self._parse(ts=5, event="Stop", session=" a\x00b\nc ")
        self.assertEqual(ev.session, "abc")
        ev = self._parse(ts=5, event="Stop", session="x" * 200)
        self.assertEqual(len(ev.session), 128)
        ev = self._parse(ts=5, event="Stop", session=123)
        self.assertEqual(ev.session, "")

    def test_bad_lines(self):
        for bad in ("", "oops", "[]", None, 3,
                    _line({"ts": "5", "event": "Stop"}),
                    _line({"ts": True, "event": "Stop"}),
                    _line({"ts": float("nan"), "event": "Stop"}),
                    _line({"ts": 5, "event": "PreToolUse"}),
                    _line({"ts": 5, "event": 123}),
                    _line({"ts": 5})):
            self.assertIsNone(agent_state.parse_hook_event(bad), bad)


class MergeStateTests(unittest.TestCase):
    NOW = 10_000.0

    def test_empty_candidates(self):
        self.assertEqual(agent_state.merge_state([], self.NOW), "")
        self.assertEqual(agent_state.merge_state(None, self.NOW), "")

    def test_picks_newest_fresh(self):
        cands = [("thinking", self.NOW - 5), ("working", self.NOW - 2)]
        self.assertEqual(agent_state.merge_state(cands, self.NOW), "working")

    def test_expired_candidates_are_dropped(self):
        self.assertEqual(agent_state.merge_state(
            [("thinking", self.NOW - agent_state.THINKING_TTL_S - 1)], self.NOW), "")
        self.assertEqual(agent_state.merge_state(
            [("working", self.NOW - agent_state.WORKING_TTL_S + 1)], self.NOW), "working")
        self.assertEqual(agent_state.merge_state(
            [("done", self.NOW - agent_state.DONE_TTL_S - 1)], self.NOW), "")
        self.assertEqual(agent_state.merge_state(
            [("waiting", self.NOW - agent_state.WAITING_TTL_S + 1)], self.NOW), "waiting")

    def test_expired_newer_does_not_hide_fresh_older(self):
        cands = [("done", self.NOW - 30), ("working", self.NOW - 40)]
        self.assertEqual(agent_state.merge_state(cands, self.NOW), "working")

    def test_future_tolerance(self):
        self.assertEqual(agent_state.merge_state(
            [("working", self.NOW + 3)], self.NOW), "working")
        self.assertEqual(agent_state.merge_state(
            [("working", self.NOW + 60)], self.NOW), "")

    def test_invalid_items_are_skipped(self):
        cands = [None, ("bogus", self.NOW), ("working", "NaN"),
                 ("thinking", self.NOW - 1), ("working", self.NOW - 0.5)]
        self.assertEqual(agent_state.merge_state(cands, self.NOW), "working")


if __name__ == "__main__":
    unittest.main()