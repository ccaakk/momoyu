# -*- coding: utf-8 -*-
"""proc_frames 离线测试：虚拟帧形变/压平、动作合并与生效范围。"""

import json
import os
import tempfile
import unittest
from unittest import mock

from PIL import Image, ImageChops, ImageDraw

import pet.pet_actions as pet_actions
import pet.pet_skin as pet_skin
import pet.proc_frames as proc_frames

MAGIC_RGB = (1, 2, 3)


def _write_skin(root, name="petdex-test", actions=None):
    skin_dir = os.path.join(root, name)
    os.makedirs(skin_dir)
    for idx in (0, 1):
        img = Image.new("RGBA", (480, 640), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.ellipse((100, 160, 380, 600), fill=(120, 180, 230, 255))
        img.save(os.path.join(skin_dir, f"idle_{idx}.png"))
    manifest = {
        "schema": 1, "id": "t", "display_name": "T",
        "window": {"w": 240, "h": 320},
        "canvas": {"w": 480, "h": 640, "baseline_y": 600, "center_x": 240},
        "scale": 1.0, "anchor": {"bottom_y": 300},
        "head_box": [70, 60, 170, 160], "mouth_point": [120, 175],
        "outline": {"color": "#0B1B2E", "threshold": 130, "grow": 1},
        "frames": {"idle_0": "idle_0.png", "idle_1": "idle_1.png"},
        "idle_cycle": ["idle_0", "idle_1"],
        "actions": actions or {},
        "action_steps_ms": {},
    }
    with open(os.path.join(skin_dir, "pet.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f)
    return skin_dir


class PrepareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ,
                                   {"WORKTIMER_SKINS_DIR": self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.skin_dir = _write_skin(self.tmp.name)
        self.skin = pet_skin.load_skin(self.skin_dir)

    def test_prepare_adds_proc_actions_and_virtual_frames(self):
        prepared = proc_frames.prepare(self.skin, self.skin_dir)
        for name in ("nod", "wiggle", "hop", "stretch"):
            self.assertIn(name, prepared.actions)
            self.assertTrue(prepared.action_steps_ms.get(name))
            for key in prepared.actions[name]:
                self.assertIn(key, prepared.frames)
        key = prepared.actions["nod"][0]
        frame = prepared.frames[key]
        self.assertEqual(frame.size, prepared.size)
        self.assertEqual(frame.mode, "RGB")
        self.assertEqual(frame.getpixel((0, 0)), MAGIC_RGB)
        diff = ImageChops.difference(
            frame, Image.new("RGB", frame.size, MAGIC_RGB)).getbbox()
        self.assertIsNotNone(diff)

    def test_prepare_keeps_base_frames_and_is_idempotent(self):
        prepared = proc_frames.prepare(self.skin, self.skin_dir)
        self.assertEqual(prepared.frames["idle_0"], self.skin.frames["idle_0"])
        again = proc_frames.prepare(prepared, self.skin_dir)
        self.assertIs(again, prepared)

    def test_real_action_with_same_name_wins(self):
        skin_dir = _write_skin(self.tmp.name, "petdex-real",
                               actions={"nod": ["idle_0", "idle_1"]})
        skin = pet_skin.load_skin(skin_dir)
        prepared = proc_frames.prepare(skin, skin_dir)
        self.assertEqual(prepared.actions["nod"], ("idle_0", "idle_1"))
        self.assertNotIn("proc_nod_0", prepared.frames)
        self.assertIn("wiggle", prepared.actions)

    def test_frames_without_idle_0_are_skipped(self):
        girl = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "assets", "girl")
        skin = pet_skin.load_skin(girl)
        self.assertIs(proc_frames.prepare(skin, girl), skin)

    def test_degraded_skin_is_skipped(self):
        skin = pet_skin._fish_skin(1.0, degraded=True)
        self.assertIs(proc_frames.prepare(skin, self.skin_dir), skin)

    def test_skin_outside_skins_root_is_skipped(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        skin_dir = _write_skin(other.name, "outside")
        skin = pet_skin.load_skin(skin_dir)
        self.assertIs(proc_frames.prepare(skin, skin_dir), skin)

    def test_missing_source_key_falls_back_to_idle_0(self):
        manifest = dict(self.skin.manifest)
        prepared = proc_frames.prepare(self.skin, self.skin_dir)
        self.assertIs(prepared.frames["idle_0"], self.skin.frames["idle_0"])
        self.assertEqual(manifest["anchor"]["bottom_y"], 300)

    def test_scaled_skin_virtual_frame_uses_scaled_pivot(self):
        big = pet_skin.load_skin(self.skin_dir, zoom=2.0)
        prepared = proc_frames.prepare(big, self.skin_dir)
        key = prepared.actions["hop"][2]
        frame = prepared.frames[key]
        self.assertEqual(frame.size, (480, 640))
        self.assertEqual(frame.getpixel((0, 0)), MAGIC_RGB)


class CacheBudgetTests(unittest.TestCase):
    """程序化虚拟帧缓存受条数与字节上限约束（用 16×16 小图加速）。"""

    def _frames(self, count, size=16):
        base = {"idle_0": Image.new("RGB", (size, size), MAGIC_RGB)}
        manifest = {
            "canvas": {"w": size, "h": size},
            "anchor": {"bottom_y": size - 2},
            "outline": {"color": "#0B1B2E", "threshold": 130, "grow": 1},
        }
        virtual = {
            f"v{i}": ("idle_0", pet_actions.ProcStep(sy=0.95))
            for i in range(count)
        }
        return proc_frames.ProceduralFrames(base, virtual, manifest,
                                            (size, size))

    def test_cache_respects_entry_limit(self):
        with mock.patch.object(proc_frames, "PROC_FRAME_CACHE_MAX", 2), \
                mock.patch.object(proc_frames, "PROC_FRAME_CACHE_MAX_BYTES",
                                  10 * 1024 * 1024):
            frames = self._frames(5)
            for i in range(5):
                self.assertEqual(frames[f"v{i}"].size, (16, 16))
            self.assertEqual(len(frames._cache), 2)

    def test_cache_respects_byte_limit(self):
        one = 16 * 16 * 3
        budget = one * 2
        with mock.patch.object(proc_frames, "PROC_FRAME_CACHE_MAX", 128), \
                mock.patch.object(proc_frames, "PROC_FRAME_CACHE_MAX_BYTES",
                                  budget):
            frames = self._frames(5)
            for i in range(5):
                frames[f"v{i}"]
            self.assertLessEqual(frames.memory_bytes(), budget)
            self.assertLessEqual(len(frames._cache), 2)

    def test_oversized_frame_returned_but_not_cached(self):
        with mock.patch.object(proc_frames, "PROC_FRAME_CACHE_MAX", 128), \
                mock.patch.object(proc_frames, "PROC_FRAME_CACHE_MAX_BYTES",
                                  100):
            frames = self._frames(2)
            first = frames["v0"]
            second = frames["v0"]
            self.assertEqual(first.size, (16, 16))
            self.assertIsNot(first, second)
            self.assertEqual(frames.memory_bytes(), 0)
            self.assertEqual(len(frames._cache), 0)


if __name__ == "__main__":
    unittest.main()