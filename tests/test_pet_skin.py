# -*- coding: utf-8 -*-
"""pet_skin 多皮肤 / 待机循环 / 路径清洗的离线测试。"""

import json
import os
import tempfile
import unittest
from unittest import mock

from PIL import Image, ImageChops

import pet_skin
import petdex


class IdleCycleTests(unittest.TestCase):
    def test_cycle_and_wrap(self):
        keys = ("a", "b", "c")
        self.assertEqual(pet_skin.idle_key_for_tick(keys, 0), "a")
        self.assertEqual(pet_skin.idle_key_for_tick(keys, 4), "b")
        self.assertIsNone(pet_skin.idle_key_for_tick((), 3))

    def test_builtin_girl_unchanged(self):
        skin = pet_skin.load_skin(os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "assets", "girl"))
        self.assertEqual(skin.idle_keys, ())
        self.assertEqual(skin.idle_step_ms, 260)
        self.assertIn("idle_t0_b0", skin.frames)
        self.assertEqual(skin.warning, "")
        self.assertEqual(skin.actions, {})
        self.assertEqual(skin.action_steps_ms, {})
        self.assertEqual(skin.action_step_ms, pet_skin.DEFAULT_ACTION_STEP_MS)


class PathTests(unittest.TestCase):
    def test_sanitize_and_resolve(self):
        self.assertIsNone(pet_skin.sanitize_skin_name("../x"))
        self.assertIsNone(pet_skin.sanitize_skin_name("a/b"))
        self.assertIsNone(pet_skin.sanitize_skin_name("CON"))
        self.assertEqual(pet_skin.sanitize_skin_name("Cute-Cat"), "Cute-Cat")
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "petdex-a"))
            with open(os.path.join(root, "petdex-a", "pet.json"), "w",
                      encoding="utf-8") as f:
                json.dump({"schema": 1, "display_name": "A"}, f)
            with mock.patch.dict(os.environ,
                                 {"WORKTIMER_SKINS_DIR": root}):
                self.assertTrue(pet_skin.resolve_skin_dir("petdex-a"))
                self.assertIsNone(pet_skin.resolve_skin_dir("missing"))
                self.assertIsNone(pet_skin.resolve_skin_dir("../x"))
                listed = pet_skin.list_installed_skins()
                self.assertEqual([i.name for i in listed], ["petdex-a"])
                self.assertEqual(listed[0].display_name, "A")

    def test_list_installed_handles_broken_manifest(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "bad"))
            with open(os.path.join(root, "bad", "pet.json"), "w",
                      encoding="utf-8") as f:
                f.write("{not json")
            with mock.patch.dict(os.environ,
                                 {"WORKTIMER_SKINS_DIR": root}):
                listed = pet_skin.list_installed_skins()
            self.assertEqual(len(listed), 1)
            self.assertTrue(listed[0].error)


class SealMagicTests(unittest.TestCase):
    def test_visible_magic_pixels_become_outline(self):
        frame = Image.new("RGB", (8, 8), (1, 2, 3))
        alpha = Image.new("L", (8, 8), 255)
        fixed = pet_skin._seal_magic_holes(frame, alpha, 130, "#0B1B2E")
        diff = ImageChops.difference(
            fixed, Image.new("RGB", (8, 8), (1, 2, 3))).getbbox()
        self.assertIsNotNone(diff)

    def test_transparent_area_untouched(self):
        frame = Image.new("RGB", (8, 8), (1, 2, 3))
        alpha = Image.new("L", (8, 8), 0)
        fixed = pet_skin._seal_magic_holes(frame, alpha, 130, "#0B1B2E")
        self.assertEqual(fixed.getpixel((0, 0)), (1, 2, 3))


class AtlasRenderValidationTests(unittest.TestCase):
    def _atlas_render(self):
        return {
            "kind": "atlas",
            "version": 1,
            "manifest": "atlas.json",
            "atlas": "spritesheet.webp",
            "files": ["atlas.json", "spritesheet.webp"],
            "actions": ["idle", "waving"],
            "tracks": {"idle": {"row": 0}},
        }

    def test_accepts_atlas_render(self):
        pet_skin._validate_render(self._atlas_render())

    def test_rejects_bad_atlas_render(self):
        cases = []
        bad = self._atlas_render()
        bad["version"] = 2
        cases.append(bad)
        bad = self._atlas_render()
        bad["files"] = ["spritesheet.webp"]
        cases.append(bad)
        bad = self._atlas_render()
        bad["manifest"] = "../atlas.json"
        cases.append(bad)
        bad = self._atlas_render()
        bad["atlas"] = "spritesheet.txt"
        cases.append(bad)
        bad = self._atlas_render()
        bad["actions"] = "idle"
        cases.append(bad)
        for render in cases:
            with self.assertRaises(pet_skin.SkinError, msg=render):
                pet_skin._validate_render(render)

    def test_fingerprint_includes_atlas_files(self):
        with tempfile.TemporaryDirectory() as root:
            manifest = {
                "frames": {"idle_0": "idle_0.png"},
                "render": self._atlas_render(),
            }
            atlas = os.path.join(root, "atlas.json")
            sheet = os.path.join(root, "spritesheet.webp")
            with open(atlas, "w", encoding="utf-8") as f:
                f.write("{}")
            with open(sheet, "wb") as f:
                f.write(b"webp")
            fp1 = pet_skin._fingerprint(root, manifest)
            os.utime(atlas, (1000, 1000))
            fp2 = pet_skin._fingerprint(root, manifest)
            self.assertNotEqual(fp1, fp2)
            self.assertTrue(any(str(p[0]).startswith("render:")
                                for p in fp2))


class ConversionIntegrationTests(unittest.TestCase):
    def test_generated_skin_loads_with_cycle(self):
        # 复用 petdex 的合成 spritesheet，验证 load_skin 完整链路
        import test_petdex as t
        with tempfile.TemporaryDirectory() as tmp:
            petdex.convert_sheet(t.make_sheet(rows=9), t.make_pet(), tmp)
            skin = pet_skin.load_skin(tmp)
            self.assertEqual(skin.idle_keys,
                             ("idle_0", "idle_1", "idle_2",
                              "idle_3", "idle_4", "idle_5"))
            self.assertEqual(skin.idle_step_ms, 183)
            self.assertFalse(skin.has_blink)
            self.assertEqual(skin.warning, "")

    def test_generated_skin_loads_actions(self):
        import test_petdex as t
        with tempfile.TemporaryDirectory() as tmp:
            petdex.convert_sheet(t.make_sheet(rows=9), t.make_pet(), tmp)
            skin = pet_skin.load_skin(tmp)
            expected = set(dict(petdex.ROW_ACTIONS)) - {"idle"}
            self.assertEqual(set(skin.actions), expected)
            for keys in skin.actions.values():
                for key in keys:
                    self.assertIn(key, skin.frames)
            self.assertEqual(skin.action_steps_ms["waving"], 150)
            self.assertEqual(skin.action_steps_ms["run_right"], 90)
            self.assertEqual(skin.action_step_ms, 140)

    def test_action_steps_clamped(self):
        import test_petdex as t
        with tempfile.TemporaryDirectory() as tmp:
            petdex.convert_sheet(t.make_sheet(rows=9), t.make_pet(), tmp)
            path = os.path.join(tmp, "pet.json")
            with open(path, encoding="utf-8") as f:
                man = json.load(f)
            man["motion"]["action_step_ms"] = 5
            man["action_steps_ms"]["waving"] = 5000
            with open(path, "w", encoding="utf-8") as f:
                json.dump(man, f)
            skin = pet_skin.load_skin(tmp)
            self.assertEqual(skin.action_step_ms, 40)
            self.assertEqual(skin.action_steps_ms["waving"], 1000)

    def test_manifest_rejects_bad_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = {
                "schema": 1,
                "window": {"w": 240, "h": 320},
                "canvas": {"w": 480, "h": 640, "baseline_y": 600},
                "anchor": {"bottom_y": 300},
                "head_box": [60, 60, 180, 180],
                "frames": {},
                "actions": "bad",
            }
            with open(os.path.join(tmp, "pet.json"), "w",
                      encoding="utf-8") as f:
                json.dump(manifest, f)
            with self.assertRaises(pet_skin.SkinError):
                pet_skin.load_skin(tmp)

    def test_missing_action_frame_filtered(self):
        import test_petdex as t
        with tempfile.TemporaryDirectory() as tmp:
            petdex.convert_sheet(t.make_sheet(rows=9), t.make_pet(), tmp)
            path = os.path.join(tmp, "pet.json")
            with open(path, encoding="utf-8") as f:
                man = json.load(f)
            man["actions"]["waving"].append("waving_missing")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(man, f)
            skin = pet_skin.load_skin(tmp)
            self.assertNotIn("waving_missing", skin.actions["waving"])
            self.assertIn("waving_missing", skin.warning)


if __name__ == "__main__":
    unittest.main()
