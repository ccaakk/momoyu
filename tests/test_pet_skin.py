# -*- coding: utf-8 -*-
"""pet_skin 多皮肤 / 待机循环 / 路径清洗的离线测试。"""

import copy
import json
import os
import tempfile
import unittest
from unittest import mock

from PIL import Image, ImageChops

import pet.pet_skin as pet_skin
import pet.petdex as petdex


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

    def test_load_skin_dispatches_atlas_without_frames(self):
        import test_atlas_pet as ta
        with tempfile.TemporaryDirectory() as root:
            ta.write_atlas_skin(root)
            skin = pet_skin.load_skin(root)
            self.assertEqual(skin.idle_keys[0], "idle_0")
            self.assertEqual(len(skin.idle_keys), 8)
            self.assertIn("waving", skin.actions)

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


class LoadSkinReadCountTests(unittest.TestCase):
    """load_skin_cached 一次未命中加载只读一次清单、只算一次指纹。"""

    def setUp(self):
        self._saved_cache = pet_skin._SKIN_CACHE.copy()
        pet_skin._SKIN_CACHE.clear()
        self.addCleanup(self._restore_cache)

    def _restore_cache(self):
        pet_skin._SKIN_CACHE.clear()
        pet_skin._SKIN_CACHE.update(self._saved_cache)

    def _count_load(self, skin_dir):
        real_read = pet_skin._read_manifest
        real_fp = pet_skin._fingerprint
        with mock.patch.object(pet_skin, "_read_manifest",
                               wraps=real_read) as read_mock, \
                mock.patch.object(pet_skin, "_fingerprint",
                                  wraps=real_fp) as fp_mock:
            skin = pet_skin.load_skin_cached(skin_dir)
        return skin, read_mock.call_count, fp_mock.call_count

    def test_plain_skin_load_reads_manifest_and_fingerprint_once(self):
        import test_petdex as t
        with tempfile.TemporaryDirectory() as tmp:
            petdex.convert_sheet(t.make_sheet(rows=9), t.make_pet(), tmp)
            skin, reads, fps = self._count_load(tmp)
            expected = pet_skin._fingerprint(
                tmp, pet_skin._read_manifest(tmp))
        self.assertEqual(skin.warning, "")
        self.assertEqual(reads, 1)
        self.assertEqual(fps, 1)
        self.assertEqual(skin.cache_key, expected)

    def test_rig_skin_load_reads_manifest_and_fingerprint_once(self):
        import test_rig_pet as tr
        with tempfile.TemporaryDirectory() as tmp:
            tr.write_rig_skin(tmp)
            skin, reads, fps = self._count_load(tmp)
            expected = pet_skin._fingerprint(
                tmp, pet_skin._read_manifest(tmp))
        self.assertEqual(skin.warning, "")
        self.assertEqual(reads, 1)
        self.assertEqual(fps, 1)
        self.assertEqual(skin.cache_key, expected)

    def test_atlas_skin_load_reads_manifest_and_fingerprint_once(self):
        import test_atlas_pet as ta
        with tempfile.TemporaryDirectory() as tmp:
            ta.write_atlas_skin(tmp)
            skin, reads, fps = self._count_load(tmp)
            expected = pet_skin._fingerprint(
                tmp, pet_skin._read_manifest(tmp))
        self.assertEqual(skin.warning, "")
        self.assertEqual(reads, 1)
        self.assertEqual(fps, 1)
        self.assertEqual(skin.cache_key, expected)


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


class ScaledSkinTests(unittest.TestCase):
    def setUp(self):
        self.girl = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "assets", "girl")
        pet_skin._SKIN_CACHE.clear()
        pet_skin._FISH_CACHE.clear()
        pet_skin._FISH_BASE = None

    def test_scale_manifest_scales_pixel_fields_only(self):
        manifest = copy.deepcopy(pet_skin.DEFAULT_MANIFEST)
        before = copy.deepcopy(manifest)
        half = pet_skin.scale_manifest(manifest, 0.5)
        double = pet_skin.scale_manifest(manifest, 2.0)
        self.assertEqual(manifest, before)          # 不修改入参
        self.assertIs(pet_skin.scale_manifest(manifest, 1.0), manifest)
        self.assertEqual(half["window"], {"w": 120, "h": 160})
        self.assertEqual(double["window"], {"w": 480, "h": 640})
        self.assertEqual(half["anchor"]["bottom_y"], 150)
        self.assertEqual(double["anchor"]["bottom_y"], 600)
        self.assertEqual(half["head_box"], [35, 30, 85, 80])
        self.assertEqual(double["head_box"], [140, 120, 340, 320])
        self.assertEqual(half["mouth_point"], [60, 88])
        self.assertEqual(double["mouth_point"], [240, 350])
        self.assertEqual(half["bubble"], {"top": 3, "pad": 7,
                                          "max_width": 98})
        self.assertEqual(double["bubble"], {"top": 12, "pad": 28,
                                            "max_width": 392})
        self.assertEqual(half["safe_margin"],
                         {"top": 14, "bottom": 2, "left": 4, "right": 4})
        self.assertEqual(half["motion"]["bob_px"], 1)
        self.assertEqual(double["motion"]["bob_px"], 4)
        self.assertEqual(half["motion"]["jump"]["lift_px"], 8)
        self.assertEqual(double["motion"]["jump"]["lift_px"], 32)
        # 不缩放的字段：母版画布、比例、时间、fx、描边
        for key in ("canvas", "scale", "fx", "outline"):
            self.assertEqual(double[key], manifest[key])
        for key in ("breath_sy", "idle_step_ms", "action_step_ms", "press"):
            self.assertEqual(double["motion"][key], manifest["motion"][key])
        self.assertEqual(double["motion"]["jump"]["stretch"],
                         manifest["motion"]["jump"]["stretch"])

    def test_load_skin_zoom_scales_size_metadata_and_frames(self):
        base = pet_skin.load_skin(self.girl)
        half = pet_skin.load_skin(self.girl, zoom=0.5)
        double = pet_skin.load_skin(self.girl, zoom=2.0)
        self.assertEqual(base.zoom, 1.0)
        self.assertEqual(half.zoom, 0.5)
        self.assertEqual(double.zoom, 2.0)
        self.assertEqual(half.size, (120, 160))
        self.assertEqual(double.size, (480, 640))
        self.assertEqual(half.head_box, (30, 29, 92, 88))
        self.assertEqual(double.head_box, (120, 116, 368, 352))
        self.assertEqual(half.mouth_point, (60, 81))
        self.assertEqual(double.mouth_point, (240, 324))
        self.assertEqual(half.bubble_top, 3)
        self.assertEqual(double.bubble_top, 12)
        self.assertEqual(half.bubble_pad, 7)
        self.assertEqual(double.bubble_pad, 28)
        self.assertEqual(half.bubble_max_width, 98)
        self.assertEqual(double.bubble_max_width, 392)
        self.assertEqual(half.manifest["anchor"]["bottom_y"], 150)
        self.assertEqual(double.manifest["anchor"]["bottom_y"], 600)
        self.assertEqual(half.manifest["motion"]["bob_px"], 1)
        self.assertEqual(double.manifest["motion"]["bob_px"], 4)
        self.assertEqual(half.manifest["motion"]["jump"]["lift_px"], 8)
        self.assertEqual(double.manifest["motion"]["jump"]["lift_px"], 32)
        # base_manifest 保持原始 100% 值
        self.assertEqual(half.base_manifest["window"],
                         {"w": 240, "h": 320})
        self.assertEqual(half.manifest["window"], {"w": 120, "h": 160})
        for skin, size in ((half, (120, 160)), (double, (480, 640))):
            for key in ("idle_t0_b0", "idle_t1_b1", "press_squash1"):
                frame = skin.frames[key]
                self.assertEqual(frame.mode, "RGB")
                self.assertEqual(frame.size, size)
                self.assertEqual(frame.getpixel((0, 0)), (1, 2, 3))
                diff = ImageChops.difference(
                    frame, Image.new("RGB", size, (1, 2, 3)))
                self.assertIsNotNone(diff.getbbox())

    def test_load_skin_size_argument_matches_zoom_metadata(self):
        half = pet_skin.load_skin(self.girl, zoom=0.5)
        sized = pet_skin.load_skin(self.girl, (120, 160))
        self.assertEqual(sized.size, (120, 160))
        self.assertEqual(sized.zoom, 0.5)
        self.assertEqual(sized.head_box, half.head_box)
        self.assertEqual(sized.mouth_point, half.mouth_point)
        self.assertEqual(sized.manifest["anchor"], half.manifest["anchor"])

    def test_load_skin_scaled_does_not_mutate_subsequent_base_load(self):
        pet_skin.load_skin(self.girl, zoom=2.0)
        base = pet_skin.load_skin(self.girl)
        self.assertEqual(base.size, (240, 320))
        self.assertEqual(base.head_box, (60, 58, 184, 176))
        self.assertEqual(base.manifest["window"], {"w": 240, "h": 320})

    def test_load_skin_cached_keyed_by_zoom_and_bounded(self):
        a1 = pet_skin.load_skin_cached(self.girl, zoom=1.0)
        a2 = pet_skin.load_skin_cached(self.girl, zoom=1.0)
        self.assertIs(a1, a2)
        others = [pet_skin.load_skin_cached(self.girl, zoom=z)
                  for z in (0.5, 1.5, 2.0)]
        self.assertNotIn(a1, others)
        self.assertEqual(others[0].size, (120, 160))
        self.assertEqual(pet_skin._SKIN_CACHE_MAX, 3)
        self.assertLessEqual(len(pet_skin._SKIN_CACHE),
                             pet_skin._SKIN_CACHE_MAX)
        fallback = pet_skin.load_or_fallback(self.girl, zoom=0.5)
        self.assertEqual(fallback.size, (120, 160))

    def test_load_strict_raises_for_missing_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(pet_skin.SkinError):
                pet_skin.load_strict(os.path.join(tmp, "missing"))

    def test_load_strict_raises_when_zoom_below_window_guard(self):
        with open(os.path.join(self.girl, "pet.json"),
                  encoding="utf-8") as f:
            manifest = json.load(f)
        manifest["window"] = {"w": 70, "h": 90}
        manifest["anchor"] = {"bottom_y": 85}
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "pet.json"), "w",
                      encoding="utf-8") as f:
                json.dump(manifest, f)
            with self.assertRaises(pet_skin.SkinError) as ctx:
                pet_skin.load_strict(tmp, zoom=0.5)
            self.assertIn("窗口尺寸过小", str(ctx.exception))

    def test_load_strict_uses_fish_only_when_no_assets_dir(self):
        with mock.patch.object(pet_skin, "find_skin_dir", return_value=None):
            skin = pet_skin.load_strict(None, zoom=1.5)
        self.assertTrue(skin.degraded)
        self.assertEqual(skin.cache_key[0], "fish")
        self.assertEqual(skin.size, (360, 300))

    def test_load_strict_returns_non_degraded_skin_on_success(self):
        skin = pet_skin.load_strict(self.girl, zoom=0.5)
        self.assertFalse(skin.degraded)
        self.assertEqual(skin.size, (120, 160))

    def test_fish_skin_zooms(self):
        fish = pet_skin._fish_skin(zoom=0.5)
        self.assertEqual(fish.size, (120, 100))
        self.assertEqual(fish.zoom, 0.5)
        self.assertEqual(fish.manifest["window"], {"w": 120, "h": 100})
        self.assertEqual(fish.head_box, (15, 29, 90, 75))
        self.assertEqual(fish.mouth_point, (28, 64))
        self.assertEqual(fish.bubble_top, 3)
        self.assertEqual(fish.bubble_max_width, 98)
        frame = fish.frames["idle_t0_b0"]
        self.assertEqual(frame.size, (120, 100))
        self.assertEqual(frame.getpixel((0, 0)), (1, 2, 3))

    def test_scale_flat_frame_keeps_outline_edges_not_magic_mix(self):
        base = pet_skin.load_skin(self.girl)
        src = base.frames["idle_t0_b0"]
        out = pet_skin._scale_flat_frame(src, (360, 480), "#0B1B2E", 130, 1)
        self.assertEqual(out.size, (360, 480))
        magic = (1, 2, 3)
        w, h = out.size
        px = out.load()
        edge_total = edge_near_magic = holes = 0
        for y in range(h):
            for x in range(w):
                c = px[x, y]
                if c == magic:
                    # 可见区域内部不应出现被描边压扁的透明色键洞
                    if (0 < x < w - 1 and 0 < y < h - 1
                            and px[x - 1, y] != magic and px[x + 1, y] != magic
                            and px[x, y - 1] != magic and px[x, y + 1] != magic):
                        holes += 1
                    continue
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < w and 0 <= ny < h and px[nx, ny] == magic:
                        edge_total += 1
                        # 与透明背景相邻的像素应是描边色/描边过渡，
                        # 不能是主体颜色直接与 MAGIC 混出的暗边
                        if max(abs(c[0] - magic[0]), abs(c[1] - magic[1]),
                               abs(c[2] - magic[2])) <= 6:
                            edge_near_magic += 1
                        break
        self.assertGreater(edge_total, 0)
        self.assertEqual(holes, 0)
        self.assertLess(edge_near_magic / edge_total, 0.05)

    def test_scaled_preview_has_clean_magic_edges_and_lazy_frames(self):
        base = pet_skin.load_skin(self.girl)
        preview = pet_skin.scale_skin_for_preview(base, 1.5)
        self.assertEqual(preview.size, (360, 480))
        self.assertEqual(preview.zoom, 1.5)
        self.assertEqual(preview.head_box, (90, 87, 276, 264))
        self.assertEqual(preview.mouth_point, (180, 243))
        self.assertEqual(len(preview.frames._cache), 0)     # 惰性
        frame = preview.frames["idle_t0_b0"]
        self.assertEqual(frame.mode, "RGB")
        self.assertEqual(frame.size, (360, 480))
        self.assertEqual(frame.getpixel((0, 0)), (1, 2, 3))
        self.assertEqual(frame.getpixel((359, 479)), (1, 2, 3))
        self.assertIn("idle_t0_b0", preview.frames)
        self.assertIs(preview.frames["idle_t0_b0"], frame)
        self.assertEqual(base.frames["idle_t0_b0"].size, (240, 320))
        self.assertEqual(base.frames["idle_t0_b0"].getpixel((0, 0)),
                         (1, 2, 3))
        self.assertIsNone(preview.expression_resolver)

    def test_preview_zoom_is_clamped_and_same_zoom_returns_base(self):
        base = pet_skin.load_skin(self.girl)
        self.assertIs(pet_skin.scale_skin_for_preview(base, 1.0), base)
        huge = pet_skin.scale_skin_for_preview(base, 9.0)
        self.assertEqual(huge.size, (960, 1280))
        tiny = pet_skin.scale_skin_for_preview(base, 0.01)
        self.assertEqual(tiny.size, (120, 160))

    def test_preview_from_zoomed_base_uses_base_manifest_metrics(self):
        half = pet_skin.load_skin(self.girl, zoom=0.5)
        preview = pet_skin.scale_skin_for_preview(half, 1.0)
        self.assertEqual(preview.size, (240, 320))
        self.assertEqual(preview.head_box, (60, 58, 184, 176))
        self.assertEqual(preview.mouth_point, (120, 162))
        frame = preview.frames["idle_t0_b0"]
        self.assertEqual(frame.size, (240, 320))


if __name__ == "__main__":
    unittest.main()
