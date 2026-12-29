# -*- coding: utf-8 -*-
"""crash_log 未捕获异常日志离线测试：追加、轮转、hook 接管。"""

import os
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import core.crash_log as crash_log


def _boom():
    raise ValueError("boom-测试")


class WriteExceptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def _log(self, exc):
        try:
            raise exc
        except Exception:
            return sys.exc_info()

    def test_appends_timestamp_and_traceback(self):
        exc_type, exc, tb = self._log(ValueError("boom-测试"))
        path = crash_log.write_exception(
            exc_type, exc, tb, data_dir=self.dir)
        self.assertEqual(path, os.path.join(self.dir, crash_log.LOG_NAME))
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("ValueError: boom-测试", text)
        self.assertIn("Traceback", text)
        self.assertRegex(text, r"\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\]")
        # 再写一次是追加而不是覆盖
        crash_log.write_exception(exc_type, exc, tb, data_dir=self.dir)
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(fh.read().count("boom-测试"), 2)

    def test_rotates_when_over_limit(self):
        exc_type, exc, tb = self._log(ValueError("first"))
        crash_log.write_exception(exc_type, exc, tb, data_dir=self.dir)
        with mock.patch.object(crash_log, "MAX_BYTES", 10):
            crash_log.write_exception(exc_type, exc, tb, data_dir=self.dir)
        path = os.path.join(self.dir, crash_log.LOG_NAME)
        self.assertTrue(os.path.exists(path + ".old"))
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(fh.read().count("first"), 1)
        with open(path + ".old", encoding="utf-8") as fh:
            self.assertEqual(fh.read().count("first"), 1)

    def test_write_failure_returns_empty_string(self):
        exc_type, exc, tb = self._log(ValueError("x"))
        with mock.patch("builtins.open", side_effect=OSError("ro")):
            self.assertEqual(
                crash_log.write_exception(exc_type, exc, tb,
                                          data_dir=self.dir), "")

    def test_log_path_defaults_to_script_dir(self):
        self.assertEqual(
            crash_log.log_path(), os.path.join(crash_log._default_dir(),
                                               crash_log.LOG_NAME))
        self.assertEqual(
            crash_log.log_path(self.dir),
            os.path.join(self.dir, crash_log.LOG_NAME))


class HookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def test_install_replaces_hooks_and_logs(self):
        old_sys, old_thread = sys.excepthook, threading.excepthook
        self.addCleanup(setattr, sys, "excepthook", old_sys)
        self.addCleanup(setattr, threading, "excepthook", old_thread)
        crash_log.install(self.dir)
        self.assertIsNot(sys.excepthook, old_sys)
        self.assertIsNot(threading.excepthook, old_thread)
        with mock.patch("sys.__excepthook__") as orig:
            sys.excepthook(ValueError, ValueError("sys-boom"), None)
            self.assertTrue(orig.called)
        with mock.patch.object(threading, "__excepthook__") as orig:
            args = SimpleNamespace(
                exc_type=ValueError, exc_value=ValueError("thread-boom"),
                exc_traceback=None, thread=threading.current_thread())
            threading.excepthook(args)
            self.assertTrue(orig.called)
        with open(os.path.join(self.dir, crash_log.LOG_NAME),
                  encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("sys-boom", text)
        self.assertIn("thread-boom", text)

    def test_hook_tk_sets_callback_handler(self):
        root = SimpleNamespace()
        crash_log.hook_tk(root, self.dir)
        self.assertTrue(callable(root.report_callback_exception))
        root.report_callback_exception(ValueError, ValueError("tk-boom"), None)
        with open(os.path.join(self.dir, crash_log.LOG_NAME),
                  encoding="utf-8") as fh:
            self.assertIn("tk-boom", fh.read())


if __name__ == "__main__":
    unittest.main()
