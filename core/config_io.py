# -*- coding: utf-8 -*-
"""config_io.py —— 配置文件读写：损坏备份、恢复提示、线程安全原子写。

职责：
    read_config_file：读 JSON 配置，区分正常 / 缺失 / 损坏 / 不可读
    损坏时把原文件改名为 <path>.corrupt 备份，并记下一次性恢复提示
    write_config_file：进程内锁 + 进程专属临时文件 + fsync + os.replace

纯标准库，不依赖 tkinter / Pillow，可离线单测。
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any

# 进程内写锁：WorkDayChecker 后台线程与主线程可能同时写配置
LOCK = threading.RLock()
# 最近一次读取配置损坏时的提示（由 take_notice 取走并清空）
_NOTICE = ""


def corrupt_backup_path(path: str) -> str:
    """损坏配置的备份路径：<path>.corrupt。"""
    return path + ".corrupt"


def read_config_file(path: str) -> tuple[dict[str, Any], str]:
    """读取配置 JSON，返回 (数据, 状态)。

    状态：""=正常，"missing"=文件不存在，"corrupt"=内容损坏（原文件已改名备份，
    并设置恢复提示），"unreadable"=其它读取失败。损坏或不可读时数据为空字典。
    """
    global _NOTICE
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}, "missing"
    except ValueError as exc:
        return _mark_corrupt(path, str(exc))
    except OSError:
        return {}, "unreadable"
    if not isinstance(data, dict):
        return _mark_corrupt(path, "顶层不是对象")
    return data, ""


def _mark_corrupt(path: str, reason: str) -> tuple[dict[str, Any], str]:
    """把损坏配置改名备份并设置一次性恢复提示。"""
    global _NOTICE
    backup = corrupt_backup_path(path)
    try:
        os.replace(path, backup)
    except OSError:
        pass
    _NOTICE = f"配置文件已损坏（{reason}），已备份为 {backup} 并恢复默认设置。"
    return {}, "corrupt"


def take_notice() -> str:
    """取出并清空最近一次配置损坏的恢复提示；没有则返回空串。"""
    global _NOTICE
    notice, _NOTICE = _NOTICE, ""
    return notice


def write_config_file(path: str, data: Any) -> bool:
    """线程安全原子写配置；序列化或写盘失败返回 False，不留下临时文件。"""
    with LOCK:
        try:
            payload = dict(data) if isinstance(data, dict) else data
            text = json.dumps(payload, ensure_ascii=False, indent=2)
        except (TypeError, ValueError, RuntimeError):
            return False
        tmp = f"{path}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
            return True
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False


__all__ = [
    "LOCK", "corrupt_backup_path", "read_config_file", "take_notice",
    "write_config_file",
]
