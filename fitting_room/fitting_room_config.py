# -*- coding: utf-8 -*-
"""fitting_room_config.py —— 试衣间桌宠配置默认值、归一化与环境变量覆盖（纯标准库）。

职责：
    DEFAULT_FITTING_CONFIG：服务器地址 / 个人令牌 / 后台更新检查开关与间隔的默认值
    clean_fitting_config：把缺省 / 手改 / 类型非法的配置归一化回默认值
    effective_config：在归一化配置上叠加 WORKTIMER_FITTING_BASE_URL / WORKTIMER_FITTING_TOKEN
不导入 tkinter / work_timer，导入时不联网；由 fitting_room_client 再导出给界面与测试使用。
"""

from __future__ import annotations

import os
from typing import Any

DEFAULT_BASE_URL = "http://127.0.0.1:8080"      # 默认地址（仅本机 http 调试放行）
ENV_BASE_URL = "WORKTIMER_FITTING_BASE_URL"     # 环境变量：覆盖服务器地址
ENV_TOKEN = "WORKTIMER_FITTING_TOKEN"           # 环境变量：覆盖个人令牌
DEFAULT_FITTING_CONFIG: dict[str, Any] = {
    "base_url": DEFAULT_BASE_URL,
    "token": "",
    "auto_update_check": False,       # 后台定时检查已安装皮肤是否有更新（默认关）
    "auto_update_check_hours": 6,     # 后台检查间隔（小时，1..168）
}
AUTO_UPDATE_CHECK_HOURS_MIN = 1       # 后台检查间隔下限（小时）
AUTO_UPDATE_CHECK_HOURS_MAX = 168     # 后台检查间隔上限（小时）
AUTO_UPDATE_CHECK_HOURS_DEFAULT = 6   # 后台检查间隔默认值（小时）


def _clean_bool(value: Any, default: bool) -> bool:
    """宽松布尔归一化：只接受 bool / 0-1 / 常见字符串，其余回退 default。"""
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


def _clean_hours(value: Any,
                 default: int = AUTO_UPDATE_CHECK_HOURS_DEFAULT) -> int:
    """后台检查间隔小时数：夹到 1..168；布尔 / 非数值 / 非有限值回退 default。"""
    if isinstance(value, bool):
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if num != num or num in (float("inf"), float("-inf")):
        return default
    hours = int(num)
    return max(AUTO_UPDATE_CHECK_HOURS_MIN, min(AUTO_UPDATE_CHECK_HOURS_MAX, hours))


def clean_fitting_config(raw: Any) -> dict[str, Any]:
    """把（可能缺省/手改的）配置整理成 {base_url, token, auto_update_check, auto_update_check_hours}。"""
    cfg = dict(DEFAULT_FITTING_CONFIG)
    if not isinstance(raw, dict):
        return cfg
    if "base_url" in raw:
        base = raw.get("base_url")
        if isinstance(base, str):
            cfg["base_url"] = base.strip().rstrip("/")
    token = raw.get("token")
    if isinstance(token, str):
        cfg["token"] = token.strip()
    cfg["auto_update_check"] = _clean_bool(
        raw.get("auto_update_check"), DEFAULT_FITTING_CONFIG["auto_update_check"])
    cfg["auto_update_check_hours"] = _clean_hours(
        raw.get("auto_update_check_hours"),
        DEFAULT_FITTING_CONFIG["auto_update_check_hours"])
    return cfg


def effective_config(raw: Any) -> dict[str, Any]:
    """配置 + 环境变量覆盖：方便桌面快捷方式/脚本注入，不必把令牌写进文件。"""
    cfg = clean_fitting_config(raw)
    env_base = os.environ.get(ENV_BASE_URL)
    if env_base and env_base.strip():
        cfg["base_url"] = env_base.strip().rstrip("/")
    env_token = os.environ.get(ENV_TOKEN)
    if env_token and env_token.strip():
        cfg["token"] = env_token.strip()
    return cfg


__all__ = [
    "DEFAULT_BASE_URL", "ENV_BASE_URL", "ENV_TOKEN", "DEFAULT_FITTING_CONFIG",
    "AUTO_UPDATE_CHECK_HOURS_MIN", "AUTO_UPDATE_CHECK_HOURS_MAX",
    "AUTO_UPDATE_CHECK_HOURS_DEFAULT", "clean_fitting_config",
    "effective_config",
]