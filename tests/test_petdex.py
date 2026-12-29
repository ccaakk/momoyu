# -*- coding: utf-8 -*-
"""petdex 切帧/转换/清单生成的离线测试（不联网、不碰真实素材）。"""

import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from PIL import Image, ImageDraw

import pet.petdex as petdex
import pet.pet_skin as pet_skin


def make_sheet(rows=9, scale=1, shift=True, extra_color=None,
               empty_actions=(), wide=False, all_actions=True):
    """合成 8 列 spritesheet：idle 保持错位矩形，其余行按实际帧数填充。"""
    cw, ch = 192 * scale, 208 * scale
    sheet = Image.new("RGBA", (cw * 8, ch * rows), (0, 0, 0, 0))
    draw = ImageDraw.Draw(sheet)
    for col in range(6):
        dx = (col * 3 if shift else 0) * scale
        box = ((40 * scale) + col * cw + dx, 20 * scale,
               (150 * scale) + col * cw + dx, (ch - 5 * scale))
        draw.rectangle(box, fill=(200, 120, 90, 255))
    if all_actions and rows > 1:
        palette = {
            "run_right": (90, 160, 220, 255),
            "run_left": (80, 120, 200, 255),
            "waving": (250, 200, 80, 255),
            "jumping": (120, 200, 120, 255),
            "failed": (200, 80, 120, 255),
            "waiting": (160, 140, 220, 255),
            "running": (100, 200, 200, 255),
            "review": (220, 160, 100, 255),
        }
        for row, (name, count) in enumerate(petdex.ROW_ACTIONS):
            if row == 0 or name in empty_actions:
                continue
            top = row * ch + 20 * scale
            bottom = (row + 1) * ch - 5 * scale
            for col in range(count):
                # 与 idle 并集同中心，保证统一变换后待机仍居中
                x1 = (40 * scale) + col * cw
                x2 = (165 * scale) + col * cw
                if wide and name == "run_right" and col == 0:
                    x1, x2 = 0, cw - 1
                draw.rectangle((x1, top, x2, bottom), fill=palette[name])
    if extra_color is not None and rows > 9:
        for r in (9, 10):
            draw.rectangle(((0, r * ch), (cw * 8, (r + 1) * ch)),
                           fill=extra_color)
    return sheet


def make_pet(slug="demo"):
    return petdex.PetdexPet(
        slug=slug, display_name="Demo", kind="creature", author="tester",
        sprite_url="https://assets.petdex.dev/pets/demo/sprite.png",
        page_url=f"https://petdex.dev/pets/{slug}")


def load_rgba(path):
    """读取并立即释放文件句柄（Windows 下临时目录才删得掉）。"""
    with Image.open(path) as img:
        return img.convert("RGBA")


class GridTests(unittest.TestCase):
    def test_detect_v1_v2_and_scaled(self):
        self.assertEqual(petdex.detect_grid(1536, 1872).rows, 9)
        self.assertEqual(petdex.detect_grid(1536, 2288).rows, 11)
        self.assertEqual(petdex.detect_grid(3072, 4576).rows, 11)
        self.assertEqual(petdex.detect_grid(768, 936).cell_w, 96)

    def test_detect_rejects_bad(self):
        for size in ((1536, 2000), (1000, 1000), (1536, 100), (0, 0)):
            with self.assertRaises(petdex.PetdexFormatError):
                petdex.detect_grid(*size)


class ConvertTests(unittest.TestCase):
    def test_convert_output_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            sheet = make_sheet(rows=9)
            keys = petdex.convert_sheet(sheet, make_pet(), tmp)
            expected_counts = dict(petdex.ROW_ACTIONS)
            expected_counts.pop("idle")
            expected_keys = [f"idle_{i}" for i in range(6)]
            for name, count in petdex.ROW_ACTIONS[1:]:
                expected_keys += [f"{name}_{i}" for i in range(count)]
            self.assertEqual(keys, expected_keys)
            for key in keys:
                img = load_rgba(os.path.join(tmp, key + ".png"))
                self.assertEqual(img.size, (480, 640))
                self.assertEqual(img.mode, "RGBA")
            with open(os.path.join(tmp, "pet.json"), encoding="utf-8") as f:
                man = json.load(f)
            self.assertEqual(man["schema"], 1)
            self.assertEqual(man["idle_cycle"], [f"idle_{i}" for i in range(6)])
            self.assertEqual({name: len(v) for name, v in man["actions"].items()},
                             expected_counts)
            self.assertEqual(man["motion"]["bob_px"], 0)
            self.assertEqual(man["motion"]["action_step_ms"],
                             petdex.DEFAULT_ACTION_STEP_MS)
            self.assertEqual(set(man["action_steps_ms"]),
                             set(expected_counts))
            skin = pet_skin.load_skin(tmp)
            self.assertEqual(len(skin.idle_keys), 6)
            self.assertEqual(set(skin.actions), set(expected_counts))
            self.assertFalse(skin.has_blink)
            self.assertEqual(skin.idle_step_ms, 183)
            # 六帧并集脚底落在基线上、整体左右居中
            idle_boxes = [load_rgba(os.path.join(tmp, k + ".png")).getbbox()
                          for k in man["idle_cycle"]]
            left = min(b[0] for b in idle_boxes)
            right = max(b[2] for b in idle_boxes)
            bottom = max(b[3] for b in idle_boxes)
            self.assertAlmostEqual(bottom, 600, delta=3)
            self.assertAlmostEqual((left + right) / 2, 240, delta=3)
            # 待机帧间相对位移保留（第 0/5 帧水平错开）
            self.assertGreater(idle_boxes[-1][0] - idle_boxes[0][0], 0)
            # mini 素材在窗口范围内
            mini = load_rgba(os.path.join(tmp, "mini.png"))
            self.assertGreater(mini.width, 0)
            self.assertGreater(mini.height, 0)
            hx1, hy1, hx2, hy2 = man["head_box"]
            self.assertTrue(0 <= hx1 < hx2 <= 240)
            self.assertTrue(0 <= hy1 < hy2 <= 320)

    def test_all_frames_share_transform(self):
        with tempfile.TemporaryDirectory() as tmp:
            keys = petdex.convert_sheet(make_sheet(rows=9), make_pet(), tmp)
            boxes = [load_rgba(os.path.join(tmp, k + ".png")).getbbox()
                     for k in keys]
            bottoms = [b[3] for b in boxes]
            self.assertLessEqual(max(bottoms) - min(bottoms), 3)
            for box in boxes:
                self.assertGreaterEqual(box[0], 0)
                self.assertLessEqual(box[2], 480)
                self.assertGreaterEqual(box[1], 115)   # 顶部留白 120，允许取整
                self.assertLessEqual(box[3], 603)

    def test_wide_frame_not_clipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            keys = petdex.convert_sheet(
                make_sheet(rows=9, wide=True), make_pet(), tmp)
            self.assertIn("run_right_0", keys)
            box = load_rgba(os.path.join(tmp, "run_right_0.png")).getbbox()
            self.assertGreaterEqual(box[0], 0)
            self.assertLessEqual(box[2], 480)
            # 宽体帧应尽量占满内容宽度（左右各留 10px 以内）
            self.assertGreater(box[2] - box[0], 430)

    def test_empty_action_rows_omitted(self):
        with tempfile.TemporaryDirectory() as tmp:
            petdex.convert_sheet(
                make_sheet(rows=9, empty_actions=("failed", "waiting")),
                make_pet(), tmp)
            with open(os.path.join(tmp, "pet.json"), encoding="utf-8") as f:
                man = json.load(f)
            self.assertNotIn("failed", man["actions"])
            self.assertNotIn("waiting", man["actions"])
            self.assertIn("waving", man["actions"])

    def test_v2_extra_rows_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            keys = petdex.convert_sheet(
                make_sheet(rows=11, extra_color=(255, 0, 255, 255)),
                make_pet(), tmp)
            for key in keys:
                colors = load_rgba(os.path.join(tmp, key + ".png")).getcolors(
                    999999) or []
                self.assertNotIn((255, 0, 255, 255), colors)

    def test_empty_idle_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            sheet = Image.new("RGBA", (1536, 1872), (0, 0, 0, 0))
            with self.assertRaises(petdex.PetdexFormatError):
                petdex.convert_sheet(sheet, make_pet(), tmp)
            self.assertEqual(os.listdir(tmp), [])

    def test_magic_pixels_cleaned(self):
        img = Image.new("RGBA", (20, 20), (1, 2, 3, 255))
        fixed = petdex._clean_magic_pixels(img)
        self.assertGreater(fixed, 0)
        self.assertEqual(img.getpixel((0, 0)), (0, 0, 0, 255))


class InstallTests(unittest.TestCase):
    def _sheet_bytes(self):
        buf = io.BytesIO()
        make_sheet(rows=9).save(buf, format="PNG")
        return buf.getvalue()

    def test_install_and_uninstall(self):
        data = self._sheet_bytes()
        thumb = io.BytesIO()
        Image.new("RGBA", (80, 80), (10, 20, 30, 255)).save(thumb, "PNG")
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(petdex, "_http_get",
                                   return_value=(data, "image/png")):
                name, display = petdex.install(
                    make_pet(), root=root, thumb_bytes=thumb.getvalue())
            path = os.path.join(root, name)
            self.assertTrue(os.path.isdir(path))
            self.assertTrue(os.path.isfile(os.path.join(path, "source",
                                                        "sprite.png")))
            self.assertTrue(os.path.isfile(os.path.join(path, "thumb.png")))
            self.assertEqual(display, "Demo")
            self.assertFalse([n for n in os.listdir(root) if n.startswith(".")])
            pet_skin.load_skin(path)
            listed = petdex.list_installed(root)
            self.assertEqual([i["id"] for i in listed], [name])
            petdex.uninstall(name, root=root)
            self.assertEqual(petdex.list_installed(root), [])

    @unittest.skipUnless(os.name == "nt", "目录 junction 仅 Windows 可用")
    def test_uninstall_under_junction_root(self):
        """root 经过 junction 时 realpath 与 abspath 不同，卸载不应误判越界。"""
        with tempfile.TemporaryDirectory() as parent:
            real = os.path.join(parent, "real")
            os.makedirs(real)
            link = os.path.join(parent, "link")
            proc = subprocess.run(["cmd", "/c", "mklink", "/J", link, real],
                                  capture_output=True)
            if proc.returncode != 0:
                self.skipTest("无法创建目录 junction")
            try:
                data = self._sheet_bytes()
                with mock.patch.object(petdex, "_http_get",
                                       return_value=(data, "image/png")):
                    name, _ = petdex.install(make_pet(), root=link)
                self.assertTrue(os.path.isdir(os.path.join(link, name)))
                petdex.uninstall(name, root=link)
                self.assertEqual(petdex.list_installed(link), [])
            finally:
                os.rmdir(link)

    def test_failed_install_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(petdex, "_http_get",
                                   side_effect=petdex.PetdexNetworkError("boom")):
                with self.assertRaises(petdex.PetdexError):
                    petdex.install(make_pet(), root=root)
            self.assertEqual(os.listdir(root), [])

    def test_uninstall_refuses_builtin(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "girl"))
            with open(os.path.join(root, "girl", "pet.json"), "w",
                      encoding="utf-8") as f:
                json.dump({"schema": 1}, f)
            with self.assertRaises(petdex.PetdexError):
                petdex.uninstall("girl", root=root)


class UpgradeTests(unittest.TestCase):
    def _old_skin(self, parent, name="petdex-old", *, provider="petdex",
                  with_source=True, corrupt_source=False):
        """生成一个只有 idle 的旧格式 petdex 皮肤。"""
        skin_dir = os.path.join(parent, name)
        os.makedirs(skin_dir)
        petdex.convert_sheet(make_sheet(rows=9), make_pet(), skin_dir)
        with open(os.path.join(skin_dir, "pet.json"), encoding="utf-8") as f:
            man = json.load(f)
        man.pop("actions", None)
        man.pop("action_steps_ms", None)
        man.get("motion", {}).pop("action_step_ms", None)
        man["frames"] = {k: f"{k}.png" for k in man["idle_cycle"]}
        man["source"]["provider"] = provider
        with open(os.path.join(skin_dir, "pet.json"), "w",
                  encoding="utf-8") as f:
            json.dump(man, f, ensure_ascii=False, indent=2)
        for name in os.listdir(skin_dir):
            if name.endswith(".png") and name not in (
                    "mini.png", "thumb.png") and not name.startswith("idle_"):
                os.remove(os.path.join(skin_dir, name))
        if with_source:
            src_dir = os.path.join(skin_dir, "source")
            os.makedirs(src_dir, exist_ok=True)
            if corrupt_source:
                with open(os.path.join(src_dir, "sprite.png"), "wb") as f:
                    f.write(b"not an image")
            else:
                make_sheet(rows=9).save(os.path.join(src_dir, "sprite.png"))
            with open(os.path.join(src_dir, "petdex_meta.json"), "w",
                      encoding="utf-8") as f:
                json.dump({"slug": "old", "display_name": "Old"}, f)
        Image.new("RGBA", (80, 80), (1, 2, 3, 255)).save(
            os.path.join(skin_dir, "thumb.png"))
        return skin_dir

    def test_upgrade_old_skin_and_idempotent(self):
        with tempfile.TemporaryDirectory() as parent:
            skin_dir = self._old_skin(parent)
            self.assertTrue(petdex.upgrade_installed(skin_dir, root=parent))
            with open(os.path.join(skin_dir, "pet.json"), encoding="utf-8") as f:
                man = json.load(f)
            self.assertEqual(len(man["actions"]), 8)
            self.assertTrue(os.path.isfile(
                os.path.join(skin_dir, "waving_0.png")))
            self.assertTrue(os.path.isfile(
                os.path.join(skin_dir, "source", "sprite.png")))
            self.assertTrue(os.path.isfile(os.path.join(skin_dir, "thumb.png")))
            pet_skin.load_skin(skin_dir)
            # 第二次调用幂等
            self.assertFalse(petdex.upgrade_installed(skin_dir, root=parent))
            self.assertFalse([n for n in os.listdir(parent)
                              if n.startswith(".upgrade-")])

    def test_upgrade_skips_when_not_applicable(self):
        with tempfile.TemporaryDirectory() as parent:
            cases = (("not-petdex", {"provider": "local"}),
                     ("no-source", {"with_source": False}),
                     ("bad-source", {"corrupt_source": True}))
            for name, kwargs in cases:
                skin_dir = self._old_skin(parent, name, **kwargs)
                before = sorted(os.listdir(skin_dir))
                self.assertFalse(petdex.upgrade_installed(skin_dir,
                                                          root=parent))
                self.assertEqual(sorted(os.listdir(skin_dir)), before)
                self.assertFalse([n for n in os.listdir(parent)
                                  if n.startswith(".upgrade-")])


class NameTests(unittest.TestCase):
    def test_sanitize(self):
        self.assertIsNone(petdex.sanitize_skin_name("../x"))
        self.assertIsNone(petdex.sanitize_skin_name("a/b"))
        self.assertIsNone(petdex.sanitize_skin_name("CON"))
        self.assertIsNone(petdex.sanitize_skin_name(""))
        self.assertEqual(petdex.sanitize_skin_name("Cute Cat 01"),
                         "Cute-Cat-01")

    def test_dir_name(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(petdex.skin_dir_name("boba", root),
                             "petdex-boba")


if __name__ == "__main__":
    unittest.main()
