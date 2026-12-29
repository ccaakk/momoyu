# -*- coding: utf-8 -*-
"""pet_icon 与 _pet_meta 离线测试：不整包加载皮肤也能拿到 20px 图标 / 角色描述。"""

import json
import os
import tempfile
import unittest
from unittest import mock

from PIL import Image, ImageChops

import pet.pet_icon as pet_icon
import pet.pet_skin as pet_skin
from work_timer import FloatingWindow


def _write_png(path: str, size=(64, 64), box=None, color=(200, 30, 30, 255)):
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    x1, y1, x2, y2 = box or (0, 0, size[0], size[1])
    img.paste(color, (x1, y1, x2, y2))
    img.save(path)


def _has_content(img: Image.Image, bg: str = pet_icon.DEFAULT_BG) -> bool:
    bg_rgb = pet_icon._rgb(bg)
    flat = Image.new("RGB", img.size, bg_rgb)
    return ImageChops.difference(img.convert("RGB"), flat).getbbox() is not None


class PetIconTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def _write_manifest(self, data: dict):
        with open(os.path.join(self.dir, "pet.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(data, fh)

    def test_uses_mini_file_when_present(self):
        _write_png(os.path.join(self.dir, "mini.png"), size=(32, 32))
        self._write_manifest({"schema": 1, "mini": "mini.png"})
        img = pet_icon.render_icon(self.dir, 20)
        self.assertIsNotNone(img)
        self.assertEqual((img.size, img.mode), ((20, 20), "RGB"))
        self.assertTrue(_has_content(img))

    def test_crops_head_from_idle_frame_without_mini(self):
        _write_png(os.path.join(self.dir, "idle_0.png"), size=(64, 64),
                   box=(8, 8, 40, 40), color=(20, 180, 90, 255))
        self._write_manifest({"schema": 1,
                              "frames": {"idle_0": "idle_0.png"},
                              "head_box": [0, 0, 48, 48]})
        img = pet_icon.render_icon(self.dir, 20)
        self.assertIsNotNone(img)
        self.assertEqual(img.size, (20, 20))
        self.assertTrue(_has_content(img))

    def test_atlas_only_skin_returns_none(self):
        self._write_manifest({"schema": 1, "frames": {}})
        self.assertIsNone(pet_icon.render_icon(self.dir, 20))

    def test_missing_dir_or_bad_manifest_returns_none(self):
        self.assertIsNone(pet_icon.render_icon(None, 20))
        self.assertIsNone(pet_icon.render_icon(
            os.path.join(self.dir, "nope"), 20))
        with open(os.path.join(self.dir, "pet.json"), "w",
                  encoding="utf-8") as fh:
            fh.write("{bad")
        self.assertIsNone(pet_icon.render_icon(self.dir, 20))

    def test_invalid_bg_falls_back(self):
        _write_png(os.path.join(self.dir, "mini.png"), size=(16, 16))
        self._write_manifest({"schema": 1, "mini": "mini.png"})
        img = pet_icon.render_icon(self.dir, 20, bg="not-a-color")
        self.assertIsNotNone(img)
        self.assertEqual(img.size, (20, 20))


class PetMetaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _fake_app(self, skin_dir):
        app = FloatingWindow.__new__(FloatingWindow)
        app.pet = None
        app._selected_skin_dir = lambda: skin_dir
        return app

    def test_pet_meta_reads_manifest_without_loading_skin(self):
        with open(os.path.join(self.tmp.name, "pet.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"schema": 1, "display_name": "测试角色"}, fh)
        with mock.patch.object(pet_skin, "load_or_fallback",
                               side_effect=AssertionError("不应整包加载")):
            meta = self._fake_app(self.tmp.name)._pet_meta()
        self.assertEqual(meta["display_name"], "测试角色")

    def test_pet_meta_without_skin_dir_uses_defaults(self):
        meta = self._fake_app(None)._pet_meta()
        self.assertTrue(meta["display_name"])


if __name__ == "__main__":
    unittest.main()
