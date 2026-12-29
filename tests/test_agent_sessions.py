# -*- coding: utf-8 -*-
"""agent_sessions 纯逻辑单元测试（无 Tk / 无网络）。"""

from __future__ import annotations

import unittest

import agent.agent_sessions as ags
import agent.agent_state as agent_state

NOW = 1_800_000_000.0


def _store(now: float = NOW) -> ags.SessionStore:
    return ags.SessionStore(clock=lambda: now)


class SessionRefTests(unittest.TestCase):
    def test_main_session_posix(self):
        ref = ags.session_ref_from_path(
            "/home/u/.claude/projects/D--momoyu/abc-123.jsonl")
        self.assertEqual(ref.session, "abc-123")
        self.assertEqual(ref.project, "D--momoyu")

    def test_main_session_windows(self):
        ref = ags.session_ref_from_path(
            r"C:\Users\u\.claude\projects\D--momoyu\abc-123.jsonl")
        self.assertEqual(ref, ags.SessionRef("abc-123", "D--momoyu"))

    def test_subagent_belongs_to_parent(self):
        ref = ags.session_ref_from_path(
            "/x/projects/proj-1/parent-9/subagents/agent-xyz.jsonl")
        self.assertEqual(ref.session, "parent-9")
        self.assertEqual(ref.project, "proj-1")
        ref = ags.session_ref_from_path(
            r"C:\x\projects\proj-1\parent-9\subagents\agent-1.jsonl")
        self.assertEqual(ref.session, "parent-9")
        self.assertEqual(ref.project, "proj-1")

    def test_fallback_project_is_parent_dir(self):
        ref = ags.session_ref_from_path("/tmp/someproj/s1.jsonl")
        self.assertEqual(ref.session, "s1")
        self.assertEqual(ref.project, "someproj")

    def test_invalid_paths(self):
        for bad in (None, "", "   ", 123, [], "/x/projects/p/subagents/agent.jsonl",
                    "/x/projects/p/session/subagents/", "/x/a.txt",
                    "/x/projects/p/.jsonl"):
            ref = ags.session_ref_from_path(bad)
            self.assertEqual(ref.session, "", bad)
            self.assertEqual(ref.project, "", bad)


class HelpersTests(unittest.TestCase):
    def test_short_id(self):
        self.assertEqual(ags.short_session_id("abcdefgh-1234"), "abcdefgh")
        self.assertEqual(ags.short_session_id("abc", 8), "abc")
        self.assertEqual(ags.short_session_id(None), "")
        self.assertEqual(ags.short_session_id("a\x00b"), "ab")

    def test_format_summary(self):
        counts = {"waiting": 1, "working": 2, "thinking": 1, "done": 0}
        self.assertEqual(ags.format_summary(counts),
                         "4 个活跃会话：1 等待确认 · 2 忙碌 · 1 思考")
        self.assertEqual(ags.format_summary(
            {"waiting": 0, "working": 0, "thinking": 0, "done": 0}), "")
        self.assertEqual(ags.format_summary(None), "")
        self.assertEqual(ags.format_summary({"done": 1}), "1 个活跃会话：1 刚完成")


class BasicApplyTests(unittest.TestCase):
    def test_states_roundtrip(self):
        store = _store()
        for state in ("thinking", "working", "waiting", "done"):
            store.clear()
            self.assertTrue(store.apply("s1", state, NOW - 1, now=NOW))
            agg = store.aggregate(NOW)
            self.assertEqual(agg["state"], state)
            self.assertEqual(agg["session"], "s1")
            self.assertEqual(agg["source"], "hook")
            self.assertAlmostEqual(agg["age_s"], 1.0)

    def test_apply_transcript_sets_project_and_source(self):
        store = _store()
        self.assertTrue(store.apply_transcript("s1", "working", NOW - 2,
                                               "momoyu", now=NOW))
        agg = store.aggregate(NOW)
        self.assertEqual(agg["state"], "working")
        self.assertEqual(agg["source"], "transcript")
        self.assertEqual(agg["project"], "momoyu")

    def test_empty_store(self):
        store = _store()
        self.assertEqual(store.state(), "")
        self.assertIsNone(store.aggregate(NOW))
        self.assertEqual(store.snapshot(NOW), [])
        self.assertEqual(store.summary(NOW), "")
        self.assertEqual(store.counts(NOW),
                         {"waiting": 0, "working": 0, "thinking": 0, "done": 0})
        self.assertEqual(len(store), 0)

    def test_invalid_inputs_rejected(self):
        store = _store()
        for kwargs in (
            {"effect": "bogus", "ts": NOW},
            {"effect": None, "ts": NOW},
            {"effect": "working", "ts": "x"},
            {"effect": "working", "ts": True},
            {"effect": "working", "ts": float("nan")},
            {"effect": "working", "ts": -1.0},
            {"effect": "working", "ts": NOW + 60},
            {"effect": "working", "ts": NOW, "source": "bogus"},
        ):
            self.assertFalse(store.apply("s1", now=NOW, **kwargs), kwargs)
        self.assertEqual(len(store), 0)

    def test_future_tolerance(self):
        store = _store()
        self.assertTrue(store.apply("s1", "working", NOW + 3, now=NOW))
        self.assertFalse(store.apply("s2", "working", NOW + 6, now=NOW))


class MultiSessionTests(unittest.TestCase):
    def test_sessions_are_independent(self):
        store = _store()
        store.apply("s1", "thinking", NOW - 5, now=NOW)
        store.apply("s2", "working", NOW - 3, now=NOW)
        self.assertEqual(store.counts(NOW)["thinking"], 1)
        self.assertEqual(store.counts(NOW)["working"], 1)
        # s1 的新事件不影响 s2
        store.apply("s1", "done", NOW - 1, now=NOW)
        snap = {r["session"]: r for r in store.snapshot(NOW)}
        self.assertEqual(snap["s1"]["state"], "done")
        self.assertEqual(snap["s2"]["state"], "working")

    def test_priority_waiting_over_others(self):
        store = _store()
        store.apply("s1", "working", NOW - 1, now=NOW)
        store.apply("s2", "waiting", NOW - 10, now=NOW)
        self.assertEqual(store.state(NOW), "waiting")
        store.apply("s3", "thinking", NOW, now=NOW)
        self.assertEqual(store.state(NOW), "waiting")

    def test_priority_order_all(self):
        store = _store()
        order = ["done", "thinking", "working", "waiting"]
        for idx, state in enumerate(order):
            store.apply("s1", state, NOW - 10 + idx, now=NOW)
            self.assertEqual(store.state(NOW), state)

    def test_tie_breaks_by_newest_state_ts(self):
        store = _store()
        store.apply("s1", "working", NOW - 5, now=NOW)
        store.apply("s2", "working", NOW - 1, now=NOW)
        agg = store.aggregate(NOW)
        self.assertEqual(agg["session"], "s2")

    def test_snapshot_sorted_and_fields(self):
        store = _store()
        store.apply("s_done", "done", NOW - 1, now=NOW)
        store.apply("s_think", "thinking", NOW - 4, now=NOW)
        store.apply("s_wait", "waiting", NOW - 9, now=NOW)
        store.apply("s_work", "working", NOW - 2, now=NOW)
        snap = store.snapshot(NOW)
        self.assertEqual([r["session"] for r in snap],
                         ["s_wait", "s_work", "s_think", "s_done"])
        wait = snap[0]
        self.assertAlmostEqual(wait["age_s"], 9.0)
        self.assertAlmostEqual(wait["activity_age_s"], 9.0)
        self.assertEqual(wait["source"], "hook")

    def test_summary_and_counts(self):
        store = _store()
        store.apply("s1", "waiting", NOW - 1, now=NOW)
        store.apply("s2", "working", NOW - 1, now=NOW)
        store.apply("s3", "working", NOW - 1, now=NOW)
        store.apply("s4", "thinking", NOW - 1, now=NOW)
        self.assertEqual(store.counts(NOW),
                         {"waiting": 1, "working": 2, "thinking": 1, "done": 0})
        self.assertEqual(store.summary(NOW),
                         "4 个活跃会话：1 等待确认 · 2 忙碌 · 1 思考")


class PersistenceTests(unittest.TestCase):
    def test_thinking_and_working_persist_past_old_ttls(self):
        store = _store()
        store.apply("s1", "thinking", NOW, now=NOW)
        store.apply("s2", "working", NOW, now=NOW)
        self.assertEqual(store.state(NOW + 700), "working")
        self.assertTrue(all(r["state"] for r in store.snapshot(NOW + 700)))

    def test_waiting_persists_past_old_ttl(self):
        store = _store()
        store.apply("s1", "waiting", NOW, now=NOW)
        self.assertEqual(store.state(NOW + 3600), "waiting")
        self.assertEqual(store.state(NOW + 86399), "waiting")
        self.assertEqual(store.state(NOW + 86401), "")

    def test_thinking_working_idle_expiry(self):
        store = _store()
        store.apply("s1", "thinking", NOW, now=NOW)
        store.apply("s2", "working", NOW, now=NOW)
        self.assertEqual(store.state(NOW + 1800), "working")
        self.assertEqual(store.snapshot(NOW + 1800.1), [])

    def test_done_lasts_about_twenty_seconds(self):
        store = _store()
        store.apply("s1", "done", NOW, now=NOW)
        self.assertEqual(store.state(NOW + 19), "done")
        self.assertEqual(store.state(NOW + 21), "")

    def test_new_event_refreshes_activity(self):
        store = _store()
        store.apply("s1", "working", NOW, now=NOW)
        self.assertTrue(store.apply("s1", "thinking", NOW + 1500, now=NOW + 1500))
        self.assertEqual(store.state(NOW + 3000), "thinking")


class WaitingResolutionTests(unittest.TestCase):
    def test_resolved_allow_is_working(self):
        store = _store()
        store.apply("s1", "waiting", NOW - 5, now=NOW)
        ev = agent_state.HookEvent("working", NOW, "s1", "PermissionResolved",
                                   "allow")
        self.assertTrue(store.apply_event(ev, now=NOW))
        agg = store.aggregate(NOW)
        self.assertEqual(agg["state"], "working")
        self.assertEqual(agg["source"], "resolved")

    def test_resolved_deny_is_thinking(self):
        store = _store()
        store.apply("s1", "waiting", NOW - 5, now=NOW)
        ev = agent_state.HookEvent("thinking", NOW, "s1", "PermissionResolved",
                                   "deny")
        self.assertTrue(store.apply_event(ev, now=NOW))
        self.assertEqual(store.state(NOW), "thinking")

    def test_new_same_session_event_clears_waiting(self):
        store = _store()
        store.apply("s1", "waiting", NOW - 5, now=NOW)
        store.apply("s1", "thinking", NOW - 1, now=NOW)
        self.assertEqual(store.state(NOW), "thinking")

    def test_permission_request_is_waiting(self):
        store = _store()
        ev = agent_state.HookEvent("waiting", NOW, "s1", "PermissionRequest")
        self.assertTrue(store.apply_event(ev, now=NOW))
        agg = store.aggregate(NOW)
        self.assertEqual(agg["state"], "waiting")
        self.assertEqual(agg["source"], "permission_request")

    def test_permission_resolved_beats_same_ts_transcript(self):
        store = _store()
        store.apply_transcript("s1", "working", NOW, "p", now=NOW)
        ev = agent_state.HookEvent("working", NOW, "s1", "PermissionResolved",
                                   "allow")
        self.assertTrue(store.apply_event(ev, now=NOW))
        self.assertEqual(store.aggregate(NOW)["source"], "resolved")
        # 反过来：同时间戳的普通钩子不会覆盖权限结果
        self.assertFalse(store.apply("s1", "thinking", NOW, now=NOW))


class TombstoneTests(unittest.TestCase):
    def test_session_end_clears_and_lists(self):
        store = _store()
        store.apply("s1", "waiting", NOW - 5, now=NOW)
        store.apply("s2", "working", NOW - 5, now=NOW)
        ev = agent_state.HookEvent("clear", NOW, "s1", "SessionEnd")
        self.assertTrue(store.apply_event(ev, now=NOW))
        self.assertEqual(store.state(NOW), "working")
        self.assertEqual(store.ended_sessions(NOW), ["s1"])

    def test_old_events_do_not_revive_ended_session(self):
        store = _store()
        store.apply("s1", "waiting", NOW - 5, now=NOW)
        ev = agent_state.HookEvent("clear", NOW, "s1", "SessionEnd")
        store.apply_event(ev, now=NOW)
        self.assertFalse(store.apply_transcript("s1", "working", NOW - 1,
                                                now=NOW))
        self.assertFalse(store.apply("s1", "waiting", NOW, now=NOW))
        self.assertEqual(store.state(NOW), "")

    def test_newer_event_revives_session(self):
        store = _store()
        store.apply("s1", "waiting", NOW - 5, now=NOW)
        store.apply_event(agent_state.HookEvent("clear", NOW, "s1", "SessionEnd"),
                          now=NOW)
        self.assertTrue(store.apply_transcript("s1", "thinking", NOW + 10,
                                               now=NOW + 10))
        self.assertEqual(store.state(NOW + 10), "thinking")
        self.assertEqual(store.ended_sessions(NOW + 10), [])

    def test_tombstone_expires_after_prune_window(self):
        store = _store()
        store.apply_event(agent_state.HookEvent("clear", NOW, "s1", "SessionEnd"),
                          now=NOW)
        self.assertEqual(store.ended_sessions(NOW + 86399), ["s1"])
        self.assertEqual(store.ended_sessions(NOW + 86401), [])
        self.assertEqual(store.prune(NOW + 86401), 1)
        self.assertEqual(len(store), 0)


class OrderingTests(unittest.TestCase):
    def test_out_of_order_rejected(self):
        store = _store()
        self.assertTrue(store.apply("s1", "working", NOW - 1, now=NOW))
        self.assertFalse(store.apply("s1", "thinking", NOW - 5, now=NOW))
        self.assertEqual(store.state(NOW), "working")

    def test_same_ts_precedence(self):
        store = _store()
        self.assertTrue(store.apply("s1", "thinking", NOW, source="hook",
                                    now=NOW))
        self.assertTrue(store.apply_transcript("s1", "working", NOW, now=NOW))
        self.assertFalse(store.apply("s1", "done", NOW, source="hook", now=NOW))
        self.assertTrue(store.apply("s1", "thinking", NOW,
                                    source="resolved", now=NOW))

    def test_hook_event_without_session_uses_legacy_key(self):
        store = _store()
        ev = agent_state.HookEvent("thinking", NOW, "", "UserPromptSubmit")
        self.assertTrue(store.apply_event(ev, now=NOW))
        self.assertEqual(store.state(NOW), "thinking")
        self.assertEqual(store.ended_sessions(NOW), [])

    def test_apply_event_rejects_non_hook_event(self):
        store = _store()
        self.assertFalse(store.apply_event(("thinking", NOW), now=NOW))
        self.assertFalse(store.apply_event(None, now=NOW))


class PruneAndCapTests(unittest.TestCase):
    def test_prune_removes_expired_keeps_active(self):
        store = _store()
        store.apply("s_done", "done", NOW - 30, now=NOW)
        store.apply("s_work", "working", NOW - 10, now=NOW)
        store.apply("s_wait", "waiting", NOW - 10, now=NOW)
        store.apply("s_old", "thinking", NOW - 2000, now=NOW)
        self.assertEqual(store.prune(NOW), 2)
        self.assertEqual(sorted(r["session"] for r in store.snapshot(NOW)),
                         ["s_wait", "s_work"])

    def test_prune_idempotent_and_clock_failure(self):
        store = _store()
        self.assertEqual(store.prune(NOW), 0)
        broken = ags.SessionStore(clock=lambda: (_ for _ in ()).throw(RuntimeError()))
        self.assertEqual(broken.prune(), 0)
        self.assertEqual(broken.aggregate(), None)
        self.assertEqual(broken.snapshot(), [])
        self.assertEqual(broken.ended_sessions(), [])
        self.assertEqual(broken.counts(), {"waiting": 0, "working": 0,
                                           "thinking": 0, "done": 0})
        self.assertFalse(broken.apply("s1", "working", NOW))

    def test_cap_drops_oldest_sessions(self):
        store = _store()
        for idx in range(70):
            store.apply(f"s{idx:03d}", "working", NOW - 100 + idx, now=NOW)
        self.assertEqual(len(store), agent_state.MAX_TRACKED_SESSIONS)
        snap = store.snapshot(NOW)
        ids = {r["session"] for r in snap}
        self.assertNotIn("s000", ids)
        self.assertIn("s069", ids)

    def test_clear_and_len(self):
        store = _store()
        store.apply("s1", "working", NOW, now=NOW)
        self.assertEqual(len(store), 1)
        store.clear()
        self.assertEqual(len(store), 0)
        self.assertEqual(store.state(NOW), "")


class BubbleTextTests(unittest.TestCase):
    def test_single_session_labels(self):
        counts = {"waiting": 0, "working": 0, "thinking": 1, "done": 0}
        self.assertEqual(ags.bubble_text("thinking", counts), "思考中…")
        self.assertEqual(ags.bubble_text("working", {"working": 1}), "忙碌中…")
        self.assertEqual(ags.bubble_text("waiting", {"waiting": 1}), "等你确认！")
        self.assertEqual(ags.bubble_text("done", {"done": 1}), "刚完成")

    def test_empty_or_unknown_state_hides_bubble(self):
        for state in ("", None, "bogus", 1, ["thinking"]):
            self.assertEqual(ags.bubble_text(state), "", state)

    def test_multi_session_uses_summary(self):
        counts = {"waiting": 1, "working": 0, "thinking": 1, "done": 0}
        self.assertEqual(
            ags.bubble_text("waiting", counts),
            "2 个活跃会话：1 等待确认 · 1 思考")
        counts = {"waiting": 0, "working": 2, "thinking": 1, "done": 0}
        self.assertEqual(
            ags.bubble_text("working", counts),
            "3 个活跃会话：2 忙碌 · 1 思考")

    def test_missing_or_invalid_counts_fall_back_to_single(self):
        for counts in (None, {}, "x", [], {"thinking": "bad"},
                       {"thinking": True}, {"thinking": 0}):
            self.assertEqual(ags.bubble_text("thinking", counts),
                             "思考中…", counts)


if __name__ == "__main__":
    unittest.main()
