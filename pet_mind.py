 # -*- coding: utf-8 -*-
"""桌宠心智：心情、精力、好感、内心素材总池与主动说话频率。

纯标准库模块，不依赖 Tk、pet_ai 或任何 IO，便于离线单测。
AI 只负责一次性素材池和极低频心跳；日常行为全部在这里本地决策。
"""

from __future__ import annotations

import copy
import hashlib
import random
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Mapping

MIND_SCHEMA = 4
MIND_VERSION = 4
MIND_CONFIG_VERSION = 6
POOL_SCHEMA = 3
POOL_VERSION = 3
USED_SCHEMA = 1
USED_VERSION = 1

STATES = ("before", "working", "lunch", "after", "rest")
MOODS = ("happy", "curious", "neutral", "sleepy", "sad")

MOOD_MIN, MOOD_MAX = -1.0, 1.0
MOOD_BASELINE = 0.15
MOOD_HALF_LIFE_H = 6.0
ENERGY_HALF_LIFE_H = 4.0
AFFINITY_MAX = 100
AFFINITY_DAILY_GAIN_CAP = 10
AFFINITY_DECAY_PER_DAY = 1
AFFINITY_DECAY_MAX_DAYS = 3

RECENT_SAYS_MAX = 12
RECENT_SAY_CHARS = 60
POOL_LOW_THOUGHTS = 2
POOL_MAX_AGE_DAYS = 30
POOL_MAX_ENTRIES = 400
MIND_USED_MAX_ENTRIES = 400
# 归一化阶段先宽松接收，再统一按 400 条裁剪；避免裁剪前就丢掉最新条目
MAX_THOUGHTS_PER_GROUP = 4096
MAX_THOUGHT_CHARS = 30


@dataclass(frozen=True)
class RateLimits:
    min_gap_s: int
    per_hour: int | None
    per_day: int | None


DEFAULT_MIND_CONFIG = {
    "config_version": MIND_CONFIG_VERSION,
    "enabled": True,
    "ai_heartbeat_enabled": True,   # 默认开，但每天最多 2 次
    "heartbeat_per_day": 2,
    "heartbeat_idle_min": 5,
    "quiet_start": "23:00",
    "quiet_end": "07:00",
    "expressions": True,
    "auto_pool_supplement": True,
    "pool_cooldown_min": 30,
    "thought_interval_s": 60,
}

# 碎碎念（thought）最小间隔：秒，默认 60 保持旧行为
DEFAULT_THOUGHT_INTERVAL_S = 60
THOUGHT_INTERVAL_MIN_S = 10
THOUGHT_INTERVAL_MAX_S = 3600

# 只保留最小间隔：日常说话不再有每小时/每天上限
THOUGHT_LIMITS = RateLimits(min_gap_s=DEFAULT_THOUGHT_INTERVAL_S,
                            per_hour=None, per_day=None)
HEARTBEAT_LIMITS = RateLimits(min_gap_s=3600, per_hour=1, per_day=2)
EXPRESSION_MIN_GAP_S = 120

STATE_MOOD_TARGET = {
    "before": 0.10, "working": 0.05, "lunch": 0.25,
    "after": 0.40, "rest": 0.50,
}
STATE_ENERGY_TARGET = {
    "before": 0.80, "working": 0.55, "lunch": 0.85,
    "after": 0.75, "rest": 0.90,
}
STATE_REACTION = {
    "before": 0.00, "working": -0.03, "lunch": 0.08,
    "after": 0.12, "rest": 0.15,
}
EVENT_EFFECTS = {
    "pet": {"mood": 0.04, "affinity": 1},
    "chat": {"mood": 0.06, "affinity": 2},
    "reminder": {"mood": -0.01, "affinity": 0},
    "heartbeat": {"mood": 0.0, "affinity": 0},
    "thought": {"mood": 0.0, "affinity": 0},
}
MOOD_HINT_TARGET = {
    "happy": 0.55, "curious": 0.30, "neutral": 0.10,
    "sleepy": 0.00, "sad": -0.50,
}
MOOD_EXPRESSION = {
    "happy": {"actions": {"jumping": 4, "waving": 3}, "fx": "hearts"},
    "curious": {"actions": {"review": 4, "waiting": 2}, "fx": "stars"},
    "neutral": {"actions": {}, "fx": "auto"},
    "sleepy": {"actions": {"waiting": 4, "failed": 1}, "fx": "zzz"},
    "sad": {"actions": {"failed": 3, "waiting": 2}, "fx": "sweat"},
}

_STATIC_POOL = {
    "thoughts": {
        "before": ("今天也慢慢来就好。", "先理一理今天要做什么。",
                   "早上好，先喝口水。", "不着急，热身一下。"),
        "working": ("敲一会儿就歇一歇吧。", "我在旁边陪着你。",
                    "这件事做完就奖励自己一下。", "慢慢来，比较快。"),
        "lunch": ("饭要好好吃呀。", "午休就闭眼歇一会儿。",
                  "今天吃点什么呢。", "吃饱了才有力气。"),
        "after": ("今天辛苦啦。", "下班就把工作放一放。",
                  "晚点做点喜欢的事吧。", "今天也算顺利收工。"),
        "rest": ("休息日就好好躺着。", "今天不用想工作。",
                 "晒晒太阳也不错。", "慢一点也没关系。"),
        "common": ("咕噜咕噜……", "别太累呀。", "我一直都在。",
                   "要不要伸个懒腰？", "喝口水再继续吧。",
                   "偶尔发发呆也挺好。"),
    },
}


# ---------------------------------------------------------------- 基础工具

def _clean_text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", value)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "y")
    return default


def _as_int(value: Any, fallback: int, low: int, high: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError):
        number = fallback
    return max(low, min(high, number))


def _as_float(value: Any, fallback: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        number = fallback
    return max(low, min(high, number))


def _iso(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def _parse_date(value: Any):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.strptime(value.strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


# ---------------------------------------------------------------- 配置

def parse_clock_minutes(text: Any, fallback: int) -> int:
    """'07:30' -> 450；非法输入返回 fallback。"""
    if not isinstance(text, str):
        return fallback
    match = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", text)
    if not match:
        return fallback
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return fallback
    return hour * 60 + minute


def clean_mind_config(raw: Any) -> dict[str, Any]:
    """把任意配置整理成完整、类型安全的心智配置。"""
    source = raw if isinstance(raw, Mapping) else {}
    cfg = dict(DEFAULT_MIND_CONFIG)
    cfg["enabled"] = _as_bool(source.get("enabled"), cfg["enabled"])
    cfg["ai_heartbeat_enabled"] = _as_bool(
        source.get("ai_heartbeat_enabled"), cfg["ai_heartbeat_enabled"])
    cfg["expressions"] = _as_bool(
        source.get("expressions"), cfg["expressions"])
    cfg["auto_pool_supplement"] = _as_bool(
        source.get("auto_pool_supplement"), cfg["auto_pool_supplement"])
    cfg["pool_cooldown_min"] = _as_int(
        source.get("pool_cooldown_min"),
        cfg["pool_cooldown_min"], 5, 180)
    cfg["heartbeat_per_day"] = _as_int(
        source.get("heartbeat_per_day"), 2, 0, 10)
    cfg["heartbeat_idle_min"] = _as_int(
        source.get("heartbeat_idle_min"), 5, 1, 60)
    cfg["thought_interval_s"] = _as_int(
        source.get("thought_interval_s"), cfg["thought_interval_s"],
        THOUGHT_INTERVAL_MIN_S, THOUGHT_INTERVAL_MAX_S)
    cfg["config_version"] = MIND_CONFIG_VERSION

    start = parse_clock_minutes(source.get("quiet_start"), 23 * 60)
    end = parse_clock_minutes(source.get("quiet_end"), 7 * 60)
    cfg["quiet_start"] = f"{start // 60:02d}:{start % 60:02d}"
    cfg["quiet_end"] = f"{end // 60:02d}:{end % 60:02d}"
    return cfg


def with_enabled(raw: Any, enabled: bool) -> dict[str, Any]:
    """返回只改动陪伴总开关的完整配置，其余设置保持不变。"""
    cfg = clean_mind_config(raw)
    cfg["enabled"] = bool(enabled)
    return cfg


def is_quiet_time(now: datetime, start_min: int, end_min: int) -> bool:
    if start_min == end_min:
        return False
    current = now.hour * 60 + now.minute
    if start_min < end_min:
        return start_min <= current < end_min
    return current >= start_min or current < end_min


# ---------------------------------------------------------------- 状态

def empty_mind_state(now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    day = now.date().isoformat()
    hour = now.strftime("%Y-%m-%dT%H")
    return {
        "schema": MIND_SCHEMA,
        "version": MIND_VERSION,
        "updated_at": _iso(now),
        "mood": 0.0,
        "energy": 0.7,
        "affinity": 0,
        "streak_days": 0,
        "last_seen_date": day,
        "last_interaction_at": "",
        "recent_says": [],
        "pool_last_at": {name: "" for name in STATES},
        "counters": {
            "day": day, "hour": hour,
            "thoughts_day": 0, "thoughts_hour": 0,
            "heartbeats_day": 0, "heartbeats_hour": 0,
            "pools_day": 0, "pools_hour": 0,
            "affinity_day": 0,
        },
        "last_events": {"thought": "", "heartbeat": "", "pool": ""},
    }


def clean_mind_state(raw: Any, now: datetime | None = None) -> dict[str, Any]:
    """容错读取 mind.json；未知/损坏字段一律回落默认值。"""
    now = now or datetime.now()
    source = raw if isinstance(raw, Mapping) else {}
    state = empty_mind_state(now)
    state["schema"] = MIND_SCHEMA
    state["version"] = MIND_VERSION

    state["updated_at"] = (
        _iso(_parse_iso(source.get("updated_at")) or now))
    state["mood"] = _as_float(source.get("mood"), 0.0, MOOD_MIN, MOOD_MAX)
    state["energy"] = _as_float(source.get("energy"), 0.7, 0.0, 1.0)
    state["affinity"] = _as_int(source.get("affinity"), 0, 0, AFFINITY_MAX)
    state["streak_days"] = _as_int(source.get("streak_days"), 0, 0, 10000)

    seen = _parse_date(source.get("last_seen_date"))
    if seen is not None:
        state["last_seen_date"] = seen.isoformat()
    state["last_interaction_at"] = (
        _iso(_parse_iso(source.get("last_interaction_at")) or now)
        if source.get("last_interaction_at") else "")

    recent = source.get("recent_says")
    if isinstance(recent, (list, tuple)):
        cleaned: list[dict[str, str]] = []
        for item in recent:
            if not isinstance(item, Mapping):
                continue
            text = _clean_text(item.get("text"), RECENT_SAY_CHARS)
            if not text:
                continue
            cleaned.append({
                "text": text,
                "kind": _clean_text(item.get("kind"), 20) or "thought",
                "at": _iso(_parse_iso(item.get("at")) or now),
            })
        state["recent_says"] = cleaned[-RECENT_SAYS_MAX:]

    raw_pool_last = source.get("pool_last_at")
    pool_last = {name: "" for name in STATES}
    if isinstance(raw_pool_last, Mapping):
        for name in STATES:
            parsed = _parse_iso(raw_pool_last.get(name))
            if parsed is not None:
                pool_last[name] = _iso(parsed)
    state["pool_last_at"] = pool_last

    raw_counters = source.get("counters")
    counters = dict(state["counters"])
    if isinstance(raw_counters, Mapping):
        for key in ("day", "hour"):
            text = _clean_text(raw_counters.get(key), 20)
            if text:
                counters[key] = text
        for key in ("thoughts_day", "thoughts_hour",
                    "heartbeats_day", "heartbeats_hour",
                    "pools_day", "pools_hour", "affinity_day"):
            counters[key] = _as_int(
                raw_counters.get(key), counters[key], 0, 100000)
    state["counters"] = counters

    raw_events = source.get("last_events")
    if isinstance(raw_events, Mapping):
        events = dict(state["last_events"])
        for key in ("thought", "heartbeat", "pool"):
            parsed = _parse_iso(raw_events.get(key))
            if parsed is not None:
                events[key] = _iso(parsed)
        state["last_events"] = events
    return state


def _copy(state: Any, now: datetime) -> dict[str, Any]:
    return copy.deepcopy(clean_mind_state(state, now))


def _roll_counters(state: dict, now: datetime) -> None:
    counters = state.setdefault("counters", {})
    day = now.date().isoformat()
    hour = now.strftime("%Y-%m-%dT%H")
    if counters.get("day") != day:
        counters["day"] = day
        counters["thoughts_day"] = 0
        counters["heartbeats_day"] = 0
        counters["pools_day"] = 0
        counters["affinity_day"] = 0
    if counters.get("hour") != hour:
        counters["hour"] = hour
        counters["thoughts_hour"] = 0
        counters["heartbeats_hour"] = 0
        counters["pools_hour"] = 0


def _roll_day(state: dict, now: datetime) -> None:
    """跨天：漏见面的天数扣好感，连续见面累加 streak。"""
    today = now.date()
    last = _parse_date(state.get("last_seen_date"))
    if last is None:
        last = today
    if today > last:
        days = (today - last).days
        missed = max(0, days - 1)
        if missed:
            state["affinity"] = max(
                0, int(state.get("affinity", 0))
                - min(missed, AFFINITY_DECAY_MAX_DAYS)
                * AFFINITY_DECAY_PER_DAY)
        state["streak_days"] = (
            int(state.get("streak_days", 0)) + 1 if days == 1 else 1)
        state.setdefault("counters", {})["affinity_day"] = 0
    state["last_seen_date"] = today.isoformat()


# ---------------------------------------------------------------- 心情

def state_targets(state_name: str, now: datetime | None = None
                  ) -> tuple[float, float]:
    key = state_name if state_name in STATES else "working"
    return STATE_MOOD_TARGET[key], STATE_ENERGY_TARGET[key]


def decay_mind(state: Any, now: datetime, state_name: str) -> dict:
    result = _copy(state, now)
    _roll_day(result, now)
    updated = _parse_iso(result.get("updated_at")) or now
    elapsed_h = max(0.0, min(24 * 30, (now - updated).total_seconds() / 3600))
    mood_target, energy_target = state_targets(state_name, now)
    if elapsed_h > 0:
        mood_alpha = 1 - 0.5 ** (elapsed_h / MOOD_HALF_LIFE_H)
        energy_alpha = 1 - 0.5 ** (elapsed_h / ENERGY_HALF_LIFE_H)
        result["mood"] = _clamp(
            result["mood"] + (mood_target - result["mood"]) * mood_alpha,
            MOOD_MIN, MOOD_MAX)
        result["energy"] = _clamp(
            result["energy"] + (energy_target - result["energy"]) * energy_alpha,
            0.0, 1.0)
    result["updated_at"] = _iso(now)
    return result


def apply_state_change(state: Any, old_state: str, new_state: str,
                       now: datetime) -> dict:
    result = _copy(state, now)
    _roll_day(result, now)
    reaction = STATE_REACTION.get(str(new_state or ""), 0.0)
    result["mood"] = _clamp(result["mood"] + reaction, MOOD_MIN, MOOD_MAX)
    result["updated_at"] = _iso(now)
    return result


def note_event(state: Any, event: str, now: datetime, *,
               state_name: str = "working") -> dict:
    result = _copy(state, now)
    _roll_day(result, now)
    effect = EVENT_EFFECTS.get(str(event or ""))
    if effect:
        result["mood"] = _clamp(
            result["mood"] + float(effect["mood"]), MOOD_MIN, MOOD_MAX)
        gain = int(effect["affinity"])
        if gain > 0:
            counters = result.setdefault("counters", {})
            used = _as_int(counters.get("affinity_day"), 0, 0, AFFINITY_MAX)
            allowed = max(0, AFFINITY_DAILY_GAIN_CAP - used)
            added = min(gain, allowed)
            result["affinity"] = min(
                AFFINITY_MAX, int(result["affinity"]) + added)
            counters["affinity_day"] = used + added
        if event in ("pet", "chat"):
            result["last_interaction_at"] = _iso(now)
    result["updated_at"] = _iso(now)
    return result


def apply_mood_hint(state: Any, mood_name: str, now: datetime) -> dict:
    result = _copy(state, now)
    key = mood_name if mood_name in MOODS else "neutral"
    target = MOOD_HINT_TARGET[key]
    result["mood"] = _clamp(
        result["mood"] + (target - result["mood"]) * 0.5,
        MOOD_MIN, MOOD_MAX)
    if key == "sleepy":
        result["energy"] = _clamp(result["energy"] - 0.15, 0.0, 1.0)
    result["updated_at"] = _iso(now)
    return result


def classify_mood(mood: float, energy: float) -> str:
    if energy < 0.25:
        return "sleepy"
    if mood < -0.30:
        return "sad"
    if mood >= 0.35:
        return "happy"
    if mood >= 0.10:
        return "curious"
    return "neutral"


def expression_for_mood(mood: str, available_actions,
                        rng: random.Random | None = None) -> dict:
    key = mood if mood in MOODS else "neutral"
    spec = MOOD_EXPRESSION[key]
    available = set(available_actions or ())
    weighted: list[str] = []
    for name, weight in spec["actions"].items():
        if name in available:
            weighted += [name] * max(1, int(weight))
    action = (rng or random).choice(weighted) if weighted else None
    return {"mood": key, "action": action, "fx": spec["fx"], "repeat": 1}


MOOD_FACE = {
    "happy": ("smile", "happy"),
    "curious": ("surprised",),
    "neutral": (),
    "sleepy": ("sleepy",),
    "sad": ("sad",),
}


def face_for_mood(mood: str, available_expressions) -> str | None:
    """情绪 -> 皮肤支持的 2.5D 表情名；皮肤没有对应表情时返回 None（保持默认脸）。"""
    key = mood if mood in MOODS else "neutral"
    available = set(available_expressions or ())
    for name in MOOD_FACE.get(key, ()):
        if name in available:
            return name
    return None


# ---------------------------------------------------------------- 素材总池

def normalize_pool(raw: Any, now: datetime | None = None) -> dict[str, Any]:
    """整理总素材池：只保留内心话，并维护 added/used 元数据。"""
    source = raw if isinstance(raw, Mapping) else {}
    generated = _parse_iso(source.get("generated_at"))
    updated = _parse_iso(source.get("updated_at"))
    default_added = generated or updated or now

    thoughts_raw = source.get("thoughts")
    if not isinstance(thoughts_raw, Mapping):
        thoughts_raw = {}
    raw_added = source.get("added")
    if not isinstance(raw_added, Mapping):
        raw_added = {}
    raw_used = source.get("used")
    if not isinstance(raw_used, Mapping):
        raw_used = {}

    thoughts: dict[str, list[str]] = {}
    added: dict[str, str] = {}
    seen_ids: set[str] = set()
    for group in STATES + ("common",):
        value = thoughts_raw.get(group)
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple)):
            value = []
        lines: list[str] = []
        for item in value:
            text = _clean_text(item, MAX_THOUGHT_CHARS)
            if not text:
                continue
            tid = thought_id(text)
            if tid in seen_ids:
                continue
            seen_ids.add(tid)
            lines.append(text)
            parsed = _parse_iso(raw_added.get(tid)) or default_added
            if parsed is not None:
                added[tid] = _iso(parsed)
            if len(lines) >= MAX_THOUGHTS_PER_GROUP:
                break
        thoughts[group] = lines

    used: dict[str, dict[str, Any]] = {}
    for raw_id, value in raw_used.items():
        tid = _clean_text(raw_id, 80)
        if tid not in seen_ids:
            continue
        if isinstance(value, Mapping):
            at = _parse_iso(value.get("at"))
            count = _as_int(value.get("count"), 1, 1, 100000)
        else:
            at = _parse_iso(value)
            count = 1
        at = at or _parse_iso(added.get(tid)) or default_added
        if at is None:
            continue
        used[tid] = {"at": _iso(at), "count": count}

    out: dict[str, Any] = {
        "schema": POOL_SCHEMA,
        "version": POOL_VERSION,
        "model": _clean_text(source.get("model"), 200),
        "generated_at": _iso(generated) if generated is not None else "",
        "updated_at": _iso(updated) if updated is not None else "",
        "thoughts": thoughts,
        "added": {tid: at for tid, at in added.items() if tid in seen_ids},
        "used": used,
        "legacy_consumed_migrated": _as_bool(
            source.get("legacy_consumed_migrated"), False),
    }
    return out


def static_pool() -> dict[str, Any]:
    return normalize_pool(_STATIC_POOL)


def thought_id(text: Any) -> str:
    cleaned = _clean_text(text, MAX_THOUGHT_CHARS)
    return "t-" + hashlib.sha1(cleaned.encode("utf-8")).hexdigest()[:10]


def empty_used(now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    return {
        "schema": USED_SCHEMA,
        "version": USED_VERSION,
        "updated_at": _iso(now),
        "used": {},
    }


def normalize_used(raw: Any, now: datetime | None = None) -> dict[str, Any]:
    """容错整理「已用回收池」；重复项按最新时间/最大次数合并。"""
    now = now or datetime.now()
    source = raw if isinstance(raw, Mapping) else {}
    entries = source.get("used")
    if not isinstance(entries, Mapping):
        entries = {}
    used: dict[str, dict[str, Any]] = {}
    for _raw_id, value in entries.items():
        if not isinstance(value, Mapping):
            continue
        text = _clean_text(value.get("text"), MAX_THOUGHT_CHARS)
        if not text:
            continue
        tid = thought_id(text)
        group = value.get("group")
        if group not in STATES and group != "common":
            group = "common"
        at = _parse_iso(value.get("at")) or now
        count = _as_int(value.get("count"), 1, 1, 100000)
        previous = used.get(tid)
        if previous is None:
            used[tid] = {
                "text": text, "group": group,
                "at": _iso(at), "count": count,
            }
            continue
        previous_at = _parse_iso(previous.get("at"))
        if previous_at is None or at >= previous_at:
            previous["at"] = _iso(at)
            previous["group"] = group
        previous["count"] = max(previous["count"], count)
    return {
        "schema": USED_SCHEMA,
        "version": USED_VERSION,
        "updated_at": _iso(now),
        "used": used,
    }


def prune_used(raw: Any, now: datetime) -> dict[str, Any]:
    """按 30 天 + 400 条裁剪已用池，保留最久未用的内容。"""
    normalized = normalize_used(raw, now=now)
    cutoff = now - timedelta(days=POOL_MAX_AGE_DAYS)
    entries = []
    for tid, value in normalized["used"].items():
        at = _parse_iso(value.get("at"))
        if at is not None and at < cutoff:
            continue
        entries.append((tid, value))
    if len(entries) > MIND_USED_MAX_ENTRIES:
        entries.sort(key=lambda item: (
            _parse_iso(item[1].get("at")) or datetime.min, item[0]))
        entries = entries[:MIND_USED_MAX_ENTRIES]
    out = dict(normalized)
    out["used"] = dict(entries)
    return out


def _used_ids(used: Any) -> set[str]:
    source = used if isinstance(used, Mapping) else {}
    entries = source.get("used")
    if not isinstance(entries, Mapping):
        return set()
    return {str(key) for key in entries}


def _recent_texts(mind: Mapping[str, Any], limit: int = 8) -> list[str]:
    return [str(item.get("text") or "")
            for item in (mind.get("recent_says") or ())][-limit:]


def _all_thought_ids(pool: Mapping[str, Any]) -> set[str]:
    ids: set[str] = set()
    for group in STATES + ("common",):
        for text in (pool.get("thoughts") or {}).get(group, ()):
            ids.add(thought_id(text))
    return ids


def prune_master_pool(pool: Any, now: datetime) -> dict[str, Any]:
    """按 30 天 + 400 条裁剪总池，保留 newest by added。"""
    normalized = normalize_pool(pool, now=now)
    cutoff = now - timedelta(days=POOL_MAX_AGE_DAYS)
    entries: list[tuple[str, str, str, datetime | None]] = []
    for group in STATES + ("common",):
        for text in normalized["thoughts"].get(group, []):
            tid = thought_id(text)
            entries.append((
                group, text, tid, _parse_iso(normalized["added"].get(tid))))

    keep_ids: set[str] = set()
    for _group, _text, tid, added in entries:
        if added is None or added >= cutoff:
            keep_ids.add(tid)
    if len(keep_ids) > POOL_MAX_ENTRIES:
        ordered = sorted(
            (entry for entry in entries if entry[2] in keep_ids),
            key=lambda entry: (entry[3] or datetime.min, entry[2]))
        keep_ids = {entry[2] for entry in ordered[-POOL_MAX_ENTRIES:]}

    thoughts: dict[str, list[str]] = {}
    for group in STATES + ("common",):
        lines: list[str] = []
        for text in normalized["thoughts"].get(group, []):
            tid = thought_id(text)
            if tid in keep_ids and text not in lines:
                lines.append(text)
        thoughts[group] = lines
    out = dict(normalized)
    out["thoughts"] = thoughts
    out["added"] = {
        tid: at for tid, at in normalized["added"].items()
        if tid in keep_ids}
    out["used"] = {
        tid: value for tid, value in normalized["used"].items()
        if tid in keep_ids}
    return out


def merge_pool_batch(current: Any, addition: Any,
                     mind: Mapping[str, Any],
                     now: datetime,
                     used: Any = None) -> dict[str, Any]:
    """把一批 AI 素材并入未用池：跳过重复、刚说过和已用内容。"""
    first = prune_master_pool(current, now)
    second = normalize_pool(addition, now=now)
    recent = set(_recent_texts(mind, 12))
    existing = _all_thought_ids(first)
    used_ids = _used_ids(used)

    thoughts = {group: list(first["thoughts"].get(group, ()))
                for group in STATES + ("common",)}
    added = dict(first["added"])
    for group in STATES + ("common",):
        for text in second["thoughts"].get(group, ()):
            tid = thought_id(text)
            if tid in existing or tid in used_ids or text in recent:
                continue
            thoughts[group].append(text)
            added[tid] = _iso(now)
            existing.add(tid)

    out = dict(first)
    out["thoughts"] = thoughts
    out["added"] = added
    out["generated_at"] = (
        second.get("generated_at") or _iso(now))
    out["updated_at"] = _iso(now)
    if second.get("model"):
        out["model"] = second["model"]
    out["used"] = {}
    return prune_master_pool(out, now)


def _pool_locations(pool: Mapping[str, Any]
                    ) -> dict[str, tuple[str, str]]:
    locations: dict[str, tuple[str, str]] = {}
    for group in STATES + ("common",):
        for text in (pool.get("thoughts") or {}).get(group, ()):
            locations[thought_id(text)] = (group, text)
    return locations


def _drop_pool_text(pool: dict[str, Any], text: str) -> None:
    for group in STATES + ("common",):
        pool["thoughts"][group] = [
            line for line in pool["thoughts"].get(group, ())
            if line != text]
    pool["added"].pop(thought_id(text), None)


def mark_thought_used(pool: Any, used: Any, text: str, now: datetime,
                      group: str | None = None
                      ) -> tuple[dict[str, Any], dict[str, Any]]:
    """把一条心里话从未用池移到已用池；复用时只更新时间和次数。"""
    pool_out = prune_master_pool(pool, now)
    used_out = prune_used(used, now)
    cleaned = _clean_text(text, MAX_THOUGHT_CHARS)
    tid = thought_id(cleaned)
    found = _pool_locations(pool_out).get(tid)
    existing = used_out["used"].get(tid)
    if found is None and existing is None:
        return pool_out, used_out
    if found is not None:
        _drop_pool_text(pool_out, cleaned)
        pool_out["updated_at"] = _iso(now)
    target = group if group in STATES or group == "common" else None
    if target is None:
        target = ((found[0] if found else None)
                  or (existing or {}).get("group") or "common")
    previous_count = int((existing or {}).get("count") or 0)
    used_out["used"][tid] = {
        "text": cleaned,
        "group": target,
        "at": _iso(now),
        "count": min(100000, previous_count + 1),
    }
    used_out["updated_at"] = _iso(now)
    return prune_master_pool(pool_out, now), prune_used(used_out, now)


def migrate_pool_used(pool: Any, used: Any, now: datetime
                      ) -> tuple[dict[str, Any], dict[str, Any]]:
    """把旧池里的 used 映射回文本，迁移到独立的已用池。"""
    pool_out = normalize_pool(pool, now=now)
    used_out = normalize_used(used, now=now)
    legacy = pool_out.get("used") or {}
    locations = _pool_locations(pool_out)
    for raw_id, value in legacy.items():
        tid = _clean_text(raw_id, 80)
        found = locations.get(tid)
        if found is None:
            continue
        group, text = found
        if isinstance(value, Mapping):
            at = _parse_iso(value.get("at"))
            count = _as_int(value.get("count"), 1, 1, 100000)
        else:
            at = _parse_iso(value)
            count = 1
        at = at or _parse_iso(pool_out["added"].get(tid)) or now
        previous = used_out["used"].get(tid)
        if previous is None:
            used_out["used"][tid] = {
                "text": text, "group": group,
                "at": _iso(at), "count": count,
            }
        else:
            previous_at = _parse_iso(previous.get("at"))
            if previous_at is None or at >= previous_at:
                previous["at"] = _iso(at)
                previous["group"] = group
            previous["count"] = max(previous["count"], count)
        _drop_pool_text(pool_out, text)
    pool_out["used"] = {}
    pool_out["updated_at"] = _iso(now)
    used_out["updated_at"] = _iso(now)
    return prune_master_pool(pool_out, now), prune_used(used_out, now)


def migrate_consumed_thoughts(pool: Any, used: Any, consumed: Any,
                              now: datetime
                              ) -> tuple[dict[str, Any], dict[str, Any]]:
    """把旧 mind.json 的 consumed_thoughts 迁移到已用池。"""
    pool_out = prune_master_pool(pool, now)
    used_out = prune_used(used, now)
    locations = _pool_locations(pool_out)
    cutoff = now - timedelta(days=POOL_MAX_AGE_DAYS)
    if isinstance(consumed, Mapping):
        for raw_id, value in consumed.items():
            tid = _clean_text(raw_id, 80)
            at = _parse_iso(value)
            if (not tid or tid not in locations or at is None
                    or at < cutoff or tid in used_out["used"]):
                continue
            group, text = locations[tid]
            used_out["used"][tid] = {
                "text": text, "group": group,
                "at": _iso(at), "count": 1,
            }
            _drop_pool_text(pool_out, text)
    pool_out["legacy_consumed_migrated"] = True
    pool_out["used"] = {}
    pool_out["updated_at"] = _iso(now)
    used_out["updated_at"] = _iso(now)
    return prune_master_pool(pool_out, now), prune_used(used_out, now)


def remove_thoughts_in_used(pool: Any, used: Any, now: datetime
                            ) -> dict[str, Any]:
    """加载时对账：同时出现在两边的句子只保留在已用池。"""
    pool_out = prune_master_pool(pool, now)
    used_ids = set(prune_used(used, now)["used"])
    if not used_ids:
        return pool_out
    for group in STATES + ("common",):
        kept: list[str] = []
        for text in pool_out["thoughts"].get(group, ()):
            if thought_id(text) in used_ids:
                pool_out["added"].pop(thought_id(text), None)
                continue
            kept.append(text)
        pool_out["thoughts"][group] = kept
    return prune_master_pool(pool_out, now)


def restore_used_thoughts(pool: Any, used: Any, now: datetime
                          ) -> tuple[dict[str, Any], dict[str, Any]]:
    """重置用量：把已用句子放回未用池，并清空已用池。"""
    pool_out = prune_master_pool(pool, now)
    used_out = prune_used(used, now)
    known = _all_thought_ids(pool_out)
    for tid, entry in used_out["used"].items():
        text = _clean_text(entry.get("text"), MAX_THOUGHT_CHARS)
        if not text or tid in known:
            continue
        group = entry.get("group")
        if group not in STATES and group != "common":
            group = "common"
        pool_out["thoughts"].setdefault(group, []).append(text)
        pool_out["added"][tid] = _iso(now)
        known.add(tid)
    pool_out["updated_at"] = _iso(now)
    return prune_master_pool(pool_out, now), empty_used(now)


def _is_expired(added: Any, now: datetime | None) -> bool:
    parsed = _parse_iso(added)
    if parsed is None or now is None:
        return False
    return parsed < now - timedelta(days=POOL_MAX_AGE_DAYS)


def select_thought(pool: Any, mind: Mapping[str, Any], state_name: str,
                   rng: random.Random | None = None,
                   now: datetime | None = None) -> str | None:
    normalized = normalize_pool(pool, now=now)
    key = state_name if state_name in STATES else "working"
    texts: list[str] = []
    for text in (normalized["thoughts"].get(key, [])
                 + normalized["thoughts"].get("common", [])):
        tid = thought_id(text)
        if _is_expired(normalized["added"].get(tid), now):
            continue
        if text not in texts:
            texts.append(text)
    if not texts:
        return None
    recent = set(_recent_texts(mind, 8))
    candidates = [text for text in texts if text not in recent]
    if not candidates:
        return None
    return (rng or random).choice(candidates)


def select_recycled_thought(used: Any, mind: Mapping[str, Any],
                            state_name: str,
                            rng: random.Random | None = None,
                            now: datetime | None = None) -> str | None:
    """未用素材耗尽后，从已用池随机复用（排除最近说过的话）。"""
    now = now or datetime.now()
    normalized = prune_used(used, now)
    key = state_name if state_name in STATES else "working"
    entries = [
        (tid, entry) for tid, entry in normalized["used"].items()
        if entry.get("group") in (key, "common")]
    if not entries:
        return None
    recent = set(_recent_texts(mind, 3))
    candidates = [
        item for item in entries if item[1].get("text") not in recent
    ] or entries
    return (rng or random).choice(candidates)[1].get("text") or None


def remaining_thoughts(pool: Any, mind: Mapping[str, Any],
                       state_name: str,
                       now: datetime | None = None) -> int:
    """当前时间段尚未使用的条数；common 有意不计入补充触发。"""
    normalized = normalize_pool(pool, now=now)
    key = state_name if state_name in STATES else "working"
    texts: set[str] = set()
    for text in normalized["thoughts"].get(key, []):
        tid = thought_id(text)
        if _is_expired(normalized["added"].get(tid), now):
            continue
        texts.add(text)
    return len(texts)


def needs_pool_supplement(pool: Any, mind: Mapping[str, Any],
                          state_name: str, now: datetime,
                          cfg: Any) -> bool:
    cleaned = clean_mind_config(cfg)
    if not cleaned["enabled"] or not cleaned["auto_pool_supplement"]:
        return False
    return remaining_thoughts(
        pool, mind, state_name, now=now) <= POOL_LOW_THOUGHTS


# ---------------------------------------------------------------- 频率 / 门控

def rate_limits_for(kind: str, cfg: Any) -> RateLimits:
    cleaned = clean_mind_config(cfg)
    if kind == "heartbeat":
        return RateLimits(
            min_gap_s=HEARTBEAT_LIMITS.min_gap_s,
            per_hour=HEARTBEAT_LIMITS.per_hour,
            per_day=cleaned["heartbeat_per_day"])
    return RateLimits(
        min_gap_s=cleaned["thought_interval_s"],
        per_hour=None, per_day=None)


def min_gap_wait_s(state: dict, kind: str, now: datetime, cfg: Any) -> float:
    """距离最小间隔放行还剩多少秒；无历史记录返回 0。"""
    limits = rate_limits_for(kind, cfg)
    last = _parse_iso((state.get("last_events") or {}).get(kind))
    if last is None:
        return 0.0
    return max(0.0, limits.min_gap_s - (now - last).total_seconds())


def tick_delay_ms(interval_s: int, wait_s: float | None, normal_ms: int,
                  *, lead_ms: int = 300, floor_ms: int = 1000) -> int:
    """下次心智 tick 的延迟：短间隔按期收敛，等待剩余时贴边重试。"""
    delay = min(normal_ms, max(floor_ms, int(interval_s) * 1000 + lead_ms))
    if wait_s is not None:
        delay = min(delay, max(floor_ms, int(wait_s * 1000) + lead_ms))
    return delay


def rate_limit_ok(state: dict, kind: str, now: datetime, cfg: Any) -> bool:
    _roll_counters(state, now)
    limits = rate_limits_for(kind, cfg)
    prefix = {"thought": "thoughts",
              "heartbeat": "heartbeats"}.get(kind)
    if prefix is None:
        return False
    last = _parse_iso((state.get("last_events") or {}).get(kind))
    if last is not None and (now - last).total_seconds() < limits.min_gap_s:
        return False
    counters = state.get("counters") or {}
    if limits.per_hour is not None and _as_int(
            counters.get(f"{prefix}_hour"), 0, 0, 100000) >= limits.per_hour:
        return False
    if limits.per_day is not None and _as_int(
            counters.get(f"{prefix}_day"), 0, 0, 100000) >= limits.per_day:
        return False
    return True


def note_pool_attempt(state: Any, state_name: str, now: datetime) -> dict:
    """记录某个时间段发起过一次素材补充，用于每状态独立冷却。"""
    result = _copy(state, now)
    _roll_day(result, now)
    key = state_name if state_name in STATES else "working"
    result.setdefault("pool_last_at", {})[key] = _iso(now)
    result["updated_at"] = _iso(now)
    return result


def pool_cooldown_ok(state: dict, state_name: str, now: datetime,
                     cfg: Any) -> bool:
    """该时间段是否已过补充冷却；各状态互不影响。"""
    cleaned = clean_mind_config(cfg)
    if not cleaned["enabled"]:
        return False
    key = state_name if state_name in STATES else "working"
    last = _parse_iso((state.get("pool_last_at") or {}).get(key))
    if last is None:
        return True
    return (now - last).total_seconds() >= cleaned["pool_cooldown_min"] * 60


def note_spoken(state: Any, text: str, kind: str, now: datetime, *,
                count: bool = True) -> dict:
    result = _copy(state, now)
    _roll_day(result, now)
    _roll_counters(result, now)
    cleaned = _clean_text(text, RECENT_SAY_CHARS)
    if cleaned:
        result["recent_says"] = (
            list(result["recent_says"])
            + [{"text": cleaned, "kind": str(kind or "thought"),
                "at": _iso(now)}])[-RECENT_SAYS_MAX:]
    counter_key = {"thought": "thoughts", "heartbeat": "heartbeats",
                   "pool": "pools"}.get(kind)
    if counter_key and count:
        counters = result.setdefault("counters", {})
        for suffix in ("_day", "_hour"):
            key = counter_key + suffix
            counters[key] = _as_int(counters.get(key), 0, 0, 100000) + 1
        result.setdefault("last_events", {})[kind] = _iso(now)
    result["updated_at"] = _iso(now)
    return result


def can_proactively_speak(*, hidden: bool = False, modal: bool = False,
                          dragging: bool = False, anim: str = "idle",
                          bubble_visible: bool = False,
                          chat_open: bool = False,
                          reminder_open: bool = False) -> bool:
    if hidden or modal or dragging or bubble_visible:
        return False
    if chat_open or reminder_open:
        return False
    return str(anim or "idle") == "idle"
