# -*- coding: utf-8 -*-
"""流式回复的打字机节奏：纯数值计算，不依赖 Tk，便于离线单测。

设计目标：
- 出字速度按「目标字/秒」走，不随网络 backlog 忽快忽慢；
- 单次刷新越贵，下一次刷新间隔越长（以慢换流畅）；
- 结束收尾时用更快的追赶快档，避免长回复拖尾过久。
"""

from __future__ import annotations

# 常规刷新间隔；渲染耗时更长时按倍数退避
BASE_INTERVAL_MS = 50
# 缓冲区为空、等待新数据时的轮询间隔
IDLE_INTERVAL_MS = 120
# 单次刷新间隔上限
MAX_INTERVAL_MS = 220

# 常规输出速度（字/秒）与收尾追赶速度
STREAM_CPS = 60
CATCHUP_CPS = 160
# 单次最多吐出多少字，避免一次蹦一大段
MAX_STEP = 24

# 相邻 tick 的实际间隔夹取范围（首 tick / 长时间空闲时不至于异常）
MIN_ELAPSED_MS = 20
MAX_ELAPSED_MS = 250


def typewriter_step(elapsed_ms, backlog: int, done: bool) -> int:
    """按实际经过时间计算本次吐出多少字符。

    ``elapsed_ms`` 是距上一次 tick 的真实耗时（不是计划延时），这样网络
    抖动或渲染卡顿后节奏能自我校正；``done`` 时用收尾快档。
    """
    if backlog <= 0:
        return 0
    cps = CATCHUP_CPS if done else STREAM_CPS
    elapsed = min(MAX_ELAPSED_MS, max(MIN_ELAPSED_MS, float(elapsed_ms)))
    step = int(round(cps * elapsed / 1000.0))
    return max(1, min(int(backlog), MAX_STEP, step))


def next_delay_ms(render_ms) -> int:
    """下一次刷新的间隔：渲染越慢，刷新越稀疏。"""
    cost = max(0.0, float(render_ms))
    return int(round(min(MAX_INTERVAL_MS,
                         max(BASE_INTERVAL_MS, cost * 1.5))))
