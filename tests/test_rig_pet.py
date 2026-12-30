# -*- coding: utf-8 -*-
"""2.5D 骨骼桌宠（rig）纯逻辑、烘焙、表情懒加载与 work_timer 接线测试。"""

import io
import json
import os
import tempfile
import types
import unittest
from unittest import mock

from PIL import Image, ImageChops, ImageDraw

import pet.pet_mind as pet_mind
import pet.pet_skin as pet_skin
import pet.rig_cache as rig_cache
import pet.rig_model as rig_model
import pet.rig_pet as rig_pet
import pet.rig_render as rig_render
import work_timer
from work_timer import BigFishPet

SKIN_ID = "pet-rig-123456"
MAGIC = (1, 2, 3)
CANVAS = (480, 640)


def _png(color, box=None):
    img = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
    if box is not None:
        ImageDraw.Draw(img).rectangle(box, fill=color)
    else:
        img = Image.new("RGBA", CANVAS, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _mini_png():
    buf = io.BytesIO()
    Image.new("RGBA", (80, 80), (230, 190, 160, 255)).save(buf, format="PNG")
    return buf.getvalue()


def rig_template():
    face = {
        "eye_left": {"center": [0.4427, 0.1813], "gaze_max": [2.2, 1.2],
                     "blink_scale": 0.1},
        "eye_right": {"center": [0.5573, 0.1813], "gaze_max": [2.2, 1.2],
                      "blink_scale": 0.1},
    }
    return {
        "canvas": {"w": 480, "h": 640, "baseline_y": 600,
                   "window": {"w": 240, "h": 320}},
        "bones": [
            {"id": "root", "parent": None, "at": [0.5, 0.9375]},
            {"id": "torso", "parent": "root", "at": [0.5, 0.45]},
            {"id": "head", "parent": "torso", "at": [0.5, 0.21]},
        ],
        "parts": [
            {"id": "body", "bone": "root", "z": 10},
            {"id": "head", "bone": "head", "z": 30},
            {"id": "eye_l", "bone": "head", "z": 40, "eye": "left"},
            {"id": "eye_r", "bone": "head", "z": 41, "eye": "right"},
        ],
        "face": face,
        "actions": {
            "idle": {"duration": 1200, "loop": True, "tracks": {
                "head": {"y": [[0, 0], [400, -6], [800, 4], [1200, 0]]},
                "torso": {"rot": [[0, 0], [600, 2], [1200, 0]]},
            }},
            "waving": {"duration": 400, "loop": False, "tracks": {
                "head": {"rot": [[0, 0], [200, 8], [400, 0]]},
            }},
            "jumping": {"duration": 300, "loop": False, "tracks": {
                "root": {"y": [[0, 0], [150, -20], [300, 0]]},
            }},
            "click": {"duration": 200, "loop": False, "tracks": {
                "head": {"y": [[0, 0], [100, 4], [200, 0]]},
            }},
            "run_left": {"duration": 200, "loop": True, "tracks": {
                "torso": {"rot": [[0, -5], [100, 5], [200, -5]]},
            }},
            "run_right": {"duration": 200, "loop": True, "tracks": {
                "torso": {"rot": [[0, 5], [100, -5], [200, 5]]},
            }},
        },
    }


def rig_json():
    template = rig_template()
    return {
        "id": SKIN_ID,
        "display_name": "2.5D 测试皮肤",
        "template": "template.json",
        "textures": {
            "body": "body.png",
            "head": "head.png",
            "eye_l": "eye_l.png",
            "eye_r": "eye_r.png",
        },
        "pivots": {"root": [240, 580], "torso": [240, 288], "head": [240, 134.4]},
        "face": template["face"],
        "expressions": {
            "smile": {"textures": {
                "head": "expr_smile_head.png",
                "eye_l": "expr_smile_eye_l.png",
                "eye_r": "expr_smile_eye_r.png",
            }},
        },
        "source": {"provider": "fitting-room", "kind": "auto-parts"},
    }


RIG_FILES = (
    "rig.json", "template.json", "body.png", "head.png", "eye_l.png",
    "eye_r.png", "expr_smile_head.png", "expr_smile_eye_l.png",
    "expr_smile_eye_r.png",
)


def rig_manifest():
    return {
        "schema": 1,
        "id": SKIN_ID,
        "display_name": "2.5D 测试皮肤",
        "window": {"w": 240, "h": 320},
        "canvas": {"w": 480, "h": 640, "baseline_y": 600,
                   "center_x": 240, "align": "canvas"},
        "scale": 1.0,
        "anchor": {"bottom_y": 300},
        "head_box": [70, 30, 170, 110],
        "mouth_point": [120, 96],
        "bubble": {"top": 6, "pad": 14, "max_width": 196},
        "safe_margin": {"top": 28, "bottom": 4, "left": 8, "right": 8},
        "motion": {"breath_sy": 1.012, "bob_px": 2,
                   "idle_step_ms": 200, "action_step_ms": 110},
        "outline": {"color": "#0B1B2E", "threshold": 130, "grow": 0},
        "fx": {"kind": "hearts", "count": [2, 4], "colors": ["#FF9DB3"]},
        "frames": {"idle_0": "idle_0.png"},
        "idle_cycle": ["idle_0"],
        "actions": {},
        "action_steps_ms": {},
        "mini": "mini.png",
        "source": {"provider": "fitting-room", "slug": SKIN_ID,
                   "kind": "pet-rig"},
        "render": {
            "kind": "rig",
            "version": 1,
            "rig": "rig.json",
            "template": "template.json",
            "files": list(RIG_FILES),
            "expressions": ["smile"],
            "actions": ["idle", "waving", "jumping", "click",
                        "run_left", "run_right"],
            "idle_step_ms": 200,
            "action_steps_ms": {
                "waving": 140, "jumping": 110, "click": 110,
                "run_left": 140, "run_right": 140,
            },
        },
    }


def rig_entries():
    """扁平 bundle 成员：文件名 -> bytes/dict（与试衣间服务端产物一致）。"""
    manifest = rig_manifest()
    return {
        "pet.json": manifest,
        "rig.json": rig_json(),
        "template.json": rig_template(),
        "body.png": _png((60, 120, 200, 255), (140, 160, 340, 600)),
        "head.png": _png((230, 190, 160, 255), (170, 60, 310, 200)),
        "eye_l.png": _png((30, 30, 40, 255), (205, 110, 220, 122)),
        "eye_r.png": _png((30, 30, 40, 255), (260, 110, 275, 122)),
        "expr_smile_head.png": _png((245, 170, 160, 255), (170, 60, 310, 200)),
        "expr_smile_eye_l.png": _png((30, 30, 40, 255), (205, 112, 220, 119)),
        "expr_smile_eye_r.png": _png((30, 30, 40, 255), (260, 112, 275, 119)),
        "idle_0.png": _png((60, 120, 200, 255), (140, 160, 340, 600)),
        "mini.png": _mini_png(),
    }


def write_rig_skin(root):
    entries = rig_entries()
    for name, data in entries.items():
        if isinstance(data, dict):
            with open(os.path.join(root, name), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        else:
            with open(os.path.join(root, name), "wb") as f:
                f.write(data)
    return entries["pet.json"]


class RigModelTests(unittest.TestCase):
    def test_validate_rig_accepts_fixture_and_rejects_bad_shapes(self):
        rig_model.validate_rig(rig_json(), rig_template())
        bad = rig_json()
        bad["textures"]["body"] = "../body.png"
        with self.assertRaises(rig_model.RigError):
            rig_model.validate_rig(bad, rig_template())
        template = rig_template()
        template["bones"][1]["parent"] = "missing"
        with self.assertRaises(rig_model.RigError):
            rig_model.validate_rig(rig_json(), template)
        template = rig_template()
        del template["actions"]["idle"]
        with self.assertRaises(rig_model.RigError):
            rig_model.validate_rig(rig_json(), template)
        template = rig_template()
        template["bones"][1]["parent"] = "head"
        template["bones"][2]["parent"] = "torso"
        with self.assertRaises(rig_model.RigError):
            rig_model.validate_rig(rig_json(), template)

    def test_matrices_and_parent_chain(self):
        a = rig_model.around((240.0, 600.0), 0.0, 10.0, -5.0)
        self.assertEqual(a[4], 10.0)
        self.assertEqual(a[5], -5.0)
        self.assertEqual((240.0 + a[4], 600.0 + a[5]), (250.0, 595.0))
        inv = rig_model.invert_affine(a)
        back = rig_model.mat_mul(inv, a)
        self.assertAlmostEqual(back[0], 1.0)
        self.assertAlmostEqual(back[4], 0.0)
        template = rig_template()
        bones = rig_model.build_bones(template, rig_json())
        self.assertEqual(bones["root"]["pivot"], (240.0, 580.0))
        self.assertEqual(bones["torso"]["parent"], "root")
        pose = rig_model.empty_pose(bones)
        pose["root"]["x"] = 10.0
        world = rig_model.world_transforms(bones, pose)
        torso = world["torso"]
        self.assertEqual((torso[4], torso[5]), (10.0, 0.0))
        self.assertEqual((240.0 + torso[4], 288.0 + torso[5]), (250.0, 288.0))

    def test_sampling_loop_clamp_and_bake_plan(self):
        keys = [[0, 0], [100, 10]]
        self.assertEqual(rig_model.sample_keys(keys, 50, True, 100), 5.0)
        self.assertEqual(rig_model.sample_keys(keys, 100, True, 100), 0.0)
        self.assertEqual(rig_model.sample_keys(keys, 250, False, 100), 10.0)
        self.assertEqual(
            rig_model.sample_keys(keys, 25, False, 100),
            rig_model.smooth(0.25) * 10)
        plan = rig_model.bake_plan(rig_manifest()["render"], rig_template())
        self.assertEqual([p["name"] for p in plan],
                         ["idle", "waving", "jumping", "click",
                          "run_left", "run_right"])
        self.assertEqual(plan[0]["step_ms"], 200)
        self.assertEqual(len(plan[0]["times"]), 6)
        self.assertEqual(plan[0]["blink_frames"], {4})
        self.assertEqual(plan[1]["step_ms"], 140)
        self.assertEqual(len(plan[1]["times"]), 3)
        self.assertEqual(len(plan[2]["times"]), 3)
        self.assertFalse(plan[1]["loop"])
        self.assertTrue(plan[4]["loop"])

    def test_eye_transform_blink_and_gaze_clamp(self):
        spec = rig_template()["face"]["eye_left"]
        normal = rig_model.eye_transform(spec, (480.0, 640.0))
        self.assertAlmostEqual(normal["center"][0], 212.496)
        self.assertAlmostEqual(normal["center"][1], 116.032)
        self.assertEqual(normal["scale_y"], 1.0)
        closed = rig_model.eye_transform(spec, (480.0, 640.0), blink_amount=1.0)
        self.assertAlmostEqual(closed["scale_y"], 0.1)
        half = rig_model.eye_transform(spec, (480.0, 640.0), blink_amount=0.5,
                                       gaze=(5.0, -5.0), scale=0.5)
        self.assertEqual(half["dx"], 2.2 * 0.5)
        self.assertEqual(half["dy"], -1.2 * 0.5)
        self.assertAlmostEqual(half["scale_y"], 0.55)


class RigBakeTests(unittest.TestCase):
    def test_load_rig_skin_at_half_zoom_scales_frames_and_metadata(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            base = pet_skin.load_skin(root)
            skin = pet_skin.load_skin(root, zoom=0.5)
        self.assertEqual(skin.size, (120, 160))
        self.assertEqual(skin.zoom, 0.5)
        self.assertEqual(skin.idle_keys, base.idle_keys)
        self.assertEqual(set(skin.actions), set(base.actions))
        self.assertEqual(skin.action_steps_ms["waving"], 140)
        self.assertEqual(skin.head_box, (35, 15, 85, 55))
        self.assertEqual(skin.mouth_point, (60, 48))
        self.assertEqual(skin.bubble_top, 3)
        self.assertEqual(skin.bubble_pad, 7)
        self.assertEqual(skin.bubble_max_width, 98)
        self.assertEqual(skin.manifest["anchor"]["bottom_y"], 150)
        self.assertEqual(skin.manifest["motion"]["bob_px"], 1)
        self.assertEqual(skin.base_manifest["window"], {"w": 240, "h": 320})
        frame = skin.frames["rig_idle_0"]
        self.assertEqual(frame.mode, "RGB")
        self.assertEqual(frame.size, (120, 160))
        self.assertEqual(frame.getpixel((0, 0)), MAGIC)
        self.assertNotEqual(frame.getpixel((60, 80)), MAGIC)
        self.assertEqual(skin.warning, "")

    def test_rig_expression_resolver_works_on_scaled_skin(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            skin = pet_skin.load_skin(root, zoom=0.5)
            self.assertEqual(skin.expressions, ("smile",))
            resolver = skin.expression_resolver
            self.assertIsNotNone(resolver)
            key = skin.idle_keys[0]
            expr_key = resolver(key, "smile")
            self.assertNotEqual(expr_key, key)
            self.assertIn(expr_key, skin.frames)
            self.assertEqual(skin.frames[expr_key].size, (120, 160))

    def test_load_rig_skin_bakes_frames_and_actions(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            skin = pet_skin.load_skin(root)
        self.assertEqual(skin.size, (240, 320))
        self.assertEqual(len(skin.idle_keys), 6)
        self.assertEqual(skin.idle_keys[0], "rig_idle_0")
        self.assertEqual(skin.idle_step_ms, 200)
        self.assertEqual(skin.action_steps_ms["waving"], 140)
        self.assertEqual(skin.action_steps_ms["jumping"], 110)
        self.assertEqual(skin.action_step_ms, 110)
        self.assertEqual(set(skin.actions),
                         {"waving", "jumping", "click", "run_left", "run_right"})
        self.assertEqual(len(skin.actions["waving"]), 3)
        self.assertEqual(len(skin.actions["click"]), 2)
        self.assertFalse(skin.has_blink)
        self.assertEqual(skin.expressions, ("smile",))
        self.assertEqual(skin.warning, "")
        frame = skin.frames["rig_idle_0"]
        self.assertEqual(frame.mode, "RGB")
        self.assertEqual(frame.size, (240, 320))
        self.assertEqual(frame.getpixel((0, 0)), MAGIC)
        self.assertNotEqual(frame.getpixel((120, 160)), MAGIC)
        self.assertIsNotNone(skin.mini_rgba)
        self.assertEqual(skin.mini_rgba.size, (80, 80))

    def test_expression_textures_baked_lazily_and_cached(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            skin = pet_skin.load_skin(root)
            base = skin.idle_keys[0]
            self.assertFalse(any(k.startswith("e_") for k in skin.frames))
            expr_key = skin.expression_resolver(base, "smile")
            self.assertEqual(expr_key, f"e_smile_{base}")
            self.assertIn(expr_key, skin.frames)
            self.assertEqual(skin.expression_resolver(base, "smile"), expr_key)
            self.assertEqual(skin.expression_resolver(base, "neutral"), base)
            self.assertEqual(skin.expression_resolver(base, "unknown"), base)
            diff = ImageChops.difference(
                skin.frames[base], skin.frames[expr_key])
            self.assertIsNotNone(diff.getbbox(), "微笑表情应改变头部/眼部贴图")
            # 动作帧也能套表情
            wave_key = skin.actions["waving"][0]
            expr_wave = skin.expression_resolver(wave_key, "smile")
            self.assertIn(expr_wave, skin.frames)

    def test_optional_part_without_texture_is_skipped(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            template = rig_template()
            template["bones"].append(
                {"id": "arm_r_lower", "parent": "torso", "at": [0.63, 0.43]})
            template["parts"].append(
                {"id": "arm_r_lower", "bone": "arm_r_lower", "z": 23,
                 "optional": True})
            with open(os.path.join(root, "template.json"), "w",
                      encoding="utf-8") as f:
                json.dump(template, f, ensure_ascii=False)
            skin = pet_skin.load_skin(root)
        self.assertEqual(len(skin.idle_keys), 6)
        self.assertNotEqual(skin.frames["rig_idle_0"].getpixel((120, 160)), MAGIC)

    def test_expression_missing_texture_degrades_to_base(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            os.remove(os.path.join(root, "expr_smile_head.png"))
            skin = pet_skin.load_skin(root)
            base = skin.idle_keys[0]
            self.assertEqual(skin.expression_resolver(base, "smile"), base)

    def test_missing_referenced_texture_fails_load(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            os.remove(os.path.join(root, "head.png"))
            with self.assertRaises(pet_skin.SkinError):
                pet_skin.load_skin(root)

    def test_fingerprint_includes_rig_files(self):
        with tempfile.TemporaryDirectory() as root:
            manifest = write_rig_skin(root)
            fp1 = pet_skin._fingerprint(root, manifest)
            target = os.path.join(root, "body.png")
            os.utime(target, (1000, 1000))
            fp2 = pet_skin._fingerprint(root, manifest)
            self.assertNotEqual(fp1, fp2)
            self.assertTrue(any(str(p[0]).startswith("render:")
                                for p in fp2))

    def test_render_manifest_validation(self):
        manifest = rig_manifest()
        bad = json.loads(json.dumps(manifest))
        bad["render"]["files"] = [f for f in bad["render"]["files"]
                                  if f != "template.json"]
        with self.assertRaises(pet_skin.SkinError):
            pet_skin._validate_render(bad["render"])
        bad = json.loads(json.dumps(manifest))
        bad["render"]["files"].append("../escape.png")
        with self.assertRaises(pet_skin.SkinError):
            pet_skin._validate_render(bad["render"])
        bad = json.loads(json.dumps(manifest))
        bad["render"]["kind"] = "spine"
        with self.assertRaises(pet_skin.SkinError):
            pet_skin._validate_render(bad["render"])
        bad = json.loads(json.dumps(manifest))
        bad["render"]["version"] = 2
        with self.assertRaises(pet_skin.SkinError):
            pet_skin._validate_render(bad["render"])
        # 动作表皮肤不带 render 仍然合法
        pet_skin._validate_render(None)


class RigDiskCacheTests(unittest.TestCase):
    """烘焙帧写入 .rig-cache/：二次加载不构造渲染器，表情帧写穿缓存。"""

    def _cache_dir(self, root):
        return os.path.join(root, rig_cache.CACHE_DIR_NAME)

    def test_second_load_uses_disk_cache_without_renderer(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            first = pet_skin.load_skin(root)
            self.assertTrue(os.path.isdir(self._cache_dir(root)))
            with mock.patch.object(
                    rig_pet, "_make_renderer",
                    side_effect=AssertionError("不应重建渲染器")):
                second = pet_skin.load_skin(root)
            self.assertEqual(list(second.frames), list(first.frames))
            for key in first.frames:
                self.assertIsNone(ImageChops.difference(
                    first.frames[key], second.frames[key]).getbbox())
            self.assertEqual(second.idle_keys, first.idle_keys)
            self.assertEqual(second.actions, first.actions)
            self.assertEqual(second.cache_key, first.cache_key)
            self.assertEqual(second.size, first.size)

    def test_expression_frame_cached_on_disk(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            skin = pet_skin.load_skin(root)
            base = skin.idle_keys[0]
            expr_key = skin.expression_resolver(base, "smile")
            self.assertEqual(expr_key, f"e_smile_{base}")
            baked = skin.frames[expr_key]
            with mock.patch.object(
                    rig_pet, "_make_renderer",
                    side_effect=AssertionError("不应重建渲染器")):
                again = pet_skin.load_skin(root)
                self.assertNotIn(expr_key, again.frames)
                got = again.expression_resolver(base, "smile")
            self.assertEqual(got, expr_key)
            self.assertIn(expr_key, again.frames)
            self.assertIsNone(ImageChops.difference(
                baked, again.frames[expr_key]).getbbox())

    def test_cache_invalidated_when_fingerprint_changes(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            pet_skin.load_skin(root)
            before = os.listdir(self._cache_dir(root))
            self.assertEqual(len(before), 1)
            os.utime(os.path.join(root, "body.png"), (1000, 1000))
            real = rig_pet._make_renderer
            with mock.patch.object(rig_pet, "_make_renderer",
                                   wraps=real) as mk:
                skin = pet_skin.load_skin(root)
            self.assertEqual(mk.call_count, 1)
            after = os.listdir(self._cache_dir(root))
            self.assertEqual(len(after), 2)
            self.assertNotEqual(set(before), set(after))
            self.assertTrue(skin.idle_keys)

    def test_zoom_variants_cache_separately(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            pet_skin.load_skin(root)
            pet_skin.load_skin(root, zoom=0.5)
            self.assertEqual(len(os.listdir(self._cache_dir(root))), 2)
            with mock.patch.object(
                    rig_pet, "_make_renderer",
                    side_effect=AssertionError("不应重建渲染器")):
                half = pet_skin.load_skin(root, zoom=0.5)
            self.assertEqual(half.size, (120, 160))

    def test_cache_write_failure_still_loads(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            with mock.patch.object(rig_cache, "save_frames",
                                   return_value=False):
                skin = pet_skin.load_skin(root)
            self.assertTrue(skin.idle_keys)
            self.assertEqual(skin.frames["rig_idle_0"].size, (240, 320))
            self.assertFalse(os.path.isdir(self._cache_dir(root)))

    def test_cache_ready_reports_state(self):
        with tempfile.TemporaryDirectory() as root:
            manifest = write_rig_skin(root)
            self.assertFalse(rig_pet.cache_ready(root, manifest, 1.0))
            pet_skin.load_skin(root)
            self.assertTrue(rig_pet.cache_ready(root, manifest, 1.0))
            self.assertFalse(rig_pet.cache_ready(root, manifest, 0.5))
            self.assertFalse(rig_pet.cache_ready(
                root, {"schema": 1, "frames": {}}, 1.0))
            folder = rig_cache.entry_dir(
                root, rig_cache.cache_key(
                    pet_skin._fingerprint(root, manifest), 100))
            os.remove(os.path.join(folder, "f000.png"))
            self.assertFalse(rig_pet.cache_ready(root, manifest, 1.0))


class WorkTimerExpressionHookTests(unittest.TestCase):
    def _fake_pet(self, skin):
        scheduled = []

        class FakeCV:
            def __init__(self):
                self.images = []

            def itemconfig(self, item, image=None):
                self.images.append(image)

        pet = types.SimpleNamespace(
            _closed=False,
            _anim="idle",
            _frame_key=None,
            _frame_base=None,
            _expression="neutral",
            _expression_token=0,
            skin=skin,
            cv=FakeCV(),
            _img_item=1,
            _photos={},
            _current_photo=None,
        )
        pet._photo = lambda key, protected=(): f"photo:{key}"
        pet._schedule = lambda ms, fn: scheduled.append((ms, fn))
        pet._set_frame = lambda key: BigFishPet._set_frame(pet, key)
        pet._set_expression = (
            lambda name, hold_ms=0: BigFishPet._set_expression(
                pet, name, hold_ms))
        pet._reset_expression = (
            lambda token: BigFishPet._reset_expression(pet, token))
        return pet, scheduled

    def test_expression_switch_and_auto_reset(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            skin = pet_skin.load_skin(root)
            pet, scheduled = self._fake_pet(skin)
            base = skin.idle_keys[0]
            pet._set_frame(base)
            self.assertEqual(pet._frame_key, base)
            self.assertTrue(pet._set_expression("smile", hold_ms=6000))
            self.assertEqual(pet._expression, "smile")
            self.assertEqual(pet._frame_key, f"e_smile_{base}")
            self.assertEqual(len(scheduled), 1)
            self.assertEqual(scheduled[0][0], 6000)
            # 到点回默认脸
            scheduled[0][1]()
            self.assertEqual(pet._expression, "neutral")
            self.assertEqual(pet._frame_key, base)

    def test_expression_wait_for_action_to_finish_before_reset(self):
        with tempfile.TemporaryDirectory() as root:
            write_rig_skin(root)
            skin = pet_skin.load_skin(root)
            pet, scheduled = self._fake_pet(skin)
            pet._set_frame(skin.idle_keys[0])
            pet._set_expression("smile")
            pet._anim = "action"
            pet._reset_expression(1)
            self.assertEqual(pet._expression, "smile")
            self.assertEqual(scheduled[-1][0], 400)

    def test_non_rig_skin_ignores_expressions(self):
        pet, _ = self._fake_pet(types.SimpleNamespace(
            frames={"idle_t0_b0": object()}, actions={}, expressions=()))
        self.assertFalse(pet._set_expression("smile"))
        self.assertEqual(pet._expression, "neutral")

    def test_press_effect_uses_click_action_when_available(self):
        called = []

        def fake_play(name, **kwargs):
            called.append((name, kwargs))
            return True

        pet = types.SimpleNamespace(
            _anim="idle",
            skin=types.SimpleNamespace(actions={"click": ("rig_click_0",)}),
            _play_action=fake_play,
        )
        done = lambda: None  # noqa: E731
        BigFishPet._press_effect(pet, on_done=done)
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0][0], "click")
        self.assertTrue(called[0][1].get("force"))
        self.assertIs(called[0][1].get("on_done"), done)

    def test_mood_face_mapping(self):
        self.assertEqual(pet_mind.face_for_mood("happy", ("smile",)), "smile")
        self.assertEqual(pet_mind.face_for_mood("curious", ("smile", "surprised")),
                         "surprised")
        self.assertIsNone(pet_mind.face_for_mood("sleepy", ("smile",)))
        self.assertIsNone(pet_mind.face_for_mood("sad", ("smile",)))
        self.assertIsNone(pet_mind.face_for_mood("neutral", ("smile",)))


if __name__ == "__main__":
    unittest.main()
