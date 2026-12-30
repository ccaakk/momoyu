# -*- coding: utf-8 -*-
"""frame_memory 离线测试：图片字节核算与条数/字节双上限 LRU。"""

import unittest

from PIL import Image

from pet.frame_memory import (
    ByteLRU,
    MIB,
    frames_bytes,
    image_bytes,
    skin_bytes,
)


class ImageBytesTests(unittest.TestCase):
    def test_image_bytes_by_mode(self):
        self.assertEqual(image_bytes(Image.new("RGB", (10, 20))), 10 * 20 * 3)
        self.assertEqual(image_bytes(Image.new("RGBA", (10, 20))), 10 * 20 * 4)
        self.assertEqual(image_bytes(Image.new("L", (10, 20))), 10 * 20)
        self.assertEqual(image_bytes(None), 0)
        self.assertEqual(image_bytes(object()), 0)

    def test_frames_bytes_dedups_shared_images(self):
        shared = Image.new("RGB", (10, 10))
        frames = {"a": shared, "b": shared, "c": Image.new("RGB", (5, 5))}
        self.assertEqual(frames_bytes(frames), 10 * 10 * 3 + 5 * 5 * 3)

    def test_frames_bytes_prefers_memory_bytes_without_iterating(self):
        class Lazy:
            def memory_bytes(self):
                return 1234

            def values(self):
                raise AssertionError("不应遍历懒帧表")

        self.assertEqual(frames_bytes(Lazy()), 1234)

    def test_skin_bytes_uses_memory_bytes_or_frames_plus_mini(self):
        class Skin:
            def __init__(self, size):
                self._size = size
                self.frames = {}
                self.mini_rgba = None

            def memory_bytes(self):
                return self._size

        class Plain:
            frames = {"a": Image.new("RGB", (10, 10))}
            mini_rgba = Image.new("RGBA", (4, 4))

        self.assertEqual(skin_bytes(Skin(4321)), 4321)
        self.assertEqual(skin_bytes(Plain()), 10 * 10 * 3 + 4 * 4 * 4)
        self.assertEqual(skin_bytes(None), 0)


class ByteLRUTests(unittest.TestCase):
    def _put(self, cache, key, size):
        image = Image.new("RGB", (size, 1))
        cache.put(key, image)
        return image

    def test_evicts_oldest_when_entries_exceeded(self):
        cache = ByteLRU(max_entries=2)
        self._put(cache, "a", 4)
        self._put(cache, "b", 4)
        self._put(cache, "c", 4)
        self.assertEqual(len(cache), 2)
        self.assertNotIn("a", cache)
        self.assertIn("b", cache)
        self.assertIn("c", cache)

    def test_get_refreshes_recent_use(self):
        cache = ByteLRU(max_entries=2)
        self._put(cache, "a", 4)
        self._put(cache, "b", 4)
        self.assertIsNotNone(cache.get("a"))
        self._put(cache, "c", 4)
        self.assertIn("a", cache)
        self.assertNotIn("b", cache)

    def test_evicts_oldest_when_bytes_exceeded(self):
        cache = ByteLRU(max_bytes=20)
        self._put(cache, "a", 4)   # 48 字节
        self._put(cache, "b", 4)
        self.assertNotIn("a", cache)
        self.assertIn("b", cache)
        self.assertLessEqual(cache.memory_bytes(), 20)

    def test_oversized_item_returns_false_and_is_not_cached(self):
        cache = ByteLRU(max_entries=9, max_bytes=100)
        image = Image.new("RGB", (20, 20))       # 1200 字节
        self.assertFalse(cache.put("big", image))
        self.assertEqual(len(cache), 0)
        self.assertEqual(cache.memory_bytes(), 0)

    def test_zero_entries_rejects_all(self):
        cache = ByteLRU(max_entries=0)
        self.assertFalse(cache.put("a", Image.new("RGB", (2, 2))))
        self.assertEqual(len(cache), 0)

    def test_update_existing_key_adjusts_bytes(self):
        cache = ByteLRU(max_entries=9, max_bytes=MIB)
        self._put(cache, "a", 4)
        self._put(cache, "a", 10)
        self.assertEqual(len(cache), 1)
        self.assertEqual(cache.memory_bytes(), 10 * 3)

    def test_pop_and_clear(self):
        cache = ByteLRU(max_entries=9, max_bytes=MIB)
        self._put(cache, "a", 4)
        popped = cache.pop("a")
        self.assertIsNotNone(popped)
        self.assertEqual(cache.memory_bytes(), 0)
        self.assertIsNone(cache.pop("a", None))
        self._put(cache, "b", 4)
        cache.clear()
        self.assertEqual(len(cache), 0)
        self.assertEqual(cache.memory_bytes(), 0)


if __name__ == "__main__":
    unittest.main()