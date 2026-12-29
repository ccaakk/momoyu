# -*- coding: utf-8 -*-
"""pet_state 纯逻辑状态机单元测试（无 Tk / 无网络）。"""

from __future__ import annotations

import unittest

import pet_state

# 所有标准动作都可用（模拟功能齐全的图集皮肤）
ALL_ACTIONS = {name: ("k",) for name in pet_state.ACTION_ORDER}
# 迁移前 work_timer.STATE_ACTION_POOL 的五个时段权重（应保持不变）
LEGACY_POOLS = {
    "before": {"waiting": 4, "review": 4},
    "working": {"review": 5, "waiting": 3, "running": 3, "failed": 2},
    "lunch": {"waiting": 4, "review": 4},
    "after": {"waving": 4, "jumping": 4, "review": 2},
    "rest": {"review": 4, "waving": 3, "jumping": 3},
}


class NormalizeWorkStateTests(unittest.TestCase):
    def test_valid_states_pass_through(self):
        for state in pet_state.WORK_STATES:
            self.assertEqual(pet_state.normalize_work_state(state), state)

    def test_invalid_values_fall_back_to_working(self):
        for bad in (None, "", "moyu", "WORKING", 1, [], {}, "unknown"):
            self.assertEqual(pet_state.normalize_work_state(bad), "working")


class ActivityStateTests(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(pet_state.ACTIVITY_STATES,
                         pet_state.WORK_STATES + (pet_state.MOYU_STATE,))
        self.assertNotIn(pet_state.MOYU_STATE, pet_state.WORK_STATES)

    def test_working_with_moyu_is_moyu(self):
        facts = pet_state.PetFacts(work_state="working", moyu=True)
        self.assertEqual(pet_state.activity_state(facts), "moyu")

    def test_moyu_ignored_outside_working(self):
        for state in ("before", "lunch", "after", "rest"):
            facts = pet_state.PetFacts(work_state=state, moyu=True)
            self.assertEqual(pet_state.activity_state(facts), state)

    def test_invalid_work_state_normalizes_then_moyu(self):
        facts = pet_state.PetFacts(work_state="???", moyu=True)
        self.assertEqual(pet_state.activity_state(facts), "moyu")

    def test_no_moyu_returns_work_state(self):
        for state in pet_state.WORK_STATES:
            facts = pet_state.PetFacts(work_state=state)
            self.assertEqual(pet_state.activity_state(facts), state)


class FoldStateTests(unittest.TestCase):
    def test_empty_facts_default_working(self):
        self.assertEqual(pet_state.fold_state(pet_state.PetFacts()), "working")

    def test_each_overlay_wins_alone(self):
        for overlay in pet_state.OVERLAY_STATES:
            facts = pet_state.PetFacts(work_state="lunch", **{overlay: True})
            self.assertEqual(pet_state.fold_state(facts), overlay)

    def test_priority_order(self):
        cases = (
            (("dragging", "flying", "reminder", "chat", "asleep", "resting"),
             "dragging"),
            (("flying", "reminder", "chat"), "flying"),
            (("reminder", "chat", "asleep"), "reminder"),
            (("chat", "asleep", "resting"), "chat"),
            (("asleep", "resting"), "asleep"),
        )
        for overlays, expected in cases:
            flags = {name: True for name in overlays}
            self.assertEqual(
                pet_state.fold_state(pet_state.PetFacts(**flags)), expected)

    def test_resting_masks_moyu(self):
        facts = pet_state.PetFacts(work_state="working", moyu=True, resting=True)
        self.assertEqual(pet_state.fold_state(facts), "resting")

    def test_no_overlay_shows_activity(self):
        facts = pet_state.PetFacts(work_state="working", moyu=True)
        self.assertEqual(pet_state.fold_state(facts), "moyu")

    def test_priority_constant_covers_all_overlays(self):
        self.assertEqual(set(pet_state.OVERLAY_PRIORITY),
                         set(pet_state.OVERLAY_STATES))


class QuoteGroupTests(unittest.TestCase):
    def test_state_groups_kept(self):
        for state in ("lunch", "after", "rest"):
            self.assertEqual(pet_state.quote_group(state, False), state)
            self.assertEqual(pet_state.quote_group(state, True), state)

    def test_before_and_working_map_to_working(self):
        self.assertEqual(pet_state.quote_group("before", False), "working")
        self.assertEqual(pet_state.quote_group("working", False), "working")
        self.assertEqual(pet_state.quote_group("before", True), "working")

    def test_working_with_moyu_is_moyu(self):
        self.assertEqual(pet_state.quote_group("working", True), "moyu")

    def test_invalid_falls_back(self):
        self.assertEqual(pet_state.quote_group("???", False), "working")
        self.assertEqual(pet_state.quote_group(None, True), "moyu")


class AmbientPoolTests(unittest.TestCase):
    def test_working_pool_weighted(self):
        pool = pet_state.ambient_pool("working", ALL_ACTIONS)
        self.assertEqual(pool.count("review"), 5)
        self.assertEqual(pool.count("waiting"), 3)
        self.assertEqual(pool.count("running"), 3)
        self.assertEqual(pool.count("failed"), 2)
        # 权重表外的标准动作各占 1 份稀有
        for name in ("waving", "jumping", "run_right", "run_left"):
            self.assertEqual(pool.count(name), 1)
        self.assertEqual(len(pool), 17)

    def test_moyu_pool_prefers_review(self):
        weights = pet_state.AMBIENT_POOLS["moyu"]
        self.assertNotIn("failed", weights)
        pool = pet_state.ambient_pool("moyu", ALL_ACTIONS)
        self.assertEqual(pool.count("review"), 5)
        self.assertEqual(pool.count("running"), 3)
        self.assertEqual(pool.count("waving"), 3)
        self.assertEqual(pool.count("waiting"), 2)
        self.assertEqual(pool.count("failed"), pet_state.RARE_ACTION_WEIGHT)
        self.assertEqual(len(pool), 17)

    def test_missing_skin_actions_are_filtered(self):
        actions = {"waving": ("a",), "jumping": ("b",)}
        pool = pet_state.ambient_pool("working", actions)
        self.assertEqual(sorted(pool), ["jumping", "waving"])
        self.assertEqual(pet_state.ambient_pool("moyu", actions).count("waving"), 3)

    def test_overlay_and_unknown_states_are_quiet(self):
        for state in pet_state.OVERLAY_STATES + ("???", ""):
            self.assertEqual(pet_state.ambient_pool(state, ALL_ACTIONS), [])

    def test_bad_actions_input(self):
        for bad in (None, {}, [], "waving", 3):
            self.assertEqual(pet_state.ambient_pool("working", bad), [])

    def test_actions_outside_order_never_enter_pool(self):
        actions = dict(ALL_ACTIONS, click=("c",), custom=("x",))
        pool = pet_state.ambient_pool("working", actions)
        self.assertNotIn("click", pool)
        self.assertNotIn("custom", pool)

    def test_every_pool_state_is_an_activity(self):
        self.assertEqual(set(pet_state.AMBIENT_POOLS),
                         set(pet_state.ACTIVITY_STATES))
        for state, weights in LEGACY_POOLS.items():
            self.assertEqual(pet_state.AMBIENT_POOLS[state], weights)


class EnterActionsTests(unittest.TestCase):
    def test_into_moyu_is_review(self):
        self.assertEqual(pet_state.enter_actions("working", "moyu"), ("review",))

    def test_into_lunch_and_after(self):
        self.assertEqual(pet_state.enter_actions("working", "lunch"),
                         ("waiting",))
        self.assertEqual(pet_state.enter_actions("working", "after"),
                         ("jumping", "waving"))

    def test_into_working_waves_from_any_activity(self):
        for prev in ("before", "lunch", "after", "rest", "moyu"):
            self.assertEqual(pet_state.enter_actions(prev, "working"),
                             ("waving",))

    def test_no_action_for_same_state_or_before_rest(self):
        self.assertEqual(pet_state.enter_actions("working", "working"), ())
        self.assertEqual(pet_state.enter_actions("working", "before"), ())
        self.assertEqual(pet_state.enter_actions("rest", "before"), ())
        self.assertEqual(pet_state.enter_actions("moyu", "rest"), ())
        self.assertEqual(pet_state.enter_actions("", "before"), ())

    def test_first_sync_and_invalid_inputs_no_crash(self):
        self.assertEqual(pet_state.enter_actions("", "moyu"), ("review",))
        self.assertEqual(pet_state.enter_actions(None, None), ())
        self.assertEqual(pet_state.enter_actions("working", None), ())


class EnterQuoteGroupTests(unittest.TestCase):
    def test_moyu_enter_and_exit(self):
        self.assertEqual(pet_state.enter_quote_group("working", "moyu"), "moyu")
        self.assertEqual(pet_state.enter_quote_group("moyu", "working"), "working")

    def test_other_transitions_silent(self):
        pairs = (("before", "working"), ("working", "lunch"),
                 ("working", "after"), ("lunch", "working"),
                 ("working", "rest"), ("working", "working"),
                 ("before", "moyu"), ("moyu", "lunch"))
        for pair in pairs:
            self.assertIsNone(pet_state.enter_quote_group(*pair))


class AllowsChatterTests(unittest.TestCase):
    def test_blocked_states(self):
        for state in ("dragging", "flying", "reminder", "chat", "asleep"):
            self.assertFalse(pet_state.allows_chatter(state))

    def test_allowed_states(self):
        for state in pet_state.ACTIVITY_STATES + ("resting", "unknown", ""):
            self.assertTrue(pet_state.allows_chatter(state))


class QuotesTests(unittest.TestCase):
    def test_moyu_group_present_and_unique(self):
        moyu = pet_state.QUOTES["moyu"]
        self.assertGreaterEqual(len(moyu), 6)
        self.assertEqual(len(set(moyu)), len(moyu))
        self.assertFalse(set(moyu) & set(pet_state.QUOTES["common"]))

    def test_every_quote_group_exists(self):
        for work_state in pet_state.WORK_STATES + ("???",):
            for moyu in (False, True):
                group = pet_state.quote_group(work_state, moyu)
                self.assertIn(group, pet_state.QUOTES)

    def test_quote_list_merges_common(self):
        merged = pet_state.quote_list("moyu")
        for quote in pet_state.QUOTES["moyu"]:
            self.assertIn(quote, merged)
        for quote in pet_state.QUOTES["common"]:
            self.assertIn(quote, merged)
        self.assertEqual(len(merged), len(pet_state.QUOTES["moyu"])
                         + len(pet_state.QUOTES["common"]))

    def test_quote_list_unknown_group_is_common(self):
        self.assertEqual(pet_state.quote_list("nope"),
                         pet_state.QUOTES["common"])

    def test_quotes_are_non_empty_strings(self):
        for pool in pet_state.QUOTES.values():
            self.assertIsInstance(pool, tuple)
            for quote in pool:
                self.assertIsInstance(quote, str)
                self.assertTrue(quote.strip())


if __name__ == "__main__":
    unittest.main()