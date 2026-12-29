# -*- coding: utf-8 -*-
"""atlas_model / atlas_pet 测试：动作图集校验、切格与画布合成（离线，PIL 合成图集）。"""

import io
import json
import os
import tempfile
import unittest

from PIL import Image, ImageChops, ImageDraw

import pet.atlas_model as atlas_model
import pet.atlas_pet as atlas_pet
import pet.pet_skin as pet_skin

CELL_W, CELL_H = 192, 208
SHEET_W, SHEET_H = CELL_W * 8, CELL_H * 9
COLOR = (200, 120, 90, 255)
MAGIC_RGB = (1, 2, 3)          # pet_skin.MAGIC 对应的 RGB
CONTENT_RECT = (40, 20, 152, 188)  # 单格内可见内容矩形

ALL_TRACKS = {
    "idle": {"row": 0, "frames": 8, "stepMs": 240, "loop": True},
    "running-right": {"row": 1, "frames": 8, "stepMs": 120, "loop": True},
    "running-left": {"row": 2, "frames": 8, "stepMs": 120, "loop": True},
    "waving": {"row": 3, "frames": 8, "stepMs": 150, "loop": False},
    "jumping": {"row": 4, "frames": 8, "stepMs": 140, "loop": False},
    "failed": {"row": 5, "frames": 8, "stepMs": 160, "loop": False},
    "waiting": {"row": 6, "frames": 8, "stepMs": 180, "loop": True},
    "running": {"row": 7, "frames": 8, "stepMs": 100, "loop": True},
    "review": {"row": 8, "frames": 8, "stepMs": 200, "loop": True},
}


def atlas_sheet(rect=CONTENT_RECT, color=COLOR, rows=(0, 3)):
    """1536×1872 图集：只给指定行画不透明矩形，其余格保持透明。"""
    img = Image.new("RGBA", (SHEET_W, SHEET_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    for row in rows:
        for col in range(8):
            x0, y0 = col * CELL_W + rect[0], row * CELL_H + rect[1]
            x1, y1 = col * CELL_W + rect[2] - 1, row * CELL_H + rect[3] - 1
            draw.rectangle((x0, y0, x1, y1), fill=color)
    return img


def atlas_bytes(img=None, fmt="WEBP"):
    """把图集编码成字节（默认 WebP，与试衣间服务端一致）。"""
    buf = io.BytesIO()
    (img if img is not None else atlas_sheet()).save(buf, format=fmt)
    return buf.getvalue()


def atlas_json(**overrides):
    """合成 atlas.json；overrides 可覆盖任意顶层字段。"""
    data = {
        "id": "pet-atlas-1",
        "displayName": "图集测试",
        "spritesheetPath": "spritesheet.webp",
        "spriteVersionNumber": 1,
        "tracks": {k: dict(v) for k, v in ALL_TRACKS.items()},
    }
    data.update(overrides)
    return data


def atlas_pet_json(**overrides):
    """合成图集皮肤的 pet.json（默认 frames 为空：atlas-only 皮肤）。"""
    manifest = {
        "schema": 1,
        "id": "pet-atlas-1",
        "display_name": "图集测试",
        "window": {"w": 240, "h": 320},
        "canvas": {"w": 480, "h": 640, "baseline_y": 600,
                   "center_x": 240, "align": "canvas"},
        "scale": 1.0,
        "anchor": {"bottom_y": 300},
        "head_box": [70, 60, 170, 160],
        "mouth_point": [120, 175],
        "bubble": {"top": 6, "pad": 14, "max_width": 196},
        "motion": {"breath_sy": 1.012, "bob_px": 2,
                   "idle_step_ms": 360, "action_step_ms": 140},
        "outline": {"color": "#0B1B2E", "threshold": 130, "grow": 0},
        "fx": {"kind": "hearts", "count": [2, 4], "colors": ["#FF9DB3"]},
        "frames": {},
        "render": {
            "kind": "atlas",
            "version": 1,
            "manifest": "atlas.json",
            "atlas": "spritesheet.webp",
            "files": ["atlas.json", "spritesheet.webp"],
            "actions": list(ALL_TRACKS),
            "tracks": {},
        },
        "mini": "mini.png",
        "source": {"provider": "fitting-room", "slug": "pet-atlas-1",
                   "kind": "pet-action-sheet"},
    }
    manifest.update(overrides)
    return manifest


def mini_png():
    buf = io.BytesIO()
    Image.new("RGBA", (80, 80), COLOR).save(buf, format="PNG")
    return buf.getvalue()


def write_atlas_skin(root, *, sheet=None, atlas=None, manifest=None,
                     sheet_name="spritesheet.webp"):
    """把合成图集皮肤写到 root；返回 root。"""
    manifest = manifest if manifest is not None else atlas_pet_json()
    sheet = sheet if sheet is not None else atlas_bytes()
    atlas = atlas if atlas is not None else atlas_json()
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "pet.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False)
    with open(os.path.join(root, "atlas.json"), "w", encoding="utf-8") as f:
        json.dump(atlas, f, ensure_ascii=False)
    with open(os.path.join(root, sheet_name), "wb") as f:
        f.write(sheet)
    with open(os.path.join(root, "mini.png"), "wb") as f:
        f.write(mini_png())
    return root


def non_magic_bbox(frame):
    """帧里非透明色键像素的外接框。"""
    diff = ImageChops.difference(
        frame.convert("RGB"), Image.new("RGB", frame.size, MAGIC_RGB))
    return diff.convert("L").point(lambda v: 255 if v else 0).getbbox()


class AtlasModelTests(unittest.TestCase):
    def test_parse_manifest_tracks_and_keys(self):
        tracks, warnings = atlas_model.parse_atlas_manifest(atlas_json())
        self.assertEqual(warnings, [])
        self.assertEqual([t.key for t in tracks],
                         ["idle", "run_right", "run_left", "waving",
                          "jumping", "failed", "waiting", "running",
                          "review"])
        self.assertEqual(tracks[0].keys[:2], ("idle_0", "idle_1"))
        self.assertEqual(len(tracks[0].keys), 8)
        self.assertEqual(tracks[0].step_ms, 240)
        self.assertTrue(tracks[0].loop)
        self.assertFalse(tracks[3].loop)

    def test_unknown_track_skipped_with_warning(self):
        data = atlas_json()
        data["tracks"]["sleeping"] = {"row": 8, "frames": 2}
        tracks, warnings = atlas_model.parse_atlas_manifest(data)
        self.assertEqual(len(warnings), 1)
        self.assertIn("sleeping", warnings[0])
        self.assertNotIn("sleeping", [t.name for t in tracks])

    def test_appended_action_rows_map_to_same_name_keys(self):
        # 试衣间追加动作：dance/eat/sleep 行名直接作为 momoyu 动作键
        for name in ("dance", "eat", "sleep"):
            self.assertEqual(atlas_model.momoyu_key(name), name)
        data = atlas_json()
        data["tracks"]["dance"] = {"row": 9, "frames": 8, "stepMs": 140,
                                   "loop": True}
        data["tracks"]["eat"] = {"row": 10, "frames": 8, "stepMs": 160,
                                 "loop": True}
        tracks, warnings = atlas_model.parse_atlas_manifest(data)
        self.assertEqual(warnings, [])
        by_key = {t.key: t for t in tracks}
        self.assertEqual(by_key["dance"].row, 9)
        self.assertEqual(by_key["dance"].step_ms, 140)
        self.assertEqual(by_key["dance"].keys[:2], ("dance_0", "dance_1"))
        self.assertTrue(by_key["dance"].loop)
        self.assertEqual(by_key["eat"].row, 10)

    def test_compose_canvas_uses_scaled_top_pad_for_hires_canvas(self):
        cell = Image.new("RGBA", (CELL_W, CELL_H), (0, 0, 0, 0))
        ImageDraw.Draw(cell).rectangle(
            (CONTENT_RECT[0], CONTENT_RECT[1],
             CONTENT_RECT[2] - 1, CONTENT_RECT[3] - 1), fill=COLOR)
        cells = {"idle_0": (cell.getchannel("A").getbbox(), cell)}
        manifest = {"canvas": {"w": 960, "h": 1280, "baseline_y": 1200}}
        frame = atlas_pet._compose_canvas(cells, "idle_0", manifest)["idle_0"]
        layout = atlas_model.frame_layout(
            [CONTENT_RECT], baseline_box=CONTENT_RECT, canvas_w=960,
            canvas_h=1280, baseline_y=1200, top_pad=80)
        bbox = frame.getchannel("A").getbbox()
        self.assertEqual(
            bbox,
            (layout.left, layout.top,
             layout.left + layout.out_w, layout.top + layout.out_h))
        self.assertEqual(layout.top, 80)

    def test_step_clamped(self):
        data = atlas_json()
        data["tracks"]["waving"]["stepMs"] = 5
        data["tracks"]["jumping"]["stepMs"] = 99999
        data["tracks"]["waiting"]["stepMs"] = "fast"
        tracks, _ = atlas_model.parse_atlas_manifest(data)
        by_key = {t.key: t.step_ms for t in tracks}
        self.assertEqual(by_key["waving"], atlas_model.MIN_STEP_MS)
        self.assertEqual(by_key["jumping"], atlas_model.MAX_STEP_MS)
        self.assertEqual(by_key["waiting"], atlas_model.DEFAULT_STEP_MS)

    def test_parse_rejects_bad_manifests(self):
        bad = []
        bad.append(["not", "dict"])
        data = atlas_json()
        data["spriteVersionNumber"] = 2
        bad.append(data)
        data = atlas_json()
        del data["tracks"]
        bad.append(data)
        data = atlas_json()
        data["tracks"] = {}
        bad.append(data)
        data = atlas_json()
        data["tracks"]["idle"]["row"] = atlas_model.MAX_ATLAS_ROWS
        bad.append(data)
        data = atlas_json()
        data["tracks"]["idle"]["frames"] = 0
        bad.append(data)
        data = atlas_json()
        data["tracks"]["idle"]["frames"] = 9
        bad.append(data)
        data = atlas_json()
        data["tracks"]["idle"] = "idle"
        bad.append(data)
        data = atlas_json()
        del data["tracks"]["idle"]
        bad.append(data)
        for data in bad:
            with self.assertRaises(atlas_model.AtlasError, msg=str(data)):
                atlas_model.parse_atlas_manifest(data)

    def test_sheet_grid(self):
        self.assertEqual(atlas_model.sheet_grid(1536, 1872), (192, 208))
        for w, h in ((1537, 1872), (1536, 1873), (0, 0), ("a", 1),
                     (64 * 8, 64 * 9 - 1), (8 * 63, 9 * 63)):
            with self.assertRaises(atlas_model.AtlasError, msg=f"{w}x{h}"):
                atlas_model.sheet_grid(w, h)

    def test_sheet_grid_allows_appended_action_rows(self):
        # 试衣间追加动作后图集行数变多：高度按单格高整数倍推导行数
        self.assertEqual(atlas_model.sheet_grid(1536, 2080), (192, 208))
        self.assertEqual(atlas_model.sheet_grid(1536, 208 * 12), (192, 208))
        over = 208 * (atlas_model.MAX_ATLAS_ROWS + 1)
        with self.assertRaises(atlas_model.AtlasError):
            atlas_model.sheet_grid(1536, over)

    def test_parse_accepts_row_beyond_base_nine(self):
        data = atlas_json()
        data["tracks"]["idle"]["row"] = 9
        tracks, warnings = atlas_model.parse_atlas_manifest(data)
        self.assertEqual(warnings, [])
        self.assertEqual(next(t.row for t in tracks if t.key == "idle"), 9)

    def test_cell_rect(self):
        self.assertEqual(atlas_model.cell_rect(0, 0, 192, 208),
                         (0, 0, 192, 208))
        self.assertEqual(atlas_model.cell_rect(3, 2, 192, 208),
                         (384, 624, 576, 832))
        for row, col in ((atlas_model.MAX_ATLAS_ROWS, 0), (-1, 0), (0, 8), (0, -1)):
            with self.assertRaises(atlas_model.AtlasError):
                atlas_model.cell_rect(row, col, 192, 208)

    def test_union_bbox(self):
        self.assertIsNone(atlas_model.union_bbox([None, None]))
        self.assertEqual(
            atlas_model.union_bbox([None, (5, 5, 10, 10), (0, 8, 6, 20)]),
            (0, 5, 10, 20))

    def test_frame_layout_matches_server_formula(self):
        box = (40, 20, 152, 188)
        layout = atlas_model.frame_layout(
            [box], baseline_box=box, canvas_w=480, canvas_h=640,
            baseline_y=600)
        # k = min(480/112, (600-40)/168) = 560/168 = 3.3333
        self.assertEqual(layout.crop, box)
        self.assertEqual(layout.out_w, 373)
        self.assertEqual(layout.out_h, 560)
        self.assertEqual(layout.left, 54)
        self.assertEqual(layout.top, 40)

    def test_frame_layout_tightens_for_below_frames(self):
        idle = (40, 20, 152, 100)
        jump = (40, 20, 152, 200)
        layout = atlas_model.frame_layout(
            [idle, jump], baseline_box=idle, canvas_w=480, canvas_h=640,
            baseline_y=600)
        # above = 100-20 = 80, below = 200-100 = 100
        # k = min(480/112, 560/80=7, (640-600-2)/100=0.38) = 0.38
        self.assertEqual(layout.out_w, 43)
        self.assertEqual(layout.out_h, 68)
        self.assertEqual(layout.top, round(600 - 80 * 0.38))

    def test_frame_layout_empty_raises(self):
        with self.assertRaises(atlas_model.AtlasError):
            atlas_model.frame_layout([None], baseline_box=None, canvas_w=480,
                                     canvas_h=640, baseline_y=600)


class AtlasSkinLoadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name

    def test_load_atlas_only_skin(self):
        write_atlas_skin(self.root)
        skin = pet_skin.load_skin(self.root)
        self.assertEqual(skin.warning, "")
        self.assertEqual(skin.idle_keys, tuple(f"idle_{i}" for i in range(8)))
        self.assertEqual(skin.idle_step_ms, 240)
        self.assertEqual(
            set(skin.actions),
            {"run_right", "run_left", "waving", "jumping", "failed",
             "waiting", "running", "review"})
        for name, keys in skin.actions.items():
            self.assertEqual(len(keys), 8, msg=name)
        self.assertEqual(skin.action_steps_ms["waving"], 150)
        self.assertEqual(skin.action_steps_ms["jumping"], 140)
        self.assertEqual(skin.action_step_ms, 140)
        self.assertEqual(skin.size, (240, 320))
        self.assertIsNotNone(skin.mini_rgba)
        self.assertFalse(skin.has_blink)
        frame = skin.frames["idle_0"]
        self.assertEqual(frame.size, (240, 320))
        self.assertEqual(frame.getpixel((0, 0)), MAGIC_RGB)
        self.assertEqual(frame.getpixel((239, 319)), MAGIC_RGB)
        # idle 内容下沿贴 anchor.bottom_y = 300
        bbox = non_magic_bbox(frame)
        self.assertIsNotNone(bbox)
        self.assertLessEqual(abs(bbox[3] - 300), 2)
        # 只有 idle 行和 waving 行有内容，其余动作帧整张透明
        self.assertIsNone(non_magic_bbox(skin.frames["jumping_0"]))

    def test_frames_take_priority_over_atlas(self):
        manifest = atlas_pet_json()
        manifest["frames"] = {"idle_0": "idle_0.png"}
        manifest["idle_cycle"] = ["idle_0"]
        write_atlas_skin(self.root, manifest=manifest)
        # 480×640 帧图用纯绿色，与图集橙色区分来源
        img = Image.new("RGBA", (480, 640), (0, 0, 0, 0))
        ImageDraw.Draw(img).rectangle((140, 160, 340, 600),
                                      fill=(0, 200, 0, 255))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        with open(os.path.join(self.root, "idle_0.png"), "wb") as f:
            f.write(buf.getvalue())
        skin = pet_skin.load_skin(self.root)
        self.assertEqual(skin.idle_keys, ("idle_0",))
        self.assertEqual(skin.actions, {})
        self.assertNotIn("waving_0", skin.frames)
        pixel = skin.frames["idle_0"].getpixel((120, 200))
        self.assertGreater(pixel[1], pixel[0])

    def test_zoom_scales_atlas_skin(self):
        write_atlas_skin(self.root)
        skin = pet_skin.load_skin(self.root, zoom=2.0)
        self.assertEqual(skin.size, (480, 640))
        self.assertEqual(skin.frames["idle_0"].size, (480, 640))
        self.assertEqual(skin.zoom, 2.0)

    def test_cached_load_and_fingerprint_change(self):
        write_atlas_skin(self.root)
        first = pet_skin.load_skin_cached(self.root)
        second = pet_skin.load_skin_cached(self.root)
        self.assertIs(first, second)
        atlas_path = os.path.join(self.root, "atlas.json")
        os.utime(atlas_path, (1000, 1000))
        third = pet_skin.load_skin_cached(self.root)
        self.assertIsNot(first, third)
        self.assertNotEqual(first.cache_key, third.cache_key)

    def test_png_atlas_accepted(self):
        manifest = atlas_pet_json()
        manifest["render"]["atlas"] = "spritesheet.png"
        manifest["render"]["files"] = ["atlas.json", "spritesheet.png"]
        atlas = atlas_json(spritesheetPath="spritesheet.png")
        write_atlas_skin(self.root, sheet=atlas_bytes(fmt="PNG"),
                         atlas=atlas, manifest=manifest,
                         sheet_name="spritesheet.png")
        skin = pet_skin.load_skin(self.root)
        self.assertEqual(len(skin.idle_keys), 8)

    def test_step_ms_clamped_in_skin(self):
        atlas = atlas_json()
        atlas["tracks"]["idle"]["stepMs"] = 5
        atlas["tracks"]["waving"]["stepMs"] = 99999
        write_atlas_skin(self.root, atlas=atlas)
        skin = pet_skin.load_skin(self.root)
        self.assertEqual(skin.idle_step_ms, 80)
        self.assertEqual(skin.action_steps_ms["waving"], 1000)

    def _assert_bad(self, needle=None):
        with self.assertRaises(pet_skin.SkinError) as ctx:
            pet_skin.load_skin(self.root)
        if needle:
            self.assertIn(needle, str(ctx.exception))

    def test_missing_atlas_file(self):
        write_atlas_skin(self.root)
        os.remove(os.path.join(self.root, "spritesheet.webp"))
        self._assert_bad("图集图片无法解码")

    def test_corrupt_atlas_json(self):
        write_atlas_skin(self.root)
        with open(os.path.join(self.root, "atlas.json"), "w",
                  encoding="utf-8") as f:
            f.write("{broken")
        self._assert_bad("atlas.json 无法解析")

    def test_bad_version_and_missing_idle(self):
        write_atlas_skin(self.root, atlas=atlas_json(spriteVersionNumber=2))
        self._assert_bad("spriteVersionNumber")
        atlas = atlas_json()
        del atlas["tracks"]["idle"]
        write_atlas_skin(self.root, atlas=atlas)
        self._assert_bad("idle")

    def test_spritesheet_path_mismatch_and_missing_ref(self):
        write_atlas_skin(self.root,
                         atlas=atlas_json(spritesheetPath="other.webp"))
        self._assert_bad("spritesheetPath")
        manifest = atlas_pet_json()
        manifest["render"]["files"] = ["atlas.json"]
        write_atlas_skin(self.root, manifest=manifest)
        self._assert_bad("render.files 缺少 atlas")

    def test_bad_grid_and_too_small_cell(self):
        small = Image.new("RGBA", (1536, 1870), COLOR)
        write_atlas_skin(self.root, sheet=atlas_bytes(small))
        self._assert_bad("网格")
        tiny = Image.new("RGBA", (8 * 40, 9 * 40), COLOR)
        write_atlas_skin(self.root, sheet=atlas_bytes(tiny))
        self._assert_bad("单格过小")

    def test_all_transparent_sheet_rejected(self):
        empty = Image.new("RGBA", (SHEET_W, SHEET_H), (0, 0, 0, 0))
        write_atlas_skin(self.root, sheet=atlas_bytes(empty))
        with self.assertRaises(pet_skin.SkinError):
            atlas_pet.validate_atlas(self.root, atlas_pet_json())
        self._assert_bad("布局失败")

    def test_unknown_track_warning_surfaces_on_skin(self):
        atlas = atlas_json()
        atlas["tracks"]["sleeping"] = {"row": 8, "frames": 2}
        write_atlas_skin(self.root, atlas=atlas)
        skin = pet_skin.load_skin(self.root)
        self.assertIn("sleeping", skin.warning)

    def test_load_atlas_skin_with_appended_rows(self):
        atlas = atlas_json()
        atlas["tracks"]["dance"] = {"row": 9, "frames": 8, "stepMs": 140,
                                    "loop": True}
        manifest = atlas_pet_json()
        manifest["render"]["actions"].append("dance")
        img = Image.new("RGBA", (SHEET_W, CELL_H * 10), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        for row in (0, 9):
            for col in range(8):
                x0, y0 = col * CELL_W + CONTENT_RECT[0], row * CELL_H + CONTENT_RECT[1]
                x1, y1 = col * CELL_W + CONTENT_RECT[2] - 1, row * CELL_H + CONTENT_RECT[3] - 1
                draw.rectangle((x0, y0, x1, y1), fill=COLOR)
        write_atlas_skin(self.root, sheet=atlas_bytes(img),
                         atlas=atlas, manifest=manifest)
        skin = pet_skin.load_skin(self.root)
        self.assertEqual(skin.warning, "")
        self.assertEqual(skin.actions.get("dance"),
                         tuple(f"dance_{i}" for i in range(8)))
        self.assertEqual(skin.action_steps_ms["dance"], 140)
        self.assertIsNotNone(non_magic_bbox(skin.frames["dance_0"]))

    def test_validate_atlas_accepts_good_skin(self):
        write_atlas_skin(self.root)
        atlas_pet.validate_atlas(self.root, atlas_pet_json())


if __name__ == "__main__":
    unittest.main()
