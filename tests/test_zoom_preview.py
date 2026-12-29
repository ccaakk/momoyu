# -*- coding: utf-8 -*-
"""zoom_preview 离线测试：PreviewCache 按 (底图, 档位) 复用缩放预览皮肤。"""

import unittest
from unittest import mock

import pet.pet_skin as pet_skin
import pet.zoom_preview as zoom_preview


class _Base:
    def __init__(self, cache_key):
        self.cache_key = cache_key


class PreviewCacheTests(unittest.TestCase):
    def _fake_scale(self, calls):
        def fake(scale, zoom):
            calls.append((id(scale), zoom))
            return ("preview", id(scale), zoom)
        return fake

    def test_same_base_and_percent_hits_cache(self):
        calls = []
        cache = zoom_preview.PreviewCache()
        base = _Base(("fp", 1))
        with mock.patch.object(pet_skin, "scale_skin_for_preview",
                               side_effect=self._fake_scale(calls)):
            first = cache.get(base, 150)
            second = cache.get(base, 150)
        self.assertIs(first, second)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], 1.5)
        self.assertEqual(len(cache), 1)

    def test_different_percent_rebuilds(self):
        calls = []
        cache = zoom_preview.PreviewCache()
        base = _Base(("fp", 1))
        with mock.patch.object(pet_skin, "scale_skin_for_preview",
                               side_effect=self._fake_scale(calls)):
            a = cache.get(base, 150)
            b = cache.get(base, 160)
        self.assertIsNot(a, b)
        self.assertEqual(len(calls), 2)

    def test_same_cache_key_shares_preview_across_instances(self):
        calls = []
        cache = zoom_preview.PreviewCache()
        one, two = _Base(("fp", 1)), _Base(("fp", 1))
        with mock.patch.object(pet_skin, "scale_skin_for_preview",
                               side_effect=self._fake_scale(calls)):
            first = cache.get(one, 120)
            second = cache.get(two, 120)
        self.assertIs(first, second)
        self.assertEqual(len(calls), 1)

    def test_same_cache_key_different_zoom_does_not_share(self):
        calls = []
        cache = zoom_preview.PreviewCache()
        one, two = _Base(("fp", 1)), _Base(("fp", 1))
        one.zoom, two.zoom = 1.0, 2.0
        with mock.patch.object(pet_skin, "scale_skin_for_preview",
                               side_effect=self._fake_scale(calls)):
            first = cache.get(one, 150)
            second = cache.get(two, 150)
        self.assertIsNot(first, second)
        self.assertEqual(len(calls), 2)

    def test_lru_evicts_oldest_beyond_limit(self):
        calls = []
        cache = zoom_preview.PreviewCache(limit=2)
        base = _Base(("fp", 1))
        with mock.patch.object(pet_skin, "scale_skin_for_preview",
                               side_effect=self._fake_scale(calls)):
            cache.get(base, 100)
            cache.get(base, 110)
            cache.get(base, 120)
            self.assertEqual(len(cache), 2)
            cache.get(base, 100)  # 已被淘汰，需要重算
        self.assertEqual(len(calls), 4)

    def test_recent_hit_keeps_entry_alive(self):
        calls = []
        cache = zoom_preview.PreviewCache(limit=2)
        base = _Base(("fp", 1))
        with mock.patch.object(pet_skin, "scale_skin_for_preview",
                               side_effect=self._fake_scale(calls)):
            cache.get(base, 100)
            cache.get(base, 110)
            cache.get(base, 100)  # 命中并刷新为最近使用
            cache.get(base, 120)  # 淘汰 110
            cache.get(base, 100)  # 仍在缓存
        self.assertEqual(len(calls), 3)

    def test_clear_drops_entries(self):
        calls = []
        cache = zoom_preview.PreviewCache()
        base = _Base(("fp", 1))
        with mock.patch.object(pet_skin, "scale_skin_for_preview",
                               side_effect=self._fake_scale(calls)):
            cache.get(base, 100)
            cache.clear()
            cache.get(base, 100)
        self.assertEqual(len(calls), 2)

    def test_base_without_cache_key_uses_identity(self):
        calls = []
        cache = zoom_preview.PreviewCache()
        one, two = _Base(None), _Base(None)
        with mock.patch.object(pet_skin, "scale_skin_for_preview",
                               side_effect=self._fake_scale(calls)):
            a = cache.get(one, 100)
            b = cache.get(two, 100)
        self.assertIsNot(a, b)
        self.assertEqual(len(calls), 2)

    def test_invalid_limit_and_percent_fall_back(self):
        calls = []
        cache = zoom_preview.PreviewCache(limit="bad")
        base = _Base(("fp", 1))
        with mock.patch.object(pet_skin, "scale_skin_for_preview",
                               side_effect=self._fake_scale(calls)):
            first = cache.get(base, "bad")
            second = cache.get(base, 100)
        self.assertIs(first, second)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], 1.0)


if __name__ == "__main__":
    unittest.main()
