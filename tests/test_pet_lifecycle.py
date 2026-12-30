# -*- coding: utf-8 -*-
"""桌宠生命周期纯函数与资源释放单测：不创建 Tk。"""

import queue
import unittest
from types import SimpleNamespace
from unittest import mock

import pet.pet_skin as pet_skin
import pet.photo_cache as photo_cache
import work_timer
from work_timer import pet_is_live, pet_window_open


def fake_pet(closed=False):
    return SimpleNamespace(_closed=closed)


def fake_app(pet):
    return SimpleNamespace(pet=pet)


class PetWindowOpenTests(unittest.TestCase):
    def test_missing_pet_attribute(self):
        self.assertFalse(pet_window_open(SimpleNamespace()))

    def test_none_pet(self):
        self.assertFalse(pet_window_open(fake_app(None)))

    def test_live_pet(self):
        self.assertTrue(pet_window_open(fake_app(fake_pet(False))))

    def test_closed_pet(self):
        self.assertFalse(pet_window_open(fake_app(fake_pet(True))))

    def test_missing_closed_flag_treated_as_closed(self):
        self.assertFalse(pet_window_open(fake_app(SimpleNamespace())))


class PetIsLiveTests(unittest.TestCase):
    def test_none_instance(self):
        self.assertFalse(pet_is_live(fake_app(None), None))

    def test_closed_instance(self):
        pet = fake_pet(True)
        self.assertFalse(pet_is_live(fake_app(pet), pet))

    def test_current_live_instance(self):
        pet = fake_pet(False)
        self.assertTrue(pet_is_live(fake_app(pet), pet))

    def test_construction_window_owner_none(self):
        # __init__ 中的 _maybe_auto_pool 早于 app.pet 赋值
        self.assertTrue(pet_is_live(fake_app(None), fake_pet(False)))

    def test_replaced_instance(self):
        old, new = fake_pet(False), fake_pet(False)
        self.assertFalse(pet_is_live(fake_app(new), old))

    def test_missing_closed_flag(self):
        pet = SimpleNamespace()
        self.assertFalse(pet_is_live(fake_app(pet), pet))


class _Photo:
    def width(self):
        return 4

    def height(self):
        return 4


class _Gesture:
    def __init__(self):
        self.reset_count = 0

    def reset(self):
        self.reset_count += 1


class PetResourceReleaseTests(unittest.TestCase):
    def test_release_pet_resources_clears_zoom_photos_and_skin(self):
        results = queue.Queue()
        results.put(("stale",))
        controller = mock.Mock()
        cache = photo_cache.PhotoCache(max_bytes=100000, max_entries=10)
        cache.get("k", lambda: _Photo())
        state = SimpleNamespace(
            _zoom_token=3,
            _zoom_busy=True,
            _zoom_dirty=True,
            _zoom_pending=[1, 2],
            _zoom_gesture=_Gesture(),
            _zoom_results=results,
            _zoom_preview_cache=controller,
            _zoom_base_skin=object(),
            _zoom_rect=(1, 2, 3, 4),
            _photo_cache=cache,
            _current_photo=_Photo(),
            _frame_key="idle_t0_b0",
            _frame_base="idle_t0_b0",
            _idle_keys=("idle_0",),
            skin=object(),
        )
        work_timer.BigFishPet._release_pet_resources(state)
        self.assertEqual(state._zoom_token, 4)
        self.assertFalse(state._zoom_busy)
        self.assertFalse(state._zoom_dirty)
        self.assertEqual(state._zoom_pending, [])
        self.assertEqual(state._zoom_gesture.reset_count, 1)
        self.assertTrue(results.empty())
        controller.reset.assert_called_once_with(None)
        self.assertIsNone(state._zoom_preview_cache)
        self.assertIsNone(state._zoom_base_skin)
        self.assertIsNone(state._zoom_rect)
        self.assertEqual(len(cache), 0)
        self.assertEqual(cache.memory_bytes(), 0)
        self.assertIsNone(state._current_photo)
        self.assertIsNone(state._frame_key)
        self.assertIsNone(state._frame_base)
        self.assertEqual(state._idle_keys, ())
        self.assertIsNone(state.skin)

    def test_release_pet_resources_tolerates_missing_optionals(self):
        state = SimpleNamespace(
            _photo_cache=photo_cache.PhotoCache(max_bytes=1000),
            _current_photo=None,
            _zoom_base_skin=None,
            _zoom_rect=None,
            _zoom_preview_cache=None,
            _frame_key=None,
            _frame_base=None,
            _idle_keys=(),
            skin=None,
        )
        work_timer.BigFishPet._release_pet_resources(state)
        self.assertEqual(state._zoom_token, 1)
        self.assertIsNone(state.skin)


class OnPetExitTests(unittest.TestCase):
    def test_clears_app_skin_and_global_caches(self):
        calls = []
        app = SimpleNamespace(
            pet=object(),
            pet_skin=object(),
            _update_pet_btn=lambda: calls.append("btn"),
            _refresh=lambda: calls.append("refresh"),
        )
        with mock.patch.object(pet_skin, "clear_caches",
                               side_effect=lambda: calls.append("clear")):
            work_timer.FloatingWindow._on_pet_exit(app)
        self.assertIsNone(app.pet)
        self.assertIsNone(app.pet_skin)
        self.assertEqual(calls, ["clear", "btn", "refresh"])

    def test_clear_caches_failure_does_not_break_state_restore(self):
        calls = []
        app = SimpleNamespace(
            pet=object(),
            pet_skin=object(),
            _update_pet_btn=lambda: calls.append("btn"),
            _refresh=lambda: calls.append("refresh"),
        )
        with mock.patch.object(pet_skin, "clear_caches",
                               side_effect=RuntimeError("boom")):
            work_timer.FloatingWindow._on_pet_exit(app)
        self.assertIsNone(app.pet)
        self.assertIsNone(app.pet_skin)
        self.assertEqual(calls, ["btn", "refresh"])


if __name__ == "__main__":
    unittest.main()