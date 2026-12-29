# -*- coding: utf-8 -*-
"""桌宠状态机：事实 → 活动状态 → 展示状态（优先级折叠）→ 动作池 / 进入动作 / 台词分组。

设计目标：
- 纯逻辑、确定性映射：同一组事实（工作时段 / 摸鱼 / Agent 联动 / 提醒 / 聊天 / 拖拽 /
  飞行 / 瞌睡 / 趴着）永远得到同一个状态与同一套动作、台词规则，零 AI 开销。
- 不依赖 tkinter / Pillow，也不 import work_timer，可离线单测。
- 非法输入（未知工作时段、未知 Agent 状态、空动作表等）一律回退默认值，不抛异常。
"""

from __future__ import annotations

from dataclasses import dataclass

# 工作时段（由 PayCalculator.state 产出）与新增的「摸鱼」活动状态
WORK_STATES = ("before", "working", "lunch", "after", "rest")
MOYU_STATE = "moyu"

# AI Agent 联动状态（由 agent_state / agent_watch 产出）→ 活动状态名
AGENT_STATES = ("thinking", "working", "waiting", "done")
AGENT_ACTIVITY = {
    "thinking": "agent_thinking",
    "working": "agent_working",
    "waiting": "agent_waiting",
    "done": "agent_done",
}
AGENT_ACTIVITY_STATES = frozenset(AGENT_ACTIVITY.values())

# 全部活动状态：工作时段 + 摸鱼 + 4 个 Agent 联动态
ACTIVITY_STATES = WORK_STATES + (MOYU_STATE,) + tuple(AGENT_ACTIVITY.values())

# 进入这些活动状态时，若桌宠在打瞌睡或趴着会先把它叫起来
WAKE_ACTIVITIES = (MOYU_STATE, "agent_waiting", "agent_done")

# 临时覆盖态：优先级从高到低（拖拽 > 飞行 > 提醒 > 聊天 > 瞌睡 > 趴着）
OVERLAY_PRIORITY = ("dragging", "flying", "reminder", "chat", "asleep", "resting")
OVERLAY_STATES = OVERLAY_PRIORITY

# 桌宠标准动作顺序（右键菜单与随机池共用）
ACTION_ORDER = ("waving", "jumping", "run_right", "run_left",
                "running", "waiting", "review", "failed")

# 可选动作：程序化派生（nod/wiggle/hop/stretch）或试衣间生图（dance/eat/sleep）
# 皮肤真有这些动作才进随机池；不改 ACTION_ORDER / AMBIENT_POOLS（既有测试锁定）
OPTIONAL_ACTIONS = ("nod", "wiggle", "hop", "stretch", "dance", "eat", "sleep")
OPTIONAL_ACTION_WEIGHTS = {
    "before": {"nod": 1, "stretch": 2, "sleep": 2},
    "working": {"nod": 2, "stretch": 1, "wiggle": 1},
    "lunch": {"eat": 3, "nod": 1, "sleep": 1},
    "after": {"hop": 2, "wiggle": 2, "dance": 1},
    "rest": {"stretch": 3, "sleep": 3, "dance": 2},
    "moyu": {"wiggle": 2, "dance": 2, "eat": 2},
    "agent_thinking": {"nod": 1},
    "agent_working": {"hop": 1},
    "agent_waiting": {"nod": 2},
    "agent_done": {"hop": 3, "dance": 2},
}

# 各活动状态的随机动作权重；不在表里的覆盖态没有随机动作
AMBIENT_POOLS = {
    "before": {"waiting": 4, "review": 4},
    "working": {"review": 5, "waiting": 3, "running": 3, "failed": 2},
    "lunch": {"waiting": 4, "review": 4},
    "after": {"waving": 4, "jumping": 4, "review": 2},
    "rest": {"review": 4, "waving": 3, "jumping": 3},
    "moyu": {"review": 5, "running": 3, "waving": 3, "waiting": 2},
    "agent_thinking": {"review": 5, "waiting": 3},
    "agent_working": {"running": 6, "review": 3, "waiting": 2},
    "agent_waiting": {"waving": 5, "jumping": 3},
    "agent_done": {"jumping": 4, "waving": 4, "review": 2},
}
# 皮肤有、但不在当前状态权重表里的动作各占的稀有份数
RARE_ACTION_WEIGHT = 1
# 随机动作的调度间隔（毫秒）与单次持续时长（毫秒）
AMBIENT_INTERVAL_MS = (10000, 25000)
AMBIENT_ACTION_MS = (4000, 7000)

# 进入活动状态时播一次的候选动作（取皮肤第一个真有的）
ENTER_ACTIONS = {
    "moyu": ("review",),
    "lunch": ("waiting",),
    "after": ("jumping", "waving"),
    "agent_thinking": ("review", "waiting"),
    "agent_working": ("running", "review"),
    "agent_waiting": ("waving", "jumping"),
    "agent_done": ("jumping", "waving"),
}
# 活动状态切换时要说一句的台词分组
ENTER_QUOTE_GROUPS = {
    ("working", "moyu"): "moyu",
    ("moyu", "working"): "working",
}
# 这些展示状态下不允许待机闲聊 / 主动冒话
NO_CHATTER_STATES = frozenset({"dragging", "flying", "reminder", "chat", "asleep"})

# 台词分组：工作时段 / 摸鱼 / 公共兜底（从 work_timer.BigFishPet.QUOTES 迁入并新增摸鱼组）
QUOTES = {
    "working": (
        "摸鱼一时爽，一直摸鱼一直爽",
        "老板来了！快切回去！",
        "工资照拿，快乐加倍",
        "我不是在摸鱼，我是在思考人生",
        "今天的砖，明天再搬",
        "嘘——别告诉老板",
        "劳逸结合，效率翻倍",
        "这条鱼，先养着",
        "工位是海，我是自由的鲸",
        "先游一会儿，再搬砖",
        "带薪呼吸，也是福利",
        "摸鱼是打工人的光合作用",
    ),
    "moyu": (
        "嘘——小声摸鱼中",
        "放风交给我，老板来了戳你",
        "这网站不错，我替你记下了",
        "鱼在网上游，你在工位上飘",
        "摸一会儿，就一会儿",
        "带薪冲浪，快乐加倍",
        "莫慌，我看着门口呢",
        "浏览器静音了吗？鱼来检查",
    ),
    "lunch": (
        "午休时间，鱼也要吃饭",
        "吃饱了才有力气摸鱼",
        "午睡十分钟，续命两小时",
        "饭要一口一口吃，鱼要一条一条摸",
        "午休暂停计薪，但快乐不打烊",
        "先干饭，再干活",
        "咕噜——饭点到了",
    ),
    "after": (
        "下班啦，今天也是赚钱的一天",
        "鱼已上岸，明日再战",
        "钱到账了吗？我先游为敬",
        "收工！今天的砖搬得漂亮",
        "下班后的时间，才是自己的",
        "游回海里，明天见",
    ),
    "rest": (
        "休息日，禁止想工作",
        "躺平是正经事",
        "今天不搬砖，只晒太阳",
        "海风很好，班先不上",
        "休息也是生产力",
    ),
    "agent_thinking": (
        "让我想想…",
        "琢磨一下～",
        "思考中，勿扰",
        "脑子转起来了",
    ),
    "agent_working": (
        "埋头干活中…",
        "敲呢敲呢～",
        "别催，在跑啦",
        "正忙，稍等～",
    ),
    "agent_waiting": (
        "有个确认等你点一下～",
        "卡住啦，需要你拍板",
        "等你点头才敢动",
        "喂喂，确认框在等你",
        "确认小窗就在旁边，点一下就行",
        "允许还是拒绝？我帮你摆好啦",
    ),
    "agent_done": (
        "干完啦，去看看结果",
        "搞定！收工看看",
        "这一轮做完啦",
        "交卷啦～",
    ),
    "common": (
        "咕噜咕噜……",
        "要不要一起摸会儿鱼？",
        "海浪很大，摸鱼很小",
        "别太累，鱼也要换气",
        "我在你旁边，慢慢游",
        "喝口水，伸个懒腰吧",
    ),
}


@dataclass(frozen=True)
class PetFacts:
    """状态机输入：当前工作时段、摸鱼检测、Agent 联动状态与各类临时覆盖标记。"""

    work_state: str = "working"
    moyu: bool = False
    reminder: bool = False
    chat: bool = False
    dragging: bool = False
    flying: bool = False
    asleep: bool = False
    resting: bool = False
    agent: str = ""


def normalize_work_state(value: object) -> str:
    """把任意工作时段值归一化到 WORK_STATES；非法 / 空值回退 working。"""
    if isinstance(value, str) and value in WORK_STATES:
        return value
    return "working"


def normalize_agent(value: object) -> str:
    """把任意 Agent 状态值归一化到 AGENT_STATES；非法 / 空值 / 未检测返回空串。"""
    if isinstance(value, str) and value in AGENT_STATES:
        return value
    return ""


def activity_state(facts: PetFacts) -> str:
    """活动状态：Agent 联动状态优先（压过摸鱼与工作时段）；否则 working 时段摸鱼 → moyu。"""
    agent = normalize_agent(getattr(facts, "agent", ""))
    if agent:
        return AGENT_ACTIVITY[agent]
    ws = normalize_work_state(facts.work_state)
    if ws == "working" and facts.moyu:
        return MOYU_STATE
    return ws


def fold_state(facts: PetFacts) -> str:
    """按 OVERLAY_PRIORITY 折叠出展示状态；没有覆盖态时为活动状态。"""
    for overlay in OVERLAY_PRIORITY:
        if getattr(facts, overlay, False):
            return overlay
    return activity_state(facts)


def quote_group(work_state: object, moyu: object = False,
                agent: object = "") -> str:
    """台词分组：Agent 状态优先 → 对应 agent_* 分组；否则 lunch / after / rest 原样；
    working 且摸鱼 → moyu；其余归 working。"""
    agent_state = normalize_agent(agent)
    if agent_state:
        return AGENT_ACTIVITY[agent_state]
    ws = normalize_work_state(work_state)
    if ws in ("lunch", "after", "rest"):
        return ws
    if ws == "working" and bool(moyu):
        return MOYU_STATE
    return "working"


def quote_list(group: str) -> tuple[str, ...]:
    """取某分组的全部台词并并入 common 兜底；未知分组只返回 common。"""
    return tuple(QUOTES.get(group, ())) + tuple(QUOTES.get("common", ()))


def ambient_pool(state: str, actions: object) -> list[str]:
    """按展示状态与皮肤可用动作生成加权随机池。

    不在 AMBIENT_POOLS 里的状态（拖拽 / 飞行 / 提醒 / 聊天 / 瞌睡 / 趴着 / 未知）返回空列表；
    皮肤没有的动作不进池；权重表外的标准动作用 RARE_ACTION_WEIGHT 份。
    """
    weights = AMBIENT_POOLS.get(state)
    if not weights or not isinstance(actions, dict):
        return []
    pool: list[str] = []
    for name in ACTION_ORDER:
        if not actions.get(name):
            continue
        pool.extend([name] * weights.get(name, RARE_ACTION_WEIGHT))
    optional = OPTIONAL_ACTION_WEIGHTS.get(state) or {}
    for name in OPTIONAL_ACTIONS:
        if not actions.get(name):
            continue
        pool.extend([name] * int(optional.get(name, RARE_ACTION_WEIGHT)))
    return pool


def enter_actions(prev: str, state: str) -> tuple[str, ...]:
    """活动状态切换时播一次的候选动作。

    进入 moyu / lunch / after / 4 个 agent_* 状态按 ENTER_ACTIONS 表；任何状态切进
    working（开工 / 午休结束 / 新工作日 / 摸鱼回神）→ waving；同状态或进入 before / rest → 无动作。
    """
    if state == prev:
        return ()
    if state in ENTER_ACTIONS:
        return ENTER_ACTIONS[state]
    if state == "working":
        return ("waving",)
    return ()


def enter_quote_group(prev: str, state: str) -> str | None:
    """活动状态切换时该说的台词分组。

    从非 agent 状态进入 agent_* → 说对应 agent 分组一句；离开 agent 状态（agent_* → 非 agent）
    不冒话；其余沿用 ENTER_QUOTE_GROUPS（进入摸鱼 → moyu；摸鱼回神 → working）。
    """
    if state in AGENT_ACTIVITY_STATES and prev not in AGENT_ACTIVITY_STATES:
        return state
    if prev in AGENT_ACTIVITY_STATES and state not in AGENT_ACTIVITY_STATES:
        return None
    return ENTER_QUOTE_GROUPS.get((prev, state))


def allows_chatter(state: str) -> bool:
    """该展示状态是否允许待机闲聊 / 主动冒话（拖拽 / 飞行 / 提醒 / 聊天 / 瞌睡时不允许）。"""
    return state not in NO_CHATTER_STATES


__all__ = [
    "WORK_STATES",
    "MOYU_STATE",
    "AGENT_STATES",
    "AGENT_ACTIVITY",
    "AGENT_ACTIVITY_STATES",
    "ACTIVITY_STATES",
    "WAKE_ACTIVITIES",
    "OVERLAY_PRIORITY",
    "OVERLAY_STATES",
    "ACTION_ORDER",
    "OPTIONAL_ACTIONS",
    "OPTIONAL_ACTION_WEIGHTS",
    "AMBIENT_POOLS",
    "RARE_ACTION_WEIGHT",
    "AMBIENT_INTERVAL_MS",
    "AMBIENT_ACTION_MS",
    "ENTER_ACTIONS",
    "ENTER_QUOTE_GROUPS",
    "NO_CHATTER_STATES",
    "QUOTES",
    "PetFacts",
    "normalize_work_state",
    "normalize_agent",
    "activity_state",
    "fold_state",
    "quote_group",
    "quote_list",
    "ambient_pool",
    "enter_actions",
    "enter_quote_group",
    "allows_chatter",
]