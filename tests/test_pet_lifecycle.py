# -*- coding: utf-8 -*-
"""桌宠生命周期纯函数单测：不创建 Tk。"""

import unittest
from types import SimpleNamespace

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


if __name__ == "__main__":
    unittest.main()
