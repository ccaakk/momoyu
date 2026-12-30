# -*- coding: utf-8 -*-
"""fitting_room_tasks.py —— 试衣间后台任务的数据模型、持久化与纯函数（无 Tk / 无线程）。

职责：
    TaskRecord：一条任务（生成动作 actions / 下载安装 install / 检查更新 update_check）的字段与容错序列化
    TaskStore：<data_dir>/fitting_room_tasks.json 的加载 / 原子保存 / 增删查 / 历史裁剪
    task_fraction / aggregate_progress：单个与汇总进度（任务栏进度条用）
    taskbar_suffix / needs_notify：任务栏标题后缀与是否需要用闪烁/点击提醒
    month_action_count：本机记录的本月动作生成任务数
    retry_request_id：重试时沿用还是换新的幂等 requestId
    active_task_for / history_trim：同皮肤活动任务去重与历史条数上限
不依赖 tkinter / Pillow / work_timer，导入时不发网络请求，可离线单测；非法输入一律回退。
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime

# ---- 常量 ----
STORE_NAME = "fitting_room_tasks.json"   # 任务存储文件名（放在配置同目录）
STORE_VERSION = 1                        # 存储结构版本
MAX_STORE_BYTES = 2 * 1024 * 1024        # 存储文件大小上限，超过按损坏/空处理
KEEP_FINISHED = 30                       # 已结束任务最多保留条数
MAX_TASKS_LOADED = 80                    # 读取时任务总数硬上限
RESUME_WINDOW_H = 24.0                   # 重启后自动续跑未完成任务的时间窗口（小时）
KINDS = ("actions", "install", "update_check")
STATUSES = ("queued", "running", "succeeded", "failed", "cancelled", "interrupted")
ACTIVE_STATUSES = frozenset({"queued", "running"})
RETRYABLE_STATUSES = frozenset({"failed", "cancelled", "interrupted"})
NOTIFY_STATUSES = frozenset({"succeeded", "failed"})
PHASES = ("submit", "poll", "download", "install", "check", "resume")
KIND_LABELS = {
    "actions": "生成动作",
    "install": "下载并换装",
    "update_check": "检查更新",
}
STATUS_LABELS = {
    "queued": "排队中",
    "running": "进行中",
    "succeeded": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
    "interrupted": "已中断",
}
PHASE_LABELS = {
    "submit": "提交任务",
    "poll": "等待生成",
    "download": "下载皮肤包",
    "install": "安装皮肤",
    "check": "检查更新",
    "resume": "恢复任务",
}
_SKIN_ID_RE = re.compile(r"^pet-[a-z0-9-]{1,40}$")   # 与服务端 / client 的皮肤 id 规则一致
_MAX_FIELD_CHARS = 200                   # 普通文本字段截断长度
_PROMPT_MAX_CHARS = 500                  # 动作补充要求上限（与服务端一致）
_MAX_ACTIONS = 10                        # 单任务最多动作数
_MAX_UPDATES = 100                       # 更新检查结果最多保留条目数
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


# ---- 时间与小工具 ----
def now_iso() -> str:
    """当前本地时间 ISO 字符串（到秒）；只用于创建/更新时间与月初统计。"""
    return datetime.now().isoformat(timespec="seconds")


def parse_iso(text) -> datetime | None:
    """ISO 字符串转 datetime；空 / 非字符串 / 非法格式 / 非有限值返回 None。"""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        return datetime.fromisoformat(text.strip())
    except ValueError:
        return None


def _text(value, limit: int = _MAX_FIELD_CHARS) -> str:
    """任意值转去除首尾空白的字符串并截断；None / 非字符串回空串。"""
    if not isinstance(value, str):
        return ""
    return value.strip()[:limit]


def _as_int(value, default: int = 0) -> int:
    """非负整数解析：布尔 / 非数值 / 负数回退 default。"""
    if isinstance(value, bool):
        return default
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return num if num >= 0 else default


def _as_bool(value, default: bool) -> bool:
    """宽松布尔：只接受 bool / 0/1 / 常见字符串，其余回退 default。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off", ""):
            return False
    return default


def valid_skin_id(skin_id) -> bool:
    """皮肤 id 是否合法（pet- 前缀 + 小写字母数字连字符，最长 44 字符）。"""
    return isinstance(skin_id, str) and bool(_SKIN_ID_RE.match(skin_id))


def new_task_id() -> str:
    """生成任务 id（uuid4 十六进制前 16 位，足够避免碰撞）。"""
    import uuid
    return uuid.uuid4().hex[:16]


# ---- 任务记录 ----
@dataclass
class TaskRecord:
    """一条试衣间后台任务；字段都可 JSON 序列化，界面只读不直接改。"""

    id: str = ""
    kind: str = "actions"
    skin_id: str = ""
    display_name: str = ""
    actions: tuple = ()
    prompt: str = ""
    request_id: str = ""
    job_id: str = ""
    phase: str = ""
    status: str = "queued"
    progress_done: int = 0
    progress_total: int = 0
    message: str = ""
    error: str = ""
    error_stage: str = ""
    switch: bool = True
    expected_sha256: str = ""
    expected_bytes: int = 0
    source_updated_at: str = ""
    created_at: str = ""
    updated_at: str = ""
    seen: bool = False
    result_dir: str = ""
    result_display: str = ""
    updates: tuple = ()

    def to_dict(self) -> dict:
        """转成可 JSON 序列化的 dict（元组转 list）。"""
        data = dict(self.__dict__)
        data["actions"] = list(self.actions)
        data["updates"] = list(self.updates)
        return data

    def label(self) -> str:
        """界面标题：显示名 + 种类中文（更新检查没有显示名时只用种类）。"""
        kind = KIND_LABELS.get(self.kind, self.kind or "任务")
        name = self.display_name or self.skin_id
        return f"{kind} · {name}" if name else kind

    def status_text(self) -> str:
        """一行状态文案：状态 + 阶段（如「进行中 · 下载皮肤包」）+ 进度百分比。"""
        parts = [STATUS_LABELS.get(self.status, self.status or "未知状态")]
        phase = PHASE_LABELS.get(self.phase, "")
        if self.status in ACTIVE_STATUSES and phase:
            parts.append(phase)
        pct = progress_percent(self)
        if self.status == "running" and pct is not None:
            parts.append(f"{pct}%")
        return " · ".join(parts)


def progress_percent(task: TaskRecord) -> int | None:
    """任务进度百分比（0..100）；没有可计量进度（progress_total <= 0）返回 None。"""
    if task.progress_total <= 0:
        return None
    done = min(max(0, task.progress_done), task.progress_total)
    return int(round(done * 100 / task.progress_total))


def clean_task(raw) -> TaskRecord | None:
    """把读取的 dict 归一化成 TaskRecord；非 dict / 缺 id 返回 None（跳过该条）。"""
    if not isinstance(raw, dict):
        return None
    task_id = _text(raw.get("id"), 64)
    if not task_id:
        return None
    kind = raw.get("kind")
    if kind not in KINDS:
        kind = "actions"
    status = raw.get("status")
    if status not in STATUSES:
        status = "interrupted"
    phase = raw.get("phase")
    if phase not in PHASES:
        phase = ""
    actions_raw = raw.get("actions")
    actions = tuple(
        name for name in (actions_raw if isinstance(actions_raw, (list, tuple)) else ())
        if isinstance(name, str) and name.strip())[:_MAX_ACTIONS]
    updates_raw = raw.get("updates")
    updates = tuple(
        _text(item) for item in (updates_raw if isinstance(updates_raw, (list, tuple)) else ())
        if _text(item))[:_MAX_UPDATES]
    sha = _text(raw.get("expected_sha256"), 64).lower()
    return TaskRecord(
        id=task_id, kind=kind,
        skin_id=_text(raw.get("skin_id"), 64),
        display_name=_text(raw.get("display_name"), 80),
        actions=actions, prompt=_text(raw.get("prompt"), _PROMPT_MAX_CHARS),
        request_id=_text(raw.get("request_id"), 64),
        job_id=_text(raw.get("job_id"), 64),
        phase=phase, status=status,
        progress_done=_as_int(raw.get("progress_done")),
        progress_total=_as_int(raw.get("progress_total")),
        message=_text(raw.get("message"), 300),
        error=_text(raw.get("error"), 500),
        error_stage=_text(raw.get("error_stage"), 30),
        switch=_as_bool(raw.get("switch"), True),
        expected_sha256=sha if _HEX64_RE.match(sha) else "",
        expected_bytes=_as_int(raw.get("expected_bytes")),
        source_updated_at=_text(raw.get("source_updated_at"), 40),
        created_at=_text(raw.get("created_at"), 40),
        updated_at=_text(raw.get("updated_at"), 40),
        seen=_as_bool(raw.get("seen"), False),
        result_dir=_text(raw.get("result_dir"), 80),
        result_display=_text(raw.get("result_display"), 80),
        updates=updates,
    )


# ---- 纯函数 ----
def task_fraction(task: TaskRecord) -> tuple[int, int] | None:
    """单任务可计量进度 (done, total)；total <= 0 返回 None（不确定态）。"""
    if task.progress_total <= 0:
        return None
    done = min(max(0, task.progress_done), task.progress_total)
    return (done, task.progress_total)


def aggregate_progress(tasks) -> tuple[str, int, int]:
    """汇总运行中任务的进度：(state, done, total)。

    state：none=没有运行中任务；normal=全部运行中任务都有可计量进度（返回合计）；
    indeterminate=有运行中任务但至少一个不可计量（不显示百分比，避免误导）。
    """
    running = [t for t in (tasks or ()) if getattr(t, "status", "") == "running"]
    if not running:
        return ("none", 0, 0)
    fractions = [task_fraction(t) for t in running]
    if any(frac is None for frac in fractions):
        return ("indeterminate", 0, 0)
    done = sum(frac[0] for frac in fractions if frac is not None)
    total = sum(frac[1] for frac in fractions if frac is not None)
    return ("normal", done, total)


def needs_notify(task: TaskRecord) -> bool:
    """任务是否需要提醒（已完成/失败且用户还没看过）。"""
    return task.status in NOTIFY_STATUSES and not task.seen


def has_unseen(tasks) -> bool:
    """是否有未查看的已结束任务（决定标题后缀与任务栏点击钩子）。"""
    return any(needs_notify(t) for t in (tasks or ()))


def taskbar_suffix(tasks) -> str:
    """任务栏占位窗标题后缀：运行中数量优先，其次未查看完成；都没有返回空串。"""
    active = sum(1 for t in (tasks or ()) if getattr(t, "status", "") in ACTIVE_STATUSES)
    if active > 0:
        return f" - 试衣间任务进行中 {active}"
    if has_unseen(tasks):
        return " - 试衣间任务完成"
    return ""


def month_action_count(tasks, now: datetime | None = None) -> int:
    """本机记录的本月动作生成任务数（actions 且 created_at 在 now 所在年月）。"""
    ref = now if isinstance(now, datetime) else datetime.now()
    count = 0
    for task in (tasks or ()):
        if getattr(task, "kind", "") != "actions":
            continue
        created = parse_iso(getattr(task, "created_at", ""))
        if created is not None and created.year == ref.year and created.month == ref.month:
            count += 1
    return count


def retry_request_id(task: TaskRecord, new_id: str) -> str:
    """重试时使用的幂等 requestId。

    actions：服务端任务已明确失败（job_failed）时换新 id 重新生成；网络 / 超时 / 取消 /
    中断沿用原 requestId（服务端幂等，能接回同一个任务）。非 actions 任务返回空串。
    """
    if task.kind != "actions":
        return ""
    if task.error_stage == "job_failed":
        return new_id
    return task.request_id or new_id


def active_install_task(task_list, skin_id: str) -> TaskRecord | None:
    """该皮肤正在进行的后台安装任务（install 且活动态）；没有返回 None。"""
    for task in task_list or ():
        if (getattr(task, "kind", "") == "install"
                and task.status in ACTIVE_STATUSES and task.skin_id == skin_id):
            return task
    return None


def install_task_text(task: TaskRecord) -> str:
    """后台安装任务在按钮上的文案：排队中 / 下载百分比 / 正在安装。"""
    if task.status == "queued":
        return "排队中…"
    if task.phase == "install":
        return "正在安装…"
    pct = progress_percent(task)
    return f"正在下载 {pct}%" if pct is not None else "正在下载…"


def finished_install_ids(task_list) -> set:
    """已结束的后台安装任务 id 集合（窗口打开时用于跳过旧结果提示）。"""
    return {t.id for t in task_list or ()
            if getattr(t, "kind", "") == "install"
            and t.status not in ACTIVE_STATUSES}


def pop_new_finished_installs(task_list, seen_ids) -> list:
    """取出新结束的 install 任务并把 id 记入 seen_ids（保持原有顺序）。"""
    fresh = []
    for task in task_list or ():
        if (getattr(task, "kind", "") == "install"
                and task.status not in ACTIVE_STATUSES
                and task.id not in seen_ids):
            seen_ids.add(task.id)
            fresh.append(task)
    return fresh


def active_task_for(tasks, kind: str, skin_id: str = "") -> TaskRecord | None:
    """查找同种类（update_check 忽略皮肤）的活动任务，用于去重。"""
    for task in (tasks or ()):
        if task.status not in ACTIVE_STATUSES or task.kind != kind:
            continue
        if kind == "update_check" or task.skin_id == skin_id:
            return task
    return None


def history_trim(tasks, keep: int = KEEP_FINISHED) -> list:
    """裁剪历史：保留全部活动任务 + 最近 keep 条已结束任务（按 updated_at 排序判定），
    返回保持原有顺序的新列表；keep < 0 按 0 处理。"""
    items = list(tasks or ())
    finished = [t for t in items if t.status not in ACTIVE_STATUSES]
    if len(finished) <= keep:
        return items
    keep_ids = {t.id for t in sorted(
        finished, key=lambda t: (t.updated_at or "", t.created_at or ""),
        reverse=True)[:max(0, keep)]}
    return [t for t in items if t.status in ACTIVE_STATUSES or t.id in keep_ids]


def resume_eligible(task: TaskRecord, reference: datetime, window_h: float = RESUME_WINDOW_H) -> bool:
    """重启时该活动任务是否在续跑时间窗口内（updated_at 可解析且不早于窗口前）。"""
    updated = parse_iso(task.updated_at) or parse_iso(task.created_at)
    if updated is None:
        return True      # 没有时间戳时不阻止续跑（用户刚提交的任务多半还在服务端）
    delta = (reference - updated).total_seconds()
    if delta < -300:
        return True      # 时间戳在未来（时钟漂移），按可续跑处理
    return delta <= max(0.0, float(window_h)) * 3600.0


# ---- 存储 ----
class TaskStore:
    """任务 JSON 存储：线程安全（可重入锁）；损坏、超限、字段非法一律回退到空 / 默认。"""

    def __init__(self, data_dir: str):
        self.data_dir = str(data_dir or "")
        self.path = os.path.join(self.data_dir, STORE_NAME)
        self.tasks: list = []
        self.last_update_check = ""
        self._lock = threading.RLock()

    def load(self) -> list:
        """读取存储文件并替换内存任务列表；缺失/损坏/过大按空列表处理，返回当前列表副本。"""
        data = self._read_json()
        tasks = []
        raw_tasks = data.get("tasks") if isinstance(data, dict) else None
        if isinstance(raw_tasks, list):
            for raw in raw_tasks[:MAX_TASKS_LOADED]:
                task = clean_task(raw)
                if task is not None:
                    tasks.append(task)
        with self._lock:
            self.tasks = history_trim(tasks)
            raw_last = data.get("last_update_check") if isinstance(data, dict) else ""
            self.last_update_check = _text(raw_last, 40)
            return list(self.tasks)

    def _read_json(self) -> dict:
        """读 JSON；文件不存在 / 过大 / 损坏 / 顶层不是 dict 一律返回空 dict。"""
        try:
            if os.path.getsize(self.path) > MAX_STORE_BYTES:
                return {}
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self) -> bool:
        """原子保存（tmp + os.replace）；失败静默返回 False（任务仍在内存里）。"""
        with self._lock:
            tasks = history_trim(self.tasks)
            self.tasks = tasks
            payload = {
                "version": STORE_VERSION,
                "last_update_check": self.last_update_check,
                "tasks": [t.to_dict() for t in tasks],
            }
            tmp = self.path + ".tmp"
            try:
                if self.data_dir:
                    os.makedirs(self.data_dir, exist_ok=True)
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False)
                os.replace(tmp, self.path)
                return True
            except OSError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                return False

    def snapshot(self) -> list:
        """当前任务列表的浅拷贝（保持添加顺序）；读取字段不加锁也安全（单写者）。"""
        with self._lock:
            return list(self.tasks)

    def get(self, task_id) -> TaskRecord | None:
        """按 id 取任务；不存在返回 None。"""
        if not isinstance(task_id, str) or not task_id:
            return None
        with self._lock:
            return next((t for t in self.tasks if t.id == task_id), None)

    def add(self, task: TaskRecord) -> TaskRecord:
        """加入一条任务（不自动保存）。"""
        with self._lock:
            self.tasks.append(task)
        return task

    def remove(self, task_id) -> bool:
        """删除指定任务（不自动保存）；返回是否删掉了。"""
        with self._lock:
            before = len(self.tasks)
            self.tasks = [t for t in self.tasks if t.id != task_id]
            return len(self.tasks) != before

    def clear_finished(self) -> int:
        """删除全部已结束任务（不自动保存）；返回删除条数。"""
        with self._lock:
            before = len(self.tasks)
            self.tasks = [t for t in self.tasks if t.status in ACTIVE_STATUSES]
            return before - len(self.tasks)


__all__ = [
    "STORE_NAME", "STORE_VERSION", "MAX_STORE_BYTES", "KEEP_FINISHED",
    "RESUME_WINDOW_H", "KINDS", "STATUSES", "ACTIVE_STATUSES",
    "RETRYABLE_STATUSES", "PHASES", "KIND_LABELS", "STATUS_LABELS",
    "PHASE_LABELS", "TaskRecord", "TaskStore", "now_iso", "parse_iso",
    "valid_skin_id", "new_task_id", "progress_percent", "clean_task",
    "task_fraction", "aggregate_progress", "needs_notify", "has_unseen",
    "taskbar_suffix", "month_action_count", "retry_request_id",
    "active_task_for", "history_trim", "resume_eligible",
    "active_install_task", "install_task_text", "finished_install_ids",
    "pop_new_finished_installs",
]