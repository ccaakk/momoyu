# -*- coding: utf-8 -*-
"""fitting_room_tasks 测试：任务记录容错归一化、JSON 存储、进度汇总与纯函数边界。

不涉及网络 / Tk / 线程；全部使用临时目录与合成记录。
"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta

import fitting_room.fitting_room_tasks as f
from fitting_room.fitting_room_tasks import TaskRecord, TaskStore

SHA_A = "a" * 64
SHA_B = "b" * 64


def _task(task_id, kind="actions", status="queued", *, phase="", updated="",
          created="", skin_id="", actions=("dance",), error_stage=""):
    return TaskRecord(id=task_id, kind=kind, skin_id=skin_id or f"pet-{task_id}",
                      status=status,
                      phase=phase, actions=tuple(actions),
                      updated_at=updated, created_at=created or updated,
                      error_stage=error_stage, progress_done=0, progress_total=0)


class TaskRecordTests(unittest.TestCase):
    def test_to_dict_roundtrip(self):
        task = TaskRecord(id="t1", kind="actions", skin_id="pet-a", display_name="甲",
                          actions=("dance", "eat"), prompt="轻一点",
                          request_id="rid", job_id="job", phase="poll",
                          status="running", progress_done=1, progress_total=2,
                          message="进行中", switch=True, expected_sha256=SHA_A,
                          expected_bytes=10, source_updated_at="2026-01-01T00:00:00",
                          created_at="2026-01-01T00:00:00",
                          updated_at="2026-01-01T00:00:01", seen=False,
                          result_dir="pet-a", result_display="甲", updates=("乙",))
        data = json.loads(json.dumps(task.to_dict(), ensure_ascii=False))
        again = f.clean_task(data)
        self.assertEqual(again, task)
        self.assertIsInstance(again.actions, tuple)
        self.assertIsInstance(again.updates, tuple)
        self.assertIsInstance(data["actions"], list)
        self.assertIsInstance(data["updates"], list)

    def test_label_and_status_text(self):
        actions = TaskRecord(id="t1", kind="actions", skin_id="pet-a",
                             display_name="甲", status="running", phase="poll",
                             progress_done=1, progress_total=4)
        self.assertEqual(actions.label(), "生成动作 · 甲")
        self.assertEqual(actions.status_text(), "进行中 · 等待生成 · 25%")
        no_name = TaskRecord(id="t2", kind="actions", skin_id="pet-b",
                             status="queued", phase="")
        self.assertEqual(no_name.label(), "生成动作 · pet-b")
        self.assertEqual(no_name.status_text(), "排队中")
        update = TaskRecord(id="t3", kind="update_check", status="running",
                            phase="check", progress_done=1, progress_total=0)
        self.assertEqual(update.label(), "检查更新")
        self.assertEqual(update.status_text(), "进行中 · 检查更新")
        idle = TaskRecord(id="t4", kind="install", skin_id="pet-c",
                          display_name="丙", status="succeeded", phase="install",
                          progress_done=5, progress_total=5)
        self.assertEqual(idle.status_text(), "已完成")   # 已结束不再显示阶段/进度

    def test_progress_percent_bounds(self):
        task = TaskRecord(id="t", progress_done=5, progress_total=4)
        self.assertEqual(f.progress_percent(task), 100)
        self.assertEqual(f.progress_percent(TaskRecord(id="t", progress_done=3,
                                                      progress_total=0)), None)
        self.assertEqual(f.progress_percent(TaskRecord(id="t", progress_done=-2,
                                                      progress_total=4)), 0)
        self.assertEqual(f.progress_percent(TaskRecord(id="t", progress_done=1,
                                                      progress_total=3)), 33)

    def test_clean_task_defaults_and_fallbacks(self):
        self.assertIsNone(f.clean_task(None))
        self.assertIsNone(f.clean_task("x"))
        self.assertIsNone(f.clean_task({"id": ""}))
        self.assertIsNone(f.clean_task({"id": "   "}))
        got = f.clean_task({"id": " t1 ", "kind": "bogus", "status": "weird",
                            "phase": "bogus", "actions": ["dance", 1, "", "eat"],
                            "updates": ["甲", "", 3], "expected_sha256": SHA_B.upper(),
                            "expected_bytes": -5, "progress_done": True,
                            "progress_total": "12", "switch": "off",
                            "seen": "yes", "skin_id": 123})
        self.assertEqual(got.id, "t1")
        self.assertEqual(got.kind, "actions")
        self.assertEqual(got.status, "interrupted")
        self.assertEqual(got.phase, "")
        self.assertEqual(got.actions, ("dance", "eat"))
        self.assertEqual(got.updates, ("甲",))
        self.assertEqual(got.expected_sha256, SHA_B)
        self.assertEqual(got.expected_bytes, 0)
        self.assertEqual(got.progress_done, 0)
        self.assertEqual(got.progress_total, 12)
        self.assertFalse(got.switch)
        self.assertTrue(got.seen)
        self.assertEqual(got.skin_id, "")
        bad_sha = f.clean_task({"id": "t2", "expected_sha256": "zz"})
        self.assertEqual(bad_sha.expected_sha256, "")
        truncated = f.clean_task({"id": "t3", "actions": ["a"] * 50})
        self.assertEqual(len(truncated.actions), 10)


class PureFunctionTests(unittest.TestCase):
    def test_task_fraction_and_aggregate(self):
        self.assertIsNone(f.task_fraction(TaskRecord(id="a", progress_total=0)))
        self.assertEqual(f.task_fraction(
            TaskRecord(id="a", progress_done=9, progress_total=5)), (5, 5))
        self.assertEqual(f.aggregate_progress([]), ("none", 0, 0))
        self.assertEqual(f.aggregate_progress([
            TaskRecord(id="a", status="succeeded", progress_done=1,
                       progress_total=1)]), ("none", 0, 0))
        ready = [TaskRecord(id="a", status="running", progress_done=3,
                            progress_total=10),
                 TaskRecord(id="b", status="running", progress_done=5,
                            progress_total=10),
                 TaskRecord(id="c", status="queued", progress_done=1,
                            progress_total=2)]
        self.assertEqual(f.aggregate_progress(ready), ("normal", 8, 20))
        mixed = ready + [TaskRecord(id="d", status="running", progress_total=0)]
        self.assertEqual(f.aggregate_progress(mixed), ("indeterminate", 0, 0))

    def test_needs_notify_and_suffix(self):
        done_unseen = TaskRecord(id="a", status="succeeded", seen=False)
        done_seen = TaskRecord(id="b", status="succeeded", seen=True)
        failed_unseen = TaskRecord(id="c", status="failed", seen=False)
        running = TaskRecord(id="d", status="running", seen=False)
        self.assertTrue(f.needs_notify(done_unseen))
        self.assertFalse(f.needs_notify(done_seen))
        self.assertFalse(f.needs_notify(TaskRecord(id="e", status="cancelled")))
        self.assertTrue(f.needs_notify(failed_unseen))
        self.assertTrue(f.has_unseen([done_seen, failed_unseen]))
        self.assertFalse(f.has_unseen([done_seen, running]))
        self.assertEqual(f.taskbar_suffix([]), "")
        self.assertEqual(f.taskbar_suffix([running, running, failed_unseen]),
                         " - 试衣间任务进行中 2")
        self.assertEqual(f.taskbar_suffix([running]), " - 试衣间任务进行中 1")
        self.assertEqual(f.taskbar_suffix([done_seen, done_unseen]),
                         " - 试衣间任务完成")
        self.assertEqual(f.taskbar_suffix([done_seen, running]), " - 试衣间任务进行中 1")

    def test_month_action_count(self):
        tasks = [TaskRecord(id="a", kind="actions",
                            created_at="2026-03-01T10:00:00"),
                 TaskRecord(id="b", kind="actions",
                            created_at="2026-03-31T23:59:59"),
                 TaskRecord(id="c", kind="actions",
                            created_at="2026-04-01T00:00:00"),
                 TaskRecord(id="d", kind="install",
                            created_at="2026-03-15T00:00:00"),
                 TaskRecord(id="e", kind="actions", created_at="bad")]
        ref = datetime(2026, 3, 20, 12, 0, 0)
        self.assertEqual(f.month_action_count(tasks, ref), 2)
        self.assertEqual(f.month_action_count(tasks, datetime(2026, 4, 1)), 1)
        self.assertEqual(f.month_action_count([], ref), 0)

    def test_retry_request_id(self):
        new = "new-id"
        base = TaskRecord(id="a", kind="actions", request_id="rid-old")
        self.assertEqual(f.retry_request_id(base, new), "rid-old")
        base.error_stage = "download"
        self.assertEqual(f.retry_request_id(base, new), "rid-old")
        base.error_stage = "job_failed"
        self.assertEqual(f.retry_request_id(base, new), "new-id")
        base.error_stage = ""
        base.request_id = ""
        self.assertEqual(f.retry_request_id(base, new), "new-id")
        self.assertEqual(f.retry_request_id(
            TaskRecord(id="b", kind="install", request_id="rid"), new), "")
        self.assertEqual(f.retry_request_id(
            TaskRecord(id="c", kind="update_check", request_id="rid"), new), "")

    def test_active_task_for(self):
        active = TaskRecord(id="a", kind="actions", skin_id="pet-a",
                            status="running")
        done = TaskRecord(id="b", kind="actions", skin_id="pet-b",
                          status="succeeded")
        check = TaskRecord(id="c", kind="update_check", status="queued")
        items = [active, done, check]
        self.assertIs(f.active_task_for(items, "actions", "pet-a"), active)
        self.assertIsNone(f.active_task_for(items, "actions", "pet-b"))
        self.assertIsNone(f.active_task_for(items, "install", "pet-a"))
        self.assertIs(f.active_task_for(items, "update_check"), check)
        self.assertIs(f.active_task_for(items, "update_check", "pet-z"), check)

    def test_history_trim(self):
        active = _task("act", status="running", updated="2000-01-01T00:00:00")
        done = [_task(f"d{i}", status="succeeded",
                      updated=f"2026-01-{i + 1:02d}T00:00:00") for i in range(5)]
        items = [done[0], active, done[1], done[2], done[3], done[4]]
        trimmed = f.history_trim(items, keep=2)
        self.assertEqual([t.id for t in trimmed], ["act", "d3", "d4"])
        self.assertEqual(f.history_trim(items, keep=10), items)
        self.assertEqual([t.id for t in f.history_trim(items, keep=0)], ["act"])
        self.assertEqual([t.id for t in f.history_trim(items, keep=-1)], ["act"])
        self.assertEqual(f.history_trim(items, keep=f.KEEP_FINISHED), items)

    def test_resume_eligible(self):
        ref = datetime(2026, 3, 10, 12, 0, 0)
        recent = _task("a", status="running",
                       updated=(ref - timedelta(hours=1)).isoformat())
        self.assertTrue(f.resume_eligible(recent, ref, 24.0))
        stale = _task("b", status="running",
                      updated=(ref - timedelta(hours=25)).isoformat())
        self.assertFalse(f.resume_eligible(stale, ref, 24.0))
        missing = _task("c", status="running", updated="")
        self.assertTrue(f.resume_eligible(missing, ref, 24.0))
        future = _task("d", status="running",
                       updated=(ref + timedelta(hours=2)).isoformat())
        self.assertTrue(f.resume_eligible(future, ref, 24.0))
        created_only = _task("e", status="running", created=ref.isoformat())
        self.assertTrue(f.resume_eligible(created_only, ref, 24.0))

    def test_valid_skin_id_and_ids(self):
        self.assertTrue(f.valid_skin_id("pet-abc-123"))
        for bad in ("", "abc", "pet-", "pet-ABC", "pet-a_b", None, 123,
                    "pet-" + "a" * 50):
            self.assertFalse(f.valid_skin_id(bad), msg=repr(bad))
        rid = f.new_task_id()
        self.assertRegex(rid, r"^[0-9a-f]{16}$")
        self.assertNotEqual(rid, f.new_task_id())

    def test_parse_iso(self):
        self.assertEqual(f.parse_iso("2026-01-02T03:04:05"),
                         datetime(2026, 1, 2, 3, 4, 5))
        for bad in ("", None, 12, "not-a-date", "  "):
            self.assertIsNone(f.parse_iso(bad))


class TaskStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def test_load_missing_and_corrupt(self):
        store = TaskStore(self.dir)
        self.assertEqual(store.load(), [])
        self.assertEqual(store.last_update_check, "")
        with open(store.path, "wb") as fh:
            fh.write(b"{not json")
        self.assertEqual(store.load(), [])
        with open(store.path, "w", encoding="utf-8") as fh:
            json.dump([1, 2, 3], fh)
        self.assertEqual(store.load(), [])
        with open(store.path, "w", encoding="utf-8") as fh:
            json.dump({"tasks": "bad", "last_update_check": 5}, fh)
        self.assertEqual(store.load(), [])
        self.assertEqual(store.last_update_check, "")

    def test_load_oversize_falls_back(self):
        store = TaskStore(self.dir)
        with open(store.path, "w", encoding="utf-8") as fh:
            fh.write("x" * (f.MAX_STORE_BYTES + 1))
        self.assertEqual(store.load(), [])

    def test_save_and_reload(self):
        store = TaskStore(self.dir)
        task = TaskRecord(id="t1", kind="actions", skin_id="pet-a",
                          display_name="甲", actions=("dance",), status="running",
                          phase="poll", progress_done=1, progress_total=2,
                          created_at="2026-01-01T00:00:00",
                          updated_at="2026-01-01T00:00:05")
        store.add(task)
        store.last_update_check = "2026-01-01T00:00:00"
        self.assertTrue(store.save())
        self.assertTrue(store.save())       # 再次保存可覆盖
        self.assertFalse(os.path.exists(store.path + ".tmp"))
        again = TaskStore(self.dir)
        loaded = again.load()
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].id, "t1")
        self.assertEqual(loaded[0].actions, ("dance",))
        self.assertEqual(again.last_update_check, "2026-01-01T00:00:00")
        with open(store.path, encoding="utf-8") as fh:
            raw = json.load(fh)
        self.assertEqual(raw["version"], f.STORE_VERSION)

    def test_save_returns_false_on_io_error(self):
        blocker = os.path.join(self.dir, "blocker")
        with open(blocker, "w", encoding="utf-8") as fh:
            fh.write("x")
        store = TaskStore(os.path.join(blocker, "sub"))
        store.add(TaskRecord(id="t1"))
        self.assertFalse(store.save())
        self.assertEqual([t.id for t in store.snapshot()], ["t1"])

    def test_load_trims_history_and_skips_junk(self):
        tasks = [{"id": f"d{i:02d}", "kind": "actions", "status": "succeeded",
                  "updated_at": f"2026-01-{i + 1:02d}T00:00:00"}
                 for i in range(40)]
        tasks.insert(5, {"id": "act", "kind": "actions", "status": "running",
                         "updated_at": "2000-01-01T00:00:00"})
        tasks.append({"no_id": True})
        tasks.append("junk")
        with open(os.path.join(self.dir, f.STORE_NAME), "w",
                  encoding="utf-8") as fh:
            json.dump({"tasks": tasks}, fh)
        store = TaskStore(self.dir)
        loaded = store.load()
        self.assertEqual(len(loaded), 1 + f.KEEP_FINISHED)
        self.assertIn("act", [t.id for t in loaded])
        ids = [t.id for t in loaded]
        self.assertNotIn("d00", ids)       # 最旧的已结束被裁掉
        self.assertIn("d39", ids)

    def test_add_get_remove_clear_finished(self):
        store = TaskStore(self.dir)
        a = store.add(TaskRecord(id="a", status="running"))
        b = store.add(TaskRecord(id="b", status="succeeded"))
        c = store.add(TaskRecord(id="c", status="failed"))
        self.assertEqual(store.snapshot(), [a, b, c])
        self.assertIsNot(store.snapshot(), store.tasks)
        self.assertIs(store.get("b"), b)
        self.assertIsNone(store.get("zz"))
        self.assertIsNone(store.get(""))
        self.assertIsNone(store.get(None))
        self.assertTrue(store.remove("b"))
        self.assertFalse(store.remove("b"))
        self.assertEqual(store.clear_finished(), 1)
        self.assertEqual([t.id for t in store.snapshot()], ["a"])


if __name__ == "__main__":
    unittest.main()