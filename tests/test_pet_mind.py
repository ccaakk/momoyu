# -*- coding: utf-8 -*-
"""桌宠心智的纯逻辑单测：不创建 Tk、不联网、不读写真实配置。"""

import random
import unittest
from datetime import datetime, timedelta

import pet.pet_mind as pet_mind


NOW = datetime(2026, 11, 13, 10, 0, 0)


def mind(**overrides):
    state = pet_mind.empty_mind_state(NOW)
    state.update(overrides)
    return state


def pool(thoughts, **overrides):
    data = {"thoughts": thoughts}
    data.update(overrides)
    return pet_mind.normalize_pool(data, now=NOW)


class MindConfigTests(unittest.TestCase):
    def test_defaults(self):
        cfg = pet_mind.clean_mind_config(None)
        self.assertTrue(cfg["enabled"])
        self.assertTrue(cfg["auto_pool_supplement"])
        self.assertEqual(cfg["pool_cooldown_min"], 30)
        self.assertNotIn("pool_supplement_per_day", cfg)
        self.assertEqual(cfg["heartbeat_per_day"], 2)
        self.assertEqual(cfg["thought_interval_s"], 60)
        self.assertEqual(cfg["quiet_start"], "23:00")
        self.assertEqual(cfg["quiet_end"], "07:00")
        self.assertEqual(cfg["config_version"], pet_mind.MIND_CONFIG_VERSION)
        self.assertNotIn("proactive_questions", cfg)
        self.assertNotIn("question_per_day", cfg)
        self.assertNotIn("question_cooldown_min", cfg)

    def test_clamps_numbers(self):
        cfg = pet_mind.clean_mind_config({
            "heartbeat_per_day": 99,
            "heartbeat_idle_min": 0,
            "pool_cooldown_min": 999,
        })
        self.assertEqual(cfg["heartbeat_per_day"], 10)
        self.assertEqual(cfg["heartbeat_idle_min"], 1)
        self.assertEqual(cfg["pool_cooldown_min"], 180)
        self.assertEqual(
            pet_mind.clean_mind_config({"pool_cooldown_min": 0})
            ["pool_cooldown_min"], 5)
        self.assertEqual(
            pet_mind.clean_mind_config({"pool_supplement_per_day": 0})
            ["pool_cooldown_min"], 30)
        self.assertEqual(
            pet_mind.clean_mind_config({"thought_interval_s": 9})
            ["thought_interval_s"], 10)
        self.assertEqual(
            pet_mind.clean_mind_config({"thought_interval_s": 3601})
            ["thought_interval_s"], 3600)
        self.assertEqual(
            pet_mind.clean_mind_config({"thought_interval_s": "abc"})
            ["thought_interval_s"], 60)
        self.assertEqual(
            pet_mind.clean_mind_config({})["thought_interval_s"], 60)

    def test_invalid_quiet_hours_fall_back_individually(self):
        cfg = pet_mind.clean_mind_config({
            "quiet_start": "25:99", "quiet_end": "07:30"})
        self.assertEqual(cfg["quiet_start"], "23:00")
        self.assertEqual(cfg["quiet_end"], "07:30")

    def test_with_enabled_preserves_other_settings(self):
        cfg = pet_mind.with_enabled(
            {"enabled": True, "heartbeat_per_day": 4,
             "thought_interval_s": 120}, False)
        self.assertFalse(cfg["enabled"])
        self.assertEqual(cfg["heartbeat_per_day"], 4)
        self.assertEqual(cfg["thought_interval_s"], 120)
        self.assertTrue(pet_mind.with_enabled(cfg, True)["enabled"])

    def test_string_booleans(self):
        cfg = pet_mind.clean_mind_config({
            "enabled": "false",
            "auto_pool_supplement": "off",
            "ai_heartbeat_enabled": "on",
        })
        self.assertFalse(cfg["enabled"])
        self.assertFalse(cfg["auto_pool_supplement"])
        self.assertTrue(cfg["ai_heartbeat_enabled"])

    def test_old_question_config_keys_are_dropped(self):
        cfg = pet_mind.clean_mind_config({
            "config_version": 3,
            "proactive_questions": False,
            "question_per_day": 1,
            "question_cooldown_min": 99,
        })
        self.assertNotIn("proactive_questions", cfg)
        self.assertNotIn("question_per_day", cfg)
        self.assertNotIn("question_cooldown_min", cfg)
        self.assertEqual(cfg["config_version"],
                         pet_mind.MIND_CONFIG_VERSION)


class MindStateTests(unittest.TestCase):
    def test_empty_state_shape(self):
        state = pet_mind.empty_mind_state(NOW)
        self.assertEqual(state["schema"], pet_mind.MIND_SCHEMA)
        self.assertEqual(state["mood"], 0.0)
        self.assertEqual(state["affinity"], 0)
        self.assertEqual(state["recent_says"], [])
        self.assertEqual(state["counters"]["pools_day"], 0)
        self.assertEqual(state["counters"]["pools_hour"], 0)
        self.assertEqual(state["last_events"]["pool"], "")
        self.assertEqual(state["pool_last_at"],
                         {name: "" for name in pet_mind.STATES})
        self.assertNotIn("asked_questions", state)
        self.assertNotIn("consumed_thoughts", state)
        self.assertNotIn("consumed_questions", state)
        self.assertNotIn("pending_questions", state)

    def test_clamps_values(self):
        state = pet_mind.clean_mind_state({
            "mood": 9, "energy": -3, "affinity": 500, "streak_days": -1})
        self.assertEqual(state["mood"], 1.0)
        self.assertEqual(state["energy"], 0.0)
        self.assertEqual(state["affinity"], 100)
        self.assertEqual(state["streak_days"], 0)

    def test_prunes_recent_says(self):
        items = [{"text": f"第{i}句", "kind": "thought", "at": ""}
                 for i in range(20)]
        state = pet_mind.clean_mind_state({"recent_says": items})
        self.assertEqual(len(state["recent_says"]), 12)
        self.assertEqual(state["recent_says"][-1]["text"], "第19句")
        self.assertLessEqual(len(state["recent_says"][-1]["text"]), 60)

    def test_drops_legacy_question_and_consumption_fields(self):
        state = pet_mind.clean_mind_state({
            "schema": 2,
            "asked_questions": {"q-1": NOW.isoformat()},
            "consumed_thoughts": {"t-1": NOW.isoformat()},
            "consumed_questions": {"q-1": NOW.isoformat()},
            "pending_questions": {"q-1": {"text": "问"}},
            "counters": {
                "pools_day": 2, "pools_hour": 1,
                "questions_day": 3, "questions_hour": 2,
            },
            "last_events": {"pool": NOW.isoformat(),
                            "question": NOW.isoformat()},
        }, now=NOW)
        self.assertNotIn("asked_questions", state)
        self.assertNotIn("consumed_thoughts", state)
        self.assertNotIn("consumed_questions", state)
        self.assertNotIn("pending_questions", state)
        self.assertEqual(state["counters"]["pools_day"], 2)
        self.assertEqual(state["counters"]["pools_hour"], 1)
        self.assertNotIn("questions_day", state["counters"])
        self.assertEqual(state["last_events"]["pool"], NOW.isoformat())
        self.assertNotIn("question", state["last_events"])

    def test_pool_last_at_tolerates_corrupt_values(self):
        state = pet_mind.clean_mind_state({
            "pool_last_at": {
                "working": NOW.isoformat(),
                "lunch": "not-a-date",
                "unknown": NOW.isoformat(),
            },
        }, now=NOW)
        self.assertEqual(state["pool_last_at"]["working"], NOW.isoformat())
        self.assertEqual(state["pool_last_at"]["lunch"], "")
        self.assertNotIn("unknown", state["pool_last_at"])
        self.assertEqual(
            set(state["pool_last_at"]), set(pet_mind.STATES))

    def test_non_dict_input(self):
        state = pet_mind.clean_mind_state("oops")
        self.assertEqual(state["schema"], pet_mind.MIND_SCHEMA)


class MoodTests(unittest.TestCase):
    def test_rest_target_is_higher_than_working(self):
        work = pet_mind.state_targets("working", NOW)
        rest = pet_mind.state_targets("rest", NOW)
        self.assertGreater(rest[0], work[0])
        self.assertGreater(rest[1], work[1])

    def test_decay_half_life(self):
        state = pet_mind.empty_mind_state(NOW)
        state["mood"] = 0.0
        state["updated_at"] = (NOW - timedelta(hours=6)).isoformat()
        result = pet_mind.decay_mind(state, NOW, "working")
        self.assertAlmostEqual(result["mood"], 0.025, places=4)

    def test_decay_zero_elapsed_keeps_values(self):
        state = pet_mind.empty_mind_state(NOW)
        state["mood"] = 0.42
        result = pet_mind.decay_mind(state, NOW, "working")
        self.assertEqual(result["mood"], 0.42)

    def test_state_change_applies_immediate_reaction(self):
        state = pet_mind.empty_mind_state(NOW)
        state["mood"] = 0.0
        result = pet_mind.apply_state_change(state, "working", "lunch", NOW)
        self.assertAlmostEqual(result["mood"], 0.08, places=4)

    def test_note_event_affinity_daily_cap(self):
        state = pet_mind.empty_mind_state(NOW)
        for _ in range(20):
            state = pet_mind.note_event(state, "chat", NOW)
        self.assertEqual(state["affinity"], pet_mind.AFFINITY_DAILY_GAIN_CAP)

    def test_missed_days_decay_affinity(self):
        state = pet_mind.empty_mind_state(NOW)
        state["affinity"] = 10
        state["last_seen_date"] = "2026-11-10"
        result = pet_mind.note_event(state, "thought", NOW)
        self.assertEqual(result["affinity"], 8)

    def test_consecutive_day_keeps_affinity_and_streak(self):
        state = pet_mind.empty_mind_state(NOW)
        state["affinity"] = 10
        state["streak_days"] = 2
        state["last_seen_date"] = "2026-11-12"
        result = pet_mind.note_event(state, "thought", NOW)
        self.assertEqual(result["affinity"], 10)
        self.assertEqual(result["streak_days"], 3)

    def test_classify_mood_boundaries(self):
        self.assertEqual(pet_mind.classify_mood(0.0, 0.1), "sleepy")
        self.assertEqual(pet_mind.classify_mood(-0.5, 0.8), "sad")
        self.assertEqual(pet_mind.classify_mood(0.4, 0.8), "happy")
        self.assertEqual(pet_mind.classify_mood(0.2, 0.8), "curious")
        self.assertEqual(pet_mind.classify_mood(0.0, 0.8), "neutral")


class ExpressionTests(unittest.TestCase):
    def test_prefers_available_actions(self):
        expr = pet_mind.expression_for_mood(
            "happy", {"jumping": ("a",)}, rng=random.Random(1))
        self.assertEqual(expr["action"], "jumping")
        self.assertEqual(expr["fx"], "hearts")

    def test_no_available_actions(self):
        expr = pet_mind.expression_for_mood(
            "curious", {}, rng=random.Random(1))
        self.assertIsNone(expr["action"])
        self.assertEqual(expr["fx"], "stars")

    def test_sleepy_uses_zzz(self):
        expr = pet_mind.expression_for_mood("sleepy", {}, rng=random.Random(1))
        self.assertEqual(expr["fx"], "zzz")


class MasterPoolTests(unittest.TestCase):
    def test_static_pool_has_only_thoughts(self):
        static = pet_mind.static_pool()
        self.assertTrue(any(static["thoughts"].values()))
        self.assertNotIn("questions", static)
        self.assertEqual(static["schema"], 3)

    def test_normalize_preserves_added_and_used(self):
        tid = pet_mind.thought_id("甲")
        data = {
            "schema": 2,
            "thoughts": {"working": ["甲"]},
            "added": {tid: (NOW - timedelta(days=2)).isoformat()},
            "used": {tid: {"at": NOW.isoformat(), "count": 3}},
            "generated_at": (NOW - timedelta(days=3)).isoformat(),
        }
        result = pet_mind.normalize_pool(data, now=NOW)
        self.assertEqual(result["thoughts"]["working"], ["甲"])
        self.assertEqual(result["added"][tid],
                         (NOW - timedelta(days=2)).isoformat())
        self.assertEqual(result["used"][tid]["count"], 3)
        self.assertEqual(result["generated_at"],
                         (NOW - timedelta(days=3)).isoformat())

    def test_normalize_drops_orphan_and_invalid_metadata(self):
        data = {
            "thoughts": {"working": ["甲"]},
            "added": {"t-missing": NOW.isoformat(), "t-bad": "oops"},
            "used": {"t-missing": {"at": NOW.isoformat(), "count": 1}},
        }
        result = pet_mind.normalize_pool(data, now=NOW)
        tid = pet_mind.thought_id("甲")
        self.assertNotIn("t-missing", result["added"])
        self.assertNotIn("t-bad", result["added"])
        self.assertNotIn("t-missing", result["used"])
        self.assertEqual(result["added"][tid], NOW.isoformat())

    def test_normalize_dedupes_across_groups(self):
        result = pet_mind.normalize_pool({
            "thoughts": {
                "working": ["重复", "工作"],
                "common": ["重复", "公共"],
            },
        }, now=NOW)
        self.assertEqual(result["thoughts"]["working"], ["重复", "工作"])
        self.assertEqual(result["thoughts"]["common"], ["公共"])

    def test_normalize_used_accepts_legacy_iso_value(self):
        tid = pet_mind.thought_id("甲")
        result = pet_mind.normalize_pool({
            "thoughts": {"working": ["甲"]},
            "used": {tid: (NOW - timedelta(hours=1)).isoformat()},
        }, now=NOW)
        self.assertEqual(result["used"][tid]["at"],
                         (NOW - timedelta(hours=1)).isoformat())
        self.assertEqual(result["used"][tid]["count"], 1)

    def test_prune_drops_older_than_30_days(self):
        old_tid = pet_mind.thought_id("旧")
        new_tid = pet_mind.thought_id("新")
        result = pet_mind.prune_master_pool({
            "thoughts": {"working": ["旧", "新"]},
            "added": {
                old_tid: (NOW - timedelta(days=31)).isoformat(),
                new_tid: (NOW - timedelta(days=29)).isoformat(),
            },
        }, NOW)
        self.assertEqual(result["thoughts"]["working"], ["新"])
        self.assertNotIn(old_tid, result["added"])

    def test_prune_keeps_400_newest_by_added(self):
        thoughts = [f"话{i}" for i in range(401)]
        added = {}
        for index, text in enumerate(thoughts):
            added[pet_mind.thought_id(text)] = (
                NOW - timedelta(minutes=401 - index)).isoformat()
        result = pet_mind.prune_master_pool({
            "thoughts": {"working": thoughts},
            "added": added,
        }, NOW)
        kept = result["thoughts"]["working"]
        self.assertEqual(len(kept), 400)
        self.assertNotIn("话0", kept)
        self.assertIn("话400", kept)

    def test_merge_batch_skips_existing_recent_and_used(self):
        current = pool({"working": ["旧"]})
        used = pet_mind.normalize_used({"used": {
            pet_mind.thought_id("已用"): {
                "text": "已用", "group": "working",
                "at": NOW.isoformat(), "count": 1}}}, now=NOW)
        addition = {
            "thoughts": {"working": ["旧", "新", "刚说过", "已用"]},
            "generated_at": NOW.isoformat(),
            "model": "m",
        }
        state = mind(recent_says=[
            {"text": "刚说过", "kind": "thought", "at": ""}])
        result = pet_mind.merge_pool_batch(
            current, addition, state, NOW, used=used)
        self.assertEqual(result["thoughts"]["working"], ["旧", "新"])
        new_tid = pet_mind.thought_id("新")
        self.assertEqual(result["used"], {})
        self.assertEqual(result["added"][new_tid], NOW.isoformat())
        self.assertEqual(result["generated_at"], NOW.isoformat())
        self.assertEqual(result["model"], "m")

    def test_mark_used_moves_line_to_used(self):
        master, used = pet_mind.mark_thought_used(
            pool({"working": ["甲"]}), pet_mind.empty_used(NOW), "甲", NOW)
        self.assertEqual(master["thoughts"]["working"], [])
        tid = pet_mind.thought_id("甲")
        entry = used["used"][tid]
        self.assertEqual(entry["text"], "甲")
        self.assertEqual(entry["group"], "working")
        self.assertEqual(entry["count"], 1)
        self.assertEqual(entry["at"], NOW.isoformat())

    def test_mark_used_recycled_updates_count(self):
        master, used = pet_mind.mark_thought_used(
            pool({"working": ["甲"]}), pet_mind.empty_used(NOW), "甲",
            NOW - timedelta(hours=1))
        master, used = pet_mind.mark_thought_used(master, used, "甲", NOW)
        tid = pet_mind.thought_id("甲")
        self.assertEqual(used["used"][tid]["count"], 2)
        self.assertEqual(used["used"][tid]["at"], NOW.isoformat())
        self.assertEqual(master["thoughts"]["working"], [])

    def test_mark_used_static_is_noop(self):
        master, used = pet_mind.mark_thought_used(
            pool({"working": ["甲"]}), pet_mind.empty_used(NOW),
            "静态台词", NOW)
        self.assertEqual(master["thoughts"]["working"], ["甲"])
        self.assertEqual(used["used"], {})

    def test_select_excludes_recent(self):
        master = pool({"working": ["甲", "乙"]})
        state = mind(recent_says=[
            {"text": "甲", "kind": "thought", "at": ""}])
        self.assertEqual(pet_mind.select_thought(
            master, state, "working", rng=random.Random(1), now=NOW), "乙")

    def test_select_includes_common(self):
        master = pool({"working": [], "common": ["公共"]})
        self.assertEqual(pet_mind.select_thought(
            master, mind(), "working", rng=random.Random(1), now=NOW),
            "公共")

    def test_select_returns_none_instead_of_relaxing_recent(self):
        master = pool({"working": ["甲"]})
        state = mind(recent_says=[
            {"text": "甲", "kind": "thought", "at": ""}])
        self.assertIsNone(pet_mind.select_thought(
            master, state, "working", rng=random.Random(1), now=NOW))

    def test_select_recycled_chooses_randomly_from_used(self):
        master = pool({"working": ["甲", "乙"]})
        used = pet_mind.empty_used(NOW)
        master, used = pet_mind.mark_thought_used(
            master, used, "甲", NOW - timedelta(hours=2))
        master, used = pet_mind.mark_thought_used(
            master, used, "乙", NOW - timedelta(hours=1))
        results = {pet_mind.select_recycled_thought(
            used, mind(), "working", rng=random.Random(seed), now=NOW)
            for seed in range(20)}
        self.assertEqual(results, {"甲", "乙"})

    def test_select_recycled_avoids_last_three_recent(self):
        master = pool({"working": ["甲", "乙"]})
        used = pet_mind.empty_used(NOW)
        master, used = pet_mind.mark_thought_used(
            master, used, "甲", NOW - timedelta(hours=2))
        master, used = pet_mind.mark_thought_used(
            master, used, "乙", NOW - timedelta(hours=1))
        state = mind(recent_says=[
            {"text": "甲", "kind": "thought", "at": ""}])
        self.assertEqual(pet_mind.select_recycled_thought(
            used, state, "working", now=NOW), "乙")

    def test_select_recycled_falls_back_to_all_when_all_recent(self):
        master = pool({"working": ["甲", "乙"]})
        used = pet_mind.empty_used(NOW)
        master, used = pet_mind.mark_thought_used(
            master, used, "甲", NOW - timedelta(hours=2))
        master, used = pet_mind.mark_thought_used(
            master, used, "乙", NOW - timedelta(hours=1))
        state = mind(recent_says=[
            {"text": "甲", "kind": "thought", "at": ""},
            {"text": "乙", "kind": "thought", "at": ""}])
        # 全部候选都刚说过时，回退到所有条目里随机复用
        results = {pet_mind.select_recycled_thought(
            used, state, "working", rng=random.Random(seed), now=NOW)
            for seed in range(20)}
        self.assertEqual(results, {"甲", "乙"})

    def test_remaining_thoughts_counts_current_state_only(self):
        master = pool({"working": ["甲", "乙"]})
        self.assertEqual(pet_mind.remaining_thoughts(
            master, mind(), "working", now=NOW), 2)
        common_only = pool({
            "working": [], "common": [f"公共{i}" for i in range(10)]})
        self.assertEqual(pet_mind.remaining_thoughts(
            common_only, mind(), "working", now=NOW), 0)

    def test_needs_supplement_ignores_common(self):
        cfg = pet_mind.clean_mind_config(None)
        self.assertTrue(pet_mind.needs_pool_supplement(
            pool({"working": ["甲"]}), mind(), "working", NOW, cfg))
        enough = pool({"working": [f"话{i}" for i in range(5)]})
        self.assertFalse(pet_mind.needs_pool_supplement(
            enough, mind(), "working", NOW, cfg))
        common_only = pool({
            "working": [], "common": [f"公共{i}" for i in range(10)]})
        self.assertTrue(pet_mind.needs_pool_supplement(
            common_only, mind(), "working", NOW, cfg))
        disabled = pet_mind.clean_mind_config(
            {"auto_pool_supplement": False})
        self.assertFalse(pet_mind.needs_pool_supplement(
            pool({"working": ["甲"]}), mind(), "working", NOW, disabled))

    def test_needs_supplement_independent_per_state(self):
        cfg = pet_mind.clean_mind_config(None)
        for state in pet_mind.STATES:
            self.assertTrue(pet_mind.needs_pool_supplement(
                pool({state: ["甲"]}), mind(), state, NOW, cfg))
            enough = pool({state: [f"话{i}" for i in range(5)]})
            self.assertFalse(pet_mind.needs_pool_supplement(
                enough, mind(), state, NOW, cfg))

    def test_migrate_pool_used_moves_lines(self):
        legacy = pet_mind.normalize_pool({
            "thoughts": {"working": ["甲", "乙"]},
            "used": {pet_mind.thought_id("甲"): {
                "at": NOW.isoformat(), "count": 2}},
        }, now=NOW)
        master, used = pet_mind.migrate_pool_used(
            legacy, pet_mind.empty_used(NOW), NOW)
        self.assertEqual(master["thoughts"]["working"], ["乙"])
        self.assertEqual(master["used"], {})
        entry = used["used"][pet_mind.thought_id("甲")]
        self.assertEqual(entry["text"], "甲")
        self.assertEqual(entry["group"], "working")
        self.assertEqual(entry["count"], 2)

    def test_migrate_consumed_thoughts(self):
        master = pool({"working": ["甲", "乙"]})
        master, used = pet_mind.migrate_consumed_thoughts(
            master,
            pet_mind.empty_used(NOW),
            {
                pet_mind.thought_id("甲"): (
                    NOW - timedelta(days=2)).isoformat(),
                "t-missing": NOW.isoformat(),
                pet_mind.thought_id("乙"): (
                    NOW - timedelta(days=45)).isoformat(),
            },
            NOW)
        self.assertIn(pet_mind.thought_id("甲"), used["used"])
        self.assertNotIn("t-missing", used["used"])
        self.assertNotIn(pet_mind.thought_id("乙"), used["used"])
        # 甲已迁移走，乙因过期留在未用池
        self.assertEqual(master["thoughts"]["working"], ["乙"])
        self.assertTrue(master["legacy_consumed_migrated"])

    def test_remove_thoughts_in_used_reconciles(self):
        master = pool({"working": ["甲", "乙"]})
        used = pet_mind.normalize_used({"used": {
            pet_mind.thought_id("甲"): {
                "text": "甲", "group": "working",
                "at": NOW.isoformat(), "count": 1}}}, now=NOW)
        reconciled = pet_mind.remove_thoughts_in_used(master, used, NOW)
        self.assertEqual(reconciled["thoughts"]["working"], ["乙"])

    def test_restore_used_thoughts_dedupes_and_clears(self):
        master = pool({"working": ["乙"]})
        used = pet_mind.normalize_used({"used": {
            pet_mind.thought_id("甲"): {
                "text": "甲", "group": "working",
                "at": NOW.isoformat(), "count": 2},
            pet_mind.thought_id("乙"): {
                "text": "乙", "group": "working",
                "at": NOW.isoformat(), "count": 1}}}, now=NOW)
        restored, empty = pet_mind.restore_used_thoughts(master, used, NOW)
        self.assertEqual(sorted(restored["thoughts"]["working"]), ["乙", "甲"])
        self.assertEqual(empty["used"], {})

    def test_normalize_used_tolerates_corrupt_entries(self):
        result = pet_mind.normalize_used({"used": {
            "bad": {"text": "", "group": "working"},
            "t-x": {"text": "甲", "group": "bogus",
                    "at": "not-a-date", "count": -3},
        }}, now=NOW)
        tid = pet_mind.thought_id("甲")
        self.assertNotIn("bad", result["used"])
        self.assertNotIn("t-x", result["used"])
        self.assertEqual(result["used"][tid]["text"], "甲")
        self.assertEqual(result["used"][tid]["group"], "common")
        self.assertEqual(result["used"][tid]["at"], NOW.isoformat())
        self.assertEqual(result["used"][tid]["count"], 1)

    def test_prune_used_drops_expired(self):
        used = pet_mind.normalize_used({"used": {
            pet_mind.thought_id("旧"): {
                "text": "旧", "group": "working",
                "at": (NOW - timedelta(days=31)).isoformat(), "count": 1},
            pet_mind.thought_id("新"): {
                "text": "新", "group": "working",
                "at": (NOW - timedelta(days=29)).isoformat(), "count": 1},
        }}, now=NOW)
        result = pet_mind.prune_used(used, NOW)
        self.assertIn(pet_mind.thought_id("新"), result["used"])
        self.assertNotIn(pet_mind.thought_id("旧"), result["used"])

    def test_prune_used_keeps_oldest_at_cap(self):
        entries = {}
        for index in range(pet_mind.MIND_USED_MAX_ENTRIES + 1):
            text = f"话{index}"
            entries[pet_mind.thought_id(text)] = {
                "text": text, "group": "working",
                "at": (NOW - timedelta(minutes=index)).isoformat(),
                "count": 1}
        used = pet_mind.normalize_used({"used": entries}, now=NOW)
        result = pet_mind.prune_used(used, NOW)
        self.assertEqual(
            len(result["used"]), pet_mind.MIND_USED_MAX_ENTRIES)
        self.assertNotIn(pet_mind.thought_id("话0"), result["used"])
        self.assertIn(
            pet_mind.thought_id(f"话{pet_mind.MIND_USED_MAX_ENTRIES}"),
            result["used"])


class RateLimitTests(unittest.TestCase):
    def test_thought_min_gap(self):
        cfg = pet_mind.clean_mind_config(None)
        state = pet_mind.note_spoken(mind(), "一句", "thought", NOW)
        self.assertFalse(pet_mind.rate_limit_ok(
            state, "thought", NOW + timedelta(seconds=59), cfg))
        self.assertTrue(pet_mind.rate_limit_ok(
            state, "thought", NOW + timedelta(seconds=60), cfg))

    def test_heartbeat_daily_cap_from_config(self):
        cfg = pet_mind.clean_mind_config({"heartbeat_per_day": 1})
        state = pet_mind.note_spoken(mind(), "心跳", "heartbeat", NOW)
        self.assertFalse(pet_mind.rate_limit_ok(
            state, "heartbeat", NOW + timedelta(hours=2), cfg))

    def test_heartbeat_zero_means_disabled(self):
        cfg = pet_mind.clean_mind_config({"heartbeat_per_day": 0})
        self.assertFalse(pet_mind.rate_limit_ok(mind(), "heartbeat", NOW, cfg))

    def test_thought_has_no_hour_or_day_cap(self):
        cfg = pet_mind.clean_mind_config(None)
        state = mind()
        for index in range(120):
            state = pet_mind.note_spoken(
                state, f"第{index}句", "thought", NOW)
        self.assertTrue(pet_mind.rate_limit_ok(
            state, "thought", NOW + timedelta(seconds=60), cfg))

    def test_thought_limits_follow_config(self):
        limits = pet_mind.rate_limits_for(
            "thought", {"thought_interval_s": 15})
        self.assertEqual(limits.min_gap_s, 15)
        self.assertIsNone(limits.per_hour)
        self.assertIsNone(limits.per_day)
        self.assertEqual(
            pet_mind.rate_limits_for("thought", None).min_gap_s, 60)

    def test_heartbeat_limits_ignore_thought_interval(self):
        limits = pet_mind.rate_limits_for(
            "heartbeat",
            {"heartbeat_per_day": 4, "thought_interval_s": 10})
        self.assertEqual(limits.min_gap_s, 3600)
        self.assertEqual(limits.per_hour, 1)
        self.assertEqual(limits.per_day, 4)

    def test_thought_min_gap_uses_custom_interval(self):
        state = pet_mind.note_spoken(mind(), "一句", "thought", NOW)

        fast = pet_mind.clean_mind_config({"thought_interval_s": 10})
        self.assertFalse(pet_mind.rate_limit_ok(
            state, "thought", NOW + timedelta(seconds=9), fast))
        self.assertTrue(pet_mind.rate_limit_ok(
            state, "thought", NOW + timedelta(seconds=10), fast))

        slow = pet_mind.clean_mind_config({"thought_interval_s": 120})
        self.assertFalse(pet_mind.rate_limit_ok(
            state, "thought", NOW + timedelta(seconds=119), slow))
        self.assertTrue(pet_mind.rate_limit_ok(
            state, "thought", NOW + timedelta(seconds=120), slow))

    def test_min_gap_wait_s(self):
        cfg = pet_mind.clean_mind_config({"thought_interval_s": 100})
        state = pet_mind.note_spoken(mind(), "一句", "thought", NOW)
        self.assertAlmostEqual(pet_mind.min_gap_wait_s(
            state, "thought", NOW + timedelta(seconds=40), cfg), 60.0)
        self.assertEqual(pet_mind.min_gap_wait_s(
            state, "thought", NOW + timedelta(seconds=101), cfg), 0.0)
        self.assertEqual(pet_mind.min_gap_wait_s(
            mind(), "thought", NOW, cfg), 0.0)


class TickDelayTests(unittest.TestCase):
    def test_short_interval_caps_normal_tick(self):
        self.assertEqual(
            pet_mind.tick_delay_ms(10, None, 20000), 10300)

    def test_long_interval_keeps_normal_tick(self):
        self.assertEqual(
            pet_mind.tick_delay_ms(60, None, 20000), 20000)

    def test_wait_tightens_delay(self):
        self.assertEqual(
            pet_mind.tick_delay_ms(300, 5.0, 20000), 5300)

    def test_wait_never_extends_normal(self):
        self.assertEqual(
            pet_mind.tick_delay_ms(300, 250.0, 20000), 20000)

    def test_delay_has_floor(self):
        self.assertEqual(
            pet_mind.tick_delay_ms(10, 0.0, 20000), 1000)

    def test_shorter_normal_is_respected(self):
        self.assertEqual(
            pet_mind.tick_delay_ms(10, None, 800), 800)


class PoolCooldownTests(unittest.TestCase):
    def test_default_and_boundary(self):
        cfg = pet_mind.clean_mind_config(None)
        state = mind()
        self.assertTrue(pet_mind.pool_cooldown_ok(
            state, "working", NOW, cfg))
        state = pet_mind.note_pool_attempt(state, "working", NOW)
        self.assertFalse(pet_mind.pool_cooldown_ok(
            state, "working", NOW + timedelta(minutes=29), cfg))
        self.assertTrue(pet_mind.pool_cooldown_ok(
            state, "working", NOW + timedelta(minutes=30), cfg))

    def test_states_are_independent(self):
        cfg = pet_mind.clean_mind_config(None)
        state = pet_mind.note_pool_attempt(mind(), "working", NOW)
        self.assertFalse(pet_mind.pool_cooldown_ok(
            state, "working", NOW + timedelta(minutes=1), cfg))
        self.assertTrue(pet_mind.pool_cooldown_ok(
            state, "lunch", NOW + timedelta(minutes=1), cfg))
        self.assertEqual(state["pool_last_at"]["lunch"], "")

    def test_custom_cooldown(self):
        cfg = pet_mind.clean_mind_config({"pool_cooldown_min": 10})
        state = pet_mind.note_pool_attempt(mind(), "working", NOW)
        self.assertTrue(pet_mind.pool_cooldown_ok(
            state, "working", NOW + timedelta(minutes=10), cfg))

    def test_disabled_companion_blocks(self):
        cfg = pet_mind.clean_mind_config({"enabled": False})
        self.assertFalse(pet_mind.pool_cooldown_ok(
            mind(), "working", NOW, cfg))

    def test_invalid_state_falls_back_to_working(self):
        cfg = pet_mind.clean_mind_config(None)
        state = pet_mind.note_pool_attempt(mind(), "bogus", NOW)
        self.assertEqual(state["pool_last_at"]["working"], NOW.isoformat())
        self.assertFalse(pet_mind.pool_cooldown_ok(
            state, "working", NOW + timedelta(minutes=1), cfg))


class QuietHoursTests(unittest.TestCase):
    def test_wraps_midnight(self):
        self.assertTrue(pet_mind.is_quiet_time(
            datetime(2026, 11, 13, 23, 30), 23 * 60, 7 * 60))
        self.assertTrue(pet_mind.is_quiet_time(
            datetime(2026, 11, 13, 6, 59), 23 * 60, 7 * 60))
        self.assertFalse(pet_mind.is_quiet_time(
            datetime(2026, 11, 13, 12, 0), 23 * 60, 7 * 60))

    def test_equal_bounds_means_disabled(self):
        self.assertFalse(pet_mind.is_quiet_time(
            datetime(2026, 11, 13, 12, 0), 60, 60))

    def test_parse_clock(self):
        self.assertEqual(pet_mind.parse_clock_minutes("07:30", -1), 450)
        self.assertEqual(pet_mind.parse_clock_minutes("7:05", -1), 425)
        self.assertEqual(pet_mind.parse_clock_minutes("bad", -1), -1)


class GateTests(unittest.TestCase):
    def test_allows_quiet_idle_pet(self):
        self.assertTrue(pet_mind.can_proactively_speak())

    def test_blocks_each_condition(self):
        for key in ("hidden", "modal", "dragging", "bubble_visible",
                    "chat_open", "reminder_open"):
            self.assertFalse(
                pet_mind.can_proactively_speak(**{key: True}), key)
        self.assertFalse(pet_mind.can_proactively_speak(anim="action"))


class NoteSpokenTests(unittest.TestCase):
    def test_records_text_and_counters(self):
        state = pet_mind.note_spoken(mind(), "一句", "thought", NOW)
        self.assertEqual(state["recent_says"][-1]["text"], "一句")
        self.assertEqual(state["counters"]["thoughts_day"], 1)
        self.assertEqual(state["last_events"]["thought"], NOW.isoformat())

    def test_count_false_records_text_without_incrementing(self):
        state = pet_mind.note_spoken(
            mind(), "回一句", "heartbeat", NOW, count=False)
        self.assertEqual(state["recent_says"][-1]["text"], "回一句")
        self.assertEqual(state["counters"]["heartbeats_day"], 0)


if __name__ == "__main__":
    unittest.main()
