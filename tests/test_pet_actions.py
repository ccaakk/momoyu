# -*- coding: utf-8 -*-
"""pet_actions 离线测试：程序化动作规格合法性、标签/台词优先级。"""

import math
import unittest

import pet.pet_actions as pet_actions
import pet.pet_state as pet_state


class ProcSpecTests(unittest.TestCase):
    def test_names_are_known_optional_actions(self):
        names = [act.name for act in pet_actions.PROC_ACTIONS]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertIn(name, pet_state.OPTIONAL_ACTIONS)

    def test_steps_and_steps_ms_within_loader_limits(self):
        for act in pet_actions.PROC_ACTIONS:
            self.assertTrue(1 <= len(act.steps) <= 24, act.name)
            self.assertTrue(40 <= act.step_ms <= 1000, act.name)
            for step in act.steps:
                self.assertTrue(step.src)
                self.assertTrue(math.isfinite(step.sx))
                self.assertTrue(0.8 <= step.sx <= 1.2, (act.name, step.sx))
                self.assertTrue(0.8 <= step.sy <= 1.2, (act.name, step.sy))
                self.assertTrue(-10.0 <= step.rot <= 10.0, (act.name, step.rot))
                self.assertTrue(-0.3 <= step.dx <= 0.3)
                self.assertTrue(-0.3 <= step.dy <= 0.3)

    def test_frame_keys_follow_naming(self):
        act = pet_actions.PROC_ACTIONS[0]
        keys = pet_actions.proc_frame_keys(act.name)
        self.assertEqual(len(keys), len(act.steps))
        self.assertEqual(keys[0], f"proc_{act.name}_0")
        self.assertTrue(all(k.startswith("proc_") for k in keys))

    def test_labels_cover_all_optional_actions(self):
        for name in pet_state.OPTIONAL_ACTIONS:
            self.assertTrue(pet_actions.label_for({}, name), name)


class ManifestMetaTests(unittest.TestCase):
    def test_manifest_labels_override_builtin(self):
        manifest = {"action_labels": {"dance": " 摇摆舞 "}}
        self.assertEqual(pet_actions.label_for(manifest, "dance"), "摇摆舞")
        self.assertEqual(pet_actions.label_for({}, "dance"), "跳舞")

    def test_blank_or_bad_manifest_labels_fall_back(self):
        manifest = {"action_labels": {"dance": "  ", "eat": 3, "sleep": None}}
        self.assertEqual(pet_actions.label_for(manifest, "dance"), "跳舞")
        self.assertEqual(pet_actions.label_for(manifest, "eat"), "干饭")
        self.assertEqual(pet_actions.label_for(manifest, "sleep"), "打盹")
        self.assertEqual(pet_actions.label_for("bad", "dance"), "跳舞")

    def test_unknown_action_has_empty_label_and_quotes(self):
        self.assertEqual(pet_actions.label_for({}, "unknown"), "")
        self.assertEqual(pet_actions.label_for({}, ""), "")
        self.assertEqual(pet_actions.quotes_for({}, "unknown"), ())

    def test_manifest_quotes_override_builtin(self):
        manifest = {"action_quotes": {"eat": ["开饭！", "  ", 3, "啊呜"]}}
        self.assertEqual(pet_actions.quotes_for(manifest, "eat"),
                         ("开饭！", "3", "啊呜"))
        self.assertTrue(pet_actions.quotes_for({}, "eat"))

    def test_bad_manifest_quotes_fall_back(self):
        manifest = {"action_quotes": {"eat": "not-a-list", "dance": [None]}}
        self.assertTrue(pet_actions.quotes_for(manifest, "eat"))
        self.assertTrue(pet_actions.quotes_for(manifest, "dance"))


if __name__ == "__main__":
    unittest.main()