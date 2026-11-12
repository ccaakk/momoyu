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


if __name__ == "__main__":
    unittest.main()
