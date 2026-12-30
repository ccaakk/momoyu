# -*- coding: utf-8 -*-
"""设置保存的纯逻辑：把设置窗口收集的字段（全是字符串 / 布尔 / 选项）校验并合并成新配置。

设计目标：
- 不依赖 tkinter / Pillow，也不 import work_timer，可离线单测。
- 校验规则与报错文案沿用原 work_timer.SettingsDialog._save：失败返回 (None, 错误文案)，
  成功返回合并后的完整配置 (new_cfg, "")，由 UI 层弹窗或 apply_config。
- 非法输入（缺失键、None、非数字字符串等）一律走默认值或返回错误，不抛异常。

字段（fields）约定：
- 标量：pay_mode("monthly"/"hourly")、monthly_salary、hourly_salary、work_start、work_end、
  lunch_start、lunch_end、weekend_mode("double"/"single")、rest_day("sun"/"sat")、payday、
  use_holiday_api(bool)、reminder_enabled(bool)、reminder_interval_min。
- 子对象：ai{enabled, provider, base_url, model, api_key, timeout_s, chat_reply_length}、
  mind{enabled, ai_heartbeat_enabled, heartbeat_per_day, heartbeat_idle_min, thought_interval_s,
  quiet_start, quiet_end, auto_pool_supplement, pool_cooldown_min}、
  fitting_room{base_url, token, auto_update_check, auto_update_check_hours}、
  agent_watch{enabled, confirm}。
"""

from __future__ import annotations

import agent.agent_watch as agent_watch  # Agent 联动配置归一化（纯逻辑）
import fitting_room.fitting_room_client as fitting_room_client  # 试衣间配置归一化与地址校验
import pet.pet_ai as pet_ai  # AI 接入配置归一化与地址校验
import pet.pet_mind as pet_mind  # 桌宠心智配置归一化

# 默认值（与 work_timer.DEFAULT_CONFIG 一致）
DEFAULT_MONTHLY_SALARY = 10000.0
DEFAULT_HOURLY_SALARY = 57.47
DEFAULT_WORK_START = "09:00"
DEFAULT_WORK_END = "18:00"
DEFAULT_LUNCH_START = "12:00"
DEFAULT_LUNCH_END = "13:00"
PAYDAY_RANGE = (1, 31)
REMINDER_INTERVAL_RANGE = (5, 240)  # 分钟


def parse_hhmm(text: object, fallback_min: int) -> int:
    """'09:30' -> 570 分钟；解析失败返回 fallback（与 work_timer.parse_hhmm 一致）。"""
    try:
        h, m = text.strip().split(":")
        h, m = int(h), int(m)
        if 0 <= h < 24 and 0 <= m < 60:
            return h * 60 + m
    except (ValueError, AttributeError):
        pass
    return fallback_min


def _text(value: object) -> str:
    """任意字段值 → 去首尾空白的字符串（None → ""，非字符串转 str）。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _as_dict(value: object) -> dict:
    """子配置字段必须是 dict；否则按空 dict 处理。"""
    return value if isinstance(value, dict) else {}


def _to_float(text: object, fallback: float) -> float:
    """尽力转 float；失败（含 None / 非数字文本）返回 fallback。"""
    try:
        return float(_text(text))
    except (TypeError, ValueError):
        return fallback


def _int_in_range(text: object, low: int, high: int) -> int | None:
    """文本 → [low, high] 内整数；非法 / 越界返回 None。"""
    try:
        value = int(_text(text))
    except (TypeError, ValueError):
        return None
    return value if low <= value <= high else None


def _timeout_seconds(text: object) -> int | None:
    """AI 超时字段：允许 '30' / '30.0' 之类；非法 / 溢出返回 None。"""
    try:
        return int(float(_text(text)))
    except (TypeError, ValueError, OverflowError):
        return None


def _build_ai_config(ai: dict) -> tuple[dict | None, str]:
    """校验并归一化 AI 配置；返回 (ai_cfg, "") 或 (None, 错误文案)。"""
    timeout = _timeout_seconds(
        ai.get("timeout_s", pet_ai.DEFAULT_AI_CONFIG["timeout_s"]))
    if timeout is None:
        return None, "AI 超时请填 5~60 的整数（秒）"
    cfg = pet_ai.clean_ai_config({
        "enabled": bool(ai.get("enabled")),
        "provider": ai.get("provider"),
        "base_url": ai.get("base_url"),
        "model": ai.get("model"),
        "api_key": ai.get("api_key"),
        "timeout_s": timeout,
        "chat_reply_length": ai.get("chat_reply_length"),
    })
    if cfg["base_url"]:
        try:
            pet_ai.validate_base_url(cfg["base_url"])
        except pet_ai.AIError as exc:
            return None, str(exc)
    if cfg["enabled"] and not pet_ai.is_ai_configured(cfg):
        return None, "启用 AI 后请填写模型名和 API Key（本地模型可留空 Key）"
    return cfg, ""


def _build_mind_config(mind: dict) -> tuple[dict | None, str]:
    """校验并归一化桌宠心智配置；返回 (mind_cfg, "") 或 (None, 错误文案)。"""
    defaults = pet_mind.DEFAULT_MIND_CONFIG
    quiet_start = _text(mind.get("quiet_start", defaults["quiet_start"]))
    quiet_end = _text(mind.get("quiet_end", defaults["quiet_end"]))
    if parse_hhmm(quiet_start, -1) < 0 or parse_hhmm(quiet_end, -1) < 0:
        return None, "安静时段请使用 HH:MM，例如 23:00 - 07:00"
    interval = _int_in_range(
        mind.get("thought_interval_s", defaults["thought_interval_s"]),
        pet_mind.THOUGHT_INTERVAL_MIN_S, pet_mind.THOUGHT_INTERVAL_MAX_S)
    if interval is None:
        mins = pet_mind.THOUGHT_INTERVAL_MIN_S
        maxs = pet_mind.THOUGHT_INTERVAL_MAX_S
        return None, f"碎碎念间隔请填 {mins}~{maxs} 的整数（秒）"
    cfg = pet_mind.clean_mind_config({
        "enabled": bool(mind.get("enabled")),
        "ai_heartbeat_enabled": bool(mind.get("ai_heartbeat_enabled")),
        "heartbeat_per_day": mind.get("heartbeat_per_day"),
        "heartbeat_idle_min": mind.get("heartbeat_idle_min"),
        "thought_interval_s": interval,
        "quiet_start": quiet_start,
        "quiet_end": quiet_end,
        "auto_pool_supplement": bool(mind.get("auto_pool_supplement")),
        "pool_cooldown_min": mind.get("pool_cooldown_min"),
    })
    return cfg, ""


def _build_fitting_config(fitting: dict,
                          base: dict | None = None) -> tuple[dict | None, str]:
    """校验并归一化试衣间配置（缺省的后台更新检查字段沿用 base 里的存档值）。"""
    saved = _as_dict(base)
    cfg = fitting_room_client.clean_fitting_config({
        "base_url": fitting.get("base_url"),
        "token": fitting.get("token"),
        "auto_update_check": fitting.get("auto_update_check",
                                         saved.get("auto_update_check")),
        "auto_update_check_hours": fitting.get(
            "auto_update_check_hours", saved.get("auto_update_check_hours")),
    })
    if cfg["base_url"]:
        try:
            cfg["base_url"] = fitting_room_client.validate_base_url(cfg["base_url"])
        except fitting_room_client.FittingRoomError as exc:
            return None, str(exc)
    elif cfg["token"]:
        return None, "填写个人令牌时也需要填写试衣间服务器地址"
    return cfg, ""


def _build_salary(fields: dict) -> tuple[tuple[float, float] | None, str]:
    """校验生效中的薪资（按 pay_mode 判断哪一项生效），并回退另一项存档值。"""
    hourly_mode = _text(fields.get("pay_mode")) == "hourly"
    active_text = _text(fields.get("hourly_salary" if hourly_mode else "monthly_salary"))
    try:
        active = float(active_text)
    except ValueError:
        return None, "生效中的薪资请输入合法数字"
    if active <= 0:
        return None, "生效中的薪资必须大于 0"
    monthly = _to_float(fields.get("monthly_salary"), DEFAULT_MONTHLY_SALARY)
    hourly = _to_float(fields.get("hourly_salary"), DEFAULT_HOURLY_SALARY)
    return (monthly, hourly), ""


def build_new_config(fields: dict, base_cfg: dict) -> tuple[dict | None, str]:
    """把设置字段校验并合并进 base_cfg 的副本。

    成功返回 (new_cfg, "")；失败返回 (None, 错误文案)（第一条校验失败的提示）。
    """
    fields = _as_dict(fields)
    salary, err = _build_salary(fields)
    if salary is None:
        return None, err
    monthly, hourly = salary
    payday = _int_in_range(fields.get("payday"), *PAYDAY_RANGE)
    if payday is None:
        return None, "发薪日请填 1~31 的整数"
    reminder_min = _int_in_range(fields.get("reminder_interval_min"),
                                 *REMINDER_INTERVAL_RANGE)
    if reminder_min is None:
        return None, "健康提醒间隔请填 5~240 的整数（分钟）"
    ai_cfg, err = _build_ai_config(_as_dict(fields.get("ai")))
    if ai_cfg is None:
        return None, err
    mind_cfg, err = _build_mind_config(_as_dict(fields.get("mind")))
    if mind_cfg is None:
        return None, err
    fitting_cfg, err = _build_fitting_config(
        _as_dict(fields.get("fitting_room")),
        _as_dict(_as_dict(base_cfg).get("fitting_room")))
    if fitting_cfg is None:
        return None, err

    new_cfg = dict(_as_dict(base_cfg))
    new_cfg.update({
        "pay_mode": "hourly" if _text(fields.get("pay_mode")) == "hourly"
        else "monthly",
        "monthly_salary": monthly,
        "hourly_salary": hourly,
        "work_start": _text(fields.get("work_start")) or DEFAULT_WORK_START,
        "work_end": _text(fields.get("work_end")) or DEFAULT_WORK_END,
        "lunch_start": _text(fields.get("lunch_start")) or DEFAULT_LUNCH_START,
        "lunch_end": _text(fields.get("lunch_end")) or DEFAULT_LUNCH_END,
        "weekend_mode": "single" if _text(fields.get("weekend_mode")) == "single"
        else "double",
        "rest_day": "sat" if _text(fields.get("rest_day")) == "sat" else "sun",
        "payday": payday,
        "use_holiday_api": bool(fields.get("use_holiday_api")),
        "reminder_enabled": bool(fields.get("reminder_enabled")),
        "reminder_interval_min": reminder_min,
        "ai": ai_cfg,
        "mind": mind_cfg,
        "fitting_room": fitting_cfg,
        "agent_watch": agent_watch.clean_config(fields.get("agent_watch")),
    })
    for key in ("work_start", "work_end", "lunch_start", "lunch_end"):
        if parse_hhmm(new_cfg[key], -1) < 0:
            return None, (f"时间格式不正确：{new_cfg[key]}\n"
                          "请使用 HH:MM，例如 09:30")
    return new_cfg, ""


__all__ = [
    "DEFAULT_MONTHLY_SALARY",
    "DEFAULT_HOURLY_SALARY",
    "DEFAULT_WORK_START",
    "DEFAULT_WORK_END",
    "DEFAULT_LUNCH_START",
    "DEFAULT_LUNCH_END",
    "PAYDAY_RANGE",
    "REMINDER_INTERVAL_RANGE",
    "parse_hhmm",
    "build_new_config",
]