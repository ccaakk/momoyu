# -*- coding: utf-8 -*-
"""config_io 配置读写离线测试：状态区分、损坏备份、原子写与并发。"""

import json
import os
import tempfile
import threading
import unittest
from unittest import mock

import core.config_io as config_io


class ReadConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        config_io.take_notice()   # 清掉其他用例可能留下的提示

    def path(self, name="cfg.json"):
        return os.path.join(self.tmp.name, name)

    def write(self, text, name="cfg.json"):
        path = self.path(name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def test_missing_file(self):
        data, status = config_io.read_config_file(self.path())
        self.assertEqual((data, status), ({}, "missing"))
        self.assertEqual(config_io.take_notice(), "")

    def test_valid_file(self):
        path = self.write(json.dumps({"a": 1, "b": "中文"}))
        data, status = config_io.read_config_file(path)
        self.assertEqual((data, status), ({"a": 1, "b": "中文"}, ""))
        self.assertEqual(config_io.take_notice(), "")

    def test_corrupt_json_backs_up_and_sets_notice(self):
        path = self.write("{not json")
        data, status = config_io.read_config_file(path)
        self.assertEqual((data, status), ({}, "corrupt"))
        backup = config_io.corrupt_backup_path(path)
        self.assertFalse(os.path.exists(path))
        with open(backup, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{not json")
        notice = config_io.take_notice()
        self.assertIn(".corrupt", notice)
        self.assertEqual(config_io.take_notice(), "")

    def test_non_dict_toplevel_treated_as_corrupt(self):
        path = self.write("[1, 2, 3]")
        data, status = config_io.read_config_file(path)
        self.assertEqual((data, status), ({}, "corrupt"))
        self.assertTrue(os.path.exists(config_io.corrupt_backup_path(path)))
        self.assertIn("顶层不是对象", config_io.take_notice())

    def test_unreadable_file(self):
        path = self.path()
        with mock.patch("builtins.open", side_effect=PermissionError("denied")):
            data, status = config_io.read_config_file(path)
        self.assertEqual((data, status), ({}, "unreadable"))
        self.assertEqual(config_io.take_notice(), "")

    def test_backup_failure_still_returns_corrupt(self):
        path = self.write("{broken")
        with mock.patch("os.replace", side_effect=OSError("no")):
            data, status = config_io.read_config_file(path)
        self.assertEqual((data, status), ({}, "corrupt"))
        self.assertIn(".corrupt", config_io.take_notice())


class WriteConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "cfg.json")

    def test_roundtrip(self):
        self.assertTrue(config_io.write_config_file(
            self.path, {"name": "中文", "n": 3}))
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"name": "中文", "n": 3})
        self.assertEqual(
            [n for n in os.listdir(self.tmp.name) if n.endswith(".tmp")], [])

    def test_replace_failure_returns_false_and_cleans_tmp(self):
        with mock.patch("os.replace", side_effect=OSError("disk")):
            self.assertFalse(config_io.write_config_file(
                self.path, {"a": 1}))
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(
            [n for n in os.listdir(self.tmp.name) if n.endswith(".tmp")], [])

    def test_unserializable_data_returns_false(self):
        self.assertFalse(config_io.write_config_file(
            self.path, {"bad": object()}))
        self.assertFalse(os.path.exists(self.path))

    def test_concurrent_writes_keep_valid_json(self):
        errors = []

        def worker(index):
            try:
                for step in range(30):
                    ok = config_io.write_config_file(
                        self.path, {"worker": index, "step": step})
                    if not ok:
                        errors.append((index, step))
            except Exception as exc:  # pragma: no cover - 记录线程异常
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        with open(self.path, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(set(data), {"worker", "step"})


if __name__ == "__main__":
    unittest.main()
