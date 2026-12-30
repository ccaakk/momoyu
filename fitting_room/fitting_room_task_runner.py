# -*- coding: utf-8 -*-
"""fitting_room_task_runner.py —— 试衣间后台任务执行器（无 Tk，标准库线程）。

职责：
    提交 / 取消 / 重试 / 移除任务，并在线程里执行：
        actions：提交动作生成任务 -> 轮询进度 -> 下载皮肤包（带进度）-> 原子安装
        install：下载皮肤包（带进度）-> 原子安装（多个安装任务用一把锁串行）
        update_check：对本地已安装的试衣间皮肤逐个查询服务端，比较安装元数据判断有无更新
    重启时 resume_interrupted：窗口时间内在跑的任务重新排队（沿用 requestId 接回），
        超时或无法接回的标记为 interrupted 留「重试」
设计目标：
- 所有任务状态都写进 TaskStore 的 TaskRecord（UI 只读快照），不依赖 tkinter / work_timer。
- 网络与安装依赖全部可注入（deps）方便离线测试；每个阶段失败记录 error_stage：
  submit / poll / job_failed / timeout / download / install / check。
- 取消只停止本地等待（服务端任务可能仍在继续）；安装进入解包后不再中断。
- 写盘节流：状态/阶段切换必写，进度变化最多每 save_every_s 秒写一次。
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

import fitting_room.fitting_room_client as fitting_room_client
import fitting_room.fitting_room_generate as fitting_room_generate
import fitting_room.fitting_room_meta as fitting_room_meta
import fitting_room.fitting_room_tasks as tasks

INSTALL_LOCK_POLL_S = 0.1      # 等待串行安装锁时的轮询间隔（秒）
SHUTDOWN_JOIN_S = 0.3          # shutdown 时每个线程最多等待的秒数
_MAX_TEXT = 500                # 错误/提示文本截断长度
_SHA_CHARS = frozenset("0123456789abcdef")


class _Cancelled(Exception):
    """内部：任务被取消或程序正在退出。"""


class _JobFailed(Exception):
    """内部：服务端动作任务返回 failed。"""


class _Timeout(Exception):
    """内部：等待服务端动作任务超时。"""


def _default_deps() -> dict:
    """默认依赖：真实试衣间客户端 / 动作生成 / 安装元数据函数。"""
    return {
        "validate_actions": fitting_room_generate.validate_actions,
        "clean_prompt": fitting_room_generate.clean_prompt,
        "new_request_id": fitting_room_generate.new_request_id,
        "start_action_job": fitting_room_generate.start_action_job,
        "poll_action_job": fitting_room_generate.poll_action_job,
        "next_poll_action": fitting_room_generate.next_poll_action,
        "download_bundle": fitting_room_client.download_bundle,
        "install_skin": fitting_room_client.install_skin,
        "list_installed": fitting_room_client.list_installed,
        "get_skin": fitting_room_client.get_skin,
        "update_available": fitting_room_meta.update_available,
        "effective_config": fitting_room_client.effective_config,
        "now_iso": tasks.now_iso,
        "new_task_id": tasks.new_task_id,
    }


def _error_text(exc: BaseException, fallback: str) -> str:
    """异常转中文提示：空消息用 fallback，截断到 _MAX_TEXT。"""
    text = str(exc).strip() if exc is not None else ""
    return (text or fallback)[:_MAX_TEXT]


def _field(obj, name, default=""):
    """从对象属性或 dict 取值（skin 兼容 SkinSummary 与 dict）。"""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _non_negative(value) -> int:
    """非负整数解析：布尔 / 非数值 / 负数返回 0。"""
    if isinstance(value, bool):
        return 0
    try:
        num = int(value)
    except (TypeError, ValueError):
        return 0
    return num if num >= 0 else 0


def _clean_sha(value) -> str:
    """小写 64 位十六进制 sha256；不合法返回空串。"""
    text = value.strip().lower() if isinstance(value, str) else ""
    if len(text) != 64 or any(ch not in _SHA_CHARS for ch in text):
        return ""
    return text


def _progress_int(progress, key: str) -> int:
    """从服务端 progress dict 取非负整数；非法返回 0。"""
    if not isinstance(progress, dict):
        return 0
    return _non_negative(progress.get(key))


class TaskRunner:
    """试衣间后台任务执行器：线程安全，UI 线程只调用公开方法并读 store 快照。"""

    def __init__(self, store, cfg_getter, *, deps: dict | None = None,
                 poll_interval: float = 2.0, deadline_s: float = 900.0,
                 resume_window_h: float = tasks.RESUME_WINDOW_H,
                 save_every_s: float = 5.0, clock=None):
        self.store = store
        self._cfg_getter = cfg_getter if callable(cfg_getter) else (lambda: {})
        self._d = _default_deps()
        if deps:
            self._d.update({k: v for k, v in deps.items() if v is not None})
        self._poll_interval = max(0.01, float(poll_interval))
        self._deadline_s = max(self._poll_interval, float(deadline_s))
        self._resume_window_h = max(0.0, float(resume_window_h))
        self._save_every_s = max(0.0, float(save_every_s))
        self._clock = clock or time.monotonic
        self._lock = threading.RLock()
        self._cancel: dict = {}
        self._threads: dict = {}
        self._last_save: dict = {}
        self._install_lock = threading.Lock()
        self._stopping = False

    # ---- 提交 / 取消 / 重试 / 移除 ----
    def submit_actions(self, skin_id, display_name, actions, prompt="",
                       *, switch: bool = True) -> tasks.TaskRecord:
        """提交动作生成任务；参数非法或同皮肤已有不同动作的活动任务时抛 FittingRoomError。"""
        if not tasks.valid_skin_id(skin_id):
            raise fitting_room_client.FittingRoomFormatError("皮肤 id 非法。")
        clean_actions = tuple(self._d["validate_actions"](actions))
        clean_prompt = self._d["clean_prompt"](prompt)
        with self._lock:
            existing = tasks.active_task_for(self.store.snapshot(), "actions", skin_id)
            if existing is not None:
                if (existing.actions == clean_actions
                        and existing.prompt == clean_prompt):
                    return existing
                raise fitting_room_client.FittingRoomError(
                    "这个皮肤已有生成任务在进行，请等它完成或在任务窗口取消。")
            now = self._d["now_iso"]()
            record = tasks.TaskRecord(
                id=self._d["new_task_id"](), kind="actions", skin_id=skin_id,
                display_name=str(display_name or skin_id)[:80],
                actions=clean_actions, prompt=clean_prompt,
                request_id=self._d["new_request_id"](), phase="submit",
                status="queued", switch=bool(switch),
                created_at=now, updated_at=now)
            self.store.add(record)
            self._start_locked(record)
            self.store.save()
            return record

    def submit_install(self, skin, *, switch: bool = True) -> tasks.TaskRecord:
        """提交下载安装任务（skin 为 SkinSummary 或同字段 dict）；同皮肤活动任务去重。"""
        skin_id = _field(skin, "id")
        if not tasks.valid_skin_id(skin_id):
            raise fitting_room_client.FittingRoomFormatError("皮肤 id 非法。")
        display = str(_field(skin, "display_name") or skin_id)[:80]
        expected_sha = _clean_sha(_field(skin, "bundle_sha256"))
        expected_bytes = _non_negative(_field(skin, "bundle_bytes"))
        source_updated = str(_field(skin, "updated_at") or "")[:40]
        with self._lock:
            existing = tasks.active_task_for(self.store.snapshot(), "install", skin_id)
            if existing is not None:
                return existing
            now = self._d["now_iso"]()
            record = tasks.TaskRecord(
                id=self._d["new_task_id"](), kind="install", skin_id=skin_id,
                display_name=display, phase="download", status="queued",
                switch=bool(switch), expected_sha256=expected_sha,
                expected_bytes=expected_bytes, source_updated_at=source_updated,
                created_at=now, updated_at=now)
            self.store.add(record)
            self._start_locked(record)
            self.store.save()
            return record

    def submit_update_check(self) -> tasks.TaskRecord:
        """提交检查更新任务；已有活动检查任务时返回它。"""
        with self._lock:
            existing = tasks.active_task_for(self.store.snapshot(), "update_check")
            if existing is not None:
                return existing
            now = self._d["now_iso"]()
            record = tasks.TaskRecord(
                id=self._d["new_task_id"](), kind="update_check", phase="check",
                status="queued", switch=False, created_at=now, updated_at=now)
            self.store.add(record)
            self._start_locked(record)
            self.store.save()
            return record

    def cancel(self, task_id) -> bool:
        """取消排队中 / 运行中的任务；任务不存在或已结束返回 False。"""
        with self._lock:
            task = self.store.get(task_id)
            if task is None or task.status not in tasks.ACTIVE_STATUSES:
                return False
            event = self._cancel.get(task_id)
            if event is not None:
                event.set()
                return True
            self._set(task_id, status="cancelled", phase="",
                      message="已取消等待。", save=True)
            return True

    def retry(self, task_id) -> tasks.TaskRecord | None:
        """重试失败 / 已取消 / 已中断的任务；任务不存在或状态不可重试返回 None。"""
        with self._lock:
            task = self.store.get(task_id)
            if task is None or task.status not in tasks.RETRYABLE_STATUSES:
                return None
            self._reset_for_retry(task)
            self._start_locked(task)
            self.store.save()
            return task

    def dismiss(self, task_id) -> bool:
        """移除已结束的任务；活动任务不能移除。"""
        with self._lock:
            task = self.store.get(task_id)
            if task is None or task.status in tasks.ACTIVE_STATUSES:
                return False
            if not self.store.remove(task_id):
                return False
            self._last_save.pop(task_id, None)
            self.store.save()
            return True

    def clear_finished(self) -> int:
        """删除全部已结束任务；返回删除条数。"""
        with self._lock:
            removed = self.store.clear_finished()
            if removed:
                self.store.save()
            return removed

    def mark_seen(self, task_id=None) -> None:
        """把已结束任务标为已查看（不指定 task_id 时标全部）；有变化才写盘。"""
        with self._lock:
            changed = False
            for task in self.store.snapshot():
                if task.status not in tasks.NOTIFY_STATUSES or task.seen:
                    continue
                if task_id is not None and task.id != task_id:
                    continue
                task.seen = True
                changed = True
            if changed:
                self.store.save()

    def shutdown(self) -> None:
        """退出：停止所有任务（未完成的状态留给下次启动 resume_interrupted）并写盘。"""
        with self._lock:
            self._stopping = True
            events = list(self._cancel.values())
            threads = [t for t in self._threads.values() if t.is_alive()]
        for event in events:
            event.set()
        for thread in threads:
            thread.join(timeout=SHUTDOWN_JOIN_S)
        self.store.save()

    def resume_interrupted(self) -> int:
        """启动时调用：重新排队时间窗口内的活动任务，其余标记 interrupted；返回重新排队数。"""
        reference = datetime.now()
        with self._lock:
            if self._stopping:
                return 0
            changed = False
            resumed = 0
            for task in self.store.snapshot():
                if task.status not in tasks.ACTIVE_STATUSES:
                    continue
                changed = True
                eligible = tasks.resume_eligible(task, reference,
                                                 self._resume_window_h)
                task.updated_at = self._d["now_iso"]()
                if eligible:
                    task.status = "queued"
                    task.phase = "resume"
                    task.message = "正在恢复未完成的任务…"
                    self._start_locked(task)
                    resumed += 1
                else:
                    task.status = "interrupted"
                    task.phase = ""
                    task.message = ""
                    task.error = "上次运行未完成，可点「重试」继续。"
                    task.error_stage = ""
                    task.seen = True
            if changed:
                self.store.save()
            return resumed

    # ---- 启动线程 ----
    def _start_locked(self, task: tasks.TaskRecord) -> None:
        """创建取消事件并启动对应类型的工作线程（调用方持锁）。"""
        cancel = threading.Event()
        self._cancel[task.id] = cancel
        runners = {"actions": self._run_actions, "install": self._run_install,
                   "update_check": self._run_update_check}
        fn = runners.get(task.kind, self._run_update_check)
        thread = threading.Thread(
            target=self._thread_main, args=(task.id, fn, cancel), daemon=True,
            name=f"fitting-task-{task.kind}")
        self._threads[task.id] = thread
        thread.start()

    def _thread_main(self, task_id, fn, cancel) -> None:
        """线程入口：兜底捕获意外异常并在结束时清理线程/事件登记。"""
        try:
            fn(task_id)
        except _Cancelled:
            if not self._is_stopping():
                self._finish_cancelled(task_id, "已取消等待。")
        except Exception as exc:  # noqa: BLE001 - 兜底，避免线程静默死掉无状态
            if not self._is_stopping():
                self._finish_failed(
                    task_id, _error_text(exc, "任务执行失败，请稍后再试。"),
                    "unexpected")
        finally:
            with self._lock:
                if self._threads.get(task_id) is threading.current_thread():
                    self._threads.pop(task_id, None)
                if self._cancel.get(task_id) is cancel:
                    self._cancel.pop(task_id, None)

    def _reset_for_retry(self, task: tasks.TaskRecord) -> None:
        """重置任务字段以便重试：actions 按幂等规则选 requestId，其余任务重新下载/检查。"""
        new_id = self._d["new_request_id"]()
        if task.kind == "actions":
            task.request_id = tasks.retry_request_id(task, new_id)
            if task.error_stage == "job_failed":
                task.job_id = ""
            task.phase = "poll" if task.job_id else "submit"
        else:
            task.request_id = ""
            task.job_id = ""
            task.phase = "check" if task.kind == "update_check" else "download"
        task.status = "queued"
        task.progress_done = 0
        task.progress_total = 0
        task.message = ""
        task.error = ""
        task.error_stage = ""
        task.seen = False
        task.result_dir = ""
        task.result_display = ""
        task.updates = ()
        task.updated_at = self._d["now_iso"]()

    # ---- 状态写入 ----
    def _is_stopping(self) -> bool:
        """是否正在退出（退出时未完成的任务保持活动状态，留给下次启动续跑）。"""
        with self._lock:
            return self._stopping

    def _set(self, task_id, *, save: bool = False, **fields):
        """更新任务字段并刷新 updated_at；save=True 时立即写盘。"""
        with self._lock:
            task = self.store.get(task_id)
            if task is None:
                return None
            for key, value in fields.items():
                if hasattr(task, key):
                    setattr(task, key, value)
            task.updated_at = self._d["now_iso"]()
            if save:
                self.store.save()
            return task

    def _should_save(self, task_id) -> bool:
        """进度类更新是否到了写盘时间（节流，调用方线程内单写）。"""
        now = self._clock()
        last = self._last_save.get(task_id, 0.0)
        if self._save_every_s > 0 and now - last < self._save_every_s:
            return False
        self._last_save[task_id] = now
        return True

    def _finish_succeeded(self, task_id, dir_name, display, message) -> None:
        """标记成功并记录安装结果（seen=False 供任务栏提醒）。"""
        self._set(task_id, status="succeeded", phase="", message=message,
                  error="", error_stage="", progress_done=1, progress_total=1,
                  result_dir=str(dir_name or ""), result_display=str(display or ""),
                  seen=False, save=True)

    def _finish_failed(self, task_id, text: str, stage: str) -> None:
        """标记失败并记录失败阶段（error_stage 用于重试时决定 requestId）。"""
        self._set(task_id, status="failed", phase="", message="",
                  error=str(text)[:_MAX_TEXT], error_stage=str(stage or "")[:30],
                  seen=False, save=True)

    def _finish_cancelled(self, task_id, text: str) -> None:
        """标记取消（保留 request_id / job_id 供重试接回）。"""
        self._set(task_id, status="cancelled", phase="", message=str(text)[:_MAX_TEXT],
                  error="", error_stage="", seen=True, save=True)

    def _progress_msg(self, task_id, msg) -> None:
        """安装器进度文本回调：只更新 message，不写盘。"""
        self._set(task_id, message=str(msg or "")[:_MAX_TEXT])

    def _current_cancel(self, task_id) -> threading.Event:
        """取任务的取消事件；缺失时补建一个（恢复/重试路径）。"""
        with self._lock:
            event = self._cancel.get(task_id)
            if event is None:
                event = threading.Event()
                self._cancel[task_id] = event
            return event

    # ---- actions 任务 ----
    def _run_actions(self, task_id: str) -> None:
        """生成动作：提交（或接回已有 job）→ 轮询 → 下载 → 安装。"""
        task = self.store.get(task_id)
        if task is None:
            return
        skin_id, request_id = task.skin_id, task.request_id
        actions, prompt, job_id = task.actions, task.prompt, task.job_id
        cancel = self._current_cancel(task_id)
        stage = "poll" if job_id else "submit"
        try:
            cfg = self._d["effective_config"](self._cfg_getter())
            if job_id:
                self._set(task_id, status="running", phase="poll",
                          message="正在查询生成任务…", save=True)
                job = self._d["poll_action_job"](cfg, skin_id, job_id)
            else:
                self._set(task_id, status="running", phase="submit",
                          message="正在提交动作生成任务…", save=True)
                job = self._d["start_action_job"](
                    cfg, skin_id, actions, prompt, request_id=request_id)
                self._set(task_id, job_id=job.job_id, phase="poll", save=True)
                stage = "poll"
            final = self._wait_job(task_id, cfg, skin_id, job, cancel)
            stage = "download"
            bundle = self._download(task_id, cfg, skin_id, cancel)
            stage = "install"
            self._set(task_id, phase="install", message="正在安装新动作…",
                      progress_done=0, progress_total=0, save=True)
            name, display = self._d["install_skin"](
                bundle,
                progress=lambda msg: self._progress_msg(task_id, msg),
                expected_sha256=final.bundle_sha256 or None,
                expected_bytes=final.bundle_bytes or None,
                source_updated_at=final.source_updated_at or "")
            self._finish_succeeded(task_id, name, display,
                                   f"已生成新动作并更新 {display}")
        except _Cancelled:
            if not self._stopping:
                self._finish_cancelled(task_id,
                                       "已取消等待（服务端任务可能仍在继续）。")
        except _JobFailed as exc:
            self._finish_failed(task_id, f"生成新动作失败：{exc}", "job_failed")
        except _Timeout:
            self._finish_failed(
                task_id,
                "等待新动作生成超时（任务可能仍在服务端继续），请稍后重试。",
                "timeout")
        except Exception as exc:  # noqa: BLE001 - 统一转任务失败状态
            if self._stopping:
                return
            if cancel.is_set():
                self._finish_cancelled(
                    task_id, "已取消等待（服务端任务可能仍在继续）。")
            else:
                self._finish_failed(
                    task_id, _error_text(exc, "生成新动作失败，请稍后再试。"),
                    stage)

    def _wait_job(self, task_id, cfg, skin_id, job, cancel) -> object:
        """轮询服务端动作任务直到成功；失败 / 超时 / 取消抛内部异常。"""
        started = self._clock()
        actions_total = len(getattr(job, "actions", ()) or ()) or 1
        while True:
            if cancel.is_set() or self._stopping:
                raise _Cancelled()
            elapsed = self._clock() - started
            step = self._d["next_poll_action"](job, elapsed, self._deadline_s)
            if step == "done":
                return job
            if step == "failed":
                raise _JobFailed(getattr(job, "error", "") or
                                 getattr(job, "message", "") or "未知原因")
            if step == "timeout":
                raise _Timeout()
            done = _progress_int(getattr(job, "progress", None), "done")
            total = _progress_int(getattr(job, "progress", None), "total") or actions_total
            self._set(task_id, status="running", phase="poll",
                      progress_done=done, progress_total=total,
                      message=(getattr(job, "message", "")
                               or f"正在生成新动作（{done}/{total}）…"),
                      save=self._should_save(task_id))
            remaining = max(0.0, self._deadline_s - elapsed)
            if cancel.wait(min(self._poll_interval, remaining)):
                raise _Cancelled()
            job = self._d["poll_action_job"](cfg, skin_id, job.job_id)

    def _download(self, task_id, cfg, skin_id, cancel) -> bytes:
        """带进度与取消的皮肤包下载，并把字节进度写入任务。"""
        self._set(task_id, phase="download", message="正在下载皮肤包…",
                  progress_done=0, progress_total=0, save=True)

        def on_progress(read, total) -> None:
            self._set(task_id, progress_done=_non_negative(read),
                      progress_total=_non_negative(total),
                      message="正在下载皮肤包…",
                      save=self._should_save(task_id))

        return self._d["download_bundle"](cfg, skin_id, progress=on_progress,
                                          cancel=cancel.is_set)

    # ---- install 任务 ----
    def _acquire_install_slot(self, cancel) -> bool:
        """等串行安装锁；取消 / 退出时返回 False。"""
        while True:
            if cancel.is_set() or self._stopping:
                return False
            if self._install_lock.acquire(timeout=INSTALL_LOCK_POLL_S):
                return True

    def _run_install(self, task_id: str) -> None:
        """下载并安装皮肤：多个安装任务串行执行，下载阶段可取消。"""
        task = self.store.get(task_id)
        if task is None:
            return
        skin_id = task.skin_id
        cancel = self._current_cancel(task_id)
        stage = "download"
        if not self._acquire_install_slot(cancel):
            if not self._stopping:
                self._finish_cancelled(task_id,
                                       "已取消下载（服务端文件不受影响）。")
            return
        try:
            if cancel.is_set() or self._stopping:
                raise _Cancelled()
            self._set(task_id, status="running", message="正在下载皮肤包…",
                      save=True)
            cfg = self._d["effective_config"](self._cfg_getter())
            bundle = self._download(task_id, cfg, skin_id, cancel)
            if cancel.is_set() or self._stopping:
                raise _Cancelled()
            stage = "install"
            self._set(task_id, phase="install", message="正在安装皮肤…", save=True)
            name, display = self._d["install_skin"](
                bundle, progress=lambda msg: self._progress_msg(task_id, msg),
                expected_sha256=task.expected_sha256 or None,
                expected_bytes=task.expected_bytes or None,
                source_updated_at=task.source_updated_at or "")
            self._finish_succeeded(task_id, name, display,
                                   f"已下载并安装 {display}")
        except _Cancelled:
            if not self._stopping:
                self._finish_cancelled(task_id,
                                       "已取消下载（服务端文件不受影响）。")
        except Exception as exc:  # noqa: BLE001 - 统一转任务失败状态
            if self._stopping:
                return
            if cancel.is_set():
                self._finish_cancelled(task_id,
                                       "已取消下载（服务端文件不受影响）。")
            else:
                self._finish_failed(
                    task_id, _error_text(exc, "下载或安装失败，请稍后再试。"),
                    stage)
        finally:
            self._install_lock.release()

    # ---- update_check 任务 ----
    def _run_update_check(self, task_id: str) -> None:
        """检查已安装的试衣间皮肤是否有更新（只读 GET，不自动下载安装）。"""
        task = self.store.get(task_id)
        if task is None:
            return
        cancel = self._current_cancel(task_id)
        try:
            self._set(task_id, status="running", phase="check",
                      message="正在检查皮肤更新…", save=True)
            cfg = self._d["effective_config"](self._cfg_getter())
            entries = [e for e in (self._d["list_installed"]() or [])
                       if isinstance(e, dict) and e.get("slug")]
            updates, errors = self._compare_updates(task_id, cfg, entries, cancel)
            if entries and len(errors) == len(entries):
                raise fitting_room_client.FittingRoomError(
                    "检查更新失败：" + errors[0])
            message = self._update_message(updates, errors, entries)
            now = self._d["now_iso"]()
            self._set(task_id, status="succeeded", phase="", message=message,
                      error="", error_stage="", updates=tuple(updates),
                      seen=not updates, save=True)
            with self._lock:
                self.store.last_update_check = now
                self.store.save()
        except _Cancelled:
            if not self._stopping:
                self._finish_cancelled(task_id, "已取消检查更新。")
        except Exception as exc:  # noqa: BLE001 - 统一转任务失败状态
            if self._stopping:
                return
            if cancel.is_set():
                self._finish_cancelled(task_id, "已取消检查更新。")
            else:
                self._finish_failed(
                    task_id, _error_text(exc, "检查更新失败，请稍后再试。"),
                    "check")

    def _compare_updates(self, task_id, cfg, entries, cancel):
        """逐个查询已安装皮肤并比较元数据；返回 (有更新的显示名列表, 失败提示列表)。"""
        updates: list = []
        errors: list = []
        for entry in entries:
            if cancel.is_set() or self._stopping:
                raise _Cancelled()
            slug = str(entry.get("slug") or "")
            self._set(task_id,
                      message=f"正在检查更新（{len(updates) + len(errors) + 1}/"
                              f"{len(entries)}）…")
            try:
                skin = self._d["get_skin"](cfg, slug)
                changed = self._d["update_available"](
                    entry, getattr(skin, "updated_at", ""),
                    getattr(skin, "bundle_sha256", ""))
            except Exception as exc:  # noqa: BLE001 - 单个失败不拖垮整体
                errors.append(_error_text(exc, "检查失败"))
                continue
            if changed:
                updates.append(str(entry.get("display_name") or slug))
        return updates, errors

    @staticmethod
    def _update_message(updates, errors, entries) -> str:
        """更新检查结果文案：有更新列出皮肤名，无更新说明最新，部分失败附注。"""
        count = len(updates)
        if count:
            names = "、".join(updates[:5]) + ("等" if count > 5 else "")
            text = f"发现 {count} 个皮肤有更新：{names}"
        elif not entries:
            text = "本地没有已安装的试衣间皮肤。"
        else:
            text = "全部试衣间皮肤都是最新的。"
        if errors:
            text += f"（{len(errors)} 个检查失败）"
        return text[:_MAX_TEXT]


__all__ = ["TaskRunner"]