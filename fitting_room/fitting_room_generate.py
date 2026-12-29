# -*- coding: utf-8 -*-
"""fitting_room_generate.py —— 试衣间「生成新动作」客户端（纯标准库，无 Tk）

职责：
    调用试衣间追加动作接口 POST /api/pet/skins/:id/actions 提交后台任务
    -> 轮询 GET /api/pet/skins/:id/action-jobs/:jobId 直到 succeeded / failed / 超时
    -> 成功后按任务给出的 bundleSha256 / bundleBytes 下载 bundle.zip
    -> 复用 fitting_room_client.install_skin 原子安装并返回 (目录名, 显示名)

不导入 tkinter，不在导入时发起任何网络请求。Bearer 个人令牌只放在请求头里，
拒绝跨源跳转，所有失败都转换为 FittingRoomError（中文提示，不含令牌）。
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

import fitting_room.fitting_room_client as fitting_room_client  # 复用配置/下载/安装/异常类型

ALLOWED_ACTIONS = ("dance", "eat", "sleep")   # 服务端支持的追加动作
ACTION_LABELS = {"dance": "跳舞", "eat": "干饭", "sleep": "打盹"}
PROMPT_MAX_CHARS = 500                        # 与服务器 PROMPT_MAX_CHARS 一致
POLL_INTERVAL_S = 2.0                         # 默认轮询间隔（服务端建议 2000ms）
DEADLINE_S = 900.0                            # 默认等待上限（3 个动作 4K 生成需数分钟）
_SLEEP_SLICE_S = 0.1                          # 等待期间检查取消的切片
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_JOB_STATUSES = ("queued", "running", "succeeded", "failed")
_TOKEN_MISSING = ("请先在设置里填写试衣间个人令牌"
                  "（网页「桌宠」页 →「接入信息」生成）。")


class _Cancelled(Exception):
    """内部：等待被取消（不是对外错误，由上层转成中文提示）。"""


def validate_actions(actions: Any) -> list[str]:
    """校验追加动作列表：非空、只允许 ALLOWED_ACTIONS、去重保序；非法抛 FittingRoomError。"""
    if not isinstance(actions, (list, tuple)):
        raise fitting_room_client.FittingRoomError("请至少选择一个要生成的动作。")
    out: list[str] = []
    for item in actions:
        if not isinstance(item, str) or item not in ALLOWED_ACTIONS:
            raise fitting_room_client.FittingRoomError(
                f"不支持的动作：{item!r}（可选：{'、'.join(ACTION_LABELS.values())}）。")
        if item not in out:
            out.append(item)
    if not out:
        raise fitting_room_client.FittingRoomError("请至少选择一个要生成的动作。")
    return out


def clean_prompt(value: Any) -> str:
    """整理可选提示词：非字符串当作空串，去首尾空白并截断到 500 字。"""
    if not isinstance(value, str):
        return ""
    return value.strip()[:PROMPT_MAX_CHARS]


def new_request_id() -> str:
    """生成幂等请求 id（32 位十六进制）；网络重试同一个 id 时服务端返回同一任务。"""
    return uuid.uuid4().hex


def action_label(name: str) -> str:
    """动作名 → 中文标签（未知名字原样返回）。"""
    return ACTION_LABELS.get(name, name)


def _check_skin_id(skin_id: Any) -> str:
    if not isinstance(skin_id, str) or not fitting_room_client._SKIN_ID_RE.match(skin_id):
        raise fitting_room_client.FittingRoomFormatError("皮肤 id 非法。")
    return skin_id


def _check_job_id(job_id: Any) -> str:
    if not isinstance(job_id, str) or not _JOB_ID_RE.match(job_id):
        raise fitting_room_client.FittingRoomError("动作任务 id 非法。")
    return job_id


def _post_json(cfg: dict[str, Any], path: str, payload: dict[str, Any]) -> dict[str, Any]:
    """带 Bearer 令牌的 POST JSON；拒绝跨源跳转，429 退避重试一次（靠 requestId 幂等）。"""
    base = fitting_room_client.validate_base_url(cfg.get("base_url"))
    token = str(cfg.get("token") or "").strip()
    if not token:
        raise fitting_room_client.FittingRoomError(_TOKEN_MISSING)
    if not path.startswith("/api/pet/"):
        raise fitting_room_client.FittingRoomError("不允许访问桌宠以外的接口。")
    url = f"{base}{path}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last_exc: Exception | None = None
    for attempt in (1, 2):
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": fitting_room_client.UA,
        })
        opener = urllib.request.build_opener(
            fitting_room_client._SameOriginRedirect())
        try:
            with opener.open(req, timeout=fitting_room_client.TIMEOUT) as resp:
                if not fitting_room_client._same_origin(url, resp.geturl()):
                    raise fitting_room_client.FittingRoomError(
                        "服务器返回了跨源跳转，已拒绝。")
                data = resp.read(fitting_room_client.MAX_JSON_BYTES + 1)
                if len(data) > fitting_room_client.MAX_JSON_BYTES:
                    raise fitting_room_client.FittingRoomFormatError(
                        "试衣间返回内容超过大小上限。")
                return _parse_json_object(data)
        except fitting_room_client.FittingRoomError:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt == 1:
                time.sleep(1.5)
                continue
            raise fitting_room_client._http_error(exc) from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_exc = exc
            if attempt == 1:
                time.sleep(0.4)
                continue
    raise fitting_room_client.FittingRoomNetworkError(
        f"连接试衣间服务器失败：{fitting_room_client._reason(last_exc)}")


def _parse_json_object(data: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise fitting_room_client.FittingRoomFormatError(
            "试衣间返回的不是合法 JSON。") from exc
    if not isinstance(parsed, dict):
        raise fitting_room_client.FittingRoomFormatError("试衣间返回格式异常。")
    return parsed


def _get_job_json(cfg: dict[str, Any], path: str) -> dict[str, Any]:
    """带 Bearer 令牌的 GET JSON（复用 client 的 _request 与大小上限）。"""
    return fitting_room_client._get_json(cfg, path)


@dataclass(frozen=True)
class ActionJob:
    """动作生成任务快照（status: queued / running / succeeded / failed）。"""
    job_id: str
    skin_id: str
    status: str
    actions: tuple[str, ...] = ()
    message: str = ""
    error: str = ""
    progress: dict[str, int] = field(default_factory=dict)
    bundle_sha256: str = ""
    bundle_bytes: int = 0
    source_updated_at: str = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)


def _int_or_zero(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    return 0


def _parse_job(data: dict[str, Any], skin_id: str,
               expect_job_id: str | None = None) -> ActionJob:
    """把服务端任务快照转成 ActionJob，并核对 jobId / skinId 与请求一致。"""
    fmt = fitting_room_client.FittingRoomFormatError
    job_id = data.get("jobId")
    if not isinstance(job_id, str) or not _JOB_ID_RE.match(job_id):
        raise fmt("试衣间返回的动作任务格式异常。")
    if expect_job_id is not None and job_id != expect_job_id:
        raise fmt("试衣间返回的动作任务与请求不匹配。")
    got_skin = data.get("skinId")
    if not isinstance(got_skin, str) or got_skin != skin_id:
        raise fmt("试衣间返回的动作任务与皮肤不匹配。")
    status = data.get("status")
    if status not in _JOB_STATUSES:
        raise fmt("试衣间返回的动作任务状态异常。")
    actions_raw = data.get("actions")
    actions: tuple[str, ...] = ()
    if isinstance(actions_raw, list):
        actions = tuple(str(a) for a in actions_raw if isinstance(a, str))
    progress: dict[str, int] = {}
    if isinstance(data.get("progress"), dict):
        progress = {
            "done": max(0, _int_or_zero(data["progress"].get("done"))),
            "total": max(0, _int_or_zero(data["progress"].get("total"))),
        }
    skin = data.get("skin") if isinstance(data.get("skin"), dict) else {}
    sha = data.get("bundleSha256")
    return ActionJob(
        job_id=job_id,
        skin_id=skin_id,
        status=str(status),
        actions=actions,
        message=str(data.get("message") or ""),
        error=str(data.get("error") or ""),
        progress=progress,
        bundle_sha256=sha.strip().lower() if isinstance(sha, str) else "",
        bundle_bytes=max(0, _int_or_zero(data.get("bundleBytes"))),
        source_updated_at=str(skin.get("updatedAt") or ""),
        raw=dict(data),
    )


def _job_field(job: Any, name: str) -> Any:
    if isinstance(job, ActionJob):
        return getattr(job, name, None)
    if isinstance(job, dict):
        return job.get(name)
    return getattr(job, name, None)


def next_poll_action(job: Any, elapsed_s: float, deadline_s: float) -> str:
    """纯函数：根据任务状态与已等待时间决定下一步 —— done / failed / timeout / wait。"""
    status = _job_field(job, "status")
    if status == "succeeded":
        return "done"
    if status == "failed":
        return "failed"
    if elapsed_s >= deadline_s:
        return "timeout"
    return "wait"


def start_action_job(cfg: dict[str, Any], skin_id: str, actions: Any,
                     prompt: Any = "", *, request_id: str | None = None) -> ActionJob:
    """提交追加动作后台任务并返回初始快照；本地参数非法在发请求前就拒绝。"""
    _check_skin_id(skin_id)
    clean_actions = validate_actions(actions)
    rid = request_id if isinstance(request_id, str) and request_id.strip() else new_request_id()
    payload: dict[str, Any] = {"requestId": rid, "actions": clean_actions}
    text = clean_prompt(prompt)
    if text:
        payload["prompt"] = text
    safe_id = urllib.request.quote(skin_id, safe="")
    job = _parse_job(
        _post_json(fitting_room_client.effective_config(cfg),
                   f"/api/pet/skins/{safe_id}/actions", payload),
        skin_id)
    return job


def poll_action_job(cfg: dict[str, Any], skin_id: str, job_id: str) -> ActionJob:
    """查询一次动作任务快照；jobId / skinId 与请求不一致时抛格式错误。"""
    _check_skin_id(skin_id)
    _check_job_id(job_id)
    safe_id = urllib.request.quote(skin_id, safe="")
    data = _get_job_json(fitting_room_client.effective_config(cfg),
                         f"/api/pet/skins/{safe_id}/action-jobs/{job_id}")
    return _parse_job(data, skin_id, expect_job_id=job_id)


def _sleep_or_cancel(seconds: float, cancel: Callable[[], bool] | None) -> None:
    """切片等待并响应取消；取消时抛内部 _Cancelled。"""
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if cancel and cancel():
            raise _Cancelled()
        left = deadline - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(_SLEEP_SLICE_S, left))


def _wait_for_job(cfg: dict[str, Any], skin_id: str, job: ActionJob,
                  *, progress: Callable[[str], None] | None,
                  cancel: Callable[[], bool] | None,
                  poll_interval: float, deadline_s: float) -> ActionJob:
    """轮询任务直到成功；失败 / 超时 / 取消抛中文异常。返回 succeeded 的终态快照。"""
    started = time.monotonic()
    deadline = max(1.0, float(deadline_s))
    interval = max(0.05, float(poll_interval))
    total = len(job.actions) or 1
    while True:
        try:
            elapsed = time.monotonic() - started
            step = next_poll_action(job, elapsed, deadline)
            if step == "done":
                return job
            if step == "failed":
                raise fitting_room_client.FittingRoomError(
                    "生成新动作失败：" + (job.error or job.message or "未知原因"))
            if step == "timeout":
                raise fitting_room_client.FittingRoomNetworkError(
                    "等待新动作生成超时（任务可能仍在服务端继续），请稍后再试。")
            if progress:
                done = job.progress.get("done", 0)
                progress(job.message or f"正在生成新动作（{done}/{total}）…")
            _sleep_or_cancel(min(interval, max(0.0, deadline - elapsed)), cancel)
        except _Cancelled:
            raise fitting_room_client.FittingRoomError(
                "已取消等待新动作生成（服务端任务可能仍在继续）。") from None
        job = poll_action_job(cfg, skin_id, job.job_id)


def generate_and_install(
    cfg: dict[str, Any],
    skin_id: str,
    actions: Any,
    *,
    prompt: Any = "",
    progress: Callable[[str], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    poll_interval: float = POLL_INTERVAL_S,
    deadline_s: float = DEADLINE_S,
    request_id: str | None = None,
    root: str | None = None,
) -> tuple[str, str]:
    """提交 → 轮询 → 校验下载 → 原子安装；返回 (目录名, 显示名)。

    取消或超时只放弃等待（服务端任务可能仍在继续）；失败不留半成品目录。
    """
    def say(msg: str) -> None:
        if progress:
            progress(msg)

    if cancel and cancel():
        raise fitting_room_client.FittingRoomError("已取消生成新动作。")
    say("正在提交新动作生成任务…")
    job = start_action_job(cfg, skin_id, actions, prompt, request_id=request_id)
    final = _wait_for_job(cfg, skin_id, job, progress=progress, cancel=cancel,
                          poll_interval=poll_interval, deadline_s=deadline_s)
    if not final.bundle_sha256:
        raise fitting_room_client.FittingRoomFormatError(
            "试衣间返回的动作任务缺少皮肤包校验和。")
    say("正在下载包含新动作的皮肤包…")
    bundle = fitting_room_client.download_bundle(cfg, skin_id)
    say("正在安装新动作…")
    return fitting_room_client.install_skin(
        bundle, root=root, progress=progress,
        expected_sha256=final.bundle_sha256,
        expected_bytes=final.bundle_bytes or None,
        source_updated_at=final.source_updated_at)


__all__ = [
    "ALLOWED_ACTIONS", "ACTION_LABELS", "PROMPT_MAX_CHARS",
    "POLL_INTERVAL_S", "DEADLINE_S", "ActionJob",
    "validate_actions", "clean_prompt", "new_request_id", "action_label",
    "next_poll_action", "start_action_job", "poll_action_job",
    "generate_and_install",
]