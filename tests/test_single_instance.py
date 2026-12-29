# -*- coding: utf-8 -*-
"""single_instance 命名互斥离线测试（Windows 上验证互斥，其它平台验证放行）。"""

import os
import sys
import unittest

import core.single_instance as single_instance


def _unique_name(tag: str) -> str:
    return f"Local\\WorkTimerTest-{tag}-{os.getpid()}"


class SingleInstanceTests(unittest.TestCase):
    def tearDown(self):
        single_instance.release()

    @unittest.skipUnless(sys.platform.startswith("win"), "仅 Windows 验证互斥")
    def test_second_acquire_fails_until_release(self):
        name = _unique_name("basic")
        self.assertTrue(single_instance.acquire(name))
        self.assertFalse(single_instance.acquire(name))
        single_instance.release()
        self.assertTrue(single_instance.acquire(name))

    @unittest.skipUnless(sys.platform.startswith("win"), "仅 Windows 验证互斥")
    def test_different_names_do_not_conflict(self):
        self.assertTrue(single_instance.acquire(_unique_name("a")))
        self.assertTrue(single_instance.acquire(_unique_name("b")))

    def test_release_is_idempotent(self):
        single_instance.release()
        single_instance.release()

    @unittest.skipIf(sys.platform.startswith("win"), "非 Windows 验证放行")
    def test_non_windows_always_allows(self):
        self.assertTrue(single_instance.acquire(_unique_name("posix")))
        single_instance.notify_existing()   # 非 Windows 应是无害空操作


if __name__ == "__main__":
    unittest.main()
