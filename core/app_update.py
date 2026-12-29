# -*- coding: utf-8 -*-
"""应用内检查更新：查询 npm registry 上的最新版本（纯标准库，无导入副作用）。

只在用户点击“检查更新”时联网，不在启动时发起任何请求。
"""

import json
import os
import urllib.error
import urllib.request

import version

PACKAGE_NAME = "momoyu"
DEFAULT_REGISTRY = "https://registry.npmjs.org"
ENV_REGISTRY = "WORKTIMER_UPDATE_REGISTRY"


class UpdateError(Exception):
    """检查更新失败（网络、超时、响应异常等）。"""


def registry_base():
    """npm registry 根地址；可用环境变量覆盖为国内镜像或测试地址。"""
    return (os.environ.get(ENV_REGISTRY) or DEFAULT_REGISTRY).rstrip("/")


def latest_version_url(registry=None):
    """拼出 <registry>/<pkg>/latest 地址（scoped 包名会转义 /）。"""
    base = (registry or registry_base()).rstrip("/")
    name = PACKAGE_NAME
    if name.startswith("@"):
        name = name.replace("/", "%2F")
    return f"{base}/{name}/latest"


def parse_version(raw):
    """把版本号解析成可比较的 key；非法格式抛 ValueError。

    支持可选的 v 前缀、构建元数据（+ 后忽略）与预发布段（-alpha.1）。
    主版本段不足三位补 0，因此 1.0 与 1.0.0 相等。
    """
    text = str(raw).strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    text = text.split("+", 1)[0]
    core, _, prerelease = text.partition("-")
    parts = core.split(".")
    if not parts or any(not p.isdigit() for p in parts):
        raise ValueError(f"非法版本号: {raw!r}")
    nums = [int(p) for p in parts]
    while len(nums) < 3:
        nums.append(0)
    if prerelease:
        ids = []
        for ident in prerelease.split("."):
            if not ident:
                raise ValueError(f"非法版本号: {raw!r}")
            ids.append((0, int(ident)) if ident.isdigit() else (1, ident))
        pre_key = (1, tuple(ids))
    else:
        pre_key = (2, ())
    return tuple(nums), pre_key


def is_newer(latest, current):
    """latest 是否比 current 新（语义化版本比较）。"""
    return parse_version(latest) > parse_version(current)


def parse_latest_version(text):
    """从 npm registry /<pkg>/latest 的 JSON 文本中取出 version 字段。"""
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise UpdateError("更新服务返回了无法解析的数据") from exc
    if not isinstance(data, dict):
        raise UpdateError("更新服务返回了无法解析的数据")
    latest = data.get("version")
    if not isinstance(latest, str) or not latest.strip():
        raise UpdateError("更新服务没有返回版本号")
    latest = latest.strip()
    try:
        parse_version(latest)
    except ValueError as exc:
        raise UpdateError(f"更新服务返回的版本号不合法：{latest}") from exc
    return latest


def fetch_latest_version(timeout=3.0):
    """GET npm registry 最新版本；失败一律抛 UpdateError。"""
    url = latest_version_url()
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": f"WorkTimer/{version.APP_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        raise UpdateError(f"检查更新失败：服务返回 HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError("检查更新失败：网络不可用或超时") from exc
    try:
        text = raw.decode("utf-8")
    except (UnicodeDecodeError, AttributeError) as exc:
        raise UpdateError("更新服务返回了无法解析的数据") from exc
    return parse_latest_version(text)
