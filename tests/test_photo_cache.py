# -*- coding: utf-8 -*-
"""photo_cache 离线测试：Tk 照片缓存的复用、保护与字节上限。"""

import unittest

from pet.photo_cache import PhotoCache, photo_bytes


class _Photo:
    def __init__(self, width, height):
        self._w, self._h = width, height

    def width(self):
        return self._w

    def height(self):
        return self._h


class PhotoCacheTests(unittest.TestCase):
    def test_photo_bytes(self):
        self.assertEqual(photo_bytes(_Photo(10, 20)), 10 * 20 * 4)
        self.assertEqual(photo_bytes(None), 0)

    def test_get_reuses_cached_photo_and_creates_once(self):
        cache = PhotoCache(max_bytes=100000, max_entries=10)
        calls = []

        def factory():
            calls.append(1)
            return _Photo(4, 4)

        first = cache.get("a", factory)
        second = cache.get("a", factory)
        self.assertIs(first, second)
        self.assertEqual(len(calls), 1)
        self.assertEqual(cache.memory_bytes(), 4 * 4 * 4)

    def test_evicts_lru_and_protects_current_key(self):
        cache = PhotoCache(max_bytes=4 * 4 * 4 * 2, max_entries=10)
        cache.get("a", lambda: _Photo(4, 4))
        cache.get("b", lambda: _Photo(4, 4))
        # 新图会把最旧的 a 挤掉，但 a 受保护时改为淘汰 b
        cache.get("c", lambda: _Photo(4, 4), protected=("a",))
        self.assertIn("a", cache)
        self.assertIn("c", cache)
        self.assertNotIn("b", cache)

    def test_oversized_photo_returned_but_not_cached(self):
        cache = PhotoCache(max_bytes=100, max_entries=10)
        big = cache.get("big", lambda: _Photo(10, 10))   # 400 字节
        self.assertEqual(big.width(), 10)
        self.assertNotIn("big", cache)
        self.assertEqual(len(cache), 0)
        self.assertEqual(cache.memory_bytes(), 0)

    def test_clear(self):
        cache = PhotoCache(max_bytes=100000, max_entries=10)
        cache.get("a", lambda: _Photo(4, 4))
        cache.clear()
        self.assertEqual(len(cache), 0)
        self.assertEqual(cache.memory_bytes(), 0)


if __name__ == "__main__":
    unittest.main()