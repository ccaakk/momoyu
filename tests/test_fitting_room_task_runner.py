# -*- coding: utf-8 -*-
"""fitting_room_task_runner 测试：任务流程、取消/重试/续跑、去重、串行安装与更新检查。

不访问真实试衣间服务器：网络 / 安装依赖全部注入内存假实现，线程用短轮询间隔跑真流程。
"""

import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

import fitting_room.fitting_room_client as frc
import fitting_room.fitting_room_generate as frg
import fitting_room.fitting_room_meta as frm
import fitting_room.fitting_room_task_runner as frt
import fitting_room.fitting_room_tasks as tasks

SKIN = "pet-abc-123456"
SKIN_B = "pet-def-654321"
SHA_1 = "1" * 64
SHA_2 = "2" * 64


def _job(job_id="job-1", status="running", done=0, total=2, actions=("dance", "eat"),
         sha="", nbytes=0, updated="", message="", error=""):
    return SimpleNamespace(
        job_id=job_id, skin_id=SKIN, status=status, actions=tuple(actions),
        progress={"done": done, "total": total}, message=message, error=error,
        bundle_sha256=sha, bundle_bytes=nbytes, source_updated_at=updated)


class Harness:
    """可观测、可控的假依赖集合 + 真实 TaskRunner（短间隔轮询）。"""

    def __init__(self, tmp, *, poll_interval=0.01, deadline_s=1.5, save_every_s=0.0):
        self.tmp = tmp
        self.store = tasks.TaskStore(tmp)
        self.store.load()
        self.cfg = {"base_url": "https://fit.test", "token": "tok"}
        self.lock = threading.Lock()
        self.start_calls = []
        self.poll_calls = []
        self.download_calls = []
        self.install_calls = []
        self.get_skin_calls = []
        self.start_results = []       # 每次调用按序消费；空时用 self.start_default
        self.poll_results = []
        self.download_results = []
        self.install_results = []
        self.start_default = _job()
        self.poll_default = _job()
        self.bundle = b"PK\x03\x04fakebundle"
        self.install_default = ("测试皮肤目录", "测试皮肤")
        self.download_hook = None     # callable(skin_id, progress, cancel) -> bytes
        self.install_sleep = 0.0
        self.installed = []
        self.skins = {}
        self.rid_seq = 0
        self.active_installs = 0
        self.max_active_installs = 0
        self.runner = frt.TaskRunner(
            self.store, lambda: self.cfg, deps=self._deps(),
            poll_interval=poll_interval, deadline_s=deadline_s,
            save_every_s=save_every_s)

    def _next(self, seq, default):
        with self.lock:
            item = seq.pop(0) if seq else default
        if callable(item) and not isinstance(item, (bytes, SimpleNamespace)):
            item = item()
        if isinstance(item, BaseException):
            raise item
        return item

    def _new_rid(self):
        with self.lock:
            self.rid_seq += 1
            return f"rid-{self.rid_seq}"

    def _start(self, cfg, skin_id, actions, prompt="", *, request_id=None):
        with self.lock:
            self.start_calls.append({"skin_id": skin_id,
                                     "actions": tuple(actions),
                                     "prompt": prompt, "request_id": request_id})
        return self._next(self.start_results, self.start_default)

    def _poll(self, cfg, skin_id, job_id):
        with self.lock:
            self.poll_calls.append(job_id)
        return self._next(self.poll_results, self.poll_default)

    def _download(self, cfg, skin_id, progress=None, cancel=None):
        with self.lock:
            self.download_calls.append(skin_id)
            hook = self.download_hook
        if hook is not None:
            return hook(skin_id, progress, cancel)
        item = self._next(self.download_results, self.bundle)
        if progress is not None:
            progress(len(item), len(item))
        return item

    def _install(self, bundle, root=None, progress=None, *, expected_sha256=None,
                 expected_bytes=None, source_updated_at=""):
        with self.lock:
            self.install_calls.append({
                "bundle": bundle, "expected_sha256": expected_sha256,
                "expected_bytes": expected_bytes,
                "source_updated_at": source_updated_at})
            self.active_installs += 1
            self.max_active_installs = max(self.max_active_installs,
                                           self.active_installs)
        try:
            if self.install_sleep:
                time.sleep(self.install_sleep)
            item = self._next(self.install_results, self.install_default)
            if progress is not None:
                progress("解包皮肤包…")
            return item
        finally:
            with self.lock:
                self.active_installs -= 1

    def _get_skin(self, cfg, slug):
        with self.lock:
            self.get_skin_calls.append(slug)
            value = self.skins.get(slug)
        if isinstance(value, BaseException):
            raise value
        return value if value is not None else SimpleNamespace(
            updated_at="", bundle_sha256="")

    def _deps(self):
        return {
            "start_action_job": self._start,
            "poll_action_job": self._poll,
            "download_bundle": self._download,
            "install_skin": self._install,
            "get_skin": self._get_skin,
            "list_installed": lambda root=None: list(self.installed),
            "new_request_id": self._new_rid,
            "update_available": frm.update_available,
        }

    def wait(self, task_id, predicate, timeout=4.0):
        end = time.time() + timeout
        last = None
        while time.time() < end:
            last = self.store.get(task_id)
            if last is not None and predicate(last):
                return last
            time.sleep(0.003)
        raise AssertionError(f"等待任务状态超时：{last}")

    def wait_status(self, task_id, *statuses, timeout=4.0):
        return self.wait(task_id, lambda t: t.status in statuses, timeout)

    def submit_actions(self, skin_id=SKIN, actions=("dance",), prompt=""):
        return self.runner.submit_actions(skin_id, "测试皮肤", actions, prompt)

    def close(self):
        self.runner.shutdown()


class RunnerCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name

    def make(self, **kwargs):
        harness = Harness(self.dir, **kwargs)
        self.addCleanup(harness.close)
        return harness


class ActionsTaskTests(RunnerCase):
    def test_actions_success_flow_and_persist(self):
        h = self.make()
        h.start_default = _job(status="running", done=0, total=2)
        h.poll_results = [_job(status="running", done=1, total=2),
                          _job(status="succeeded", done=2, total=2, sha=SHA_1,
                               nbytes=123, updated="2026-02-02T00:00:00")]
        task = h.submit_actions(actions=("dance", "eat"), prompt=" 轻一点 ")
        self.assertEqual(task.status, "queued")
        self.assertEqual(task.actions, ("dance", "eat"))
        self.assertEqual(task.prompt, "轻一点")
        done = h.wait_status(task.id, "succeeded")
        self.assertEqual(h.start_calls[0]["request_id"], "rid-1")
        self.assertEqual(done.phase, "")
        self.assertEqual(done.result_dir, "测试皮肤目录")
        self.assertEqual(done.result_display, "测试皮肤")
        self.assertEqual(done.progress_done, 1)
        self.assertEqual(done.progress_total, 1)
        self.assertFalse(done.seen)
        self.assertIn("测试皮肤", done.message)
        self.assertEqual(h.start_calls[0]["actions"], ("dance", "eat"))
        self.assertGreaterEqual(len(h.poll_calls), 1)
        call = h.install_calls[0]
        self.assertEqual(call["expected_sha256"], SHA_1)
        self.assertEqual(call["expected_bytes"], 123)
        self.assertEqual(call["source_updated_at"], "2026-02-02T00:00:00")
        reloaded = tasks.TaskStore(self.dir).load()
        self.assertEqual(reloaded[0].status, "succeeded")
        self.assertEqual(reloaded[0].job_id, _job().job_id)

    def test_job_failed_then_retry_gets_new_request_id(self):
        h = self.make()
        h.poll_results = [_job(status="failed", error="额度不足")]
        task = h.submit_actions()
        failed = h.wait_status(task.id, "failed")
        self.assertEqual(failed.error_stage, "job_failed")
        self.assertIn("额度不足", failed.error)
        self.assertTrue(failed.job_id)
        first_request = h.start_calls[0]["request_id"]
        # 重试：job_failed 必须换新 requestId 并重新提交
        h.poll_results = [_job(status="succeeded", done=2, total=2)]
        h.start_results = [_job(job_id="job-2", status="running")]
        retried = h.runner.retry(task.id)
        self.assertEqual(retried.status, "queued")
        done = h.wait_status(task.id, "succeeded")
        self.assertEqual(len(h.start_calls), 2)
        self.assertNotEqual(h.start_calls[1]["request_id"], first_request)
        self.assertEqual(done.job_id, "job-2")
        self.assertEqual(done.error, "")

    def test_cancel_keeps_ids_and_retry_polls_same_job(self):
        h = self.make(deadline_s=5.0)
        task = h.submit_actions()
        running = h.wait(task.id, lambda t: t.job_id == "job-1"
                         and len(h.poll_calls) >= 1)
        self.assertTrue(h.runner.cancel(task.id))
        cancelled = h.wait_status(task.id, "cancelled")
        self.assertIn("服务端任务可能仍在继续", cancelled.message)
        self.assertEqual(cancelled.job_id, "job-1")
        self.assertEqual(cancelled.request_id, running.request_id)
        self.assertFalse(h.runner.cancel(task.id))    # 已结束不能再取消
        # 重试：沿用 requestId，直接从 poll_action_job 接回同一 job
        h.poll_default = _job(status="succeeded", done=2, total=2, sha=SHA_1)
        h.runner.retry(task.id)
        done = h.wait_status(task.id, "succeeded")
        self.assertEqual(len(h.start_calls), 1)
        self.assertGreaterEqual(len(h.poll_calls), 2)
        self.assertEqual(done.request_id, running.request_id)

    def test_timeout_records_stage_and_retry_keeps_job(self):
        h = self.make(deadline_s=0.05, poll_interval=0.01)
        h.poll_default = _job(status="running", done=1, total=2)
        task = h.submit_actions()
        failed = h.wait_status(task.id, "failed")
        self.assertEqual(failed.error_stage, "timeout")
        self.assertIn("超时", failed.error)
        self.assertEqual(failed.job_id, "job-1")
        h.poll_default = _job(status="succeeded", done=2, total=2)
        h.runner.retry(task.id)
        done = h.wait_status(task.id, "succeeded")
        self.assertEqual(len(h.start_calls), 1)     # 超时重试不重新提交
        self.assertEqual(done.error_stage, "")

    def test_download_failure_then_retry_same_job(self):
        h = self.make()
        h.start_default = _job(status="running")
        h.poll_results = [_job(status="succeeded", done=2, total=2, sha=SHA_1)]
        h.download_results = [frc.FittingRoomError("连接试衣间服务器失败：断网")]
        task = h.submit_actions()
        failed = h.wait_status(task.id, "failed")
        self.assertEqual(failed.error_stage, "download")
        self.assertIn("断网", failed.error)
        self.assertEqual(len(h.install_calls), 0)
        h.poll_default = _job(status="succeeded", done=2, total=2, sha=SHA_1)
        h.runner.retry(task.id)
        done = h.wait_status(task.id, "succeeded")
        self.assertEqual(len(h.start_calls), 1)       # 下载失败：接回同一 job
        self.assertEqual(done.request_id, h.start_calls[0]["request_id"])

    def test_install_failure_records_stage(self):
        h = self.make()
        h.poll_default = _job(status="succeeded", done=2, total=2, sha=SHA_1)
        h.install_results = [frc.FittingRoomFormatError("皮肤包校验失败")]
        task = h.submit_actions()
        failed = h.wait_status(task.id, "failed")
        self.assertEqual(failed.error_stage, "install")
        self.assertIn("校验失败", failed.error)
        h.runner.retry(task.id)
        h.wait_status(task.id, "succeeded")
        self.assertEqual(len(h.install_calls), 2)

    def test_submit_validation_and_dedupe(self):
        h = self.make(deadline_s=5.0)
        with self.assertRaises(frc.FittingRoomFormatError):
            h.runner.submit_actions("../x", "x", ["dance"])
        with self.assertRaises(frc.FittingRoomError):
            h.runner.submit_actions(SKIN, "甲", ["moonwalk"])
        task = h.submit_actions(actions=("dance",))
        same = h.runner.submit_actions(SKIN, "甲", ["dance"])    # 同参数去重
        self.assertEqual(same.id, task.id)
        with self.assertRaises(frc.FittingRoomError):
            h.runner.submit_actions(SKIN, "甲", ["eat"])         # 同皮肤不同动作
        other = h.submit_actions(skin_id=SKIN_B, actions=("eat",))
        self.assertNotEqual(other.id, task.id)                   # 不同皮肤可并行
        h.runner.cancel(task.id)
        h.runner.cancel(other.id)
        h.wait_status(task.id, "cancelled")
        h.wait_status(other.id, "cancelled")
        after = self.make()
        after.poll_default = _job(status="succeeded", done=2, total=2)
        task2 = after.submit_actions()
        after.wait_status(task2.id, "succeeded")
        again = after.runner.submit_actions(SKIN, "甲", ["dance"])
        self.assertNotEqual(again.id, task2.id)                  # 结束后可再提交


class InstallTaskTests(RunnerCase):
    def test_install_success_fields_and_progress(self):
        h = self.make()
        seen_progress = []
        gate = threading.Event()

        def hook(skin_id, progress, cancel):
            progress(3, 10)
            seen_progress.append(3)
            gate.wait(2.0)
            progress(10, 10)
            seen_progress.append(10)
            return b"PK\x03\x04bundle"

        h.download_hook = hook
        skin = {"id": SKIN, "display_name": "甲皮肤", "bundle_sha256": SHA_2.upper(),
                "bundle_bytes": 456, "updated_at": "2026-03-03T00:00:00"}
        task = h.runner.submit_install(skin)
        self.assertEqual(task.kind, "install")
        self.assertEqual(task.expected_sha256, SHA_2)
        mid = h.wait(task.id, lambda t: t.progress_done == 3, timeout=2.0)
        self.assertEqual(mid.status, "running")
        self.assertEqual(mid.progress_total, 10)
        self.assertEqual(mid.phase, "download")
        gate.set()
        done = h.wait_status(task.id, "succeeded")
        self.assertEqual(done.result_dir, "测试皮肤目录")
        self.assertIn("已下载并安装 测试皮肤", done.message)
        self.assertFalse(done.seen)
        call = h.install_calls[0]
        self.assertEqual(call["expected_sha256"], SHA_2)
        self.assertEqual(call["expected_bytes"], 456)
        self.assertEqual(call["source_updated_at"], "2026-03-03T00:00:00")

    def test_install_cancel_during_download_then_retry(self):
        h = self.make()

        def blocking(skin_id, progress, cancel):
            deadline = time.time() + 3.0
            while time.time() < deadline:
                if cancel():
                    raise frc.FittingRoomError("已取消下载。")
                time.sleep(0.004)
            raise AssertionError("下载未被取消")

        h.download_hook = blocking
        task = h.runner.submit_install({"id": SKIN, "display_name": "甲"})
        h.wait(task.id, lambda t: t.status == "running")
        self.assertTrue(h.runner.cancel(task.id))
        cancelled = h.wait_status(task.id, "cancelled")
        self.assertIn("已取消下载", cancelled.message)
        self.assertEqual(len(h.install_calls), 0)
        h.download_hook = None
        h.runner.retry(task.id)
        done = h.wait_status(task.id, "succeeded")
        self.assertEqual(done.status, "succeeded")
        self.assertEqual(len(h.install_calls), 1)

    def test_install_tasks_run_serially(self):
        h = self.make()
        h.install_sleep = 0.06
        one = h.runner.submit_install({"id": SKIN, "display_name": "甲"})
        two = h.runner.submit_install({"id": SKIN_B, "display_name": "乙"})
        h.wait_status(one.id, "succeeded")
        h.wait_status(two.id, "succeeded")
        self.assertEqual(h.max_active_installs, 1)
        self.assertEqual(len(h.install_calls), 2)

    def test_install_dedupe_and_validation(self):
        h = self.make()
        h.install_sleep = 0.05
        first = h.runner.submit_install({"id": SKIN, "display_name": "甲"})
        again = h.runner.submit_install(SimpleNamespace(
            id=SKIN, display_name="甲", bundle_sha256="bad", bundle_bytes="x",
            updated_at=None))
        self.assertEqual(first.id, again.id)
        h.wait_status(first.id, "succeeded")
        with self.assertRaises(frc.FittingRoomFormatError):
            h.runner.submit_install({"id": ""})


class UpdateCheckTests(RunnerCase):
    def _installed(self, slug, name, sha, updated):
        return {"id": f"dir-{slug}", "display_name": name, "slug": slug,
                "installed_at": "2026-01-01T00:00:00",
                "source_updated_at": updated, "bundle_sha256": sha}

    def test_reports_updates_with_partial_failure(self):
        h = self.make()
        h.installed = [self._installed("pet-a", "甲", SHA_1, "t1"),
                       self._installed("pet-b", "乙", SHA_1, "t1"),
                       self._installed("pet-c", "丙", SHA_1, "t1")]
        h.skins = {
            "pet-a": SimpleNamespace(updated_at="t2", bundle_sha256=SHA_2),
            "pet-b": SimpleNamespace(updated_at="t1", bundle_sha256=SHA_1),
            "pet-c": frc.FittingRoomNetworkError("超时"),
        }
        task = h.runner.submit_update_check()
        done = h.wait_status(task.id, "succeeded")
        self.assertEqual(done.updates, ("甲",))
        self.assertIn("发现 1 个皮肤有更新：甲", done.message)
        self.assertIn("1 个检查失败", done.message)
        self.assertFalse(done.seen)
        self.assertEqual(h.get_skin_calls, ["pet-a", "pet-b", "pet-c"])
        self.assertTrue(h.store.last_update_check)
        reloaded = tasks.TaskStore(self.dir).load()
        self.assertEqual(reloaded[0].updates, ("甲",))

    def test_all_current_and_no_installed(self):
        h = self.make()
        h.installed = [self._installed("pet-b", "乙", SHA_1, "t1")]
        h.skins = {"pet-b": SimpleNamespace(updated_at="t1",
                                            bundle_sha256=SHA_1)}
        task = h.runner.submit_update_check()
        done = h.wait_status(task.id, "succeeded")
        self.assertEqual(done.updates, ())
        self.assertEqual(done.message, "全部试衣间皮肤都是最新的。")
        self.assertTrue(done.seen)
        h.installed = []
        task2 = h.runner.submit_update_check()
        done2 = h.wait_status(task2.id, "succeeded")
        self.assertEqual(done2.message, "本地没有已安装的试衣间皮肤。")
        self.assertTrue(done2.seen)

    def test_all_failed_marks_failed_check(self):
        h = self.make()
        h.installed = [self._installed("pet-a", "甲", SHA_1, "t1")]
        h.skins = {"pet-a": frc.FittingRoomNetworkError("连不上")}
        task = h.runner.submit_update_check()
        failed = h.wait_status(task.id, "failed")
        self.assertEqual(failed.error_stage, "check")
        self.assertIn("检查更新失败", failed.error)
        self.assertIn("连不上", failed.error)
        self.assertFalse(h.store.last_update_check)

    def test_update_check_dedupe_and_cancel(self):
        h = self.make()
        h.installed = [self._installed("pet-a", "甲", SHA_1, "t1"),
                       self._installed("pet-b", "乙", SHA_1, "t1")]
        gate = threading.Event()
        h.skins = {"pet-a": SimpleNamespace(updated_at="t2",
                                            bundle_sha256=SHA_2),
                   "pet-b": SimpleNamespace(updated_at="t1",
                                            bundle_sha256=SHA_1)}

        def slow_get(cfg, slug):
            gate.wait(2.0)
            return h.skins[slug]

        h._get_skin = slow_get
        h.runner = frt.TaskRunner(h.store, lambda: h.cfg,
                                  deps={**h._deps(), "get_skin": slow_get},
                                  poll_interval=0.01, deadline_s=1.5,
                                  save_every_s=0.0)
        task = h.runner.submit_update_check()
        again = h.runner.submit_update_check()
        self.assertEqual(task.id, again.id)
        h.wait(task.id, lambda t: t.status == "running", timeout=2.0)
        self.assertTrue(h.runner.cancel(task.id))
        gate.set()
        cancelled = h.wait_status(task.id, "cancelled")
        self.assertEqual(cancelled.error_stage, "")


class LifecycleTests(RunnerCase):
    def _put(self, store, **kwargs):
        now = datetime.now().isoformat(timespec="seconds")
        base = dict(id="t-old", kind="actions", skin_id=SKIN,
                    display_name="甲", actions=("dance",), request_id="rid-old",
                    status="running", phase="poll", created_at=now, updated_at=now)
        base.update(kwargs)
        record = tasks.TaskRecord(**base)
        store.add(record)
        store.save()
        return record

    def test_resume_recent_polls_existing_job(self):
        h = self.make()
        self._put(h.store, job_id="job-old")
        h.poll_default = _job(job_id="job-old", status="succeeded",
                              done=2, total=2)
        self.assertEqual(h.runner.resume_interrupted(), 1)
        done = h.wait_status("t-old", "succeeded")
        self.assertEqual(len(h.start_calls), 0)
        self.assertTrue(h.poll_calls)
        self.assertEqual(set(h.poll_calls), {"job-old"})
        self.assertEqual(done.phase, "")

    def test_resume_without_job_reuses_request_id(self):
        h = self.make()
        self._put(h.store, status="running", phase="submit", job_id="")
        h.start_default = _job(job_id="job-new", status="succeeded",
                               done=2, total=2)
        self.assertEqual(h.runner.resume_interrupted(), 1)
        h.wait_status("t-old", "succeeded")
        self.assertEqual(h.start_calls[0]["request_id"], "rid-old")

    def test_resume_stale_or_disabled_marks_interrupted(self):
        h = self.make()
        old = (datetime.now() - timedelta(hours=30)).isoformat(
            timespec="seconds")
        self._put(h.store, updated_at=old)
        self.assertEqual(h.runner.resume_interrupted(), 0)
        task = h.store.get("t-old")
        self.assertEqual(task.status, "interrupted")
        self.assertIn("重试", task.error)
        self.assertTrue(task.seen)
        retried = h.runner.retry("t-old")
        self.assertEqual(retried.status, "queued")
        h.poll_default = _job(job_id="job-old", status="succeeded",
                              done=2, total=2)
        h.wait_status("t-old", "succeeded")

    def test_resume_skips_finished_tasks(self):
        h = self.make()
        self._put(h.store, status="succeeded", phase="")
        self.assertEqual(h.runner.resume_interrupted(), 0)
        self.assertEqual(h.store.get("t-old").status, "succeeded")

    def test_shutdown_keeps_active_for_next_start(self):
        h = self.make(deadline_s=5.0)
        task = h.submit_actions()
        h.wait(task.id, lambda t: t.phase == "poll" and bool(h.poll_calls))
        h.runner.shutdown()
        after = h.store.get(task.id)
        self.assertIn(after.status, ("queued", "running"))    # 不标取消
        self.assertTrue(after.job_id)
        reloaded = tasks.TaskStore(self.dir).load()
        self.assertEqual(reloaded[0].status, after.status)
        # 下次启动：新 runner 自动续等并完成
        h2 = self.make()
        h2.poll_default = _job(job_id=after.job_id, status="succeeded",
                               done=2, total=2)
        self.assertEqual(h2.runner.resume_interrupted(), 1)
        done = h2.wait_status(task.id, "succeeded")
        self.assertEqual(len(h2.start_calls), 0)
        self.assertEqual(done.result_display, "测试皮肤")

    def test_shutdown_while_install_queued_keeps_active(self):
        h = self.make()
        started = threading.Event()
        release = threading.Event()

        def hold(skin_id, progress, cancel):
            started.set()
            release.wait(2.0)
            raise frc.FittingRoomError("已取消下载。")

        h.download_hook = hold
        first = h.runner.submit_install({"id": SKIN})
        h.wait(first.id, lambda t: t.status == "running")
        second = h.runner.submit_install({"id": SKIN_B})
        h.wait(second.id, lambda t: t.status == "queued")
        h.runner.shutdown()
        release.set()
        self.assertEqual(h.store.get(second.id).status, "queued")  # 等待续跑
        self.assertIn(h.store.get(first.id).status, ("queued", "running"))
        self.assertIsNone(h.store.get(second.id).error or None)

    def test_shutdown_during_update_check_keeps_active(self):
        h = self.make()
        gate = threading.Event()
        release = threading.Event()

        def slow_get(cfg, slug):
            gate.set()
            release.wait(2.0)
            return SimpleNamespace(updated_at="t1", bundle_sha256=SHA_1)

        h.installed = [{"id": "dir-a", "display_name": "甲", "slug": "pet-a",
                        "installed_at": "t1", "source_updated_at": "t1",
                        "bundle_sha256": SHA_1}]
        h.runner = frt.TaskRunner(h.store, lambda: h.cfg,
                                  deps={**h._deps(), "get_skin": slow_get},
                                  poll_interval=0.01, deadline_s=1.5,
                                  save_every_s=0.0)
        task = h.runner.submit_update_check()
        self.assertTrue(gate.wait(2.0))
        h.runner.shutdown()
        release.set()
        self.assertEqual(h.store.get(task.id).status, "running")
        self.assertEqual(h.store.get(task.id).error, "")

    def test_mark_seen_and_dismiss_finished(self):
        h = self.make()
        h.poll_default = _job(status="succeeded", done=2, total=2)
        done = h.wait_status(h.submit_actions().id, "succeeded")
        self.assertTrue(tasks.needs_notify(done))
        self.assertFalse(h.runner.cancel(done.id))
        self.assertIsNone(h.runner.retry(done.id))      # 成功任务不可重试
        h.runner.mark_seen()
        self.assertTrue(h.store.get(done.id).seen)
        self.assertTrue(h.runner.dismiss(done.id))
        self.assertIsNone(h.store.get(done.id))
        self.assertEqual(tasks.TaskStore(self.dir).load(), [])

    def test_dismiss_rules_and_clear_finished(self):
        h = self.make(deadline_s=5.0)
        active = h.submit_actions()
        self.assertFalse(h.runner.dismiss(active.id))
        self.assertTrue(h.runner.cancel(active.id))
        h.wait_status(active.id, "cancelled")
        self.assertTrue(h.runner.dismiss(active.id))    # 已取消可移除
        h.poll_default = _job(status="succeeded", done=2, total=2)
        done = h.submit_actions()
        h.wait_status(done.id, "succeeded")
        h.runner.mark_seen(done.id)
        self.assertTrue(h.store.get(done.id).seen)
        self.assertFalse(h.runner.dismiss("missing"))
        last = h.submit_actions()
        h.wait_status(last.id, "succeeded")
        self.assertEqual(h.runner.clear_finished(), 2)
        self.assertIsNone(h.store.get(done.id))
        self.assertIsNone(h.store.get(last.id))

    def test_cancel_unknown_task(self):
        h = self.make(deadline_s=5.0)
        self.assertFalse(h.runner.cancel("nope"))
        task = h.submit_actions()
        self.assertTrue(h.runner.cancel(task.id))
        cancelled = h.wait_status(task.id, "cancelled")
        self.assertEqual(cancelled.job_id, "job-1")
        self.assertFalse(h.runner.cancel(task.id))

    def test_missing_token_fails_at_submit_stage(self):
        h = self.make()

        def bad_effective(_raw):
            raise frc.FittingRoomError("请先在设置里填写试衣间个人令牌")

        h.runner._d["effective_config"] = bad_effective
        task = h.submit_actions()
        failed = h.wait_status(task.id, "failed")
        self.assertIn("令牌", failed.error)
        self.assertEqual(failed.error_stage, "submit")


if __name__ == "__main__":
    unittest.main()