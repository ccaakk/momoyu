# -*- coding: utf-8 -*-
"""rig_cache 离线测试：烘焙帧磁盘缓存的读写、校验、裁剪与降级。"""

import json
import os
import tempfile
import unittest
from unittest import mock

from PIL import Image, ImageChops

import pet.rig_cache as rig_cache


def _img(color, size=(8, 8)):
    return Image.new("RGB", size, color)


class RigCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.win = (8, 8)
        self.keys = ["rig_idle_0", "rig_idle_1"]
        self.fp = ("fp", 1)
        self.frames = {"rig_idle_0": _img((10, 20, 30)),
                       "rig_idle_1": _img((40, 50, 60))}

    def _save(self):
        return rig_cache.save_frames(
            self.dir, self.fp, 100, self.win, self.frames, self.keys)

    def _folder(self, fp=None, pct=100):
        return rig_cache.entry_dir(
            self.dir, rig_cache.cache_key(fp or self.fp, pct))

    def test_cache_key_stable_and_distinct(self):
        a = rig_cache.cache_key(("fp", 1), 100)
        b = rig_cache.cache_key(("fp", 1), 100)
        c = rig_cache.cache_key(("fp", 1), 110)
        d = rig_cache.cache_key(("fp", 2), 100)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 16)
        self.assertNotEqual(a, c)
        self.assertNotEqual(a, d)

    def test_save_then_load_roundtrip(self):
        self.assertTrue(self._save())
        folder = self._folder()
        self.assertTrue(os.path.isdir(folder))
        self.assertTrue(os.path.isfile(os.path.join(folder, "meta.json")))
        loaded = rig_cache.load_frames(
            self.dir, self.fp, 100, self.win, self.keys)
        self.assertIsNotNone(loaded)
        self.assertEqual(list(loaded), self.keys)
        for key in self.keys:
            self.assertEqual(loaded[key].mode, "RGB")
            self.assertEqual(loaded[key].size, self.win)
            self.assertIsNone(ImageChops.difference(
                loaded[key], self.frames[key]).getbbox())

    def test_load_rejects_meta_mismatch(self):
        self.assertTrue(self._save())
        self.assertIsNone(rig_cache.load_frames(
            self.dir, self.fp, 110, self.win, self.keys))
        self.assertIsNone(rig_cache.load_frames(
            self.dir, self.fp, 100, (9, 9), self.keys))
        self.assertIsNone(rig_cache.load_frames(
            self.dir, self.fp, 100, self.win, ["rig_idle_0"]))
        self.assertIsNone(rig_cache.load_frames(
            self.dir, ("fp", 9), 100, self.win, self.keys))

    def test_load_rejects_wrong_version(self):
        self.assertTrue(self._save())
        path = os.path.join(self._folder(), "meta.json")
        with open(path, "r", encoding="utf-8") as fh:
            meta = json.load(fh)
        meta["version"] = rig_cache.CACHE_VERSION + 1
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(meta, fh)
        self.assertIsNone(rig_cache.load_frames(
            self.dir, self.fp, 100, self.win, self.keys))

    def test_load_removes_corrupt_entry(self):
        self.assertTrue(self._save())
        folder = self._folder()
        with open(os.path.join(folder, "f001.png"), "wb") as fh:
            fh.write(b"not a png")
        self.assertIsNone(rig_cache.load_frames(
            self.dir, self.fp, 100, self.win, self.keys))
        self.assertFalse(os.path.isdir(folder))

    def test_load_missing_frame_returns_none(self):
        self.assertTrue(self._save())
        folder = self._folder()
        os.remove(os.path.join(folder, "f000.png"))
        self.assertIsNone(rig_cache.load_frames(
            self.dir, self.fp, 100, self.win, self.keys))

    def test_has_frames_checks_files_without_opening_images(self):
        self.assertTrue(self._save())
        with mock.patch.object(rig_cache.Image, "open",
                               side_effect=AssertionError("不应打开图片")):
            self.assertTrue(rig_cache.has_frames(
                self.dir, self.fp, 100, self.win, self.keys))
            self.assertFalse(rig_cache.has_frames(
                self.dir, self.fp, 100, self.win, ["rig_idle_0"]))
            self.assertFalse(rig_cache.has_frames(
                self.dir, self.fp, 100, (9, 9), self.keys))
        os.remove(os.path.join(self._folder(), "f001.png"))
        self.assertFalse(rig_cache.has_frames(
            self.dir, self.fp, 100, self.win, self.keys))

    def test_expression_frame_roundtrip_and_size_check(self):
        self.assertTrue(self._save())
        frame = _img((70, 80, 90))
        self.assertTrue(rig_cache.save_frame(
            self.dir, self.fp, 100, "e_smile_rig_idle_0", frame))
        loaded = rig_cache.load_frame(
            self.dir, self.fp, 100, "e_smile_rig_idle_0", self.win)
        self.assertIsNotNone(loaded)
        self.assertIsNone(ImageChops.difference(loaded, frame).getbbox())
        self.assertIsNone(rig_cache.load_frame(
            self.dir, self.fp, 100, "e_smile_rig_idle_0", (9, 9)))
        self.assertIsNone(rig_cache.load_frame(
            self.dir, self.fp, 100, "missing", self.win))
        # 表情帧不写 meta，不影响基础帧读取
        self.assertIsNotNone(rig_cache.load_frames(
            self.dir, self.fp, 100, self.win, self.keys))

    def test_save_frame_creates_entry_dir(self):
        self.assertTrue(rig_cache.save_frame(
            self.dir, self.fp, 150, "e_smile_rig_idle_0", _img((1, 2, 3))))
        folder = self._folder(pct=150)
        self.assertTrue(os.path.isdir(folder))
        self.assertFalse(os.path.isfile(os.path.join(folder, "meta.json")))
        self.assertIsNotNone(rig_cache.load_frame(
            self.dir, self.fp, 150, "e_smile_rig_idle_0", self.win))

    def test_prune_keeps_newest_entries(self):
        folders = []
        for index in range(5):
            fp = ("fp", index)
            self.assertTrue(rig_cache.save_frames(
                self.dir, fp, 100, self.win,
                {"rig_idle_0": _img((index, 0, 0))}, ["rig_idle_0"]))
            folder = self._folder(fp=fp)
            stamp = 1000 + index
            os.utime(folder, (stamp, stamp))
            folders.append(folder)
        rig_cache.prune(self.dir)
        remaining = os.listdir(os.path.join(
            self.dir, rig_cache.CACHE_DIR_NAME))
        self.assertEqual(len(remaining), rig_cache.MAX_ENTRIES)
        self.assertFalse(os.path.isdir(folders[0]))
        for folder in folders[1:]:
            self.assertTrue(os.path.isdir(folder))

    def test_save_frames_failure_returns_false_and_cleans_tmp(self):
        with mock.patch.object(rig_cache.os, "replace",
                               side_effect=OSError("disk full")):
            self.assertFalse(self._save())
        root = os.path.join(self.dir, rig_cache.CACHE_DIR_NAME)
        self.assertEqual(os.listdir(root), [])
        self.assertIsNone(rig_cache.load_frames(
            self.dir, self.fp, 100, self.win, self.keys))

    def test_bad_skin_dir_is_best_effort(self):
        bogus = os.path.join(self.dir, "afile")
        with open(bogus, "w", encoding="utf-8") as fh:
            fh.write("x")
        self.assertFalse(rig_cache.save_frames(
            bogus, self.fp, 100, self.win, self.frames, self.keys))
        self.assertFalse(rig_cache.save_frame(
            bogus, self.fp, 100, "e_smile_rig_idle_0", _img((1, 2, 3))))
        self.assertIsNone(rig_cache.load_frames(
            bogus, self.fp, 100, self.win, self.keys))
        self.assertFalse(rig_cache.has_frames(
            bogus, self.fp, 100, self.win, self.keys))
        self.assertIsNone(rig_cache.load_frame(
            bogus, self.fp, 100, "e_smile_rig_idle_0", self.win))
        rig_cache.prune(bogus)  # 不抛异常


if __name__ == "__main__":
    unittest.main()
