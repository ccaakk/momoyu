# -*- coding: utf-8 -*-
"""WorkTimer —— 上班计时赚钱悬浮小工具

实时显示：今日已工作时长、已赚金额、距下班时间。
支持月薪/时薪折算、扣除午休、节假日 API 自动判断工作日。
配置保存在 exe（或脚本）同目录的 worktimer_config.json。
"""

import calendar
import io
import json
import os
import queue
import random
import sys
import threading
import time
import tkinter as tk
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from tkinter import messagebox, ttk

petdex = None             # 桌宠库依赖 Pillow，延迟到首次打开桌宠库时再导入

import app_update         # 应用内检查更新（纯标准库，仅点击时联网）
import chat_theme         # 聊天界面双主题调色板（纯数据）
import chat_view          # 聊天气泡视图（可选功能，纯 Tk）
import config_io          # 配置读写：损坏备份 / 原子写（纯标准库）
import crash_log          # 未捕获异常写本地日志（纯标准库）
import fitting_room_client  # 试衣间桌宠客户端（纯标准库，仅用户操作时联网）
import fitting_room_dialog  # 试衣间桌宠窗口（Tk）
import pet_ai             # 可选 AI 接入；纯标准库，无网络副作用
import pet_mind           # 桌宠心智：心情/好感/内心台词调度（纯逻辑）
import pet_motion         # 桌宠桌面物理：甩抛/弹弓/趴着/打瞌睡/位置记忆（不依赖 Tk）
import pet_state          # 桌宠状态机：时段/摸鱼/提醒/聊天/拖拽折叠 + 动作池与台词分组（纯逻辑）
import pet_open           # 打开桌宠：同步 / 占位异步加载（不依赖 Tk）
import pet_zoom           # 桌宠缩放纯函数 / 滚轮钩子（纯标准库）
import single_instance    # Windows 单实例互斥（纯标准库）
import skin_switch        # 桌宠切皮肤：后台加载 + 原地换皮（不依赖 Tk）
import stream_pacing      # 流式打字机节奏（纯数值，无 Tk）
import version            # 应用版本号（唯一来源）
import zoom_preview       # 桌宠缩放预览缓存（Pillow，不依赖 Tk）


def rr_points(x1, y1, x2, y2, r):
    """圆角矩形多边形的点集（配合 create_polygon(smooth=True) 使用）。"""
    return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]

# ---------------------------------------------------------------- 基础工具

def app_dir():
    """exe 模式取 exe 所在目录，脚本模式取脚本所在目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


MOYU_SITE_TITLE = "摸鱼导航"   # moyu.games 页面标题的识别子串


def foreground_title() -> str | None:
    """当前前台窗口标题；非 Windows / 失败返回 None。"""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        buf = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
        user32.GetWindowTextW(hwnd, buf, buf._length_)
        return buf.value
    except Exception:
        return None


CONFIG_PATH = (os.environ.get("WORKTIMER_CONFIG_PATH")
               or os.path.join(app_dir(), "worktimer_config.json"))

DEFAULT_CONFIG = {
    "pay_mode": "monthly",        # monthly=月薪折算 / hourly=时薪
    "monthly_salary": 10000.0,
    "hourly_salary": 57.47,
    "work_start": "09:00",
    "work_end": "18:00",
    "lunch_start": "12:00",
    "lunch_end": "13:00",
    "weekend_mode": "double",     # double=双休 / single=单休
    "rest_day": "sun",            # 单休时的休息日: sun=周日休 / sat=周六休
    "payday": 15,                 # 每月发薪日（1~31，小月自动取月末）
    "use_holiday_api": True,
    "win_x": None,                # 悬浮窗位置，None=默认屏幕位置
    "win_y": None,
    "dock_edge": "",              # 悬浮窗贴边："" / "left" / "right"
    "holiday_cache": {},          # {"2026-11-11": true/false}，API 结果按日期缓存
    # 提成记录（按笔存储、按日期归属月份）：
    # [{"date": "2026-11-12", "amount": 500.0, "note": "某单"}]
    "commissions": [],
    "pet_skin": "",               # 选中的桌宠目录名；空 = 内置 assets/girl
    "pet_scale": 100,             # 桌宠缩放百分比（50~400，10 的倍数）
    "pet_x": None,                # 桌宠位置（上次松手/落地）；None=默认放主窗旁
    "pet_y": None,
    "chat_theme": "dark",         # 聊天窗口主题：dark / light
    # 健康提醒（仅工作时段生效；下次提醒时间等运行时状态不入库）
    "reminder_enabled": True,
    "reminder_interval_min": 60,  # 分钟，5~240
    # 可选 AI 接入（OpenAI 兼容）；enabled=False 时完全不发请求
    "ai": dict(pet_ai.DEFAULT_AI_CONFIG),
    # 试衣间桌宠（可选）：在网页「桌宠」页生成个人令牌后填入；token 为空不启用
    "fitting_room": dict(fitting_room_client.DEFAULT_FITTING_CONFIG),
    # 桌宠心智：心情/好感/内心独白；大部分行为零 token
    "mind": dict(pet_mind.DEFAULT_MIND_CONFIG),
}

# 健康提醒文案：每次随机挑一条
REMINDER_TIPS = (
    "起来走动一下，去趟洗手间吧～",
    "该喝水啦，接杯温水，别等渴了才喝。",
    "站起来伸个懒腰，活动一下肩颈。",
    "看屏幕太久了，望望远处，让眼睛休息 20 秒。",
    "转转脖子、耸耸肩，放松一下肩颈。",
    "坐久了腰会抗议，起身走两分钟吧。",
    "深呼吸几次，给大脑补点氧。",
    "吃点水果或坚果，补充点能量。",
    "手腕转转、手指张合，预防鼠标手。",
    "看看窗外的远处，顺便多眨几下眼。",
)
REMINDER_SNOOZE_MIN = 5


def _clean_commissions(raw):
    """过滤非法提成记录：date 可解析、amount > 0；结果按日期升序。"""
    out = []
    for rec in raw:
        if not isinstance(rec, dict):
            continue
        try:
            datetime.strptime(str(rec.get("date", "")), "%Y-%m-%d")
            amount = float(rec.get("amount"))
        except (ValueError, TypeError):
            continue
        if amount <= 0:
            continue
        out.append({"date": str(rec["date"]), "amount": amount,
                    "note": str(rec.get("note", ""))})
    out.sort(key=lambda r: r["date"])
    return out


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    cfg["commissions"] = []   # 不共享 DEFAULT_CONFIG 里的可变默认值
    data, _status = config_io.read_config_file(CONFIG_PATH)  # 损坏会备份并记提示
    cfg.update({k: v for k, v in data.items()
                if k not in ("holiday_cache", "commissions")})
    cache = data.get("holiday_cache")
    if isinstance(cache, dict):
        cfg["holiday_cache"] = cache
    raw_bonus = data.get("commissions")
    if isinstance(raw_bonus, list):
        cfg["commissions"] = _clean_commissions(raw_bonus)
    # 容忍旧配置/手改配置里的非法提醒参数
    cfg["reminder_enabled"] = bool(cfg.get("reminder_enabled", True))
    try:
        interval = int(cfg.get("reminder_interval_min", 60))
    except (TypeError, ValueError):
        interval = 60
    cfg["reminder_interval_min"] = max(5, min(240, interval))
    # AI 配置允许缺省/手改错误类型，统一整理成完整结构
    cfg["ai"] = pet_ai.clean_ai_config(cfg.get("ai"))
    cfg["fitting_room"] = fitting_room_client.clean_fitting_config(
        cfg.get("fitting_room"))
    cfg["mind"] = pet_mind.clean_mind_config(cfg.get("mind"))
    cfg["chat_theme"] = chat_theme.normalize_theme_name(cfg.get("chat_theme"))
    cfg["dock_edge"] = validate_dock_edge(cfg.get("dock_edge"))
    cfg["pet_scale"] = pet_zoom.normalize_percent(cfg.get("pet_scale"))
    return cfg


def save_config(cfg) -> bool:
    return config_io.write_config_file(CONFIG_PATH, cfg)


def parse_hhmm(text, fallback_min):
    """'09:30' -> 570 分钟；解析失败返回 fallback。"""
    try:
        h, m = text.strip().split(":")
        h, m = int(h), int(m)
        if 0 <= h < 24 and 0 <= m < 60:
            return h * 60 + m
    except (ValueError, AttributeError):
        pass
    return fallback_min


# ---------------------------------------------------------------- 工作日判断

def days_per_month(weekend_mode):
    """月计薪天数：双休 21.75 / 单休 26.08。"""
    rest_per_week = 1 if weekend_mode == "single" else 2
    return (365 - 52 * rest_per_week) / 12


def next_payday(today, payday):
    """返回 (下次发薪日 date, 距今天数)；今天就是发薪日时返回 (today, 0)。"""
    payday = max(1, min(31, int(payday)))
    y, m = today.year, today.month
    day = min(payday, calendar.monthrange(y, m)[1])
    d = date(y, m, day)
    if d < today:  # 本月已过，取下一月（跨年）
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        d = date(y, m, min(payday, calendar.monthrange(y, m)[1]))
    return d, (d - today).days


class WorkDayChecker:
    """优先节假日 API，失败回退周末判断；API 原始结果按日期缓存。"""

    API_URL = "https://timor.tech/api/holiday/info/{}"

    def __init__(self, cfg):
        self.cfg = cfg
        self._lock = threading.Lock()
        self._pending = set()  # 正在后台查询的日期，避免每秒重复发请求

    def _single_mode(self):
        return self.cfg.get("weekend_mode") == "single"

    def _rest_weekday(self):
        """单休时的休息日：sat=周六(5) / sun=周日(6)。"""
        return 5 if self.cfg.get("rest_day") == "sat" else 6

    def _weekend_fallback(self, day):
        """无 API 数据时的兜底：双休周六日休，单休仅休息配置的那一天。"""
        if self._single_mode():
            return day.weekday() != self._rest_weekday()
        return day.weekday() < 5

    @staticmethod
    def _decide(day, api_type, single, rest_weekday=6):
        """结合休息制度解读 API type。无法判断时返回 None。
        type: 0=工作日, 1=周末, 2=节假日, 3=调休补班"""
        if api_type == 2:
            return False  # 法定节假日，单休双休都休息
        if api_type in (0, 3):
            return True
        if api_type == 1:
            # API 判为周末：单休时除配置的休息日外另一个周末日算上班
            return bool(single and day.weekday() != rest_weekday)
        return None

    def is_workday(self, day):
        """同步快速判断：命中缓存直接返回，否则先按周末兜底并异步拉 API。"""
        key = day.isoformat()
        single = self._single_mode()
        rest_wd = self._rest_weekday()
        with self._lock:
            cached = self.cfg.get("holiday_cache", {}).get(key)
        if isinstance(cached, bool):
            return cached  # 兼容旧版缓存（直接存布尔）
        if cached is not None:
            result = self._decide(day, cached, single, rest_wd)
            if result is not None:
                return result
        elif self.cfg.get("use_holiday_api"):
            with self._lock:
                if key not in self._pending:
                    self._pending.add(key)
                    threading.Thread(target=self._fetch, args=(day, key), daemon=True).start()
        return self._weekend_fallback(day)

    def _fetch(self, day, key):
        try:
            req = urllib.request.Request(
                self.API_URL.format(key),
                headers={"User-Agent": "WorkTimer/1.0"},
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            t = data.get("type", {}).get("type")
            if t is None:
                return
            with self._lock:
                self.cfg.setdefault("holiday_cache", {})[key] = int(t)
                # 缓存最多留 400 条，避免无限膨胀
                if len(self.cfg["holiday_cache"]) > 400:
                    for k in sorted(self.cfg["holiday_cache"])[:-400]:
                        self.cfg["holiday_cache"].pop(k, None)
                save_config(self.cfg)
        except (OSError, ValueError):
            pass  # 网络失败：保持周末兜底结果，当天不再重试
        finally:
            with self._lock:
                self._pending.discard(key)


# ---------------------------------------------------------------- 计薪逻辑

class PayCalculator:
    def __init__(self, cfg):
        self.cfg = cfg
        self.reload()

    def reload(self):
        c = self.cfg
        self.start = parse_hhmm(c["work_start"], 9 * 60)
        self.end = parse_hhmm(c["work_end"], 18 * 60)
        self.l1 = parse_hhmm(c["lunch_start"], 12 * 60)
        self.l2 = parse_hhmm(c["lunch_end"], 13 * 60)
        if self.end <= self.start:
            self.end = self.start + 8 * 60
        if self.l2 <= self.l1:
            self.l1 = self.l2 = -1  # 午休无效 -> 全程计薪
        # 每秒收益：月薪按实际每日工作时长折算，不写死 8 小时；
        # 配置异常导致净工作时长 <= 0 时回退标准 8 小时
        daily_hours = self.day_work_minutes() / 60
        if daily_hours <= 0:
            daily_hours = 8.0
        # 每秒收益：月薪按实际每日工作时长 + 休息制度折算
        if c["pay_mode"] == "hourly":
            rate_hour = max(float(c["hourly_salary"] or 0), 0)
        else:
            monthly = max(float(c["monthly_salary"] or 0), 0)
            rate_hour = monthly / days_per_month(c.get("weekend_mode")) / daily_hours
        self.rate_per_second = rate_hour / 3600

    @staticmethod
    def _overlap_minutes(a, b, l1, l2):
        """[a,b) 与午休 [l1,l2) 的重叠分钟数。"""
        if l1 < 0:
            return 0
        return max(0, min(b, l2) - max(a, l1))

    def day_work_minutes(self):
        """全天净工作分钟数。"""
        return (self.end - self.start) - self._overlap_minutes(self.start, self.end, self.l1, self.l2)

    def daily_pay(self):
        """一个完整工作日的收入。"""
        return self.day_work_minutes() * 60 * self.rate_per_second

    def worked_minutes(self, now_min):
        """截至 now_min 已累计的净工作分钟数。"""
        if now_min <= self.start:
            return 0
        b = min(now_min, self.end)
        return (b - self.start) - self._overlap_minutes(self.start, b, self.l1, self.l2)

    def remaining_minutes(self, now_min):
        """距下班分钟数；午休期间倒计时冻结。"""
        if now_min <= self.start:
            return self.day_work_minutes()
        if self.l1 >= 0 and self.l1 <= now_min < self.l2:
            now_min = self.l2
        return max(0, self.end - now_min)

    def state(self, now_min, workday):
        """返回 (状态, 是否计薪中)。"""
        if not workday:
            return "rest", False
        if now_min < self.start:
            return "before", False
        if self.l1 >= 0 and self.l1 <= now_min < self.l2:
            return "lunch", False
        if now_min >= self.end:
            return "after", False
        return "working", True


def fmt_hms(total_seconds):
    total_seconds = max(0, int(total_seconds))
    h, rest = divmod(total_seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}小时{m:02d}分{s:02d}秒"


def fmt_hm(total_seconds):
    total_seconds = max(0, int(total_seconds))
    h, rest = divmod(total_seconds, 3600)
    m = rest // 60
    if h:
        return f"{h}小时{m:02d}分"
    return f"{m}分钟"


# ---------------------------------------------------------------- 悬浮主窗

MAGIC = "#010203"     # 透明魔法色（root 透明区）
CARD = "#191e26"      # 卡片底色
BORDER = "#2c3442"    # 卡片描边
TROUGH = "#252b35"    # 进度条槽
BG = "#20242c"        # 设置窗口底色
FG = "#e8eaed"
ACCENT = "#4fc3f7"
GREEN = "#6ee7a0"
ORANGE = "#ffb74d"
PURPLE = "#b39ddb"
BLUE = "#64b5f6"
GRAY = "#8b93a1"

ALPHA_NORMAL = 0.88
ALPHA_HOVER = 1.0
ALPHA_HIDDEN = 0.08

WT, HT = 340, 258     # 悬浮窗尺寸

# 贴边收缩（左右边缘）：收起=整窗平移出屏，只露一条不透明“把手”
DOCK_SLIVER = 6             # 收起后露出的边条宽度（px）
DOCK_SNAP_THRESHOLD = 20    # 松手时距边缘多少 px 内判定贴边
DOCK_MIN_VISIBLE = 40       # 收起时边条至少可见高度（px，防被任务栏盖住）
DOCK_RECOLLAPSE_MS = 1200   # 悬停展开后，指针移开多久自动收回


def validate_dock_edge(value):
    """把配置值规范成 "" / "left" / "right"；其它一律视为未贴边。"""
    text = str(value or "").strip().lower()
    return text if text in ("left", "right") else ""


def snap_edge(x, win_w, screen_w, threshold):
    """松手位置是否贴近左/右边缘；两侧都超阈值时取更近的一边。"""
    x, win_w, screen_w = int(x), int(win_w), int(screen_w)
    left = max(0, x)
    right = max(0, screen_w - (x + win_w))
    if left <= threshold and left <= right:
        return "left"
    if right <= threshold and right < left:
        return "right"
    return None


def collapsed_geometry(edge, y, win_w, win_h, screen_w, screen_h,
                       sliver, min_visible):
    """贴边收起后的窗口位置：只平移出屏，不改尺寸。"""
    if edge == "left":
        x = -(int(win_w) - int(sliver))
    else:
        x = int(screen_w) - int(sliver)
    if y is None:
        y = 0
    y = max(0, min(int(y), int(screen_h) - int(min_visible)))
    return x, y


def expanded_x(edge, screen_w, win_w):
    """贴边状态下展开后的窗口 x。"""
    if edge == "left":
        return 0
    return int(screen_w) - int(win_w)


def clamp_window_pos(x, y, w, h, sw, sh, overshoot=10):
    """未贴边窗口位置的边界钳制（允许少量出屏，与原启动逻辑一致）。"""
    return (max(0, min(int(x), int(sw) - int(w) + int(overshoot))),
            max(0, min(int(y), int(sh) - int(h) + int(overshoot))))


def user_idle_seconds() -> int:
    """距离最后一次键鼠输入的秒数；非 Windows 或失败时返回 0（宁可不发心跳）。"""
    if not sys.platform.startswith("win"):
        return 0
    try:
        import ctypes

        class _LastInputInfo(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint),
                        ("dwTime", ctypes.c_uint)]

        info = _LastInputInfo()
        info.cbSize = ctypes.sizeof(_LastInputInfo)
        user32 = ctypes.windll.user32
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return 0
        kernel32 = ctypes.windll.kernel32
        kernel32.GetTickCount.restype = ctypes.c_uint
        now_ticks = int(kernel32.GetTickCount())
        # 32 位 tick 约 49.7 天回绕一次，用无符号差值处理
        elapsed = (now_ticks - int(info.dwTime)) & 0xFFFFFFFF
        if elapsed > 0x7FFFFFFF:
            return 0
        return elapsed // 1000
    except Exception:
        return 0


def pet_window_open(app):
    """桌宠窗口是否已打开且未关闭（用于 UI 可用性判断）。"""
    pet = getattr(app, "pet", None)
    return pet is not None and not getattr(pet, "_closed", True)


def pet_is_live(app, pet):
    """异步回调归属校验：实例未关闭，且仍是 app 当前持有的桌宠。

    BigFishPet.__init__ 内的 _maybe_auto_pool 会先于 ``app.pet = ...`` 执行，
    此时 owner 为 None，按存活处理；真正发请求前还会再校验一次。
    """
    if pet is None or getattr(pet, "_closed", True):
        return False
    owner = getattr(app, "pet", None)
    return owner is None or owner is pet


class FloatingWindow:
    def __init__(self, root):
        self.root = root
        self.cfg = load_config()
        notice = config_io.take_notice()   # 配置损坏恢复提示（只弹一次）
        if notice:
            self.root.after(300, lambda: messagebox.showwarning(
                "WorkTimer", notice, parent=self.root))
        self.checker = WorkDayChecker(self.cfg)
        self.calc = PayCalculator(self.cfg)
        self.hidden = False
        self._drag_from = None
        self._drag_moved = False
        self.dock_edge = validate_dock_edge(self.cfg.get("dock_edge"))
        self.dock_expanded = False             # 贴边后是否处于悬停展开态
        self._dock_recollapse_id = None        # 自动收回定时器
        self._dock_handles = {}                # edge -> (背景, 箭头) 画布项
        self._dock_expand_at = None            # 按下把手触发展开的时间戳
        self._month_cache_date = None   # 本月已过工作日数的缓存日期
        self._month_past_days = 0       # 本月 1 号 ~ 昨天的工作日数
        self.moyu_active = False        # 正在看摸鱼网站（前台窗口监测）
        self.pet = None                 # 大肥鱼桌宠
        self._icon_kind = None          # 当前状态图标类型（避免每秒重画）
        self._icon_photo = None         # 状态栏迷你图标（必须持有引用）
        self._last_state = "working"    # 最近一次状态，用于挑选摸鱼语录
        self.pet_skin = None            # 当前桌宠皮肤（图片女孩或鱼兜底）
        self._skin_warned = False       # 素材缺失提示只弹一次
        self._skin_switch = None        # 切皮肤会话（懒创建，见 apply_skin）
        self._pet_opener = None         # 打开桌宠会话（懒创建，见 toggle_pet）

        # 健康提醒（运行时状态，不写入配置）
        self._reminder_dialog = None     # 当前提醒弹窗，保证同时只有一个
        self._reminder_next = None       # 下次触发的 datetime
        self._reminder_last_state = None # 上一 tick 的工作状态
        self._reminder_last_tip = None   # 避免连续重复文案

        self._build_window()
        self._build_menu()
        self._tick()
        if sys.platform == "win32":
            self._moyu_watch()

    # ---- 窗口 ----
    def _build_window(self):
        r = self.root
        r.title("WorkTimer")
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.attributes("-alpha", ALPHA_NORMAL)
        r.configure(bg=MAGIC)  # 魔法色区域透明，露出卡片圆角
        r.attributes("-transparentcolor", MAGIC)
        r.geometry(f"{WT}x{HT}")

        x, y = self.cfg.get("win_x"), self.cfg.get("win_y")
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        if x is None:
            x = sw - 360
        if y is None:
            y = 80
        if self.dock_edge:
            # 贴边启动：直接收在边上，绕过普通位置的出屏钳制
            x, y = collapsed_geometry(self.dock_edge, y, WT, HT, sw, sh,
                                      DOCK_SLIVER, DOCK_MIN_VISIBLE)
        else:
            x, y = clamp_window_pos(x, y, WT, HT, sw, sh)
        r.geometry(f"{WT}x{HT}+{x}+{y}")

        self.cv = tk.Canvas(r, width=WT, height=HT, bg=MAGIC,
                            highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)

        # 卡片底 + 圆角描边
        self._round_rect(1, 1, WT - 1, HT - 1, 14, fill=CARD, outline=BORDER)

        # 顶行：日期（左）  状态图标+状态（右）；图标由 _set_icon 按状态动态绘制
        self.it_date = self.cv.create_text(18, 24, anchor="w", text="",
                                           font=("Microsoft YaHei UI", 9), fill=GRAY)
        self.it_state = self.cv.create_text(WT - 88, 24, anchor="e", text="",
                                            font=("Microsoft YaHei UI", 9, "bold"), fill=GREEN)

        # 金额区
        self.it_earn_lbl = self.cv.create_text(18, 50, anchor="w", text="今日已赚",
                                               font=("Microsoft YaHei UI", 8), fill=GRAY)
        self.it_earn = self.cv.create_text(18, 80, anchor="w", text="",
                                           font=("Microsoft YaHei UI", 22, "bold"), fill=GREEN)

        # 两列统计（第一行：时间）
        self.it_l1_lbl = self.cv.create_text(18, 118, anchor="w", text="已工作",
                                             font=("Microsoft YaHei UI", 8), fill=GRAY)
        self.it_l1_val = self.cv.create_text(18, 136, anchor="w", text="",
                                             font=("Microsoft YaHei UI", 11), fill=FG)
        self.it_l2_lbl = self.cv.create_text(178, 118, anchor="w", text="距下班",
                                             font=("Microsoft YaHei UI", 8), fill=GRAY)
        self.it_l2_val = self.cv.create_text(178, 136, anchor="w", text="",
                                             font=("Microsoft YaHei UI", 11), fill=FG)

        # 分割线 + 两列统计（第二行：发薪/月累计）
        self.it_sep = self.cv.create_line(18, 154, WT - 18, 154, fill=TROUGH)
        self.it_l3_lbl = self.cv.create_text(18, 174, anchor="w", text="距发薪日",
                                             font=("Microsoft YaHei UI", 8), fill=GRAY)
        self.it_l3_val = self.cv.create_text(18, 192, anchor="w", text="",
                                             font=("Microsoft YaHei UI", 11), fill=ACCENT)
        self.it_l4_lbl = self.cv.create_text(178, 174, anchor="w", text="本月累计",
                                             font=("Microsoft YaHei UI", 8), fill=GRAY)
        self.it_l4_val = self.cv.create_text(178, 192, anchor="w", text="",
                                             font=("Microsoft YaHei UI", 11), fill=GREEN)

        # 圆角进度条
        self._bar_x1, self._bar_y1, self._bar_h = 18, 220, 7
        self.it_trough = self._round_rect(18, 220, WT - 18, 227, 3, fill=TROUGH, outline="")
        self.it_bar = self._round_rect(18, 220, 20, 227, 3, fill=ACCENT, outline="")
        self.it_pct = self.cv.create_text(18, 241, anchor="w", text="",
                                          font=("Microsoft YaHei UI", 8), fill=GRAY)

        # 桌宠按钮（右上，圆角胶囊）：开/关桌宠
        self.pet_btn_bg = self._round_rect(WT - 78, 14, WT - 18, 34, 10,
                                           fill="#28313d", outline="", tags="pet_btn")
        self.pet_btn_txt = self.cv.create_text(WT - 48, 24, text="桌宠", tags="pet_btn",
                                               font=("Microsoft YaHei UI", 8, "bold"), fill=ACCENT)
        self.cv.tag_bind("pet_btn", "<Button-1>", lambda e: self.toggle_pet())
        self.cv.tag_bind("pet_btn", "<Enter>", lambda e: self._update_pet_btn(hover=True))
        self.cv.tag_bind("pet_btn", "<Leave>", lambda e: self._update_pet_btn())

        # 摸鱼按钮（右下，圆角胶囊）：跳转摸鱼网站
        self.it_btn_bg = self._round_rect(WT - 74, 231, WT - 18, 251, 10,
                                          fill="#28313d", outline="", tags="moyu_btn")
        self.it_btn_txt = self.cv.create_text(WT - 46, 241, text="摸鱼", tags="moyu_btn",
                                              font=("Microsoft YaHei UI", 8, "bold"), fill=ACCENT)
        self.cv.tag_bind("moyu_btn", "<Button-1>",
                         lambda e: webbrowser.open("https://moyu.games/"))
        self.cv.tag_bind("moyu_btn", "<Enter>", lambda e: self._update_moyu_btn(hover=True))
        self.cv.tag_bind("moyu_btn", "<Leave>", lambda e: self._update_moyu_btn())

        # 贴边收起的“把手”：贴左时画在画布右缘（可见的是窗口右条），
        # 贴右时画在画布左缘；细条不透明即可参与命中测试
        self._dock_handles["right"] = (
            self._round_rect(2, 12, 5, HT - 12, 1.5, fill=ACCENT, outline=""),)
        self._dock_handles["left"] = (
            self._round_rect(WT - 5, 12, WT - 2, HT - 12, 1.5,
                             fill=ACCENT, outline=""),)
        self._show_dock_handle()

        # 交互：拖动 / 双击隐身 / 右键菜单 / 悬停提亮
        self.cv.bind("<Button-1>", self._press)
        self.cv.bind("<B1-Motion>", self._move)
        self.cv.bind("<ButtonRelease-1>", self._release)
        self.cv.bind("<Double-Button-1>", lambda e: self._toggle_hide())
        self.cv.bind("<Button-3>", self._popup_menu)
        self.cv.bind("<Enter>", self._on_hover_enter, add="+")
        self.cv.bind("<Leave>", self._on_hover_leave, add="+")
        # 贴边收起时指针静止、geometry 移动不触发 Enter/Leave，
        # 必须靠 Motion 检测悬停展开
        self.cv.bind("<Motion>", self._on_hover_motion, add="+")

    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        """用平滑多边形画圆角矩形（卡片/进度条共用）。"""
        return self.cv.create_polygon(self._rr_pts(x1, y1, x2, y2, r), smooth=True, **kw)

    @staticmethod
    def _rr_pts(x1, y1, x2, y2, r):
        return rr_points(x1, y1, x2, y2, r)

    # ---- 状态图标 / 摸鱼按钮 ----
    def _set_icon(self, kind, color):
        """按状态重画小图标（仅状态/皮肤变化时重画，避免闪烁）。"""
        skin_key = getattr(self.pet_skin, "cache_key", None) if kind == "slack" else None
        cache_key = (kind, skin_key)
        if self._icon_kind == cache_key:
            return
        self._icon_kind = cache_key
        cv, t = self.cv, "status_icon"
        cv.delete(t)
        self._icon_photo = None
        cx, cy = WT - 135, 24
        if kind == "before":      # 时钟
            cv.create_oval(cx - 7, cy - 7, cx + 7, cy + 7, outline=color, width=2, tags=t)
            cv.create_line(cx, cy, cx, cy - 4, fill=color, width=2, tags=t)
            cv.create_line(cx, cy, cx + 3, cy + 1, fill=color, width=2, tags=t)
        elif kind == "working":   # 砖墙
            cv.create_rectangle(cx - 7, cy - 7, cx - 1, cy - 1, fill=color, outline=CARD, tags=t)
            cv.create_rectangle(cx + 1, cy - 7, cx + 7, cy - 1, fill=color, outline=CARD, tags=t)
            cv.create_rectangle(cx - 7, cy + 1, cx + 2, cy + 7, fill=color, outline=CARD, tags=t)
            cv.create_rectangle(cx + 4, cy + 1, cx + 7, cy + 7, fill=color, outline=CARD, tags=t)
        elif kind == "slack":     # 迷你桌宠头像（失败时回退 Canvas 小鱼）
            photo = self._pet_icon_photo(color)
            if photo is not None:
                cv.create_image(cx, cy, image=photo, tags=t)
            else:
                cv.create_oval(cx - 7, cy - 3, cx + 3, cy + 5, fill=color, outline="", tags=t)
                cv.create_polygon(cx + 3, cy + 1, cx + 9, cy - 4, cx + 9, cy + 8,
                                  fill=color, outline="", tags=t)
                cv.create_oval(cx - 5, cy - 1, cx - 3, cy + 1, fill=CARD, outline="", tags=t)
        elif kind == "lunch":     # zZ
            cv.create_text(cx, cy, text="zZ", fill=color, tags=t,
                           font=("Microsoft YaHei UI", 9, "bold"))
        elif kind == "rest":      # 月牙
            cv.create_oval(cx - 6, cy - 7, cx + 6, cy + 7, fill=color, outline="", tags=t)
            cv.create_oval(cx - 1, cy - 9, cx + 11, cy + 5, fill=CARD, outline="", tags=t)
        elif kind == "after":     # 啤酒杯
            cv.create_rectangle(cx - 5, cy - 6, cx + 3, cy + 7, fill=color, outline="", tags=t)
            cv.create_oval(cx + 2, cy - 2, cx + 8, cy + 4, outline=color, width=2, tags=t)
            cv.create_oval(cx - 7, cy - 8, cx + 5, cy - 3, fill="#dfe9f5", outline="", tags=t)

    def _selected_skin_dir(self):
        """配置里选中的桌宠目录；空/失效时返回 None（走内置 girl 逻辑）。"""
        try:
            from pet_skin import resolve_skin_dir
            return resolve_skin_dir(self.cfg.get("pet_skin"))
        except Exception:
            return None

    def _pet_meta(self):
        """当前角色的描述；桌宠未打开时直接读 pet.json，不整包加载皮肤。"""
        try:
            if self.pet is not None and not getattr(self.pet, "_closed", True):
                return dict(getattr(self.pet, "_ai_meta", pet_ai.DEFAULT_META))
            return pet_ai.character_meta(self._selected_skin_dir())
        except Exception:
            return dict(pet_ai.DEFAULT_META)

    def _upgrade_skin_if_needed(self, path):
        """旧 petdex 皮肤用本地 source 精灵图补全动作；失败保持原样。"""
        if not path:
            return
        try:
            from petdex import upgrade_installed
            self.root.config(cursor="watch")
            self.root.update_idletasks()
            try:
                upgraded = upgrade_installed(path)
            finally:
                self.root.config(cursor="")
            if upgraded:
                self._icon_kind = None   # 强制状态栏图标重画
        except Exception:
            pass

    def _pet_icon_photo(self, color):
        """20px 桌宠图标：优先当前皮肤头部裁剪，失败回退迷你鲸鱼。"""
        try:
            from PIL import ImageTk
            from pet_skin import render_mini_icon
            # 桌宠开着时以它实际加载的皮肤为准，避免切换后图标滞后
            skin = getattr(self.pet, "skin", None) or self.pet_skin
            if skin is None:   # 未加载皮肤：只读 manifest + 小图，不整包加载
                from pet_icon import render_icon
                img = render_icon(self._selected_skin_dir(), 20, bg=CARD)
            else:
                img = render_mini_icon(skin, 20, bg=CARD)
            if img is None:
                return self._mini_whale_photo(color)
            self._icon_photo = ImageTk.PhotoImage(img, master=self.root)
            return self._icon_photo
        except Exception:
            return self._mini_whale_photo(color)

    def _mini_whale_photo(self, color):
        """20px 迷你鲸鱼图标；Pillow 不可用时返回 None。"""
        try:
            from PIL import ImageTk
            from fish_art import render_mini_whale
            img = render_mini_whale(20, color=color, bg=CARD)
            self._icon_photo = ImageTk.PhotoImage(img, master=self.root)
            return self._icon_photo
        except Exception:
            self._icon_photo = None
            return None

    def _update_pet_btn(self, hover=False):
        if self.pet is not None:
            bg = "#7fd4fa" if hover else ACCENT
            fg = "#10202b"
        else:
            bg = "#33414f" if hover else "#28313d"
            fg = ACCENT
        self.cv.itemconfig(self.pet_btn_bg, fill=bg)
        self.cv.itemconfig(self.pet_btn_txt, fill=fg)

    def _update_moyu_btn(self, hover=False):
        bg = "#33414f" if hover else "#28313d"
        self.cv.itemconfig(self.it_btn_bg, fill=bg)

    def toggle_pet(self, preloaded=None):
        """桌宠按钮：开/关桌宠（当前选中皮肤，素材缺失时回退大肥鱼）。"""
        if self.pet is not None:
            self.pet._exit()  # 关闭并触发 _on_pet_exit 恢复状态
            return
        if self._pet_opener is None:
            self._pet_opener = pet_open.PetOpener(
                self, make_pet=lambda skin: BigFishPet(self, skin=skin),
                warn=lambda text: messagebox.showwarning(
                    "WorkTimer", text, parent=self.root),
                error=lambda text: messagebox.showerror(
                    "WorkTimer", text, parent=self.root))
        self._pet_opener.open(preloaded)

    def apply_skin(self, name, on_done=None):
        """切换到指定桌宠目录；校验失败保留原皮肤。桌宠开着时异步原地换皮。"""
        if self._skin_switch is None:
            self._skin_switch = skin_switch.SkinSwitchSession(
                self, save_config=save_config,
                warn=lambda text: messagebox.showwarning(
                    "WorkTimer", text, parent=self.root))
        return self._skin_switch.apply(name, on_done)

    def quote_group(self):
        """按当前工作状态与摸鱼检测挑选语录分组；未知状态回退到 working。"""
        return pet_state.quote_group(self._last_state, self.moyu_active)

    def _month_commissions(self, month):
        """某月（YYYY-MM）提成合计。"""
        return sum(r["amount"] for r in self.cfg.get("commissions", ())
                   if r["date"].startswith(month))

    def _on_pet_exit(self):
        """桌宠关闭后的回调：恢复状态。"""
        self.pet = None
        try:
            self._update_pet_btn()
            self._refresh()
        except tk.TclError:
            pass

    def _build_menu(self):
        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="记一笔提成…", command=lambda: BonusDialog(self))
        self.menu.add_command(label="桌宠库…", command=self._open_petdex)
        self.menu.add_command(label="试衣间桌宠…", command=self._open_fitting_room)
        self.menu.add_command(label="设置", command=self._open_settings)
        self.menu.add_command(label="隐藏 / 显示（也可双击）", command=self._toggle_hide)
        self.menu.add_command(label="取消贴边", command=self._undock)
        self.menu.add_separator()
        self.menu.add_command(label="退出", command=self._quit)

    # ---- 拖动 / 贴边 ----
    def _press(self, e):
        self._cancel_recollapse()
        if self.dock_edge and not self.dock_expanded:
            self._expand_dock()      # 收起中直接按把手：先展开再拖
            self._dock_expand_at = time.monotonic()
        self._drag_from = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())
        self._drag_moved = False

    def _move(self, e):
        if self._drag_from:
            self.root.geometry(f"+{e.x_root - self._drag_from[0]}+{e.y_root - self._drag_from[1]}")
            self._drag_moved = True

    def _release(self, e):
        if not self._drag_from:
            return
        moved = self._drag_moved
        self._drag_from = None
        self._drag_moved = False
        self._cancel_recollapse()
        if not moved:
            return              # 只是单击，别把本来就在边缘的窗口误贴边
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        edge = snap_edge(self.root.winfo_x(), WT, sw, DOCK_SNAP_THRESHOLD)
        if edge:
            self._set_dock(edge)
            return
        if self.dock_edge:
            self._undock(save=False)
        x, y = clamp_window_pos(self.root.winfo_x(), self.root.winfo_y(),
                                WT, HT, sw, sh)
        self.cfg["win_x"], self.cfg["win_y"] = x, y
        try:
            self.root.geometry(f"+{x}+{y}")   # 把拖出屏幕的部分收回
        except tk.TclError:
            pass
        save_config(self.cfg)

    def _show_dock_handle(self):
        for edge, items in self._dock_handles.items():
            state = ("normal"
                     if self.dock_edge == edge and not self.dock_expanded
                     else "hidden")
            for item in items:
                try:
                    self.cv.itemconfig(item, state=state)
                except tk.TclError:
                    pass

    def _expand_dock(self):
        """贴边收起 → 悬停展开（窗口整体移回屏内，y 保持当前高度）。"""
        if not self.dock_edge or self.dock_expanded:
            return
        self._cancel_recollapse()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        y = self.cfg.get("win_y")
        if y is None:
            y = 80
        x, y = clamp_window_pos(expanded_x(self.dock_edge, sw, WT), y,
                                WT, HT, sw, sh)
        try:
            self.root.geometry(f"+{x}+{y}")
            if not self.hidden:
                self.root.attributes("-alpha", ALPHA_HOVER)
        except tk.TclError:
            return
        self.dock_expanded = True
        self._show_dock_handle()

    def _collapse_dock(self):
        """贴边展开 → 收回边条；y 取当前窗口高度。"""
        if not self.dock_edge:
            return
        self._cancel_recollapse()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        try:
            y = self.root.winfo_y()
        except tk.TclError:
            y = self.cfg.get("win_y") or 0
        x, y = collapsed_geometry(self.dock_edge, y, WT, HT, sw, sh,
                                  DOCK_SLIVER, DOCK_MIN_VISIBLE)
        try:
            self.root.geometry(f"+{x}+{y}")
            self.root.attributes("-alpha", ALPHA_NORMAL)
        except tk.TclError:
            return
        self.dock_expanded = False
        self._show_dock_handle()

    def _set_dock(self, edge):
        """松手贴边：保存展开位与边，随后收进边条。"""
        edge = validate_dock_edge(edge)
        if not edge:
            return
        self._cancel_recollapse()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        try:
            y = self.root.winfo_y()
        except tk.TclError:
            y = 80
        x, y = clamp_window_pos(expanded_x(edge, sw, WT), y, WT, HT, sw, sh)
        self.cfg["win_x"], self.cfg["win_y"] = x, y
        self.cfg["dock_edge"] = edge
        self.dock_edge = edge
        self.dock_expanded = True    # 此刻仍在展开位，交给 _collapse_dock 收回
        self._show_dock_handle()
        self._collapse_dock()
        save_config(self.cfg)

    def _undock(self, save=True):
        """取消贴边；收起状态下先把窗口移回屏内。"""
        self._cancel_recollapse()
        was_collapsed = bool(self.dock_edge) and not self.dock_expanded
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.cfg["dock_edge"] = ""
        self.dock_edge = ""
        self.dock_expanded = False
        self._show_dock_handle()
        if was_collapsed:
            y = self.cfg.get("win_y")
            if y is None:
                y = 80
            x, y = clamp_window_pos(sw - 360, y, WT, HT, sw, sh)
            self.cfg["win_x"], self.cfg["win_y"] = x, y
            try:
                self.root.geometry(f"+{x}+{y}")
            except tk.TclError:
                pass
        if save:
            save_config(self.cfg)

    def _cancel_recollapse(self):
        if self._dock_recollapse_id is None:
            return
        try:
            self.root.after_cancel(self._dock_recollapse_id)
        except tk.TclError:
            pass
        self._dock_recollapse_id = None

    def _arm_recollapse(self):
        self._cancel_recollapse()
        try:
            self._dock_recollapse_id = self.root.after(
                DOCK_RECOLLAPSE_MS, self._recollapse_tick)
        except tk.TclError:
            self._dock_recollapse_id = None

    def _recollapse_tick(self):
        """自动收回前复查：拖动中 / 弹窗持 grab / 指针仍在窗口则不收。"""
        self._dock_recollapse_id = None
        if not self.dock_edge or not self.dock_expanded:
            return
        if self._drag_from:
            return
        if self._modal_active():
            self._arm_recollapse()   # 菜单/弹窗持 grab 时稍后再试
            return
        try:
            px, py = self.root.winfo_pointerx(), self.root.winfo_pointery()
            wx, wy = self.root.winfo_x(), self.root.winfo_y()
        except tk.TclError:
            return
        if wx <= px < wx + WT and wy <= py < wy + HT:
            self._arm_recollapse()   # Leave 被菜单等误触发：重新等
            return
        self._collapse_dock()

    def _on_hover_enter(self, _e=None):
        if not self.hidden:
            try:
                self.root.attributes("-alpha", ALPHA_HOVER)
            except tk.TclError:
                pass
        self._on_hover_motion()

    def _on_hover_motion(self, _e=None):
        if self.dock_edge and not self.dock_expanded:
            self._expand_dock()

    def _on_hover_leave(self, _e=None):
        if not self.hidden:
            try:
                self.root.attributes("-alpha", ALPHA_NORMAL)
            except tk.TclError:
                pass
        if self.dock_edge and self.dock_expanded and not self._drag_from:
            self._arm_recollapse()

    def _toggle_hide(self):
        # 双击收起中的把手：第一次按下已经触发展开，这里只吞掉双击，不隐身
        if (self._dock_expand_at is not None
                and time.monotonic() - self._dock_expand_at < 0.8):
            self._dock_expand_at = None
            return
        if self.dock_edge and not self.dock_expanded:
            self._expand_dock()      # 收起中的双击 = 展开，不隐身
            return
        if self.dock_edge and not self.hidden:
            self._undock()           # 贴边展开态隐身前先取消贴边
        self.hidden = not self.hidden
        self.root.attributes("-alpha", ALPHA_HIDDEN if self.hidden else ALPHA_NORMAL)

    def _popup_menu(self, e):
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()

    def _quit(self):
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if self.dock_edge:
            # 贴边时 win_x/win_y 存的是展开位，直接沿用
            y = self.cfg.get("win_y")
            if y is None:
                y = 80
            x, y = clamp_window_pos(expanded_x(self.dock_edge, sw, WT), y,
                                    WT, HT, sw, sh)
        else:
            x, y = clamp_window_pos(self.root.winfo_x(), self.root.winfo_y(),
                                    WT, HT, sw, sh)
        self.cfg["win_x"], self.cfg["win_y"] = x, y
        save_config(self.cfg)
        if self.pet is not None:
            try:
                self.pet.destroy()
            except tk.TclError:
                pass
            self.pet = None
        self._close_reminder_dialog()
        for win in list(self.root.winfo_children()):
            if isinstance(win, PetChatDialog):
                try:
                    win.destroy()
                except tk.TclError:
                    pass
        self.root.destroy()

    # ---- 每秒刷新 ----
    def _tick(self):
        try:
            self._refresh()
        except Exception:
            pass  # 界面刷新失败不影响下一次循环
        self.root.after(1000, self._tick)

    # ---- 健康提醒 ----
    def _reminder_interval(self):
        try:
            return max(5, min(240, int(self.cfg.get("reminder_interval_min", 60))))
        except (TypeError, ValueError):
            return 60

    def _modal_active(self):
        """设置/提成/菜单/消息框等持有 grab 时返回 True。"""
        try:
            return self.root.grab_current() is not None
        except tk.TclError:
            return True

    def _maybe_remind(self, now, state):
        """每秒由 _refresh 调用：只在工作状态累计，休息状态清零。"""
        if self._reminder_dialog is not None:
            return
        if not self.cfg.get("reminder_enabled", True):
            self._reminder_next = None
            self._reminder_last_state = state
            return
        if state != "working":
            # 未上班/午休/下班/休息日：不累计，回到上班后重新计时
            self._reminder_next = None
            self._reminder_last_state = state
            return
        if self._reminder_last_state != "working" or self._reminder_next is None:
            # 刚进入工作状态：从零开始计满一个间隔
            self._reminder_next = now + timedelta(minutes=self._reminder_interval())
            self._reminder_last_state = state
            return
        self._reminder_last_state = state
        if now < self._reminder_next:
            return
        if self.hidden or self._modal_active():
            # 隐身或被其他弹窗抢焦点时延后重试，不丢弃本次提醒
            self._reminder_next = now + timedelta(seconds=10)
            return
        self._fire_reminder(now)

    def _fire_reminder(self, now):
        pool = [t for t in REMINDER_TIPS if t != self._reminder_last_tip]
        tip = random.choice(pool or list(REMINDER_TIPS))
        self._reminder_last_tip = tip
        self._reminder_next = None

        pet = self.pet
        if pet is not None and not getattr(pet, "_closed", True):
            try:
                pet._react_to_reminder(tip)   # 说一句 + 动作反馈
            except tk.TclError:
                pass

        try:
            self._reminder_dialog = ReminderDialog(self, tip, self._on_reminder_done)
        except Exception:
            # 弹窗创建失败也不能中断主循环，按完整间隔重排
            self._reminder_dialog = None
            self._reminder_next = now + timedelta(minutes=self._reminder_interval())

    def _on_reminder_done(self, action):
        self._reminder_dialog = None
        now = datetime.now()
        if action == "snooze":
            self._reminder_next = now + timedelta(minutes=REMINDER_SNOOZE_MIN)
        else:
            self._reminder_next = now + timedelta(minutes=self._reminder_interval())
        self._reminder_last_state = "working"

    def _close_reminder_dialog(self):
        """程序化关闭提醒弹窗（退出/停用提醒），不触发重新排期。"""
        dlg, self._reminder_dialog = self._reminder_dialog, None
        if dlg is None:
            return
        try:
            dlg.grab_release()
        except tk.TclError:
            pass
        try:
            dlg.destroy()
        except tk.TclError:
            pass

    def _moyu_watch(self):
        """每 2s 检查前台窗口：盯着 moyu.games 才算摸鱼，切走自动恢复。

        只维护 moyu_active 标志，显示由每秒一次的 _tick/_refresh 重绘。
        """
        active = bool(MOYU_SITE_TITLE in (foreground_title() or ""))
        self.moyu_active = active
        self.root.after(2000, self._moyu_watch)

    def _refresh(self):
        now = datetime.now()
        today = now.date()
        now_min = now.hour * 60 + now.minute + now.second / 60

        workday = self.checker.is_workday(today)
        prev_state = self._last_state
        state, _ = self.calc.state(now_min, workday)
        self._last_state = state
        if state != prev_state and self.pet is not None \
                and not getattr(self.pet, "_closed", True):
            try:
                self.pet._on_state_changed(prev_state, state)
            except tk.TclError:
                pass
        self._maybe_remind(now, state)
        if self.pet is not None and not getattr(self.pet, "_closed", True):
            try:
                self.pet._sync_pet_state()
            except tk.TclError:
                pass

        # 距发薪日 + 本月累计（跨天时才重算已过工作日数）
        if self._month_cache_date != today:
            d = today.replace(day=1)
            self._month_past_days = 0
            while d < today:
                if self.checker.is_workday(d):
                    self._month_past_days += 1
                d += timedelta(days=1)
            self._month_cache_date = today
        payday_date, payday_left = next_payday(today, self.cfg.get("payday", 15))
        payday_txt = "今天发薪！" if payday_left == 0 else f"{payday_left} 天"

        self.cv.itemconfig(self.it_date,
                           text=f"{today.strftime('%Y-%m-%d')} 星期{'一二三四五六日'[today.weekday()]}")

        month_base = (self._month_past_days * self.calc.daily_pay()
                      + self._month_commissions(today.strftime("%Y-%m")))

        def row2(today_earned=0.0):
            return (("距发薪日", payday_txt),
                    ("本月累计", f"¥{month_base + today_earned:,.2f}"))

        self._update_pet_btn()

        if state == "rest":
            r3, r4 = row2()
            self._render(state_text="休息日", state_fg=PURPLE, icon="rest",
                         earn="今天休息", earn_fg=ORANGE, earn_size=18,
                         l1_lbl="安排", l1_val="安心躺平",
                         l2_lbl="事项", l2_val="别想班的事",
                         pct=0, pct_text="节假日 / 周末，不上班",
                         r3=r3, r4=r4)
            return

        earned = self.calc.worked_minutes(now_min) * 60 * self.calc.rate_per_second
        worked_s = self.calc.worked_minutes(now_min) * 60
        remain_s = self.calc.remaining_minutes(now_min) * 60
        pct = self.calc.worked_minutes(now_min) / max(self.calc.day_work_minutes(), 1) * 100
        end_txt = f"{self.calc.end // 60:02d}:{self.calc.end % 60:02d}"

        if state == "before":
            to_start = (self.calc.start - now_min) * 60
            expect = self.calc.daily_pay()
            start_txt = f"{self.calc.start // 60:02d}:{self.calc.start % 60:02d}"
            r3, r4 = row2()
            self._render(state_text="未上班", state_fg=GRAY, icon="before",
                         earn="还没上班", earn_fg=GRAY, earn_size=18,
                         l1_lbl="距上班", l1_val=fmt_hm(to_start),
                         l2_lbl="今日预计", l2_val=f"¥{expect:,.2f}",
                         pct=0, pct_text=f"0% · {start_txt} 开始计薪",
                         r3=r3, r4=r4)
        elif state == "lunch":
            r3, r4 = row2(earned)
            self._render(state_text="午休中", state_fg=ORANGE, icon="lunch",
                         earn=f"¥{earned:,.2f}", earn_fg=GREEN, earn_size=22,
                         l1_lbl="已工作", l1_val=fmt_hms(worked_s),
                         l2_lbl="距下班", l2_val=fmt_hm(remain_s),
                         pct=pct, pct_text=f"{pct:.0f}% · 午休暂停计薪",
                         r3=r3, r4=r4)
        elif state == "after":
            r3, r4 = row2(earned)
            self._render(state_text="已下班", state_fg=BLUE, icon="after",
                         earn=f"¥{earned:,.2f}", earn_fg=GREEN, earn_size=22,
                         l1_lbl="今日工作", l1_val=fmt_hms(self.calc.day_work_minutes() * 60),
                         l2_lbl="已入账", l2_val=f"¥{earned:,.2f}",
                         pct=100, pct_text="100% · 今日收工，恭喜！",
                         r3=r3, r4=r4)
        else:  # working / 摸鱼中
            r3, r4 = row2(earned)
            if self.moyu_active:
                state_text, state_fg, icon = "摸鱼中", ACCENT, "slack"
            else:
                state_text, state_fg, icon = "搬砖中", GREEN, "working"
            self._render(state_text=state_text, state_fg=state_fg, icon=icon,
                         earn=f"¥{earned:,.2f}", earn_fg=GREEN, earn_size=22,
                         l1_lbl="已工作", l1_val=fmt_hms(worked_s),
                         l2_lbl="距下班", l2_val=fmt_hms(remain_s),
                         pct=pct, pct_text=f"{pct:.1f}% · {end_txt} 下班",
                         r3=r3, r4=r4)

    def _render(self, state_text, state_fg, icon, earn, earn_fg, earn_size,
                l1_lbl, l1_val, l2_lbl, l2_val, pct, pct_text, r3, r4):
        """把当前状态渲染到 canvas 各元素上。r3/r4 = 第二行 (标签, 值)。"""
        cv = self.cv
        cv.itemconfig(self.it_state, text=state_text, fill=state_fg)
        self._set_icon(icon, state_fg)
        cv.itemconfig(self.it_earn, text=earn, fill=earn_fg,
                      font=("Microsoft YaHei UI", earn_size, "bold"))
        cv.itemconfig(self.it_l1_lbl, text=l1_lbl)
        cv.itemconfig(self.it_l1_val, text=l1_val)
        cv.itemconfig(self.it_l2_lbl, text=l2_lbl)
        cv.itemconfig(self.it_l2_val, text=l2_val)
        cv.itemconfig(self.it_l3_lbl, text=r3[0])
        cv.itemconfig(self.it_l3_val, text=r3[1])
        cv.itemconfig(self.it_l4_lbl, text=r4[0])
        cv.itemconfig(self.it_l4_val, text=r4[1])
        cv.itemconfig(self.it_pct, text=pct_text)
        # 进度条填充（宽度按 pct，最小为圆角直径）
        w = (WT - 36) * max(0.0, min(pct, 100)) / 100
        x2 = self._bar_x1 + max(w, 7)
        cv.coords(self.it_bar, *self._rr_pts(self._bar_x1, self._bar_y1,
                                             x2, self._bar_y1 + self._bar_h, 3))
        cv.itemconfig(self.it_bar, fill=ACCENT if pct < 100 else GREEN)

    def _rr_pts(self, x1, y1, x2, y2, r):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
               x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return pts

    # ---- 设置窗口 ----
    def _open_settings(self):
        SettingsDialog(self)

    def _open_petdex(self):
        """打开桌宠库；已打开时只唤起，避免多个入口重复开窗。"""
        global petdex
        if petdex is None:
            try:
                import petdex  # 延迟导入：首次打开桌宠库才加载 Pillow
            except Exception:
                petdex = None
        for win in self.root.winfo_children():
            if isinstance(win, PetdexDialog):
                try:
                    win.deiconify()
                    win.lift()
                    win.focus_force()
                except tk.TclError:
                    pass
                return
        PetdexDialog(self)

    def _open_fitting_room(self):
        """打开试衣间桌宠窗口；已打开时只唤起，避免多个入口重复开窗。"""
        for win in self.root.winfo_children():
            if isinstance(win, fitting_room_dialog.FittingRoomDialog):
                try:
                    win.deiconify()
                    win.lift()
                    win.focus_force()
                except tk.TclError:
                    pass
                return
        fitting_room_dialog.FittingRoomDialog(self)

    def apply_config(self, new_cfg):
        self.cfg.clear()
        self.cfg.update(new_cfg)
        self.cfg["pet_scale"] = pet_zoom.normalize_percent(
            self.cfg.get("pet_scale"))
        save_config(self.cfg)
        self.calc.reload()
        self._month_cache_date = None  # 休息制度等变化后重算本月已过工作日数
        # 提醒配置变化后从零起算；关闭提醒时连带关掉已打开的弹窗
        self._reminder_next = None
        self._reminder_last_state = None
        if not self.cfg.get("reminder_enabled", True):
            self._close_reminder_dialog()
        # AI 配置变化：桌宠重新加载台词缓存，已打开的聊天窗口切换可用状态
        pet = self.pet
        if pet is not None and not getattr(pet, "_closed", True):
            try:
                pet.on_ai_config_changed()
                pet.on_mind_config_changed()
            except Exception:
                pass
        for win in list(self.root.winfo_children()):
            if isinstance(win, PetChatDialog):
                try:
                    win.on_config_changed()
                except tk.TclError:
                    pass
        self._refresh()


# ---------------------------------------------------------------- 大肥鱼桌宠

# petdex 动作行 -> 中文标签（右键「动作」菜单使用）
ACTION_LABELS = {
    "waving": "挥手",
    "jumping": "跳跃",
    "click": "点击",
    "run_right": "向右跑",
    "run_left": "向左跑",
    "running": "忙碌",
    "waiting": "等待",
    "review": "张望",
    "failed": "沮丧",
}
FALLBACK_ACTIONS = frozenset({"waving", "jumping"})
MIND_SPEECH_QUIET_S = 30               # 距上一次气泡的最小间隔，避免抢话
# 动作专属台词：动作开始时说一句；长动作整段只触发一次
ACTION_QUOTES = {
    "waving": ("嗨～", "挥挥！", "嘿嘿！", "这边～", "你好呀～"),
    "jumping": ("嘿咻！", "蹦～", "跳跳！", "起飞～", "一蹦三尺高！"),
    "run_right": ("嗖～", "冲呀！", "哒哒哒", "往右跑！", "溜了溜了"),
    "run_left": ("哒哒哒", "溜～", "回工位～", "往左晃～", "撤！"),
    "running": ("呼哧呼哧", "忙忙忙！", "忙起来～", "转圈圈～", "干活干活！"),
    "waiting": ("咕噜……", "等呀等～", "还没到点～", "慢慢来～", "坐等～"),
    "review": ("嗯？", "看看～", "咦？", "暗中观察～", "左看右看～"),
    "failed": ("呜……", "唉", "垂头丧气～", "没力气了……", "摆烂一下"),
}


class BigFishPet(tk.Toplevel):
    """桌宠：图片皮肤驱动（女孩）或大肥鱼兜底，点击互动，右键切换 / 收起。"""

    DEFAULT_W, DEFAULT_H = 240, 200
    def __init__(self, app, skin=None):
        super().__init__(app.root)
        self.app = app
        if skin is None:
            from pet_skin import load_or_fallback
            pct = pet_zoom.normalize_percent(app.cfg.get("pet_scale"))
            skin = load_or_fallback(zoom=pet_zoom.percent_to_zoom(pct))
        self.skin = skin
        self.W, self.H = skin.size
        self._motion_cfg = skin.manifest.get("motion", {})
        # 待机循环（petdex 皮肤）：按 idle_cycle 逐帧播放；旧皮肤为空走呼吸形变
        self._idle_keys = tuple(getattr(skin, "idle_keys", ()) or ())
        self._idle_step = max(80, min(1000, int(
            getattr(skin, "idle_step_ms", 260) or 260)))
        self.withdraw()                 # 先隐藏，帧就绪后再显示
        self._closed = False
        self._afters = []
        self._drag = None
        self._anim = "idle"             # idle / blink / press / jump / action
        self._anim_token = 0
        self._active_action = None      # 正在播放的动作名（仅 _anim == "action"）
        self._photos = {}               # 帧 key -> PhotoImage（惰性创建）
        self._frame_key = None
        self._frame_base = None         # 未套表情的帧 key（表情切换时重解析）
        self._expression = "neutral"    # 2.5D 表情名；非 2.5D 皮肤恒为 neutral
        self._expression_token = 0
        self._bob_y = 0
        self._jump_y = 0
        self._tick_count = 0 if self._idle_keys else 2
        self._last_quote = None
        self._last_action_quotes = {}   # 动作名 -> 上次说的台词
        self._fx_id = 0
        # 可选 AI：当前皮肤专属台词缓存、角色描述、生成任务队列
        self._ai_quotes = {}
        self._ai_meta = dict(pet_ai.DEFAULT_META)
        self._ai_queue = queue.Queue()
        self._ai_generating = False
        self._ai_gen_token = 0
        self._chat_dialog = None
        self._init_ai_state()
        # 心智：心情/好感/内心台词与低频心跳
        self._mind = {}
        self._mind_pool = {}
        self._mind_used = {}
        self._mind_queue = queue.Queue()
        self._mind_gen_token = 0
        self._heartbeat_pending = False
        self._pool_generating = False
        self._mind_poll_scheduled = False
        self._companion_was_off = False
        self._bubble_priority = 0
        self._bubble_serial = 0
        self._last_any_bubble_at = 0.0
        self._last_expression_at = 0.0
        self._mind_dirty = False
        self._mind_saved_at = 0.0
        self._init_mind_state()
        # 缩放状态（Ctrl+滚轮）：正式皮肤 + 预览 + 防抖后台重烘焙
        self.zoom = float(getattr(skin, "zoom", 1.0) or 1.0)
        self._zoom_pct = pet_zoom.zoom_to_percent(self.zoom)
        self._zoom_target_pct = self._zoom_pct
        self._zoom_final_pct = self._zoom_pct
        self._zoom_preview_pct = self._zoom_pct
        self._zoom_base_skin = skin
        self._zoom_preview_cache = zoom_preview.PreviewCache()
        self._zoom_token = 0
        self._zoom_busy = False
        self._zoom_dirty = False
        self._zoom_wheel_residual = 0
        self._zoom_pending = []
        self._zoom_results = queue.Queue()
        self._zoom_preview_after = None
        self._zoom_final_after = None
        self._zoom_poll_after = None
        self._zoom_hook = None
        self._zoom_tk_bind_id = None
        self._zoom_rect = None
        self._zoom_gesture = pet_zoom.WheelGesture()
        # 桌面物理与位置记忆：拖拽甩抛 / 弹弓 / 趴着 / 打瞌睡 / 位置保存
        self._motion = pet_motion.PetMotion(
            self, save=lambda: save_config(self.app.cfg))
        # 状态机：展示状态与活动状态（工作时段 + 摸鱼），由 _sync_pet_state 折叠
        self._pet_state = self._activity = ""

        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.97)
        self.configure(bg=MAGIC)
        self.attributes("-transparentcolor", MAGIC)

        # 优先恢复上次位置；首次打开放主窗左侧 10px，放不下翻右侧
        root_x, root_y = app.root.winfo_x(), app.root.winfo_y()
        x, y = pet_motion.initial_position(
            app.cfg, root_x, root_y, WT, self.W, self.H,
            (self.winfo_screenwidth(), self.winfo_screenheight()))
        self.geometry(f"{self.W}x{self.H}+{x}+{y}")

        self.cv = tk.Canvas(self, width=self.W, height=self.H, bg=MAGIC,
                            highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        self.cv.configure(cursor="hand2")

        if self._idle_keys and self._idle_keys[0] in self.skin.frames:
            initial = self._idle_keys[0]
        elif "idle_t1_b0" in self.skin.frames:
            initial = "idle_t1_b0"
        else:
            initial = "idle_t0_b0"
        self._img_item = self.cv.create_image(
            0, 0, anchor="nw", image=self._photo(initial), tags="fish")
        self._frame_key = initial
        self._frame_base = initial

        self.cv.bind("<Button-1>", self._press)
        self.cv.bind("<B1-Motion>", self._drag_motion)
        self.cv.bind("<Double-Button-1>", self._double_press)
        self.cv.bind("<ButtonRelease-1>", self._release)
        self.cv.bind("<Button-3>", self._popup_menu)

        self.deiconify()
        self.lift()
        self._update_zoom_rect(x, y)
        self._install_zoom_wheel()
        self._schedule(self._idle_step, self._idle_tick)
        self._schedule(600, self._bob)
        self._schedule(random.randint(4000, 8000), self._blink_loop)
        self._schedule(random.randint(15000, 25000), self._idle_chat)
        self._schedule(random.randint(20000, 35000), self._mind_tick)
        self._schedule(random.randint(*pet_state.AMBIENT_INTERVAL_MS),
                       self._ambient_action_loop)

    # ---- 帧缓存 / 生命周期 ----
    def _photo(self, key):
        """按需把 PIL 帧转成 PhotoImage；动作帧多，避免一次性预转换。"""
        photo = self._photos.get(key)
        if photo is None:
            from PIL import ImageTk
            photo = ImageTk.PhotoImage(self.skin.frames[key], master=self)
            self._photos[key] = photo
        return photo

    def _schedule(self, ms, fn):
        if self._closed:
            return
        aid = None

        def run():
            if aid in self._afters:
                self._afters.remove(aid)
            if not self._closed:
                fn()

        aid = self.after(ms, run)
        self._afters.append(aid)

    def destroy(self):
        try:
            self._save_mind_if_due(datetime.now(), force=True)
        except Exception:
            pass
        self._closed = True
        motion = getattr(self, "_motion", None)
        if motion is not None:
            motion.on_destroy()
        if getattr(self, "_zoom_dirty", False):
            try:
                save_config(self.app.cfg)
            except Exception:
                pass
            self._zoom_dirty = False
        for attr in ("_zoom_preview_after", "_zoom_final_after",
                     "_zoom_poll_after"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        hook = getattr(self, "_zoom_hook", None)
        if hook is not None:
            try:
                hook.close()
            except Exception:
                pass
            self._zoom_hook = None
        bind_id = getattr(self, "_zoom_tk_bind_id", None)
        if bind_id is not None:
            try:
                self.app.root.unbind("<MouseWheel>", bind_id)
            except Exception:
                pass
            self._zoom_tk_bind_id = None
        self._ai_generating = False
        self._ai_gen_token += 1
        self._mind_gen_token += 1
        self._heartbeat_pending = False
        self._pool_generating = False
        dlg = getattr(self, "_chat_dialog", None)
        if dlg is not None:
            try:
                dlg.destroy()
            except tk.TclError:
                pass
            self._chat_dialog = None
        for aid in self._afters:
            try:
                self.after_cancel(aid)
            except tk.TclError:
                pass
        self._afters.clear()
        self._photos.clear()
        super().destroy()

    def _exit(self):
        """关闭桌宠并恢复主窗状态（程序继续运行）。"""
        if self._closed:
            return
        self.destroy()
        self.app._on_pet_exit()

    # ---- 右键菜单 ----
    def _current_skin_name(self):
        """配置里实际生效的皮肤目录名；失效/被删时按内置皮肤算。"""
        from pet_skin import resolve_skin_dir
        name = str(self.app.cfg.get("pet_skin") or "")
        return name if resolve_skin_dir(name) else ""

    def _build_action_menu(self, parent):
        """右键「动作」子菜单：列出当前皮肤真实可播的动作。"""
        menu = tk.Menu(parent, tearoff=0)
        shown = False
        for name in pet_state.ACTION_ORDER:
            if name in self.skin.actions or name in FALLBACK_ACTIONS:
                menu.add_command(
                    label=ACTION_LABELS.get(name, name),
                    command=lambda n=name: self._schedule(
                        20, lambda: self._play_action(
                            n, force=True, say_quote=True)))
                shown = True
        for name in sorted(set(self.skin.actions) - set(pet_state.ACTION_ORDER)):
            menu.add_command(
                label=name,
                command=lambda n=name: self._schedule(
                    20, lambda: self._play_action(
                        n, force=True, say_quote=True)))
            shown = True
        if not shown:
            menu.add_command(label="当前皮肤没有动作帧", state="disabled")
        return menu

    def _popup_menu(self, e):
        """右键：快速切换已安装皮肤，或收起桌宠。"""
        self._motion.wake()
        import pet_skin
        current = self._current_skin_name()
        menu = tk.Menu(self, tearoff=0)
        switch = tk.Menu(menu, tearoff=0)
        self._skin_var = tk.StringVar(master=self, value=current)

        def choose(name):
            # 菜单收起、grab 释放后再切换，避免在回调里销毁桌宠自身
            self.app.root.after(20, lambda: self._switch_skin(name))

        switch.add_radiobutton(label="小鲸娘（内置）", variable=self._skin_var,
                               value="", command=lambda: choose(""))
        try:
            installed = pet_skin.list_installed_skins()
        except Exception:
            installed = []
        for item in installed:
            if item.error:
                continue
            label = item.display_name
            if item.author:
                label = f"{label} · {item.author}"
            switch.add_radiobutton(label=label, variable=self._skin_var,
                                   value=item.name,
                                   command=lambda n=item.name: choose(n))
        menu.add_command(
            label="桌宠库…",
            command=lambda: self.app.root.after(20, self.app._open_petdex))
        menu.add_command(
            label="试衣间桌宠…",
            command=lambda: self.app.root.after(
                20, self.app._open_fitting_room))
        menu.add_cascade(label="动作", menu=self._build_action_menu(menu))
        ready = pet_ai.is_ai_ready(self.app.cfg.get("ai"))
        dlg = getattr(self, "_chat_dialog", None)
        dlg_open = dlg is not None and not getattr(dlg, "_closed", True)
        if dlg_open or ready:
            chat_label, chat_state = "和 TA 聊天…", "normal"
        else:
            chat_label, chat_state = "和 TA 聊天…（需先配置 AI）", "disabled"
        menu.add_command(label=chat_label, state=chat_state,
                         command=lambda: self.app.root.after(
                             20, self._open_chat))
        companion_on = bool(self._mind_config()["enabled"])
        self._companion_var = tk.BooleanVar(master=self, value=companion_on)
        menu.add_checkbutton(
            label="陪伴",
            variable=self._companion_var,
            command=lambda: self.app.root.after(
                20, lambda: self.set_companion_enabled(
                    bool(self._companion_var.get()))))
        if self._ai_generating:
            gen_label, gen_state = "正在生成专属台词…", "disabled"
        elif ready:
            gen_label, gen_state = "生成专属台词…", "normal"
        else:
            gen_label = "生成专属台词…（需先配置 AI）"
            gen_state = "disabled"
        menu.add_command(label=gen_label, state=gen_state,
                         command=lambda: self.app.root.after(
                             20, self._generate_ai_quotes))
        if self._pool_generating:
            mind_label, mind_state = "正在整理当前时段碎碎念…", "disabled"
        elif ready and companion_on:
            mind_label, mind_state = "生成当前时段碎碎念…", "normal"
        elif ready:
            mind_label, mind_state = (
                "生成当前时段碎碎念…（陪伴已关闭）", "disabled")
        else:
            mind_label = "生成当前时段碎碎念…（需先配置 AI）"
            mind_state = "disabled"
        menu.add_command(
            label=mind_label, state=mind_state,
            command=lambda: self.app.root.after(
                20, lambda: self._start_pool_generation()))
        menu.add_command(
            label="重置心情/好感",
            command=lambda: self.app.root.after(20, self.reset_mind))
        menu.add_separator()
        menu.add_cascade(label="切换桌宠", menu=switch)
        menu.add_separator()
        menu.add_command(label="退出桌宠",
                         command=lambda: self.app.root.after(20, self._exit))
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            menu.grab_release()

    def _switch_skin(self, name):
        """切到指定皮肤；与当前一致时不重复关闭重开。"""
        if self._closed:
            return
        if name == str(self.app.cfg.get("pet_skin") or "") and self.app.pet is not None:
            return
        self.app.apply_skin(name)

    # ---- 换帧 / 定位 ----
    def _set_frame(self, key):
        base = key
        self._frame_base = base
        resolver = getattr(self.skin, "expression_resolver", None)
        if resolver is not None and self._expression != "neutral":
            try:
                key = resolver(base, self._expression)
            except Exception:
                key = base
            if key not in self.skin.frames:
                key = base
        if key == self._frame_key or key not in self.skin.frames:
            return
        try:
            self.cv.itemconfig(self._img_item, image=self._photo(key))
        except tk.TclError:
            return
        self._frame_key = key

    def _set_expression(self, name, hold_ms=0):
        """切换 2.5D 表情；hold_ms > 0 时到点自动回到默认脸。"""
        names = tuple(getattr(self.skin, "expressions", ()) or ())
        resolver = getattr(self.skin, "expression_resolver", None)
        if resolver is None or not names:
            return False
        expr = name if name in names else "neutral"
        self._expression = expr
        self._expression_token += 1
        token = self._expression_token
        if self._anim == "idle" and self._frame_base is not None:
            self._set_frame(self._frame_base)
        if hold_ms and hold_ms > 0 and expr != "neutral":
            self._schedule(max(200, int(hold_ms)),
                           lambda: self._reset_expression(token))
        return True

    def _reset_expression(self, token):
        if self._closed or token != self._expression_token:
            return
        if self._anim != "idle":
            self._schedule(400, lambda: self._reset_expression(token))
            return
        self._expression = "neutral"
        if self._frame_base is not None:
            self._set_frame(self._frame_base)

    def _apply_pos(self):
        try:
            self.cv.coords(self._img_item, 0, self._bob_y + self._jump_y)
        except tk.TclError:
            pass

    # ---- 缩放（Ctrl+滚轮） ----
    def _px(self, n, minimum: int = 1) -> int:
        """按当前缩放倍率换算硬编码像素量。"""
        zoom = float(getattr(self.skin, "zoom", 1.0) or 1.0)
        return max(minimum, int(round(n * zoom)))

    def _update_zoom_rect(self, x=None, y=None):
        if x is None or y is None:
            try:
                pos_x, pos_y = self.winfo_x(), self.winfo_y()
            except tk.TclError:
                return
            if x is None:
                x = pos_x
            if y is None:
                y = pos_y
        self._zoom_rect = (int(x), int(y),
                           int(x) + self.W, int(y) + self.H)

    def _install_zoom_wheel(self):
        """优先装全局低层鼠标钩子；失败则退回 Tk 绑定（需程序内焦点）。"""
        try:
            hook = pet_zoom.WheelZoomHook(lambda: self._zoom_rect,
                                          self._zoom_pending)
            if hook.install():
                self._zoom_hook = hook
                self._schedule(50, self._poll_zoom_hook)
                return
        except Exception:
            self._zoom_hook = None
        try:
            self.cv.bind("<MouseWheel>", self._on_tk_zoom_wheel)
        except tk.TclError:
            pass
        try:
            self._zoom_tk_bind_id = self.app.root.bind(
                "<MouseWheel>", self._on_tk_zoom_wheel, add="+")
        except tk.TclError:
            self._zoom_tk_bind_id = None

    def _on_tk_zoom_wheel(self, event):
        try:
            if not (int(getattr(event, "state", 0)) & 0x0004):
                self._zoom_gesture.reset()
                return None
            now_ms = int(time.monotonic() * 1000)
            if not self._zoom_gesture.hit(
                    event.x_root, event.y_root, self._zoom_rect, now_ms):
                return None
            self._apply_zoom_wheel_delta(int(getattr(event, "delta", 0)))
            return "break"
        except Exception:
            return None

    def _poll_zoom_hook(self):
        if self._closed:
            return
        pending = self._zoom_pending
        if pending:
            deltas = pending[:]
            pending.clear()
            for delta in deltas:
                if self._closed:
                    return
                self._apply_zoom_wheel_delta(delta)
        if self._closed:
            return
        self._schedule(50, self._poll_zoom_hook)

    def _zoom_floor_pct(self) -> int:
        """当前皮肤允许的最小档位（缩放后窗口仍满足加载器 40px 保护）。"""
        base = getattr(self._zoom_base_skin, "base_manifest", None) or {}
        window = base.get("window") or {}
        return pet_zoom.min_percent_for_window(window.get("w"), window.get("h"))

    def _apply_zoom_wheel_delta(self, delta: int) -> None:
        """消费一次滚轮 delta：更新目标档位、配置、预览与终结定时器。"""
        if self._closed:
            return
        notches, residual = pet_zoom.wheel_notches(
            delta, self._zoom_wheel_residual)
        self._zoom_wheel_residual = residual
        if not notches:
            return
        new_pct = pet_zoom.step_percent(self._zoom_target_pct, notches)
        floor = self._zoom_floor_pct()
        if new_pct < floor:
            new_pct = floor
        if new_pct == self._zoom_target_pct:
            return
        self._zoom_target_pct = new_pct
        self._zoom_dirty = True
        try:
            self.app.cfg["pet_scale"] = new_pct
        except Exception:
            pass
        self._schedule_zoom_preview()
        self._schedule_zoom_final()
        self._motion.wake()

    def _schedule_zoom_preview(self):
        if self._zoom_preview_after is not None:
            try:
                self.after_cancel(self._zoom_preview_after)
            except tk.TclError:
                pass
        self._zoom_preview_after = self.after(30, self._zoom_preview_tick)

    def _schedule_zoom_final(self):
        if self._zoom_final_after is not None:
            try:
                self.after_cancel(self._zoom_final_after)
            except tk.TclError:
                pass
        self._zoom_final_after = self.after(250, self._zoom_finalize_tick)

    def _zoom_preview_tick(self):
        self._zoom_preview_after = None
        if self._closed:
            return
        target = self._zoom_target_pct
        if target == self._zoom_pct:
            if self._zoom_preview_pct != self._zoom_pct:
                self._apply_display_skin(self._zoom_base_skin)
                self._zoom_preview_pct = self._zoom_pct
            return
        if target == self._zoom_preview_pct:
            return
        try:
            preview = self._zoom_preview_cache.get(self._zoom_base_skin, target)
        except Exception:
            return
        self._apply_display_skin(preview)
        self._zoom_preview_pct = target

    def _zoom_finalize_tick(self):
        self._zoom_final_after = None
        if self._closed:
            return
        if self._zoom_dirty:
            try:
                save_config(self.app.cfg)
                self._zoom_dirty = False
            except Exception:
                pass
        self._zoom_final_pct = self._zoom_target_pct
        if self._zoom_final_pct != self._zoom_pct:
            self._start_zoom_load(self._zoom_final_pct)

    def _start_zoom_load(self, pct: int):
        if self._closed or self._zoom_busy:
            return
        self._zoom_busy = True
        self._zoom_token += 1
        token = self._zoom_token
        path = self.app._selected_skin_dir()
        zoom = pet_zoom.percent_to_zoom(pct)
        results = self._zoom_results

        def worker():
            try:
                import pet_skin
                skin = pet_skin.load_strict(path, zoom=zoom)
                results.put((token, pct, skin, None))
            except Exception as exc:  # noqa: BLE001
                results.put((token, pct, None, exc))

        threading.Thread(target=worker, daemon=True).start()
        self._schedule_zoom_poll()

    def _schedule_zoom_poll(self):
        if self._closed or self._zoom_poll_after is not None:
            return
        self._zoom_poll_after = self.after(50, self._zoom_poll_tick)

    def _zoom_poll_tick(self):
        self._zoom_poll_after = None
        if self._closed:
            return
        try:
            item = self._zoom_results.get_nowait()
        except queue.Empty:
            if self._zoom_busy:
                self._schedule_zoom_poll()
            return
        token, pct, skin, exc = item
        self._zoom_busy = False
        if token == self._zoom_token:
            # 加载失败或原本非兜底却退化成鱼兜底，都按失败处理回退旧皮肤
            failed = (exc is not None or skin is None
                      or (getattr(skin, "degraded", False)
                          and not getattr(self._zoom_base_skin, "degraded", False)))
            status = pet_zoom.zoom_result_status(
                pct, self._zoom_target_pct, self._zoom_final_pct,
                failed=failed)
            if status == "accept":
                self._zoom_base_skin = skin
                self._zoom_pct = pct
                self._zoom_preview_pct = pct
                self._apply_display_skin(skin, final=True)
            elif status == "revert":
                # 加载失败：回到当前正式档位并恢复配置
                self._zoom_target_pct = self._zoom_pct
                self._zoom_final_pct = self._zoom_pct
                try:
                    self.app.cfg["pet_scale"] = self._zoom_pct
                    save_config(self.app.cfg)
                except Exception:
                    pass
                self._zoom_dirty = False
                if self._zoom_preview_pct != self._zoom_pct:
                    self._apply_display_skin(self._zoom_base_skin)
                    self._zoom_preview_pct = self._zoom_pct
        if self._closed:
            return
        if (self._zoom_final_after is None
                and self._zoom_final_pct != self._zoom_pct):
            self._start_zoom_load(self._zoom_final_pct)
        elif self._zoom_busy:
            self._schedule_zoom_poll()

    def _apply_display_skin(self, skin, *, final: bool = False) -> None:
        """原地换上缩放后的皮肤（预览或正式），保持脚底锚点与动画状态。"""
        if self._closed:
            return
        try:
            old_x, old_y = self.winfo_x(), self.winfo_y()
        except tk.TclError:
            return
        old_zoom = float(getattr(self.skin, "zoom", 1.0) or 1.0)
        new_zoom = float(getattr(skin, "zoom", 1.0) or 1.0)
        old_w, old_h = self.W, self.H
        new_w, new_h = skin.size
        bounds = pet_zoom.monitor_workarea(old_x + old_w // 2,
                                           old_y + old_h - 1)
        if bounds is None:
            bounds = (0, 0, self.winfo_screenwidth(),
                      self.winfo_screenheight())
        x, y = pet_zoom.anchored_position(old_x, old_y, old_w, old_h,
                                          new_w, new_h, bounds)
        if old_zoom > 0:
            ratio = new_zoom / old_zoom
            self._bob_y = int(round(self._bob_y * ratio))
            self._jump_y = int(round(self._jump_y * ratio))
        self.skin = skin
        self.zoom = new_zoom
        self.W, self.H = new_w, new_h
        self._motion_cfg = skin.manifest.get("motion", {})
        self._idle_keys = tuple(getattr(skin, "idle_keys", ()) or ())
        self._idle_step = max(80, min(1000, int(
            getattr(skin, "idle_step_ms", 260) or 260)))
        # 清理气泡/FX，避免旧像素坐标残留
        try:
            self._clear_bubble()
            self.cv.delete("fx")
        except tk.TclError:
            pass
        try:
            self.geometry(f"{new_w}x{new_h}+{x}+{y}")
            self.cv.configure(width=new_w, height=new_h)
        except tk.TclError:
            return
        self._photos.clear()
        base_key = self._frame_base or self._frame_key
        self._frame_key = None
        if base_key is not None and base_key in self.skin.frames:
            self._set_frame(base_key)
        self._apply_pos()
        self._update_zoom_rect(x, y)
        motion = getattr(self, "_motion", None)
        if motion is not None:
            motion.on_skin_changed()

    def _idle_key(self):
        if self._idle_keys:
            return self._idle_keys[self._tick_count % len(self._idle_keys)]
        tail = (self._tick_count // 2) % 3
        breath = (self._tick_count // 8) % 2
        return f"idle_t{tail}_b{breath}"

    def _begin(self, kind):
        """开始一段独占动画，并作废所有旧序列的回调。"""
        self._anim = kind
        if kind != "action":
            self._active_action = None
        self._anim_token += 1
        return self._anim_token

    # ---- petdex 动作 ----
    def _play_action(self, name, *, repeat=1, loop=False, force=False,
                     on_done=None, say_quote=False):
        """播放一段 petdex 动作；结束回 idle。返回是否真正启动。

        loop=True 时一直循环（拖动奔跑），需要调用方 _stop_action()。
        say_quote=True 时动作开始时说一句专属台词；repeat/loop 只触发一次。
        """
        if self._closed:
            return False
        if self._drag is not None and name not in ("run_left", "run_right"):
            return False
        if not force and self._anim in ("press", "jump"):
            return False

        keys = self.skin.actions.get(name, ())
        keys = tuple(k for k in keys if k in self.skin.frames)
        if not keys:
            started = self._play_fallback(name, on_done=on_done)
            if started and say_quote:
                text = self._pick_action_quote(name)
                if text:
                    self._say(text)
            return started

        token = self._begin("action")
        self._active_action = name
        if self._jump_y:
            self._jump_y = 0
            self._apply_pos()
        step_ms = self.skin.action_steps_ms.get(
            name, self.skin.action_step_ms)
        state = {"i": 0, "left": max(1, int(repeat))}

        def step():
            if self._closed or token != self._anim_token:
                return
            if state["i"] >= len(keys):
                if loop:
                    state["i"] = 0
                elif state["left"] > 1:
                    state["left"] -= 1
                    state["i"] = 0
                else:
                    self._anim = "idle"
                    self._active_action = None
                    self._set_frame(self._idle_key())
                    if on_done:
                        on_done()
                    return
            self._set_frame(keys[state["i"]])
            state["i"] += 1
            self._schedule(step_ms, step)

        step()
        if say_quote:
            text = self._pick_action_quote(name)
            if text:
                self._say(text)
        return True

    def _play_fallback(self, name, on_done=None):
        """内置皮肤没有动作帧时的降级：挥手 -> 按压，跳跃 -> 形变跳。"""
        if name == "waving":
            if self._anim in ("press", "jump"):
                return False
            self._press_effect(on_done=on_done)
            return True
        if name == "jumping":
            if self._anim in ("press", "jump"):
                return False
            self._jump()
            if on_done:
                self._schedule(280, on_done)
            return True
        return False

    def _stop_action(self):
        """停止当前动作并回到 idle（拖动结束 / 手动打断）。"""
        if self._anim != "action":
            self._active_action = None
            return
        self._begin("idle")
        self._active_action = None
        self._jump_y = 0
        self._apply_pos()
        self._set_frame(self._idle_key())

    # ---- 待机动画 ----
    def _idle_tick(self):
        if self._closed:
            return
        self._tick_count += 1
        if self._anim == "idle":
            self._set_frame(self._idle_key())
        self._schedule(self._idle_step, self._idle_tick)

    def _bob(self):
        if self._closed:
            return
        amp = int(self._motion_cfg.get("bob_px", 2))
        if amp <= 0:
            return              # 皮肤自带 idle 动画时不再叠加整体上下浮动
        self._bob_y = 0 if self._bob_y else amp
        self._apply_pos()
        self._schedule(600, self._bob)

    def _blink_loop(self):
        if self._closed:
            return
        # 先排下一轮，保证被其它动画打断后眨眼仍会继续
        self._schedule(random.randint(4000, 8000), self._blink_loop)
        if not self.skin.has_blink or self._anim != "idle" or self._motion.asleep:
            return
        token = self._begin("blink")
        idle_key = self._idle_key()
        seq = [("blink_half", 60), ("blink_closed", 110),
               ("blink_half", 60), (idle_key, 0)]

        def step(i=0):
            if self._closed or token != self._anim_token:
                return
            if i >= len(seq):
                self._anim = "idle"
                return
            key, delay = seq[i]
            self._set_frame(key)
            self._schedule(delay, lambda: step(i + 1))

        step()

    # ---- 拖动 / 点击 ----
    def _press(self, e):
        self._drag = {"x": e.x_root, "y": e.y_root,
                      "wx": self.winfo_x(), "wy": self.winfo_y(), "moved": False}
        self._motion.begin_drag()
        try:
            self.cv.focus_set()      # 回退 Tk 滚轮绑定需要焦点
        except tk.TclError:
            pass

    def _drag_motion(self, e):
        if not self._drag:
            return
        dx, dy = e.x_root - self._drag["x"], e.y_root - self._drag["y"]
        if abs(dx) + abs(dy) > 4:
            self._drag["moved"] = True
        if self._drag["moved"]:
            nx = self._drag["wx"] + dx
            ny = self._drag["wy"] + dy
            self.geometry(f"+{nx}+{ny}")
            self._update_zoom_rect(nx, ny)
            self._motion.sample(nx, ny)
            direction = "run_right" if dx >= 0 else "run_left"
            if direction in self.skin.actions:
                if self._active_action != direction or self._anim != "action":
                    self._play_action(direction, loop=True, force=True)

    def _double_press(self, e):
        """双击：标记为弹弓，松手时向上起跳（松手见 _release）。"""
        self._press(e)
        self._drag["double"] = True

    def _release(self, e):
        drag, self._drag = self._drag, None
        if drag and drag["moved"]:
            if self._active_action in ("run_left", "run_right"):
                self._stop_action()
            self._motion.end_drag()
            return
        if self._active_action in ("run_left", "run_right"):
            self._stop_action()
        self._motion.abort_drag()
        if drag and drag.get("double"):
            self._motion.slingshot()
            return
        self._motion.wake()
        self._press_effect(on_done=self._interact)

    # ---- Q 弹按压 ----
    def _press_effect(self, on_done=None):
        if self._anim in ("press", "jump"):
            return
        if self.skin.actions.get("click"):
            if self._play_action("click", force=True, on_done=on_done):
                return
        token = self._begin("press")
        idle_key = self._idle_key()
        seq = [("press_squash1", 40), ("press_squash2", 45),
               ("press_rebound", 55), (idle_key, 40)]

        def step(i=0):
            if self._closed or token != self._anim_token:
                return
            if i >= len(seq):
                self._anim = "idle"
                if on_done:
                    on_done()
                return
            key, delay = seq[i]
            self._set_frame(key)
            self._schedule(delay, lambda: step(i + 1))

        step()

    # ---- 待机自动冒话 ----
    def _idle_chat(self):
        if self._closed:
            return
        # 心智开启时由 _mind_tick 统一控制说话节奏，避免两个定时器抢气泡
        if not self._mind_config()["enabled"] and pet_state.allows_chatter(self._pet_state):
            self._say(self._pick_quote())
        self._schedule(random.randint(25000, 45000), self._idle_chat)

    def _pick_quote(self, group=None, include_common=True):
        if group is None:
            group = "working"
            try:
                group = self.app.quote_group()
            except Exception:
                pass
        pool = list(pet_state.quote_list(group) if include_common
                    else pet_state.QUOTES.get(group, ()))
        if not pool:
            return "咕噜咕噜……"
        if self._last_quote and len(pool) > 1:
            pool = [q for q in pool if q != self._last_quote] or pool
        self._last_quote = random.choice(pool)
        return self._last_quote

    def _pick_action_quote(self, name):
        """为动作挑一句专属台词；优先 AI 缓存，未配置时用内置台词。"""
        pool = ((self._ai_quotes.get(name) if self._ai_quotes else None)
                or ACTION_QUOTES.get(name) or ())
        if not pool:
            return None
        last = self._last_action_quotes.get(name)
        if last and len(pool) > 1:
            pool = tuple(q for q in pool if q != last) or pool
        text = random.choice(pool)
        self._last_action_quotes[name] = text
        return text

    # ---- AI 台词 / 聊天 ----
    def _init_ai_state(self):
        """载入当前角色的描述与 AI 台词缓存；失败时静默回退静态台词。"""
        try:
            skin_dir = self.app._selected_skin_dir()
            if not skin_dir:
                from pet_skin import find_skin_dir
                skin_dir = find_skin_dir()
            name = str(self.skin.manifest.get("display_name") or "")
            self._ai_meta = pet_ai.character_meta(skin_dir, display_name=name)
        except Exception:
            self._ai_meta = dict(pet_ai.DEFAULT_META)
        self._load_ai_quotes()

    def _load_ai_quotes(self):
        cfg = self.app.cfg.get("ai")
        if pet_ai.is_ai_ready(cfg):
            self._ai_quotes = pet_ai.load_cached_quotes(self._ai_meta)
        else:
            self._ai_quotes = {}
        self._last_action_quotes.clear()

    def on_ai_config_changed(self):
        """设置保存后刷新缓存与聊天可用状态，并作废进行中的生成。"""
        if self._closed:
            return
        self._ai_gen_token += 1
        self._ai_generating = False
        self._mind_gen_token += 1
        self._heartbeat_pending = False
        self._pool_generating = False
        self._load_ai_quotes()
        try:
            self._load_mind_pool()
        except Exception:
            pass
        dlg = self._chat_dialog
        if dlg is not None and not getattr(dlg, "_closed", True):
            try:
                dlg.on_config_changed()
            except tk.TclError:
                pass

    def _open_chat(self):
        if self._closed:
            return
        self._motion.wake()
        dlg = self._chat_dialog
        if dlg is not None and not getattr(dlg, "_closed", True):
            try:
                dlg.show()
                return
            except tk.TclError:
                self._chat_dialog = None
        self._chat_dialog = PetChatDialog(self.app, self)

    def _generate_ai_quotes(self):
        if not pet_is_live(self.app, self) or self._ai_generating:
            return
        cfg = pet_ai.clean_ai_config(self.app.cfg.get("ai"))
        if not pet_ai.is_ai_ready(cfg):
            self._say("还没有配置 AI 呀，先去设置里填一下吧～")
            return
        self._ai_generating = True
        token = self._ai_gen_token
        self._say("正在酝酿专属台词…")
        threading.Thread(
            target=self._ai_quotes_worker,
            args=(cfg, dict(self._ai_meta), token),
            daemon=True).start()
        self._schedule(120, self._poll_ai_quotes)

    def _ai_quotes_worker(self, cfg, meta, token):
        """后台生成台词；只做网络/解析/写缓存，不碰 Tk。"""
        try:
            quotes = pet_ai.generate_action_quotes(cfg, meta)
        except pet_ai.AIError as exc:
            self._ai_queue.put(("quotes_err", token, str(exc)))
        except Exception:
            self._ai_queue.put(("quotes_err", token, "生成失败，请稍后再试。"))
        else:
            ok = pet_ai.save_cached_quotes(
                meta, quotes, model=str(cfg.get("model") or ""))
            self._ai_queue.put(("quotes_ok", token, quotes, ok))

    def _poll_ai_quotes(self):
        if self._closed:
            return
        try:
            while True:
                msg = self._ai_queue.get_nowait()
                kind, token = msg[0], msg[1]
                if token != self._ai_gen_token:
                    continue
                if kind == "quotes_ok":
                    self._ai_quotes = msg[2]
                    self._last_action_quotes.clear()
                    self._ai_generating = False
                    self._say("专属台词已更新～" if msg[3]
                              else "台词已生效，但缓存写入失败")
                else:
                    self._ai_generating = False
                    self._say(pet_ai.short_reply(str(msg[2]), 40))
        except queue.Empty:
            pass
        if self._ai_generating:
            self._schedule(120, self._poll_ai_quotes)

    # ---- 心智：心情 / 内心独白 / 低频心跳 ----
    def _mind_config(self):
        return pet_mind.clean_mind_config(self.app.cfg.get("mind"))

    def _init_mind_state(self):
        """载入角色心情与总素材池；失败时静默使用内置静态池。"""
        meta = dict(getattr(self, "_ai_meta", pet_ai.DEFAULT_META))
        try:
            self._mind = pet_ai.load_mind_state(meta)
        except Exception:
            self._mind = pet_mind.empty_mind_state()
        self._load_mind_pool()
        self._companion_was_off = not self._mind_config()["enabled"]
        self._maybe_auto_pool()

    def _maybe_auto_pool(self, delay_ms=None):
        """当前时段未用素材不足且 AI 就绪时，开机后自动补一次。"""
        cfg = self._mind_config()
        if not pet_is_live(self.app, self) or not cfg["enabled"]:
            return False
        try:
            if not pet_ai.is_ai_ready(self.app.cfg.get("ai")):
                return False
        except Exception:
            return False
        now = datetime.now()
        state = getattr(self.app, "_last_state", "working")
        if not pet_mind.needs_pool_supplement(
                self._mind_pool, self._mind, state, now, cfg):
            return False
        if not pet_mind.pool_cooldown_ok(self._mind, state, now, cfg):
            return False
        delay = (random.randint(20000, 30000) if delay_ms is None
                 else int(delay_ms))
        self._schedule(
            delay,
            lambda: self._start_pool_generation(auto=True, state=state))
        return True

    def _load_mind_pool(self):
        meta = dict(getattr(self, "_ai_meta", pet_ai.DEFAULT_META))
        try:
            self._mind_pool, self._mind_used = pet_ai.load_mind_pool_pair(
                meta, now=datetime.now())
        except Exception:
            self._mind_pool = {}
            self._mind_used = pet_mind.empty_used()
        return self._mind_pool

    def reload_mind(self, *, say=False):
        """设置页/菜单改动后重新载入心情与素材池。"""
        if self._closed:
            return
        meta = dict(getattr(self, "_ai_meta", pet_ai.DEFAULT_META))
        try:
            self._mind = pet_ai.load_mind_state(meta)
        except Exception:
            self._mind = pet_mind.empty_mind_state()
        self._load_mind_pool()
        self._heartbeat_pending = False
        self._mind_dirty = False
        if say:
            self._say("心情和记忆已刷新～", priority=1)

    def reload_mind_pool(self):
        """只重载总素材池，不覆盖尚未落盘的心情状态。"""
        if self._closed:
            return
        self._load_mind_pool()

    def reset_mind(self, *, say=True):
        if self._closed:
            return
        now = datetime.now()
        self._mind = pet_mind.empty_mind_state(now)
        self._mind_dirty = True
        try:
            pet_ai.save_mind_state(self._ai_meta, self._mind)
        except Exception:
            pass
        try:
            pool, used, _ = pet_ai.reset_cached_mind_pool_usage(
                self._ai_meta, now=now)
            if pool:
                self._mind_pool = pool
            self._mind_used = used
        except Exception:
            pass
        if say:
            self._say("我们重新认识一下吧～", priority=1)

    def on_mind_config_changed(self):
        if self._closed:
            return
        cfg = self._mind_config()
        enabled = bool(cfg["enabled"])
        reopening = enabled and self._companion_was_off
        self._companion_was_off = not enabled
        if not enabled or not cfg["ai_heartbeat_enabled"]:
            self._heartbeat_pending = False
        if not enabled:
            self._pool_generating = False
            self._mind_gen_token += 1   # 丢弃在途心跳/素材池结果
            self._clear_bubble()
        self._load_mind_pool()
        if reopening:
            # 从关闭切到开启：按当前时段的冷却决定是否补一次
            self._maybe_auto_pool(delay_ms=3000)

    def set_companion_enabled(self, enabled):
        """右键“陪伴”开关：关闭后不再产生任何心智相关的 Token 消耗。"""
        if self._closed:
            return
        enabled = bool(enabled)
        self.app.cfg["mind"] = pet_mind.with_enabled(
            self.app.cfg.get("mind"), enabled)
        save_config(self.app.cfg)
        if not enabled:
            self._save_mind_if_due(datetime.now(), force=True)
        self.on_mind_config_changed()
        if enabled:
            self._say("陪伴模式已开启～", priority=1)
        else:
            self._say("陪伴模式已关闭", priority=1)

    def _save_mind_if_due(self, now, force=False):
        if not self._mind or self._closed:
            return
        mono = time.monotonic()
        if not force and not self._mind_dirty:
            return
        if not force and mono - self._mind_saved_at < 60:
            return
        try:
            pet_ai.save_mind_state(self._ai_meta, self._mind)
        except Exception:
            return
        self._mind_saved_at = mono
        self._mind_dirty = False

    def _note_mind_event(self, event, *, state_name=None):
        if self._closed:
            return
        now = datetime.now()
        state = state_name or getattr(self.app, "_last_state", "working")
        try:
            self._mind = pet_mind.note_event(
                self._mind, event, now, state_name=state)
        except Exception:
            return
        self._mind_dirty = True
        self._save_mind_if_due(now)

    def _mind_tick(self):
        """心智主循环：本地决策优先，AI 心跳只在长时间空闲时偶尔发生。"""
        if not pet_is_live(self.app, self):
            return
        cfg = self._mind_config()
        if not cfg["enabled"] or not self._mind:
            self._schedule(random.randint(25000, 45000), self._mind_tick)
            return
        now = datetime.now()
        state = getattr(self.app, "_last_state", "working")
        self._mind = pet_mind.decay_mind(self._mind, now, state)
        self._mind_dirty = True
        self._save_mind_if_due(now)
        self._maybe_supplement_pool(now, state)

        speech_gap = min(MIND_SPEECH_QUIET_S, cfg["thought_interval_s"])
        if not self._can_speak_now(speech_gap):
            self._maybe_express_mood(now)
            self._schedule(
                self._mind_retry_delay(speech_gap), self._mind_tick)
            return

        thought_wait_s = None
        spoke = False
        if self._should_heartbeat(now, state):
            self._start_heartbeat(now, state)
            spoke = True
        elif pet_mind.rate_limit_ok(self._mind, "thought", now, cfg):
            spoke = self._speak_thought(now, state)
        else:
            thought_wait_s = pet_mind.min_gap_wait_s(
                self._mind, "thought", now, cfg)
        if not spoke:
            self._maybe_express_mood(now)
        delay_ms = pet_mind.tick_delay_ms(
            cfg["thought_interval_s"], thought_wait_s,
            random.randint(15000, 30000))
        self._schedule(delay_ms, self._mind_tick)

    def _mind_retry_delay(self, min_gap_s=MIND_SPEECH_QUIET_S):
        """临时阻塞（气泡/动作/静默窗口）就尽快重试；窗口类阻塞按常规间隔。"""
        normal = random.randint(15000, 30000)
        dlg = self._chat_dialog
        chat_open = dlg is not None and not getattr(dlg, "_closed", True)
        try:
            modal = bool(self.app._modal_active())
        except Exception:
            modal = True
        if (bool(getattr(self.app, "hidden", False)) or modal or chat_open
                or getattr(self.app, "_reminder_dialog", None) is not None
                or self._drag is not None):
            return normal
        try:
            if self.cv.find_withtag("bubble"):
                return random.randint(1500, 3000)
        except tk.TclError:
            return normal
        if self._anim != "idle":
            return random.randint(3000, 6000)
        quiet_left = min_gap_s - (
            time.monotonic() - self._last_any_bubble_at)
        if quiet_left > 0:
            return int(min(15000, max(1500, quiet_left * 1000)))
        return normal

    def _can_speak_now(self, min_gap_s=MIND_SPEECH_QUIET_S):
        if not pet_state.allows_chatter(self._pet_state):
            return False
        try:
            if self.cv.find_withtag("bubble"):
                return False
        except tk.TclError:
            return False
        dlg = self._chat_dialog
        chat_open = dlg is not None and not getattr(dlg, "_closed", True)
        try:
            modal = bool(self.app._modal_active())
        except Exception:
            modal = True
        if not pet_mind.can_proactively_speak(
                hidden=bool(getattr(self.app, "hidden", False)),
                modal=modal,
                dragging=self._drag is not None,
                anim=self._anim,
                bubble_visible=False,
                chat_open=chat_open,
                reminder_open=(getattr(self.app, "_reminder_dialog", None)
                               is not None)):
            return False
        return (time.monotonic() - self._last_any_bubble_at
                ) >= min_gap_s

    def _speak_thought(self, now, state):
        text = pet_mind.select_thought(
            self._mind_pool, self._mind, state, now=now)
        if not text:
            # 未用素材耗尽：从已用池随机复用
            text = pet_mind.select_recycled_thought(
                self._mind_used, self._mind, state, now=now)
        if not text:
            # 两个池都为空/全部过期时，用内置静态台词兜底
            text = pet_mind.select_thought(
                pet_mind.static_pool(), self._mind, state, now=now)
        if not text:
            return False
        if not self._say(text, kind="thought", priority=0):
            return False
        try:
            pool, used, _ = pet_ai.mark_thought_used_in_cache(
                self._ai_meta, text, now=now)
            self._mind_pool = pool
            self._mind_used = used
        except Exception:
            pass
        self._mind = pet_mind.note_spoken(
            self._mind, text, "thought", now)
        self._mind_dirty = True
        # 内心话消费要立刻落盘，避免重启后重复
        self._save_mind_if_due(now, force=True)
        return True

    def _maybe_express_mood(self, now=None, *, force=False):
        if not self._mind or self._closed:
            return
        cfg = self._mind_config()
        if not cfg["expressions"] or not cfg["enabled"]:
            return
        if self._anim != "idle" or self._drag is not None:
            return
        mono = time.monotonic()
        if (not force and mono - self._last_expression_at
                < pet_mind.EXPRESSION_MIN_GAP_S):
            return
        try:
            if self.cv.find_withtag("bubble") and not force:
                return
        except tk.TclError:
            return
        mood = pet_mind.classify_mood(
            float(self._mind.get("mood") or 0.0),
            float(self._mind.get("energy") or 0.7))
        expression = pet_mind.expression_for_mood(mood, self.skin.actions)
        if expression["action"]:
            self._play_action(expression["action"], repeat=1)
        face = None
        if getattr(self.skin, "expressions", ()):
            try:
                face = pet_mind.face_for_mood(mood, self.skin.expressions)
            except Exception:
                face = None
            if face:
                self._set_expression(face, hold_ms=6000)
            else:
                self._set_expression("neutral")
        self._emit_fx(kind=expression["fx"])
        self._last_expression_at = mono

    # ---- 低频 AI 心跳（默认每天最多 2 次，只带极小上下文）----
    def _should_heartbeat(self, now, state):
        cfg = self._mind_config()
        if not cfg["enabled"] or not cfg["ai_heartbeat_enabled"]:
            return False
        if self._heartbeat_pending or self._pool_generating:
            return False
        if state not in ("before", "working", "lunch", "after"):
            return False
        try:
            if not pet_ai.is_ai_ready(self.app.cfg.get("ai")):
                return False
        except Exception:
            return False
        start = pet_mind.parse_clock_minutes(cfg["quiet_start"], 23 * 60)
        end = pet_mind.parse_clock_minutes(cfg["quiet_end"], 7 * 60)
        if pet_mind.is_quiet_time(now, start, end):
            return False
        idle = user_idle_seconds()
        if idle < cfg["heartbeat_idle_min"] * 60:
            return False
        return pet_mind.rate_limit_ok(self._mind, "heartbeat", now, cfg)

    def _start_heartbeat(self, now, state):
        if not pet_is_live(self.app, self):
            return
        cfg = pet_ai.clean_ai_config(self.app.cfg.get("ai"))
        token = self._mind_gen_token
        recent = [item.get("text") or ""
                  for item in (self._mind.get("recent_says") or ())][-3:]
        snapshot = {
            "state": state,
            "mood": pet_mind.classify_mood(
                float(self._mind.get("mood") or 0.0),
                float(self._mind.get("energy") or 0.7)),
            "recent": recent,
        }
        # 先记次数再请求：失败也不重试，避免刷 token
        self._heartbeat_pending = True
        self._mind = pet_mind.note_spoken(
            self._mind, "", "heartbeat", now)
        self._mind_dirty = True
        self._save_mind_if_due(now, force=True)
        self._say("…", kind="thinking", priority=1, duration_ms=5000)
        threading.Thread(
            target=self._heartbeat_worker,
            args=(cfg, dict(self._ai_meta), snapshot, token),
            daemon=True).start()
        self._ensure_mind_poll()

    def _heartbeat_worker(self, cfg, meta, snapshot, token):
        try:
            result = pet_ai.generate_heartbeat(cfg, meta, snapshot)
        except pet_ai.AIError as exc:
            self._mind_queue.put(("heartbeat_err", token, str(exc)))
        except Exception:
            self._mind_queue.put(("heartbeat_err", token, "情绪反馈失败"))
        else:
            self._mind_queue.put(("heartbeat_ok", token, result))

    # ---- 一次性内心素材池 / 用完自动补充 ----
    def _mind_pool_avoid(self):
        """给生成提示词准备一小段“别再重复”的样本。"""
        avoid: list[str] = []
        try:
            recent = (self._mind.get("recent_says") or ())
            avoid += [str(item.get("text") or "") for item in recent][-8:]
            for group in pet_mind.STATES + ("common",):
                lines = ((self._mind_pool.get("thoughts") or {})
                         .get(group) or ())
                if lines:
                    avoid.append(lines[0])
        except Exception:
            pass
        return [text for text in avoid if text][:12]

    def _maybe_supplement_pool(self, now, state):
        """当前时段素材低水位时静默补充；每个时段独立冷却。"""
        if (not pet_is_live(self.app, self) or self._pool_generating
                or self._heartbeat_pending):
            return False
        cfg = self._mind_config()
        if not cfg["enabled"]:
            return False
        try:
            if not pet_ai.is_ai_ready(self.app.cfg.get("ai")):
                return False
        except Exception:
            return False
        if not pet_mind.needs_pool_supplement(
                self._mind_pool, self._mind, state, now, cfg):
            return False
        if not pet_mind.pool_cooldown_ok(self._mind, state, now, cfg):
            return False
        self._start_pool_generation(auto=True, state=state)
        return True

    def _ensure_mind_poll(self):
        """心跳和素材池共用一个 200ms 轮询链，避免重复调度叠加。"""
        if self._closed or self._mind_poll_scheduled:
            return
        self._mind_poll_scheduled = True
        self._schedule(200, self._poll_mind)

    def _start_pool_generation(self, auto=False, state=None):
        if not pet_is_live(self.app, self) or self._pool_generating:
            return
        if not self._mind_config()["enabled"]:
            if not auto:
                self._say("先打开「陪伴」再生成碎碎念吧～", priority=1)
            return
        cfg = pet_ai.clean_ai_config(self.app.cfg.get("ai"))
        if not pet_ai.is_ai_ready(cfg):
            if not auto:
                self._say("还没有配置 AI 呀，先去设置里填一下吧～", priority=1)
            return
        now = datetime.now()
        state = state or getattr(self.app, "_last_state", "working")
        mind_cfg = self._mind_config()
        if auto and self._mind:
            if not pet_mind.pool_cooldown_ok(
                    self._mind, state, now, mind_cfg):
                return
        self._pool_generating = True
        token = self._mind_gen_token
        if self._mind:
            # 先记一次补充尝试：即使失败/重启也不会在冷却内重试
            self._mind = pet_mind.note_pool_attempt(
                self._mind, state, now)
            self._mind_dirty = True
            self._save_mind_if_due(now, force=True)
        if not auto:
            self._say(
                f"正在整理「{pet_ai.STATE_CN.get(state, state)}」"
                "碎碎念…", priority=1)
        threading.Thread(
            target=self._mind_pool_worker,
            args=(cfg, dict(self._ai_meta), token, auto,
                  self._mind_pool_avoid(), state),
            daemon=True).start()
        self._ensure_mind_poll()

    def _mind_pool_worker(self, cfg, meta, token, auto, avoid, state):
        try:
            pool = pet_ai.generate_mind_pool(
                cfg, meta, avoid=avoid, state=state)
        except pet_ai.AIError as exc:
            self._mind_queue.put(("pool_err", token, str(exc), auto))
        except Exception:
            self._mind_queue.put(
                ("pool_err", token, "生成碎碎念失败", auto))
        else:
            self._mind_queue.put(("pool_ok", token, auto, pool))

    def _poll_mind(self):
        if self._closed:
            return
        self._mind_poll_scheduled = False
        try:
            while True:
                msg = self._mind_queue.get_nowait()
                kind, token = msg[0], msg[1]
                if token != self._mind_gen_token:
                    continue
                if kind == "heartbeat_ok":
                    self._heartbeat_pending = False
                    result = msg[2]
                    self._mind = pet_mind.apply_mood_hint(
                        self._mind, result.get("mood"), datetime.now())
                    self._mind_dirty = True
                    self._say(result.get("text") or "", priority=1)
                    self._mind = pet_mind.note_spoken(
                        self._mind, result.get("text") or "",
                        "heartbeat", datetime.now(), count=False)
                    self._save_mind_if_due(datetime.now(), force=True)
                    self._maybe_express_mood(force=True)
                elif kind == "heartbeat_err":
                    self._heartbeat_pending = False
                elif kind == "pool_ok":
                    self._pool_generating = False
                    auto, addition = msg[2], msg[3]
                    merged = addition
                    ok = False
                    try:
                        cfg = pet_ai.clean_ai_config(self.app.cfg.get("ai"))
                        merged, ok = pet_ai.merge_and_save_cached_mind_pool(
                            self._ai_meta, addition, self._mind,
                            model=str(cfg.get("model") or ""),
                            now=datetime.now())
                    except Exception:
                        try:
                            merged = pet_mind.merge_pool_batch(
                                self._mind_pool, addition, self._mind,
                                datetime.now(), used=self._mind_used)
                        except Exception:
                            pass
                    # 缓存写失败也先在本进程内生效
                    if merged:
                        self._mind_pool = merged
                    if not auto and ok:
                        self._say("碎碎念已更新～", priority=1)
                    elif not auto:
                        self._say("碎碎念已生效，但缓存写入失败", priority=1)
                elif kind == "pool_err":
                    self._pool_generating = False
                    if not msg[3]:
                        self._say(pet_ai.short_reply(str(msg[2]), 40),
                                  priority=1)
        except queue.Empty:
            pass
        if self._heartbeat_pending or self._pool_generating:
            self._ensure_mind_poll()

    # ---- 互动 ----
    def _interact(self):
        self._note_mind_event("pet")
        if not self.skin.actions:
            action = random.choice(("talk", "jump", "emote"))
        else:
            choices = ["talk", "emote"]
            choices += [name for name in ("waving", "jumping")
                        if self.skin.actions.get(name)]
            action = random.choice(choices)
        if action == "talk":
            self._say(self._pick_quote())
        elif action == "jump":
            self._jump()
        elif action in ("waving", "jumping"):
            self._play_action(action, force=True, say_quote=True)
        else:
            self._emit_fx()

    def _action_cycle_ms(self, name):
        """一个动作完整循环的毫秒数，用于折算持续时长。"""
        keys = [k for k in self.skin.actions.get(name, ())
                if k in self.skin.frames]
        step_ms = self.skin.action_steps_ms.get(
            name, self.skin.action_step_ms)
        return max(step_ms, len(keys) * step_ms)

    def _pet_facts(self):
        """收集状态机输入：工作时段 / 摸鱼 / 提醒 / 聊天 / 拖拽 / 飞行 / 瞌睡 / 趴着。"""
        dlg = getattr(self, "_chat_dialog", None)
        motion = getattr(self, "_motion", None)
        return pet_state.PetFacts(
            work_state=getattr(self.app, "_last_state", "working"),
            moyu=bool(getattr(self.app, "moyu_active", False)),
            reminder=getattr(self.app, "_reminder_dialog", None) is not None,
            chat=dlg is not None and not getattr(dlg, "_closed", True),
            dragging=self._drag is not None,
            flying=bool(getattr(motion, "_flying", False)),
            asleep=bool(getattr(motion, "asleep", False)),
            resting=bool(getattr(motion, "_resting", False)))

    def _sync_pet_state(self):
        """汇总状态输入并折叠桌宠状态；活动状态切换时触发进入动作 / 摸鱼台词。"""
        if self._closed:
            return
        facts = self._pet_facts()
        activity = pet_state.activity_state(facts)
        prev_activity = self._activity
        if (activity == pet_state.MOYU_STATE and activity != prev_activity
                and not facts.dragging and not facts.flying
                and (facts.asleep or facts.resting)):
            self._motion.wake()   # 摸鱼来了：打瞌睡 / 趴着也起来放风
            facts = self._pet_facts()
        state = pet_state.fold_state(facts)
        self._pet_state, self._activity = state, activity
        if activity != prev_activity and state == activity:
            self._play_enter_activity(prev_activity, activity)

    def _play_enter_activity(self, prev, state):
        """活动状态切换：说一句对应台词，再按皮肤可用动作播一次进入动作。"""
        group = pet_state.enter_quote_group(prev, state)
        if group:
            self._say(self._pick_quote(group, include_common=False))
        if self._drag is not None or self._anim != "idle":
            return
        for name in pet_state.enter_actions(prev, state):
            if self.skin.actions.get(name):
                self._play_action(name, say_quote=group is None)
                return

    def _ambient_action_loop(self):
        """闲置时按当前桌宠状态随机播一小段动作，保持桌宠有生气。"""
        if self._closed:
            return
        self._schedule(random.randint(*pet_state.AMBIENT_INTERVAL_MS),
                       self._ambient_action_loop)
        if self._anim != "idle" or self._drag is not None:
            return
        try:
            if self.cv.find_withtag("bubble"):
                return
        except tk.TclError:
            return
        pool = pet_state.ambient_pool(self._pet_state, self.skin.actions)
        if pool:
            name = random.choice(pool)
            # 按目标时长折算完整循环轮数，动作连续播放一段后自然回待机
            cycle_ms = self._action_cycle_ms(name)
            repeat = max(1, round(random.randint(
                *pet_state.AMBIENT_ACTION_MS) / cycle_ms))
            try:
                # 陪伴开启时由 _mind_tick 统一冒话，动作不再抢气泡
                speak = not self._mind_config()["enabled"]
            except Exception:
                speak = True
            self._play_action(name, repeat=repeat, say_quote=speak)

    def _on_state_changed(self, old, new):
        """工作时段切换：更新心智并唤醒桌宠；进入动作由状态机在同一 tick 同步触发。"""
        if self._closed:
            return
        self._motion.wake()
        try:
            now = datetime.now()
            self._mind = pet_mind.apply_state_change(
                self._mind, old, new, now)
            self._mind_dirty = True
            self._save_mind_if_due(now)
        except Exception:
            pass
        # 进入新时段后检查该时段自己的素材是否不足
        self._schedule(
            2500,
            lambda: self._maybe_supplement_pool(datetime.now(), new))

    def _react_to_reminder(self, text):
        """健康提醒：说一句并挥手（无挥手帧时用沮丧/按压）。"""
        self._motion.wake()
        self._note_mind_event("reminder")
        self._say(text, priority=3)
        if self._anim != "idle":
            return
        if self.skin.actions.get("waving"):
            self._play_action("waving")
        elif self.skin.actions.get("failed"):
            self._play_action("failed")
        elif not self.skin.actions:
            self._press_effect()

    def _say(self, text, *, kind="normal", priority=0, duration_ms=None):
        """头顶弹出对话气泡；高优先级气泡不会被低优先级内容覆盖。"""
        if self._closed:
            return False
        text = str(text or "")
        if not text:
            return False
        try:
            if self.cv.find_withtag("bubble") and priority < self._bubble_priority:
                return False
            self.cv.delete("bubble")
            hx1, hy1, hx2, _ = self.skin.head_box
            edge_margin = self._px(28)
            anchor_x = max(edge_margin,
                           min(self.W - edge_margin, (hx1 + hx2) // 2))
            top = self.skin.bubble_top
            pad = self.skin.bubble_pad
            max_w = max(self._px(80),
                        min(self.skin.bubble_max_width, self.W - self._px(44)))
            if kind == "thinking":
                fg, fill, outline = "#6b7785", "#eef2f7", "#c9d3df"
                tags = ("bubble", "thinking")
            else:
                fg, fill, outline = "#20303c", "#f4f8ff", "#cfe0f0"
                tags = ("bubble", kind)
            font_size = max(7, int(round(9 * self.zoom)))
            t = self.cv.create_text(
                anchor_x, top + self._px(14), text=text, fill=fg, tags=tags,
                font=("Microsoft YaHei UI", font_size), width=max_w,
                justify="center")
            bbox = self.cv.bbox(t)
            if not bbox:
                return False
            side = self._px(8)
            x1 = max(side, bbox[0] - pad)
            y1 = max(top, bbox[1] - self._px(9))
            x2 = min(self.W - side, bbox[2] + pad)
            y2 = bbox[3] + self._px(9)
            tail_w = self._px(18)
            tail_x = min(max(x1 + tail_w, bbox[0] + self._px(12)),
                         x2 - self._px(26))
            tail_tip_y = min(y2 + self._px(13),
                             max(y2 + self._px(8), hy1 - self._px(4)))
            self.cv.create_polygon(rr_points(x1, y1, x2, y2, self._px(10)),
                                   smooth=True, fill=fill, outline=outline,
                                   tags=tags)
            self.cv.create_polygon(tail_x, y2 - 1, tail_x + self._px(9),
                                   tail_tip_y, tail_x + tail_w, y2 - 1,
                                   fill=fill, outline=outline, tags=tags)
            self.cv.tag_raise(t)
            self._bubble_priority = int(priority)
            self._bubble_serial += 1
            serial = self._bubble_serial
            self._last_any_bubble_at = time.monotonic()
            stay = duration_ms if duration_ms is not None else max(
                2200, min(4200, 120 * len(text)))
            self._schedule(stay, lambda: self._clear_bubble(serial))
            return True
        except tk.TclError:
            return False

    def _clear_bubble(self, serial=None):
        try:
            if serial is not None and serial != self._bubble_serial:
                return
            self.cv.delete("bubble")
            self._bubble_priority = 0
            if serial is None:
                # 手动清除时作废仍在等待的旧定时器
                self._bubble_serial += 1
        except tk.TclError:
            pass

    def _jump(self):
        """快速上跳再落回，位移由皮肤清单的 lift_px 决定。"""
        if self._anim in ("jump", "press"):
            return
        token = self._begin("jump")
        lift = int(self._motion_cfg.get("jump", {}).get("lift_px", 16))
        top_margin = int(self.skin.manifest.get("safe_margin", {}).get("top", 28))
        lift = max(4, min(lift, max(6, top_margin - 4)))
        steps = [(round(-0.3 * lift), "jump_stretch"),
                 (round(-0.7 * lift), "jump_stretch"),
                 (-lift, "jump_stretch"),
                 (round(-0.7 * lift), "jump_stretch"),
                 (round(-0.3 * lift), "jump_land"),
                 (0, None)]

        def step(i=0):
            if self._closed or token != self._anim_token:
                return
            if i >= len(steps):
                self._anim = "idle"
                self._jump_y = 0
                self._apply_pos()
                self._set_frame(self._idle_key())
                return
            dy, key = steps[i]
            self._jump_y = dy
            self._apply_pos()
            if key:
                self._set_frame(key)
            self._schedule(45, lambda: step(i + 1))

        step()

    def _emit_fx(self, kind=None):
        """按皮肤配置或心情指定，从嘴部/胸口发射粒子。"""
        kind = str(kind or self.skin.fx_kind or "")
        if kind in ("", "auto"):
            kind = self.skin.fx_kind
        lo, hi = self.skin.fx_count
        count = random.randint(max(1, int(lo)), max(1, int(hi)))
        mx, my = self.skin.mouth_point
        colors = list(self.skin.fx_colors) or ["#9adcf9"]
        for _ in range(count):
            x = mx + random.randint(-self._px(10), self._px(12))
            y = my + random.randint(-self._px(10), self._px(8))
            color = random.choice(colors)
            if kind == "sweat":
                color = "#7fb8e6"
            elif kind == "zzz":
                color = "#8a9bb5"
            tag = f"fx{self._fx_id}"
            self._fx_id += 1
            tags = (tag, "fx")
            try:
                if kind == "bubbles":
                    r = random.randint(self._px(3), self._px(6))
                    self.cv.create_oval(x - r, y - r, x + r, y + r,
                                        outline=color, width=self._px(2),
                                        tags=tags)
                elif kind == "stars":
                    self._draw_star(x, y, color, tags)
                elif kind == "sweat":
                    self._draw_sweat(x, y, color, tags)
                elif kind == "zzz":
                    self._draw_zzz(x, y, color, tags)
                else:
                    self._draw_heart(x, y, color, tags)
            except tk.TclError:
                return
            self._animate_fx(tag, random.uniform(-0.8, 0.8), 0)

    def _draw_sweat(self, x, y, color, tag):
        r = random.randint(self._px(3), self._px(5))
        self.cv.create_oval(x - r, y - r, x + r, y + r,
                            fill=color, outline="", tags=tag)
        self.cv.create_polygon(x - r + 1, y, x, y - r - self._px(4),
                               x + r - 1, y, fill=color, outline="", tags=tag)

    def _draw_zzz(self, x, y, color, tag):
        lo = max(7, self._px(8))
        hi = max(lo, self._px(12))
        self.cv.create_text(x, y, text="Z", fill=color, tags=tag,
                            font=("Arial", random.randint(lo, hi), "bold"))

    def _draw_heart(self, x, y, color, tag):
        r = random.randint(self._px(4), self._px(7))
        self.cv.create_oval(x - r, y - r, x, y, fill=color, outline="", tags=tag)
        self.cv.create_oval(x, y - r, x + r, y, fill=color, outline="", tags=tag)
        self.cv.create_polygon(x - r, y - self._px(2), x + r, y - self._px(2),
                               x, y + r + self._px(3),
                               fill=color, outline="", tags=tag)

    def _draw_star(self, x, y, color, tag):
        import math
        r = random.randint(self._px(4), self._px(7))
        pts = []
        for i in range(10):
            angle = -math.pi / 2 + i * math.pi / 5
            radius = r if i % 2 == 0 else r * 0.45
            pts += [x + radius * math.cos(angle), y + radius * math.sin(angle)]
        self.cv.create_polygon(pts, fill=color, outline="", tags=tag)

    def _animate_fx(self, item, dx, steps):
        if self._closed or steps > 30 or not self.cv.find_withtag(item):
            try:
                self.cv.delete(item)
            except tk.TclError:
                pass
            return
        try:
            self.cv.move(item, dx, -self._px(4))
        except tk.TclError:
            return
        self._schedule(50, lambda: self._animate_fx(item, dx, steps + 1))


class MemoryPickerDialog(tk.Toplevel):
    """从当前角色的历史摘要中单选一条，作为本次聊天的参考上下文。"""

    WIDTH = 480
    HEIGHT = 360

    def __init__(self, parent, theme, entries, *, current_id=None):
        super().__init__(parent)
        self.theme = theme
        self.entries = list(entries)
        self.result = None
        self._index = -1

        self.title("导入历史对话")
        self.configure(bg=theme.bg, padx=14, pady=12)
        self.resizable(False, False)
        self.transient(parent)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())

        tk.Label(
            self, text="选择一条历史摘要作为本次聊天的参考上下文：",
            bg=theme.bg, fg=theme.fg, anchor="w",
            font=("Microsoft YaHei UI", 9)).pack(fill="x")
        tk.Label(
            self, text="同一时刻只会带入一条，可随时更换或清除。",
            bg=theme.bg, fg=theme.gray, anchor="w",
            font=("Microsoft YaHei UI", 8)).pack(fill="x", pady=(2, 8))

        list_frame = tk.Frame(self, bg=theme.bg)
        list_frame.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(
            list_frame, height=9, selectmode="browse",
            exportselection=False, activestyle="none", relief="flat", bd=0,
            bg=theme.input_bg, fg=theme.fg,
            selectbackground=theme.user_bg,
            selectforeground=theme.user_fg,
            highlightbackground=theme.border, highlightthickness=1,
            font=("Microsoft YaHei UI", 9))
        scroll = tk.Scrollbar(
            list_frame, command=self.listbox.yview,
            bg=theme.btn_bg, activebackground=theme.card,
            troughcolor=theme.input_bg, relief="flat", bd=0)
        self.listbox.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.listbox.pack(side="left", fill="both", expand=True)
        self.listbox.bind("<<ListboxSelect>>", self._on_select)
        self.listbox.bind("<Double-Button-1>", self._accept)
        self.listbox.bind("<Return>", self._accept)

        self.preview = tk.Label(
            self, text="", bg=theme.card, fg=theme.fg, justify="left",
            anchor="nw", padx=10, pady=8,
            wraplength=self.WIDTH - 60,
            font=("Microsoft YaHei UI", 9))
        self.preview.pack(fill="x", pady=(8, 8))

        btns = tk.Frame(self, bg=theme.bg)
        btns.pack(fill="x")
        self.clear_btn = tk.Button(
            btns, text="清除导入", relief="flat", bg=theme.btn_bg,
            fg=theme.fg, activebackground=theme.card,
            activeforeground=theme.fg, command=self._clear,
            state="normal" if current_id else "disabled")
        self.clear_btn.pack(side="left")
        cancel_btn = tk.Button(
            btns, text="取消", width=6, relief="flat", bg=theme.btn_bg,
            fg=theme.fg, activebackground=theme.card,
            activeforeground=theme.fg, command=self._cancel)
        cancel_btn.pack(side="right")
        self.ok_btn = tk.Button(
            btns, text="导入", width=6, relief="flat", bg=theme.accent,
            fg=theme.accent_fg, activebackground=theme.accent,
            activeforeground=theme.accent_fg, command=self._accept)
        self.ok_btn.pack(side="right", padx=(0, 6))

        for entry in self.entries:
            self.listbox.insert("end", self._row_text(entry))
        if self.entries:
            index = 0
            if current_id:
                for i, entry in enumerate(self.entries):
                    if entry.memory_id == current_id:
                        index = i
                        break
            self.listbox.selection_set(index)
            self.listbox.activate(index)
            self.listbox.see(index)
            self._show_preview(index)
        else:
            self.listbox.configure(state="disabled")
            self.ok_btn.config(state="disabled")
            self.preview.config(
                text="还没有可导入的记忆摘要。"
                     "关闭聊天窗口时选择“是”即可保存一条。",
                fg=theme.gray)

        self.update_idletasks()
        x = parent.winfo_rootx() + max(
            0, (parent.winfo_width() - self.WIDTH) // 2)
        y = parent.winfo_rooty() + max(
            0, (parent.winfo_height() - self.HEIGHT) // 3)
        self.geometry(f"{self.WIDTH}x{self.HEIGHT}+{x}+{y}")
        self.lift()
        self.grab_set()
        self.listbox.focus_set()

    @staticmethod
    def _row_text(entry):
        snippet = entry.summary.replace("\n", " ")
        if len(snippet) > 32:
            snippet = snippet[:32] + "…"
        return (f"{entry.created_at.strftime('%Y-%m-%d')} · "
                f"{entry.message_count} 条 · {snippet}")

    def _on_select(self, _event=None):
        selection = self.listbox.curselection()
        if not selection:
            return
        self._show_preview(int(selection[0]))

    def _show_preview(self, index):
        if index < 0 or index >= len(self.entries):
            return
        self._index = index
        entry = self.entries[index]
        stamp = entry.created_at.strftime("%Y-%m-%d %H:%M")
        self.preview.config(
            text=f"{stamp} · {entry.message_count} 条消息\n\n"
                 f"{entry.summary}",
            fg=self.theme.fg)

    def _accept(self, _event=None):
        if self._index < 0 or self._index >= len(self.entries):
            return "break"
        self._finish(("select", self.entries[self._index]))
        return "break"

    def _clear(self):
        self._finish(("clear", None))

    def _cancel(self):
        self._finish(None)

    def _finish(self, result):
        self.result = result
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


class PetChatDialog(tk.Toplevel):
    """和当前桌宠聊天：近期原文 + 早期摘要 + 手动导入的历史摘要。"""

    MAX_INPUT_CHARS = 2000

    def __init__(self, app, pet):
        super().__init__(app.root)
        self.app = app
        self.pet = pet
        self.meta = dict(getattr(pet, "_ai_meta", pet_ai.DEFAULT_META))
        self._name = self.meta.get("display_name") or "桌宠"
        self._theme_name = chat_theme.load_theme_name(getattr(app, "cfg", {}))
        self._theme = chat_theme.get_palette(self._theme_name)
        self._closed = False
        self._busy = False
        self._closing = False
        self._prompting = False
        self._gen = 0
        self._save_gen = 0
        self._save_cancel = None
        self._save_lock = threading.Lock()
        self._pending_memory_summary = ""
        self._imported_memory = None
        self._memory_text = ""
        self._session = None
        self._queue = queue.Queue()
        self._poll_id = None
        self._stream_cancel = None
        self._stream_buf = ""
        self._stream_shown = ""
        self._stream_done = False
        self._stream_error = None
        self._stream_final = ""
        self._stream_bubble = None
        self._type_id = None
        self._last_tick_at = None
        self._typing_visible = False
        self._input_resize_id = None
        self._placeholder_on = False
        state = getattr(app, "_last_state", "working")
        try:
            pet_ai.cleanup_stale_chat_sessions()
            pet_ai.cleanup_old_chat_memories()
        except Exception:
            pass

        t = self._theme
        self.title(f"和 {self._name} 聊天")
        self.configure(bg=t.bg, padx=12, pady=10)
        self.resizable(True, True)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())

        self._header = tk.Frame(self, bg=t.bg)
        self._header.pack(fill="x")
        self._title_lbl = tk.Label(self._header, text=self._name, fg=t.accent,
                                   bg=t.bg,
                                   font=("Microsoft YaHei UI", 12, "bold"))
        self._title_lbl.pack(side="left")
        self._subtitle_lbl = tk.Label(self._header, text="AI 桌宠 · 在线",
                                      fg=t.gray, bg=t.bg,
                                      font=("Microsoft YaHei UI", 8))
        self._subtitle_lbl.pack(side="left", padx=(8, 0))
        self.theme_btn = tk.Button(
            self._header, text=self._theme_btn_text(), width=6, relief="flat",
            bg=t.btn_bg, fg=t.fg, activebackground=t.card, activeforeground=t.fg,
            command=self._toggle_theme, font=("Microsoft YaHei UI", 9))
        self.theme_btn.pack(side="right", padx=(0, 6))
        self.clear_btn = tk.Button(
            self._header, text="清空", width=5, relief="flat", bg=t.btn_bg,
            fg=t.fg, activebackground=t.card, activeforeground=t.fg,
            command=self._clear, font=("Microsoft YaHei UI", 9))
        self.clear_btn.pack(side="right", padx=(0, 6))
        self.import_btn = tk.Button(
            self._header, text="导入历史对话", width=8, relief="flat",
            bg=t.btn_bg, fg=t.fg, activebackground=t.card,
            activeforeground=t.fg, command=self._open_memory_picker,
            font=("Microsoft YaHei UI", 9))
        self.import_btn.pack(side="right", padx=(0, 6))

        self._divider = tk.Frame(self, bg=t.border, height=1)
        self._divider.pack(fill="x", pady=(6, 0))

        self._body = tk.Frame(self, bg=t.bg)
        self._body.pack(fill="both", expand=True, pady=(8, 6))
        self.chat_view = chat_view.ChatView(self._body, t, name=self._name)
        self.chat_view.pack(fill="both", expand=True)

        self.notice = tk.Frame(self, bg=t.bg)
        self._notice_lbl = tk.Label(
            self.notice, text="还没有启用 AI。配置好后，就能和 TA 聊天啦～",
            fg=t.gray, bg=t.bg, font=("Microsoft YaHei UI", 9))
        self._notice_lbl.pack(anchor="w")
        self._settings_btn = tk.Button(
            self.notice, text="打开设置", relief="flat", bg=t.btn_bg, fg=t.fg,
            command=self.app._open_settings)
        self._settings_btn.pack(anchor="w", pady=(6, 0))

        self.composer = tk.Frame(self, bg=t.bg)
        self._input_box = tk.Frame(self.composer, bg=t.input_bg,
                                   highlightbackground=t.border,
                                   highlightthickness=1)
        self._input_box.pack(side="left", fill="x", expand=True)
        self.input = tk.Text(
            self._input_box, height=1, width=1, wrap="word", bg=t.input_bg,
            fg=t.fg, insertbackground=t.fg, relief="flat", bd=0, padx=8, pady=6,
            font=("Microsoft YaHei UI", 9))
        self.input.pack(fill="x", expand=True)
        self.input.tag_configure("placeholder", foreground=t.gray)
        self.input.bind("<Key>", self._on_input_key)
        self.input.bind("<Return>", self._on_enter)
        self.input.bind("<Shift-Return>", self._on_shift_enter)
        self.input.bind("<<Modified>>", self._on_input_modified)
        self.input.bind("<FocusOut>", self._on_input_focus_out)
        self.send_btn = tk.Button(
            self.composer, text="发送", width=6, relief="flat", bg=t.accent,
            fg=t.accent_fg, activebackground=t.accent,
            activeforeground=t.accent_fg, command=self._send)
        self.send_btn.pack(side="left", padx=(6, 0))
        self.status_lbl = tk.Label(self, text="", fg=t.gray, bg=t.bg,
                                   font=("Microsoft YaHei UI", 8))
        self._hint_lbl = tk.Label(
            self, text="Enter 发送 · Shift+Enter 换行 · Esc 关闭",
            fg=t.gray, bg=t.bg, font=("Microsoft YaHei UI", 8))
        self._hint_lbl.pack(anchor="w", pady=(4, 0))

        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        width, height = min(460, sw - 80), min(600, sh - 120)
        x = max(0, min(app.root.winfo_x() + 60, sw - width - 20))
        y = max(0, min(app.root.winfo_y() + 60, sh - height - 60))
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(380, 420)
        try:
            self._session = pet_ai.ChatSession(self.meta, state=state)
        except Exception:
            self._session = None
        self._poll_id = self.after(100, self._poll)
        self.on_config_changed()
        self._append(
            "hint",
            f"和 {self._name} 说点什么吧～"
            "（点右上角「导入历史对话」可带入一条历史摘要）")

    # ---- 主题 ----
    def _theme_btn_text(self) -> str:
        return "☀ 浅色" if self._theme_name == "dark" else "☾ 深色"

    def _toggle_theme(self) -> None:
        self._theme_name = ("light" if self._theme_name == "dark"
                            else "dark")
        self._theme = chat_theme.get_palette(self._theme_name)
        try:
            self.app.cfg["chat_theme"] = self._theme_name
            save_config(self.app.cfg)
        except Exception:      # noqa: BLE001 - 存盘失败不影响本次换肤
            pass
        self._apply_theme()

    def _apply_theme(self) -> None:
        """把当前调色板应用到对话框外壳与全部聊天消息。"""
        t = self._theme
        self.configure(bg=t.bg)
        self._header.configure(bg=t.bg)
        self._title_lbl.configure(bg=t.bg, fg=t.accent)
        self._subtitle_lbl.configure(bg=t.bg, fg=t.gray)
        self.theme_btn.configure(bg=t.btn_bg, fg=t.fg,
                                 activebackground=t.card,
                                 activeforeground=t.fg,
                                 text=self._theme_btn_text())
        self.clear_btn.configure(bg=t.btn_bg, fg=t.fg,
                                 activebackground=t.card,
                                 activeforeground=t.fg)
        self.import_btn.configure(bg=t.btn_bg, fg=t.fg,
                                  activebackground=t.card,
                                  activeforeground=t.fg)
        self._divider.configure(bg=t.border)
        self._body.configure(bg=t.bg)
        self.notice.configure(bg=t.bg)
        self._notice_lbl.configure(bg=t.bg, fg=t.gray)
        self._settings_btn.configure(bg=t.btn_bg, fg=t.fg)
        self.composer.configure(bg=t.bg)
        self._input_box.configure(bg=t.input_bg,
                                  highlightbackground=t.border)
        self.input.configure(bg=t.input_bg, fg=t.fg,
                             insertbackground=t.fg)
        self.input.tag_configure("placeholder", foreground=t.gray)
        self.send_btn.configure(bg=t.accent, fg=t.accent_fg,
                                activebackground=t.accent,
                                activeforeground=t.accent_fg)
        self.status_lbl.configure(bg=t.bg, fg=t.gray)
        self._hint_lbl.configure(bg=t.bg, fg=t.gray)
        self.chat_view.set_theme(t)

    # ---- 输入框 ----
    def _set_placeholder(self):
        if self._placeholder_on or self._closed:
            return
        try:
            if self.input.get("1.0", "end-1c"):
                return
            self.input.insert("1.0", f"和 {self._name} 说点什么…",
                              "placeholder")
            self.input.edit_modified(False)
            self._placeholder_on = True
        except tk.TclError:
            pass

    def _clear_placeholder(self):
        if not self._placeholder_on:
            return
        try:
            self.input.delete("1.0", "end")
            self.input.edit_modified(False)
        except tk.TclError:
            return
        self._placeholder_on = False

    def _on_input_key(self, _event):
        self._clear_placeholder()
        return None

    def _on_input_focus_out(self, _event):
        if self._closed:
            return
        try:
            if not self.input.get("1.0", "end-1c"):
                self._placeholder_on = False
                self._set_placeholder()
        except tk.TclError:
            pass

    def _on_input_modified(self, _event=None):
        try:
            if not self.input.edit_modified():
                return
            self.input.edit_modified(False)
        except tk.TclError:
            return
        if self._input_resize_id is not None:
            try:
                self.after_cancel(self._input_resize_id)
            except tk.TclError:
                pass
        self._input_resize_id = self.after(40, self._adjust_input_height)

    def _adjust_input_height(self):
        self._input_resize_id = None
        if self._closed or self._placeholder_on:
            return
        try:
            count = self.input.count("1.0", "end-1c", "displaylines")
        except tk.TclError:
            return
        if isinstance(count, tuple):
            count = count[0] if count else 0
        try:
            lines = int(count)
        except (TypeError, ValueError):
            lines = 1
        try:
            self.input.configure(height=max(1, min(5, lines or 1)))
        except tk.TclError:
            pass

    def _input_text(self):
        if self._placeholder_on:
            return ""
        try:
            return self.input.get("1.0", "end-1c")
        except tk.TclError:
            return ""

    def _reset_input(self):
        try:
            self.input.delete("1.0", "end")
            self.input.configure(height=1)
            self.input.edit_modified(False)
        except tk.TclError:
            return
        self._placeholder_on = False
        self._set_placeholder()

    # ---- 显示 ----
    def _append(self, tag, text):
        try:
            self.chat_view.add_message(tag, str(text))
        except tk.TclError:
            pass

    def on_config_changed(self):
        if self._closed:
            return
        cfg = pet_ai.clean_ai_config(self.app.cfg.get("ai"))
        ready = pet_ai.is_ai_ready(cfg)
        locked = self._closing
        try:
            if ready:
                self.notice.pack_forget()
                self.composer.pack(fill="x")
                self.status_lbl.pack(anchor="w", pady=(2, 0))
                self.input.config(state="disabled" if locked else "normal")
                self.clear_btn.config(
                    state="disabled" if locked else "normal")
                self.import_btn.config(
                    state="disabled" if locked else "normal")
                self.send_btn.config(
                    state="disabled" if (self._busy or locked) else "normal")
                if not locked:
                    self._set_placeholder()
                    self.input.focus_set()
            else:
                self.composer.pack_forget()
                self.status_lbl.pack_forget()
                self.notice.pack(fill="x")
        except tk.TclError:
            pass

    def _set_status(self, text, color=None):
        try:
            self.status_lbl.config(text=text, fg=color or self._theme.gray)
        except tk.TclError:
            pass

    # ---- 发送 / 接收 ----
    def _on_enter(self, _event):
        self._send()
        return "break"

    def _on_shift_enter(self, _event):
        self._clear_placeholder()
        try:
            self.input.insert("insert", "\n")
            self.input.see("insert")
        except tk.TclError:
            pass
        return "break"

    def _send(self):
        if self._busy or self._closed or self._closing:
            return
        cfg = pet_ai.clean_ai_config(self.app.cfg.get("ai"))
        if not pet_ai.is_ai_ready(cfg):
            self.on_config_changed()
            return
        text = self._input_text().strip()[:self.MAX_INPUT_CHARS]
        if not text:
            return
        try:
            self.pet._note_mind_event("chat")
        except Exception:
            pass
        self._reset_input()
        state = getattr(self.app, "_last_state", "working")
        system_prompt = pet_ai.build_chat_system_prompt(
            self.meta, state, reply_length=cfg["chat_reply_length"])
        session = self._session
        if session is not None:
            session.append("user", text)
            session.save()
        self._append("user", text)
        self._busy = True
        self.send_btn.config(state="disabled")
        self._set_status(f"{self._name} 正在思考…", self._theme.accent)
        self._gen += 1
        gen = self._gen
        self._reset_stream_state()
        cancel = threading.Event()
        self._stream_cancel = cancel
        try:
            self._stream_bubble = self.chat_view.add_message("assistant", "")
            self._typing_visible = True
            self.chat_view.show_typing()
        except tk.TclError:
            self._stream_bubble = None
        snapshot = {
            "cfg": cfg,
            "system_prompt": system_prompt,
            "memory_text": self._memory_text,
            "summary": session.summary if session else "",
            "summarized_count": session.summarized_count if session else 0,
            "messages": session.pending_messages() if session else [],
            "name": self._name,
        }
        threading.Thread(target=self._chat_worker,
                         args=(gen, snapshot, cancel), daemon=True).start()

    def _chat_worker(self, gen, snapshot, cancel):
        try:
            plan = pet_ai.plan_context(
                snapshot["messages"], snapshot["summarized_count"])
            summary = snapshot["summary"]
            if plan.needs_fold:
                self._queue.put(("status", gen, "正在整理早期对话…"))
                try:
                    new_summary = pet_ai.summarize_history(
                        snapshot["cfg"], summary, plan.fold_messages)
                except pet_ai.AIError as exc:
                    self._queue.put(("fold_err", gen, str(exc)))
                except Exception:
                    self._queue.put(("fold_err", gen, "上下文整理失败。"))
                else:
                    self._queue.put(("fold", gen, new_summary,
                                     plan.new_summarized_count))
                    summary = new_summary
            self._queue.put(
                ("status", gen, f"{snapshot['name']} 正在思考…"))
            messages = pet_ai.build_chat_messages(
                snapshot["system_prompt"], summary,
                plan.request_messages,
                memory_text=snapshot["memory_text"])
            reply = pet_ai.stream_chat_completion(
                snapshot["cfg"], messages,
                on_delta=lambda chunk: self._queue.put(
                    ("delta", gen, chunk)),
                cancel=cancel)
        except pet_ai.AICancelled:
            return
        except pet_ai.AIError as exc:
            if cancel.is_set():
                return
            self._queue.put(("err", gen, str(exc)))
        except Exception:
            if cancel.is_set():
                return
            self._queue.put(("err", gen, "对话失败，请稍后再试。"))
        else:
            self._queue.put(("ok", gen, reply))

    # ---- 流式显示 ----
    def _reset_stream_state(self):
        self._stream_buf = ""
        self._stream_shown = ""
        self._stream_done = False
        self._stream_error = None
        self._stream_final = ""
        self._stream_bubble = None
        self._stream_cancel = None
        self._last_tick_at = None
        if self._type_id is not None:
            try:
                self.after_cancel(self._type_id)
            except tk.TclError:
                pass
            self._type_id = None

    def _cancel_stream(self):
        cancel = self._stream_cancel
        if cancel is not None:
            cancel.set()
        try:
            self.chat_view.hide_typing()
        except tk.TclError:
            pass
        self._typing_visible = False
        self._reset_stream_state()

    def _schedule_type_tick(self, gen):
        if self._type_id is None:
            self._type_id = self.after(0, lambda: self._type_tick(gen))

    def _on_delta(self, gen, chunk):
        chunk = str(chunk or "")
        if not chunk or self._closed or gen != self._gen:
            return
        self._stream_buf += chunk
        self._schedule_type_tick(gen)

    def _on_stream_ok(self, gen, reply):
        if self._closed or gen != self._gen:
            return
        reply = str(reply or "")
        self._stream_done = True
        self._stream_final = reply
        if not self._stream_buf and not self._stream_shown and reply:
            self._stream_buf = reply
        session = self._session
        if session is not None and reply:
            session.append("assistant", reply)
            session.save()
        self._schedule_type_tick(gen)

    def _on_stream_err(self, gen, message):
        if self._closed or gen != self._gen:
            return
        self._stream_error = str(message or "对话失败，请稍后再试。")
        self._schedule_type_tick(gen)

    def _type_tick(self, gen):
        self._type_id = None
        if self._closed or gen != self._gen:
            return
        now = time.monotonic()
        if self._last_tick_at is None:
            elapsed_ms = stream_pacing.BASE_INTERVAL_MS
        else:
            elapsed_ms = (now - self._last_tick_at) * 1000.0
        self._last_tick_at = now
        buf = self._stream_buf
        if buf:
            step = stream_pacing.typewriter_step(
                elapsed_ms, len(buf), self._stream_done)
            chunk, self._stream_buf = buf[:step], buf[step:]
            self._stream_shown += chunk
            if self._typing_visible:
                self._typing_visible = False
                try:
                    self.chat_view.hide_typing()
                except tk.TclError:
                    pass
            render_started = time.monotonic()
            if self._stream_bubble is not None:
                try:
                    self.chat_view.set_message_text(
                        self._stream_bubble, self._stream_shown,
                        final=False)
                except tk.TclError:
                    pass
            render_ms = (time.monotonic() - render_started) * 1000.0
            delay = stream_pacing.next_delay_ms(render_ms)
            self._type_id = self.after(delay, lambda: self._type_tick(gen))
            return
        if self._stream_done:
            self._finish_success()
        elif self._stream_error is not None:
            self._finish_error()
        else:
            self._last_tick_at = None
            self._type_id = self.after(
                stream_pacing.IDLE_INTERVAL_MS,
                lambda: self._type_tick(gen))

    def _finish_success(self):
        bubble = self._stream_bubble
        text = self._stream_final or self._stream_shown
        if bubble is not None and text:
            try:
                self.chat_view.set_message_text(bubble, text, final=True)
            except tk.TclError:
                pass
        try:
            self.chat_view.hide_typing()
        except tk.TclError:
            pass
        self._typing_visible = False
        self._reset_stream_state()
        self._set_idle()

    def _finish_error(self):
        message = self._stream_error or "对话失败，请稍后再试。"
        bubble = self._stream_bubble
        shown = self._stream_shown
        if shown and bubble is not None:
            try:
                self.chat_view.set_message_text(bubble, shown, final=True)
            except tk.TclError:
                pass
            self._append(
                "hint",
                f"（回复中断：{pet_ai.short_reply(message, 80)}）")
        elif bubble is not None:
            try:
                self.chat_view.remove_message(bubble)
            except tk.TclError:
                pass
            self._append(
                "error",
                f"（暂时无法回复：{pet_ai.short_reply(message, 80)}）")
        try:
            self.chat_view.hide_typing()
        except tk.TclError:
            pass
        self._typing_visible = False
        self._reset_stream_state()
        self._set_idle()

    def _set_idle(self):
        self._busy = False
        if self._closed:
            return
        try:
            self.send_btn.config(state="normal")
            self.clear_btn.config(state="normal")
            self.status_lbl.config(text="")
            self.input.focus_set()
        except tk.TclError:
            pass

    def _poll(self):
        if self._closed:
            return
        try:
            while not self._closed:
                try:
                    msg = self._queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle(msg)
                except Exception:
                    continue  # 单条事件失败不停止轮询
        except tk.TclError:
            return
        if not self._closed:
            try:
                self._poll_id = self.after(100, self._poll)
            except tk.TclError:
                pass

    def _handle(self, msg):
        if self._closed:
            return
        kind = msg[0]
        if kind in ("mem_ok", "mem_summary_err", "mem_save_err"):
            self._handle_memory(msg)
            return
        gen = msg[1] if len(msg) > 1 else None
        if gen != self._gen:
            return
        if kind == "status":
            self._set_status(msg[2], self._theme.accent)
            return
        if kind == "hint":
            self._append("hint", str(msg[2]))
            return
        if kind == "fold":
            session = self._session
            if session is not None and session.apply_fold(msg[2], msg[3]):
                session.save()
            return
        if kind == "fold_err":
            self._append(
                "hint",
                "（上下文整理失败，本轮先带最近对话继续："
                f"{pet_ai.short_reply(str(msg[2]), 60)}）")
            return
        if kind == "delta":
            self._on_delta(gen, msg[2])
            return
        if kind == "ok":
            self._on_stream_ok(gen, msg[2])
            return
        if kind == "err":
            self._on_stream_err(gen, msg[2])
            return

    # ---- 导入历史对话 ----
    def _open_memory_picker(self):
        if self._closed or self._closing:
            return
        try:
            entries = pet_ai.list_chat_memories(self.meta)
        except Exception:
            entries = []
        current_id = (self._imported_memory.memory_id
                      if self._imported_memory is not None else None)
        dialog = MemoryPickerDialog(self, self._theme, entries,
                                    current_id=current_id)
        try:
            self.wait_window(dialog)
        except tk.TclError:
            return
        if self._closed or self._closing:
            return
        result = dialog.result
        if not result:
            return
        action, entry = result
        if action == "clear":
            self._clear_imported_memory()
        elif action == "select" and entry is not None:
            self._set_imported_memory(entry)

    def _set_imported_memory(self, entry):
        self._imported_memory = entry
        self._memory_text = pet_ai.format_chat_memory(entry)
        self._update_context_ui()
        self._append(
            "hint",
            f"已导入 {entry.created_at.strftime('%Y-%m-%d')} 的上下文"
            f"（{entry.message_count} 条消息），之后的回复会参考这条摘要。")

    def _clear_imported_memory(self):
        if self._imported_memory is None:
            return
        self._imported_memory = None
        self._memory_text = ""
        self._update_context_ui()
        self._append("hint", "已清除导入的上下文，之后的回复不再参考历史摘要。")

    def _update_context_ui(self):
        entry = self._imported_memory
        try:
            if entry is None:
                self.import_btn.config(text="导入历史对话")
                self._subtitle_lbl.config(text="AI 桌宠 · 在线")
            else:
                self.import_btn.config(text="更换上下文")
                self._subtitle_lbl.config(
                    text="AI 桌宠 · 上下文 "
                         + entry.created_at.strftime("%Y-%m-%d"))
        except tk.TclError:
            pass

    def _clear(self):
        if self._closed or self._closing:
            return
        session = self._session
        if session is None or not session.messages:
            return
        if not messagebox.askyesno("清空对话", "清空当前对话记录？", parent=self):
            return
        if self._closed:
            return
        self._gen += 1
        self._cancel_stream()
        self._busy = False
        session.reset()
        session.save()
        try:
            self.chat_view.clear()
            if self._imported_memory is not None:
                self._append(
                    "hint", "已清空对话，导入的上下文仍会生效。")
            self.send_btn.config(state="normal")
            self.clear_btn.config(state="normal")
            self.status_lbl.config(text="")
            self._reset_input()
            self.input.focus_set()
        except tk.TclError:
            pass

    # ---- 生命周期 ----
    def show(self):
        """从最小化/后台状态恢复；不清空会话或流式状态。"""
        if self._closed:
            return
        self.deiconify()
        self.lift()
        self.focus_force()
        if not self._closing:
            try:
                self.input.focus_set()
            except tk.TclError:
                pass

    def _close(self):
        if self._closed or self._closing or self._prompting:
            return
        session = self._session
        if session is None or not session.messages:
            self.destroy()
            return
        self._prompting = True
        try:
            action = self._ask_close_action()
        finally:
            self._prompting = False
        if self._closed or action is None:
            return
        if action == "save":
            self._begin_save()
        else:
            self.destroy()

    def _ask_close_action(self):
        """关闭前询问，返回 "save" / "discard" / None（取消）。"""
        if self._busy:
            try:
                ok = messagebox.askyesno(
                    "正在回复",
                    "正在等待回复，关闭会中断本次回复。仍要关闭吗？",
                    parent=self)
            except tk.TclError:
                return None
            if not ok or self._closed:
                return None
            self._gen += 1
            self._cancel_stream()
            self._set_idle()
        cfg = pet_ai.clean_ai_config(self.app.cfg.get("ai"))
        if not pet_ai.is_ai_ready(cfg):
            try:
                give_up = messagebox.askyesno(
                    "无法保存记忆",
                    "AI 当前不可用，无法压缩对话。是否放弃保存并关闭？",
                    parent=self)
            except tk.TclError:
                return None
            return "discard" if give_up else None
        try:
            choice = messagebox.askyesnocancel(
                "保存对话",
                "要把这次聊天压缩成摘要，保存为长期记忆吗？\n"
                "只保存摘要，不会保留完整原文；记忆保留 30 天。",
                parent=self)
        except tk.TclError:
            return None
        if choice is None:
            return None
        return "save" if choice else "discard"

    def _begin_save(self):
        if self._closed or self._closing:
            return
        session = self._session
        if session is None or not session.messages:
            self.destroy()
            return
        self._closing = True
        self._save_gen += 1
        token = self._save_gen
        cancel = threading.Event()
        with self._save_lock:
            self._save_cancel = cancel
        snapshot = {
            "cfg": pet_ai.clean_ai_config(self.app.cfg.get("ai")),
            "meta": dict(self.meta),
            "summary": session.summary,
            "messages": session.pending_messages(),
            "created_at": session.created_at,
            "message_count": len(session.messages),
            "session_id": session.session_id,
            "pending_summary": self._pending_memory_summary,
        }
        try:
            self.input.config(state="disabled")
            self.send_btn.config(state="disabled")
            self.clear_btn.config(state="disabled")
        except tk.TclError:
            pass
        self._set_status("正在压缩并保存记忆…", self._theme.accent)
        threading.Thread(target=self._save_worker,
                         args=(token, cancel, snapshot),
                         daemon=True).start()

    def _save_worker(self, token, cancel, snapshot):
        summary = snapshot["pending_summary"]
        try:
            if not summary:
                summary = pet_ai.summarize_history(
                    snapshot["cfg"], snapshot["summary"],
                    snapshot["messages"])
            if cancel.is_set():
                return
            with self._save_lock:
                if cancel.is_set():
                    return
                path = pet_ai.save_chat_memory(
                    snapshot["meta"], summary,
                    session_created_at=snapshot["created_at"],
                    message_count=snapshot["message_count"],
                    session_id=snapshot["session_id"])
            if path:
                self._queue.put(("mem_ok", token))
            else:
                self._queue.put(
                    ("mem_save_err", token, "记忆文件写入失败。", summary))
        except pet_ai.AIError as exc:
            self._queue.put(("mem_summary_err", token, str(exc)))
        except Exception:
            self._queue.put(("mem_summary_err", token, "记忆压缩失败。"))

    def _handle_memory(self, msg):
        token = msg[1] if len(msg) > 1 else None
        if token != self._save_gen:
            return
        kind = msg[0]
        if kind == "mem_ok":
            self.destroy()
            return
        if kind == "mem_save_err" and len(msg) > 3:
            self._pending_memory_summary = str(msg[3] or "")
        else:
            self._pending_memory_summary = ""
        self._closing = False
        self._set_status("")
        self.on_config_changed()
        detail = str(msg[2]) if len(msg) > 2 else ""
        try:
            choice = messagebox.askyesnocancel(
                "保存失败",
                "对话压缩/保存失败："
                f"{pet_ai.short_reply(detail, 120)}\n\n"
                "选择“是”重试，选择“否”放弃保存并关闭，"
                "选择“取消”留在窗口。",
                parent=self)
        except tk.TclError:
            return
        if self._closed or choice is None:
            return
        if choice:
            self._begin_save()
        else:
            self.destroy()

    def destroy(self):
        if self._closed:
            return
        self._closed = True
        self._gen += 1
        self._save_gen += 1
        self._cancel_stream()
        if self._input_resize_id is not None:
            try:
                self.after_cancel(self._input_resize_id)
            except tk.TclError:
                pass
            self._input_resize_id = None
        lock = getattr(self, "_save_lock", None)
        cancel = self._save_cancel
        if cancel is not None:
            cancel.set()
        if lock is not None and lock.acquire(blocking=False):
            try:
                self._save_cancel = None
            finally:
                lock.release()
        if self._poll_id is not None:
            try:
                self.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None
        pet = self.pet
        if pet is not None and getattr(pet, "_chat_dialog", None) is self:
            pet._chat_dialog = None
        session = self._session
        self._session = None
        if session is not None:
            try:
                session.close()
            except Exception:
                pass
        try:
            super().destroy()
        except tk.TclError:
            pass


class SettingsDialog(tk.Toplevel):
    def __init__(self, app: FloatingWindow):
        super().__init__(app.root)
        self.app = app
        self._updating = False   # 防 trace 递归：写折算值时抑制回调
        c = app.cfg

        self.title("WorkTimer 设置")
        self.configure(bg=BG, padx=16, pady=12)
        self.resizable(False, False)
        self.transient(app.root)
        self.attributes("-topmost", True)
        self.grab_set()

        # 深色单选按钮样式（Radiobutton 无弹出层，不受 grab_set 影响）
        rstyle = ttk.Style(self)
        rstyle.theme_use("clam")
        rstyle.configure("wt.TRadiobutton", background=BG, foreground=FG,
                         focuscolor=BG, font=("Microsoft YaHei UI", 9))
        rstyle.map("wt.TRadiobutton",
                   background=[("active", BG)],
                   foreground=[("active", ACCENT), ("selected", ACCENT)])

        # 固定窗口大小；内容超出时用滚轮 / 滚动条查看
        sc_w, sc_h = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{min(560, sc_w - 80)}x{min(720, sc_h - 120)}")
        scroll_host = tk.Frame(self, bg=BG)
        scroll_host.pack(fill="both", expand=True)
        self._canvas = tk.Canvas(scroll_host, bg=BG, highlightthickness=0,
                                 bd=0)
        self._canvas.pack(side="left", fill="both", expand=True)
        vbar = tk.Scrollbar(scroll_host, orient="vertical",
                            command=self._canvas.yview)
        vbar.pack(side="right", fill="y")
        self._canvas.configure(yscrollcommand=vbar.set)
        body = tk.Frame(self._canvas, bg=BG)
        self._body_window = self._canvas.create_window(
            (0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda _e: self._canvas.configure(
            scrollregion=self._canvas.bbox("all")))
        self._canvas.bind("<Configure>", lambda e: self._canvas.itemconfigure(
            self._body_window, width=e.width))

        def row(label):
            f = tk.Frame(body, bg=BG)
            f.pack(fill="x", pady=3)
            tk.Label(f, text=label, fg=FG, bg=BG, width=14, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
            return f

        def airow(label):
            """AI 区行距更紧凑，避免设置窗口在小屏上被截断。"""
            f = tk.Frame(body, bg=BG)
            f.pack(fill="x", pady=1)
            tk.Label(f, text=label, fg=FG, bg=BG, width=14, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(side="left")
            return f

        def radios(parent, var, values):
            for text in values:
                ttk.Radiobutton(parent, text=text, variable=var, value=text,
                                style="wt.TRadiobutton").pack(side="left", padx=(0, 14))

        def section(title, divider=True):
            """统一的大分组标题；返回标题 Frame，便于在右侧追加控件。"""
            if divider:
                tk.Frame(body, bg="#3a4048",
                         height=1).pack(fill="x", pady=(8, 6))
            head = tk.Frame(body, bg=BG)
            head.pack(fill="x")
            tk.Label(head, text=title, fg=ACCENT, bg=BG,
                     font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
            return head

        # ---- 工作时间 ----
        section("工作时间", divider=False)

        # 休息制度（单选按钮，替代无法与 grab 共存的 Combobox）
        def weekend_text(cfg):
            if cfg.get("weekend_mode") != "single":
                return "双休"
            return "单休（休周六）" if cfg.get("rest_day") == "sat" else "单休（休周日）"

        f = row("休息制度")
        self.weekend_var = tk.StringVar(value=weekend_text(c))
        radios(f, self.weekend_var, ["双休", "单休（休周日）", "单休（休周六）"])

        f = row("上班时间")
        self.start_var = tk.StringVar(value=c["work_start"])
        tk.Entry(f, textvariable=self.start_var, width=20, bg="#2a2f38", fg=FG,
                 insertbackground=FG, relief="flat").pack(side="left")

        f = row("下班时间")
        self.end_var = tk.StringVar(value=c["work_end"])
        tk.Entry(f, textvariable=self.end_var, width=20, bg="#2a2f38", fg=FG,
                 insertbackground=FG, relief="flat").pack(side="left")

        f = row("午休开始 ~ 结束")
        lf = tk.Frame(f, bg=BG)
        lf.pack(side="left")
        self.lunch1_var = tk.StringVar(value=c["lunch_start"])
        self.lunch2_var = tk.StringVar(value=c["lunch_end"])
        tk.Entry(lf, textvariable=self.lunch1_var, width=8, bg="#2a2f38", fg=FG,
                 insertbackground=FG, relief="flat").pack(side="left")
        tk.Label(lf, text="  ~  ", fg=GRAY, bg=BG).pack(side="left")
        tk.Entry(lf, textvariable=self.lunch2_var, width=8, bg="#2a2f38", fg=FG,
                 insertbackground=FG, relief="flat").pack(side="left")

        # ---- 薪资统计 ----
        section("薪资统计")

        # 薪资模式
        f = row("薪资模式")
        self.mode_var = tk.StringVar(value="月薪" if c["pay_mode"] == "monthly" else "时薪")
        radios(f, self.mode_var, ["月薪", "时薪"])

        f = row("月薪（元/月）")
        self.monthly_var = tk.StringVar(value=str(c["monthly_salary"]))
        self.monthly_entry = tk.Entry(f, textvariable=self.monthly_var, width=20,
                                      bg="#2a2f38", fg=FG, insertbackground=FG,
                                      readonlybackground="#2a2f38",
                                      relief="flat")
        self.monthly_entry.pack(side="left")

        f = row("时薪（元/小时）")
        self.hourly_var = tk.StringVar(value=str(c["hourly_salary"]))
        self.hourly_entry = tk.Entry(f, textvariable=self.hourly_var, width=20,
                                     bg="#2a2f38", fg=FG, insertbackground=FG,
                                     readonlybackground="#2a2f38",
                                     relief="flat")
        self.hourly_entry.pack(side="left")

        f = row("发薪日（每月）")
        self.payday_var = tk.StringVar(value=str(c.get("payday", 15)))
        tk.Spinbox(f, from_=1, to=31, textvariable=self.payday_var, width=5,
                   bg="#2a2f38", fg=FG, buttonbackground="#3a4048",
                   insertbackground=FG, relief="flat").pack(side="left")
        tk.Label(f, text=" 日（小月自动取月末）", fg=GRAY, bg=BG,
                 font=("Microsoft YaHei UI", 8)).pack(side="left")

        self.api_var = tk.BooleanVar(value=bool(c["use_holiday_api"]))
        tk.Checkbutton(body, text="启用节假日 API（自动判断工作日/调休/节假日）",
                       variable=self.api_var, fg=FG, bg=BG, selectcolor="#2a2f38",
                       activebackground=BG, activeforeground=FG,
                       font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(4, 2))

        self.tip_lbl = tk.Label(body, fg=GRAY, bg=BG, font=("Microsoft YaHei UI", 8),
                                justify="left", anchor="w", text="")
        self.tip_lbl.pack(anchor="w", pady=(0, 2))
        self._sync_mode_fields()
        # 时间/制度/薪资字段变动时刷新提示里的有效时薪
        for var in (self.start_var, self.end_var, self.lunch1_var, self.lunch2_var,
                    self.weekend_var, self.monthly_var, self.hourly_var):
            var.trace_add("write", lambda *_: self._update_tip())
        self.mode_var.trace_add("write", lambda *_: self._sync_mode_fields())

        # ---- 桌宠陪伴（本地为主，AI 只用于素材池与低频情绪反馈）----
        section("桌宠陪伴（大部分行为不消耗 Token）")
        mind_cfg = pet_mind.clean_mind_config(c.get("mind"))
        self.mind_enabled_var = tk.BooleanVar(value=bool(mind_cfg["enabled"]))
        tk.Checkbutton(body, text="启用陪伴（心情 / 好感 / 碎碎念）",
                       variable=self.mind_enabled_var, fg=FG, bg=BG,
                       selectcolor="#2a2f38", activebackground=BG,
                       activeforeground=FG,
                       font=("Microsoft YaHei UI", 9)).pack(
                           anchor="w", pady=(2, 0))

        f = row("碎碎念")
        self.mind_thought_interval_var = tk.StringVar(
            value=str(mind_cfg["thought_interval_s"]))
        tk.Spinbox(f, from_=pet_mind.THOUGHT_INTERVAL_MIN_S,
                   to=pet_mind.THOUGHT_INTERVAL_MAX_S,
                   textvariable=self.mind_thought_interval_var,
                   width=5, bg="#2a2f38", fg=FG, buttonbackground="#3a4048",
                   insertbackground=FG, relief="flat").pack(side="left")
        tk.Label(f, text=" 秒一次（10~3600）", fg=GRAY, bg=BG,
                 font=("Microsoft YaHei UI", 8)).pack(side="left")

        # 监控管理（健康提醒）
        f = row("监控管理")
        self.reminder_var = tk.BooleanVar(value=bool(c.get("reminder_enabled", True)))
        tk.Checkbutton(f, text="健康提醒：每", variable=self.reminder_var, fg=FG, bg=BG,
                       selectcolor="#2a2f38", activebackground=BG,
                       activeforeground=FG,
                       font=("Microsoft YaHei UI", 9)).pack(side="left")
        self.reminder_interval_var = tk.StringVar(
            value=str(c.get("reminder_interval_min", 60)))
        tk.Spinbox(f, from_=5, to=240, textvariable=self.reminder_interval_var,
                   width=5, bg="#2a2f38", fg=FG, buttonbackground="#3a4048",
                   insertbackground=FG, relief="flat").pack(side="left")
        tk.Label(f, text=" 分钟（仅上班时段）", fg=GRAY, bg=BG,
                 font=("Microsoft YaHei UI", 8)).pack(side="left")

        self.mind_heartbeat_var = tk.BooleanVar(
            value=bool(mind_cfg["ai_heartbeat_enabled"]))
        tk.Checkbutton(body, text="启用低频 AI 情绪反馈（仅长时间空闲，每次 ≤120 tokens）",
                       variable=self.mind_heartbeat_var, fg=FG, bg=BG,
                       selectcolor="#2a2f38", activebackground=BG,
                       activeforeground=FG,
                       font=("Microsoft YaHei UI", 9)).pack(anchor="w")

        f = airow("情绪反馈")
        self.mind_heartbeat_day_var = tk.StringVar(
            value=str(mind_cfg["heartbeat_per_day"]))
        tk.Spinbox(f, from_=0, to=10, textvariable=self.mind_heartbeat_day_var,
                   width=3, bg="#2a2f38", fg=FG, buttonbackground="#3a4048",
                   insertbackground=FG, relief="flat").pack(side="left")
        tk.Label(f, text="次/天 · 空闲", fg=GRAY, bg=BG,
                 font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(4, 0))
        self.mind_idle_var = tk.StringVar(
            value=str(mind_cfg["heartbeat_idle_min"]))
        tk.Spinbox(f, from_=1, to=60, textvariable=self.mind_idle_var,
                   width=3, bg="#2a2f38", fg=FG, buttonbackground="#3a4048",
                   insertbackground=FG, relief="flat").pack(side="left")
        tk.Label(f, text="分钟后 · 安静时段", fg=GRAY, bg=BG,
                 font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(4, 0))
        self.mind_quiet_start_var = tk.StringVar(
            value=mind_cfg["quiet_start"])
        tk.Entry(f, textvariable=self.mind_quiet_start_var, width=6,
                 bg="#2a2f38", fg=FG, insertbackground=FG,
                 relief="flat").pack(side="left")
        tk.Label(f, text="-", fg=GRAY, bg=BG).pack(side="left", padx=2)
        self.mind_quiet_end_var = tk.StringVar(value=mind_cfg["quiet_end"])
        tk.Entry(f, textvariable=self.mind_quiet_end_var, width=6,
                 bg="#2a2f38", fg=FG, insertbackground=FG,
                 relief="flat").pack(side="left")

        self.mind_supplement_var = tk.BooleanVar(
            value=bool(mind_cfg["auto_pool_supplement"]))
        tk.Checkbutton(
            body, text="碎碎念不足时自动补充（每个时段独立冷却，用完后复用已用碎碎念）",
            variable=self.mind_supplement_var, fg=FG, bg=BG,
            selectcolor="#2a2f38", activebackground=BG,
            activeforeground=FG,
            font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        f = airow("补充冷却")
        self.mind_pool_cooldown_var = tk.StringVar(
            value=str(mind_cfg["pool_cooldown_min"]))
        tk.Spinbox(f, from_=5, to=180,
                   textvariable=self.mind_pool_cooldown_var,
                   width=4, bg="#2a2f38", fg=FG, buttonbackground="#3a4048",
                   insertbackground=FG, relief="flat").pack(side="left")
        tk.Label(f, text="分钟/每个时段 · 每次约 1.2k tokens", fg=GRAY, bg=BG,
                 font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(4, 0))

        f = tk.Frame(body, bg=BG)
        f.pack(fill="x", pady=(4, 0))
        pet_open = pet_window_open(self.app)
        self.mind_pool_btn = tk.Button(
            f, text="生成碎碎念…", width=14, relief="flat",
            bg="#3a4048", fg=FG, command=self._generate_mind_pool)
        self.mind_pool_btn.pack(side="left")
        if not pet_open:
            self.mind_pool_btn.config(state="disabled")
        self.mind_reset_btn = tk.Button(
            f, text="重置心情/好感", width=11, relief="flat",
            bg="#3a4048", fg=FG, command=self._reset_mind_state)
        self.mind_reset_btn.pack(side="left", padx=(6, 0))
        self.mind_status_lbl = tk.Label(
            f, text="", fg=GRAY, bg=BG, font=("Microsoft YaHei UI", 8))
        self.mind_status_lbl.pack(side="left", padx=(8, 0))
        if not pet_open:
            self.mind_status_lbl.config(
                text="桌宠未打开，打开桌宠后才能生成碎碎念")
        self._mind_queue = queue.Queue()
        self._mind_poll = None
        self._mind_busy = False

        tk.Label(body, text="碎碎念按角色存入未用池，说过的进入已用回收池；"
                            "保留 30 天、各最多 400 条；未用碎碎念不足时只补充"
                            "当前时段 + common（每次 10 条），每个时段独立冷却；"
                            "用完后按最久未用顺序复用，最后使用内置台词。"
                            "情绪反馈每次 ≤120 tokens；其余全部本地完成。",
                 fg=GRAY, bg=BG, wraplength=430, justify="left",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(2, 6))

        # ---- AI 接入（可选，OpenAI 兼容）----
        head = section("AI 接入（可选）")
        ai = pet_ai.clean_ai_config(c.get("ai"))
        self.ai_enabled_var = tk.BooleanVar(value=bool(ai["enabled"]))
        self.ai_enabled_chk = tk.Checkbutton(
            head, text="启用 AI（总开关）", variable=self.ai_enabled_var,
            command=self._refresh_ai_edit_state, fg=FG, bg=BG,
            selectcolor="#2a2f38", activebackground=BG,
            activeforeground=FG, font=("Microsoft YaHei UI", 9))
        self.ai_enabled_chk.pack(side="right")

        f = airow("服务预设")
        self.ai_provider_var = tk.StringVar(value=ai["provider"])
        self.ai_preset_btn = tk.Menubutton(
            f, text="", width=18, bg="#2a2f38", fg=FG,
            activebackground="#3a4048", activeforeground=FG, relief="flat",
            font=("Microsoft YaHei UI", 9))
        preset_menu = tk.Menu(self.ai_preset_btn, tearoff=0)
        for preset in pet_ai.provider_presets():
            preset_menu.add_command(
                label=preset.name,
                command=lambda p=preset: self._apply_ai_preset(p))
        self.ai_preset_btn.config(menu=preset_menu)
        self.ai_preset_btn.pack(side="left")
        self.ai_doc_btn = tk.Button(
            f, text="文档", width=5, relief="flat", bg="#3a4048", fg=FG,
            command=self._open_ai_docs)
        self.ai_doc_btn.pack(side="left", padx=(6, 0))

        f = airow("接口地址")
        self.ai_base_var = tk.StringVar(value=ai["base_url"])
        self.ai_base_entry = tk.Entry(
            f, textvariable=self.ai_base_var, width=42, bg="#2a2f38", fg=FG,
            insertbackground=FG, relief="flat")
        self.ai_base_entry.pack(side="left")

        f = airow("模型")
        self.ai_model_var = tk.StringVar(value=ai["model"])
        self.ai_model_entry = tk.Entry(
            f, textvariable=self.ai_model_var, width=28, bg="#2a2f38", fg=FG,
            insertbackground=FG, relief="flat")
        self.ai_model_entry.pack(side="left")
        self.ai_model_hint = tk.Label(
            f, text="", fg=GRAY, bg=BG, font=("Microsoft YaHei UI", 8))
        self.ai_model_hint.pack(side="left", padx=(6, 0))

        f = airow("API Key")
        self.ai_key_var = tk.StringVar(value=ai["api_key"])
        self.ai_key_entry = tk.Entry(
            f, textvariable=self.ai_key_var, width=28, show="*", bg="#2a2f38",
            fg=FG, insertbackground=FG, relief="flat")
        self.ai_key_entry.pack(side="left")
        self.ai_key_show_var = tk.BooleanVar(value=False)
        self.ai_key_show_chk = tk.Checkbutton(
            f, text="显示", variable=self.ai_key_show_var,
            command=self._toggle_ai_key, fg=FG, bg=BG,
            selectcolor="#2a2f38", activebackground=BG,
            activeforeground=FG, font=("Microsoft YaHei UI", 8))
        self.ai_key_show_chk.pack(side="left", padx=(6, 0))

        f = airow("回复长度")
        self.ai_reply_length_var = tk.StringVar(value=ai["chat_reply_length"])
        self.ai_reply_btn = tk.Menubutton(
            f, text="", width=8, bg="#2a2f38", fg=FG,
            activebackground="#3a4048", activeforeground=FG, relief="flat",
            font=("Microsoft YaHei UI", 9))
        reply_menu = tk.Menu(self.ai_reply_btn, tearoff=0)
        for key in pet_ai.CHAT_REPLY_LENGTHS:
            reply_menu.add_command(
                label=pet_ai.CHAT_REPLY_LENGTH_LABELS[key],
                command=lambda k=key: self._set_ai_reply_length(k))
        self.ai_reply_btn.config(menu=reply_menu)
        self.ai_reply_btn.pack(side="left")
        tk.Label(f, text="短 2~4 句 / 适中 150~400 字 / 详细 400~900 字",
                 fg=GRAY, bg=BG,
                 font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(6, 0))
        self._set_ai_reply_length(ai["chat_reply_length"])

        f = tk.Frame(body, bg=BG)
        f.pack(fill="x", pady=(4, 0))
        tk.Label(f, text="超时", fg=FG, bg=BG,
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        self.ai_timeout_var = tk.StringVar(value=str(ai["timeout_s"]))
        self.ai_timeout_spin = tk.Spinbox(
            f, from_=5, to=60, textvariable=self.ai_timeout_var, width=4,
            bg="#2a2f38", fg=FG, buttonbackground="#3a4048",
            insertbackground=FG, relief="flat")
        self.ai_timeout_spin.pack(side="left", padx=(4, 0))
        tk.Label(f, text="秒", fg=GRAY, bg=BG,
                 font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(2, 8))
        self.ai_test_btn = tk.Button(
            f, text="测试连接", width=8, relief="flat", bg="#3a4048", fg=FG,
            command=self._test_ai)
        self.ai_test_btn.pack(side="left")
        self.ai_test_lbl = tk.Label(
            f, text="", fg=GRAY, bg=BG, font=("Microsoft YaHei UI", 8))
        self.ai_test_lbl.pack(side="left", padx=(8, 0))

        tk.Label(body, text="API Key 以明文保存在本机 worktimer_config.json；"
                            "建议使用专用 Key，或用环境变量 WORKTIMER_AI_API_KEY 覆盖。",
                 fg=GRAY, bg=BG, wraplength=430, justify="left",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(2, 6))

        self._ai_queue = queue.Queue()
        self._ai_test_poll = None
        self._ai_testing = False
        self._ai_edit_widgets = [
            self.ai_preset_btn, self.ai_doc_btn,
            self.ai_base_entry, self.ai_model_entry,
            self.ai_key_entry, self.ai_key_show_chk,
            self.ai_reply_btn, self.ai_timeout_spin, self.ai_test_btn,
        ]
        self._apply_ai_preset(
            pet_ai.preset_by_id(ai["provider"]), reset_base=False,
            set_model=False)
        self._refresh_ai_edit_state()

        # ---- 试衣间桌宠（可选）----
        section("试衣间桌宠（可选）")
        fit = fitting_room_client.clean_fitting_config(c.get("fitting_room"))
        f = airow("服务器地址")
        self.fitting_base_var = tk.StringVar(value=fit["base_url"])
        self.fitting_base_entry = tk.Entry(
            f, textvariable=self.fitting_base_var, width=42, bg="#2a2f38",
            fg=FG, insertbackground=FG, relief="flat")
        self.fitting_base_entry.pack(side="left")

        f = airow("个人令牌")
        self.fitting_token_var = tk.StringVar(value=fit["token"])
        self.fitting_token_entry = tk.Entry(
            f, textvariable=self.fitting_token_var, width=28, show="*",
            bg="#2a2f38", fg=FG, insertbackground=FG, relief="flat")
        self.fitting_token_entry.pack(side="left")
        self.fitting_token_show_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            f, text="显示", variable=self.fitting_token_show_var,
            command=self._toggle_fitting_token, fg=FG, bg=BG,
            selectcolor="#2a2f38", activebackground=BG,
            activeforeground=FG, font=("Microsoft YaHei UI", 8)).pack(
                side="left", padx=(6, 0))

        f = tk.Frame(body, bg=BG)
        f.pack(fill="x", pady=(4, 0))
        self.fitting_page_btn = tk.Button(
            f, text="打开桌宠页", width=10, relief="flat", bg="#3a4048",
            fg=FG, command=self._open_fitting_page)
        self.fitting_page_btn.pack(side="left")
        self.fitting_test_btn = tk.Button(
            f, text="测试连接", width=8, relief="flat", bg="#3a4048",
            fg=FG, command=self._test_fitting)
        self.fitting_test_btn.pack(side="left", padx=(6, 0))
        self.fitting_list_btn = tk.Button(
            f, text="刷新皮肤列表", width=11, relief="flat", bg="#3a4048",
            fg=FG, command=self._open_fitting_list)
        self.fitting_list_btn.pack(side="left", padx=(6, 0))
        self.fitting_test_lbl = tk.Label(
            f, text="", fg=GRAY, bg=BG, font=("Microsoft YaHei UI", 8))
        self.fitting_test_lbl.pack(side="left", padx=(8, 0))

        tk.Label(body, text="在网页「桌宠」页生成个人令牌后粘贴到这里；"
                            "令牌以明文保存在本机 worktimer_config.json，"
                            "可用环境变量 WORKTIMER_FITTING_TOKEN 覆盖。"
                            "只在测试连接、刷新列表、下载皮肤时访问试衣间。",
                 fg=GRAY, bg=BG, wraplength=430, justify="left",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(2, 6))

        self._fitting_queue = queue.Queue()
        self._fitting_poll = None
        self._fitting_testing = False

        # ---- 版本与更新 ----
        section("版本与更新")
        f = row("当前版本")
        tk.Label(f, text=f"v{version.APP_VERSION}", fg=FG, bg=BG,
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        self.update_btn = tk.Button(
            f, text="检查更新", width=8, relief="flat", bg="#3a4048", fg=FG,
            command=self._check_update)
        self.update_btn.pack(side="left", padx=(8, 0))
        self.update_lbl = tk.Label(
            f, text="", fg=GRAY, bg=BG, font=("Microsoft YaHei UI", 8))
        self.update_lbl.pack(side="left", padx=(8, 0))
        self._update_queue = queue.Queue()
        self._update_poll = None
        self._update_checking = False
        tk.Label(body, text="通过 npm 安装：更新请运行 momoyu update 或 "
                            "npm install -g momoyu@latest；重新安装/修复：momoyu reinstall。",
                 fg=GRAY, bg=BG, wraplength=430, justify="left",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(2, 6))

        tk.Label(body, text="小提示：左键拖动移动窗口，双击临时隐身，右键打开本菜单。"
                            "桌宠上按住 Ctrl 滚轮可缩放。",
                 fg=GRAY, bg=BG, font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(0, 8))

        def _bind_wheel(widget):
            widget.bind("<MouseWheel>", self._on_settings_wheel)
            for child in widget.winfo_children():
                _bind_wheel(child)

        _bind_wheel(body)
        self._canvas.bind("<MouseWheel>", self._on_settings_wheel)

        btns = tk.Frame(self, bg=BG)
        btns.pack(fill="x")
        tk.Button(btns, text="保存", width=8, command=self._save,
                  bg=ACCENT, fg="#111", relief="flat", font=("Microsoft YaHei UI", 9, "bold")
                  ).pack(side="right")
        tk.Button(btns, text="取消", width=8, command=self.destroy,
                  bg="#3a4048", fg=FG, relief="flat").pack(side="right", padx=8)

        self.update_idletasks()
        x = app.root.winfo_x() + 40
        y = app.root.winfo_y() + 40
        self.geometry(f"+{x}+{y}")

    def _sync_mode_fields(self):
        """按模式切可编辑性：不生效的框只读显示折算值，指针提示不可编辑。"""
        hourly_mode = self.mode_var.get() == "时薪"
        ro_entry = self.monthly_entry if hourly_mode else self.hourly_entry
        rw_entry = self.hourly_entry if hourly_mode else self.monthly_entry
        rw_entry.config(state="normal", cursor="")
        ro_entry.config(state="readonly")
        for name in ("no", "X_cursor"):
            try:
                ro_entry.config(cursor=name)
                break
            except tk.TclError:
                continue
        self._update_tip()

    def _update_tip(self):
        if self._updating:
            return
        self._updating = True
        try:
            start = parse_hhmm(self.start_var.get(), -1)
            end = parse_hhmm(self.end_var.get(), -1)
            l1 = parse_hhmm(self.lunch1_var.get(), -1)
            l2 = parse_hhmm(self.lunch2_var.get(), -1)
            dpm = days_per_month("single" if "单休" in self.weekend_var.get() else "double")
            if start < 0 or end < 0 or end <= start:
                hours = 8.0  # 时间未填合法时按标准 8 小时折算，与 PayCalculator 一致
                time_txt = f"月计薪 {dpm:.2f} 天；上下班时间可自由填写，支持非 8 小时制（格式 HH:MM）"
            else:
                lunch = max(0, min(end, l2) - max(start, l1)) if l1 >= 0 and l2 > l1 else 0
                hours = (end - start - lunch) / 60
                time_txt = f"月计薪 {dpm:.2f} 天，每日净工作 {hours:.2f} 小时"
            if hours <= 0:
                hours = 8.0
            # 不生效的框实时填入折算值（保存时一并落盘，切模式后数字一致）
            if self.mode_var.get() == "时薪":
                eff = self._to_float(self.hourly_var.get(), 0)
                self.monthly_var.set(f"{eff * dpm * hours:.2f}")
                src = "时薪模式：直接采用输入值"
            else:
                monthly = self._to_float(self.monthly_var.get(), 0)
                eff = monthly / dpm / hours
                self.hourly_var.set(f"{eff:.2f}")
                src = f"月薪模式：月薪 ÷ {dpm:.2f} ÷ {hours:.2f} 折算"
            self.tip_lbl.config(text=f"{time_txt}\n{src}，当前有效时薪 ¥{eff:,.2f}/小时")
        finally:
            self._updating = False

    def _on_settings_wheel(self, event):
        """设置内容区滚轮：内容未超出时不动，避免无意义的抖动。"""
        try:
            bbox = self._canvas.bbox("all")
            if not bbox or bbox[3] - bbox[1] <= self._canvas.winfo_height():
                return
            step = -1 if event.delta > 0 else 1
            self._canvas.yview_scroll(step, "units")
        except (tk.TclError, AttributeError):
            return
        return "break"

    # ---- AI 接入 ----
    def _apply_ai_preset(self, preset, reset_base=True, set_model=True):
        self.ai_provider_var.set(preset.id)
        self.ai_preset_btn.config(text=preset.name)
        if reset_base and preset.base_url:
            self.ai_base_var.set(preset.base_url)
        if set_model and preset.suggested_model:
            self.ai_model_var.set(preset.suggested_model)
        self.ai_model_hint.config(text=preset.model_hint)
        self.ai_doc_btn.config(state="normal" if preset.docs_url else "disabled")

    def _refresh_ai_edit_state(self):
        """总开关：勾选后可编辑 AI 配置，未勾选则整块置灰。"""
        editable = bool(self.ai_enabled_var.get())
        state = "normal" if editable else "disabled"
        for widget in getattr(self, "_ai_edit_widgets", []):
            try:
                widget.config(state=state)
            except tk.TclError:
                pass
        if editable:
            preset = pet_ai.preset_by_id(self.ai_provider_var.get())
            self.ai_doc_btn.config(
                state="normal" if preset.docs_url else "disabled")
        else:
            try:
                self.ai_test_lbl.config(text="")
            except tk.TclError:
                pass

    def _open_ai_docs(self):
        preset = pet_ai.preset_by_id(self.ai_provider_var.get())
        if preset.docs_url:
            webbrowser.open(preset.docs_url)

    def _toggle_ai_key(self):
        self.ai_key_entry.config(show="" if self.ai_key_show_var.get() else "*")

    def _set_ai_reply_length(self, key):
        key = pet_ai.normalize_chat_reply_length(key)
        self.ai_reply_length_var.set(key)
        self.ai_reply_btn.config(text=pet_ai.CHAT_REPLY_LENGTH_LABELS[key])

    def _ai_cfg_from_fields(self, *, enabled=True):
        return pet_ai.clean_ai_config({
            "enabled": enabled,
            "provider": self.ai_provider_var.get(),
            "base_url": self.ai_base_var.get(),
            "model": self.ai_model_var.get(),
            "api_key": self.ai_key_var.get(),
            "timeout_s": self.ai_timeout_var.get(),
            "chat_reply_length": self.ai_reply_length_var.get(),
        })

    def _test_ai(self):
        if self._ai_testing:
            return
        cfg = self._ai_cfg_from_fields(enabled=True)
        try:
            pet_ai.validate_base_url(cfg["base_url"])
        except pet_ai.AIError as exc:
            self.ai_test_lbl.config(text=str(exc), fg=P_ERROR)
            return
        if not pet_ai.is_ai_configured(cfg):
            self.ai_test_lbl.config(
                text="请填写模型名和 API Key（本地模型可留空 Key）", fg=P_ERROR)
            return

        self._ai_testing = True
        self.ai_test_btn.config(state="disabled")
        self.ai_test_lbl.config(text="正在连接…", fg=ACCENT)

        def worker():
            try:
                reply = pet_ai.chat_completion(
                    cfg, [{"role": "user", "content": "请只回复：连接成功"}],
                    max_tokens=32)
            except pet_ai.AIError as exc:
                self._ai_queue.put(("err", str(exc)))
            except Exception:
                self._ai_queue.put(("err", "连接失败，请稍后再试。"))
            else:
                self._ai_queue.put(("ok", reply))

        threading.Thread(target=worker, daemon=True).start()
        self._ai_test_poll = self.after(100, self._poll_ai_test)

    def _poll_ai_test(self):
        try:
            kind, message = self._ai_queue.get_nowait()
        except queue.Empty:
            self._ai_test_poll = self.after(100, self._poll_ai_test)
            return
        self._ai_testing = False
        self._ai_test_poll = None
        try:
            self.ai_test_btn.config(state="normal")
            if kind == "ok":
                self.ai_test_lbl.config(
                    text=f"连接成功：{pet_ai.short_reply(message, 20)}",
                    fg=GREEN)
            else:
                self.ai_test_lbl.config(
                    text=f"连接失败：{pet_ai.short_reply(message, 60)}",
                    fg=P_ERROR)
        except tk.TclError:
            pass

    # ---- 试衣间桌宠 ----
    def _toggle_fitting_token(self):
        self.fitting_token_entry.config(
            show="" if self.fitting_token_show_var.get() else "*")

    def _fitting_cfg_from_fields(self):
        return fitting_room_client.clean_fitting_config({
            "base_url": self.fitting_base_var.get(),
            "token": self.fitting_token_var.get(),
        })

    def _open_fitting_page(self):
        try:
            url = fitting_room_client.pet_page_url(
                fitting_room_client.effective_config(
                    self._fitting_cfg_from_fields()))
        except fitting_room_client.FittingRoomError as exc:
            self.fitting_test_lbl.config(text=str(exc), fg=P_ERROR)
            return
        webbrowser.open(url)

    def _test_fitting(self):
        if self._fitting_testing:
            return
        cfg = fitting_room_client.effective_config(
            self._fitting_cfg_from_fields())
        try:
            fitting_room_client.validate_base_url(cfg["base_url"])
        except fitting_room_client.FittingRoomError as exc:
            self.fitting_test_lbl.config(text=str(exc), fg=P_ERROR)
            return
        if not cfg["token"]:
            self.fitting_test_lbl.config(
                text="请先填写个人令牌（网页「桌宠」页 →「接入信息」生成）",
                fg=P_ERROR)
            return

        self._fitting_testing = True
        self.fitting_test_btn.config(state="disabled")
        self.fitting_test_lbl.config(text="正在连接…", fg=ACCENT)

        def worker():
            try:
                count = fitting_room_client.test_connection(cfg)
            except fitting_room_client.FittingRoomError as exc:
                self._fitting_queue.put(("err", str(exc)))
            except Exception:
                self._fitting_queue.put(("err", "连接失败，请稍后再试。"))
            else:
                self._fitting_queue.put(("ok", count))

        threading.Thread(target=worker, daemon=True).start()
        self._fitting_poll = self.after(100, self._poll_fitting_test)

    def _poll_fitting_test(self):
        try:
            kind, payload = self._fitting_queue.get_nowait()
        except queue.Empty:
            self._fitting_poll = self.after(100, self._poll_fitting_test)
            return
        self._fitting_testing = False
        self._fitting_poll = None
        try:
            self.fitting_test_btn.config(state="normal")
            if kind == "ok":
                self.fitting_test_lbl.config(
                    text=f"连接成功：共 {payload} 个桌宠皮肤", fg=GREEN)
            else:
                self.fitting_test_lbl.config(
                    text=f"连接失败：{payload}", fg=P_ERROR)
        except tk.TclError:
            pass

    def _open_fitting_list(self):
        cfg = fitting_room_client.effective_config(
            self._fitting_cfg_from_fields())
        try:
            fitting_room_client.validate_base_url(cfg["base_url"])
        except fitting_room_client.FittingRoomError as exc:
            self.fitting_test_lbl.config(text=str(exc), fg=P_ERROR)
            return
        for win in self.app.root.winfo_children():
            if isinstance(win, fitting_room_dialog.FittingRoomDialog):
                try:
                    win.deiconify()
                    win.lift()
                    win.focus_force()
                except tk.TclError:
                    pass
                win.update_cfg(cfg)
                return
        fitting_room_dialog.FittingRoomDialog(self.app, cfg=cfg)

    # ---- 版本与更新 ----
    def _check_update(self):
        if self._update_checking:
            return
        self._update_checking = True
        self.update_btn.config(state="disabled")
        self.update_lbl.config(text="正在检查…", fg=ACCENT)
        current = version.APP_VERSION

        def worker():
            try:
                latest = app_update.fetch_latest_version()
                newer = app_update.is_newer(latest, current)
            except app_update.UpdateError as exc:
                self._update_queue.put(("err", str(exc)))
            except Exception:
                self._update_queue.put(("err", "检查更新失败，请稍后再试。"))
            else:
                self._update_queue.put(("ok", (latest, newer)))

        threading.Thread(target=worker, daemon=True).start()
        self._update_poll = self.after(100, self._poll_update)

    def _poll_update(self):
        try:
            kind, payload = self._update_queue.get_nowait()
        except queue.Empty:
            self._update_poll = self.after(100, self._poll_update)
            return
        self._update_checking = False
        self._update_poll = None
        try:
            self.update_btn.config(state="normal")
            if kind != "ok":
                self.update_lbl.config(text=payload, fg=P_ERROR)
                return
            latest, newer = payload
            if newer:
                self.update_lbl.config(
                    text=f"发现新版本 v{latest}", fg=ACCENT)
                messagebox.showinfo(
                    "WorkTimer",
                    f"发现新版本 v{latest}（当前 v{version.APP_VERSION}）。\n\n"
                    "更新命令：\n  momoyu update\n或\n"
                    "  npm install -g momoyu@latest\n\n"
                    "更新后重新运行 momoyu 即可使用新版本。",
                    parent=self)
            else:
                self.update_lbl.config(
                    text=f"已是最新版本 v{latest}", fg=GREEN)
        except tk.TclError:
            pass

    def _generate_mind_pool(self):
        if getattr(self, "_mind_busy", False):
            return
        if not pet_window_open(self.app):
            self.mind_status_lbl.config(
                text="桌宠未打开：先打开桌宠再生成（已避免无谓的 Token 消耗）",
                fg=P_ERROR)
            return
        if not self.mind_enabled_var.get():
            self.mind_status_lbl.config(
                text="请先启用陪伴，避免无谓的 Token 消耗", fg=P_ERROR)
            return
        cfg = self._ai_cfg_from_fields(enabled=True)
        try:
            pet_ai.validate_base_url(cfg["base_url"])
        except pet_ai.AIError as exc:
            self.mind_status_lbl.config(text=str(exc), fg=P_ERROR)
            return
        if not pet_ai.is_ai_configured(cfg):
            self.mind_status_lbl.config(
                text="请填写模型名和 API Key（本地模型可留空 Key）",
                fg=P_ERROR)
            return

        now = datetime.now()
        meta = self.app._pet_meta()
        pet = self.app.pet
        pet_alive = pet is not None and not getattr(pet, "_closed", True)
        try:
            mind = (dict(getattr(pet, "_mind", {}) or {})
                    if pet_alive else pet_ai.load_mind_state(meta))
        except Exception:
            mind = pet_mind.empty_mind_state(now)
        state = getattr(self.app, "_last_state", "working")
        mind = pet_mind.note_pool_attempt(mind, state, now)
        if pet_alive:
            try:
                pet._mind = mind
                pet._mind_dirty = True
                pet._save_mind_if_due(now, force=True)
            except Exception:
                pass
        else:
            try:
                pet_ai.save_mind_state(meta, mind)
            except Exception:
                pass

        self._mind_busy = True
        self.mind_pool_btn.config(state="disabled")
        state_name = pet_ai.STATE_CN.get(state, state)
        self.mind_status_lbl.config(
            text=f"正在生成「{state_name}」碎碎念…", fg=ACCENT)
        self._mind_pending_meta = meta
        self._mind_pending_mind = dict(mind)
        self._mind_pending_model = str(cfg.get("model") or "")
        try:
            before = pet_ai.load_mind_pool_info(meta)
            self._mind_pending_before = int(before.get("total") or 0)
        except Exception:
            self._mind_pending_before = 0
        try:
            avoid = pet._mind_pool_avoid() if pet_alive else []
        except Exception:
            avoid = []

        def worker():
            try:
                addition = pet_ai.generate_mind_pool(
                    cfg, meta, avoid=avoid, state=state)
            except pet_ai.AIError as exc:
                self._mind_queue.put(("err", str(exc)))
            except Exception:
                self._mind_queue.put(("err", "生成失败，请稍后再试。"))
            else:
                self._mind_queue.put(("ok", addition))

        threading.Thread(target=worker, daemon=True).start()
        self._mind_poll = self.after(100, self._poll_mind_pool)

    def _poll_mind_pool(self):
        self._mind_poll = None
        try:
            msg = self._mind_queue.get_nowait()
        except queue.Empty:
            self._mind_poll = self.after(100, self._poll_mind_pool)
            return
        self._mind_busy = False
        try:
            self.mind_pool_btn.config(
                state="normal" if pet_window_open(self.app) else "disabled")
        except tk.TclError:
            return
        if msg[0] == "ok":
            addition = msg[1]
            meta = getattr(self, "_mind_pending_meta", None)
            mind = getattr(self, "_mind_pending_mind", None)
            model = getattr(self, "_mind_pending_model", "")
            before = getattr(self, "_mind_pending_before", 0)
            merged: dict = {}
            ok = False
            try:
                merged, ok = pet_ai.merge_and_save_cached_mind_pool(
                    meta, addition, mind or pet_mind.empty_mind_state(),
                    model=model, now=datetime.now())
            except Exception:
                pass
            total = sum(
                len(lines) for lines in (merged.get("thoughts") or {}).values())
            added = max(0, total - before)
            text = (f"已并入 {added} 条"
                    f"（未用池 {total} 条 / {pet_mind.POOL_MAX_ENTRIES}）")
            if not ok:
                text += "（缓存写入失败）"
            self.mind_status_lbl.config(text=text,
                                        fg=GREEN if ok else P_ERROR)
            pet = self.app.pet
            if pet is not None and not getattr(pet, "_closed", True):
                try:
                    pet.reload_mind_pool()
                except Exception:
                    pass
        else:
            self.mind_status_lbl.config(
                text="失败：" + pet_ai.short_reply(str(msg[1]), 60),
                fg=P_ERROR)

    def _reset_mind_state(self):
        if not messagebox.askyesno(
                "WorkTimer", "重置当前桌宠的心情、好感和碎碎念记录？",
                parent=self):
            return
        meta = self.app._pet_meta()
        try:
            ok = pet_ai.save_mind_state(
                meta, pet_mind.empty_mind_state())
        except Exception:
            ok = False
        pet = self.app.pet
        if pet is not None and not getattr(pet, "_closed", True):
            try:
                pet.reset_mind(say=True)
            except Exception:
                pass
        else:
            try:
                pet_ai.reset_cached_mind_pool_usage(meta)
            except Exception:
                pass
        try:
            self.mind_status_lbl.config(
                text="已重置" if ok else "重置失败",
                fg=GREEN if ok else P_ERROR)
        except tk.TclError:
            pass

    def destroy(self):
        if self._ai_test_poll is not None:
            try:
                self.after_cancel(self._ai_test_poll)
            except tk.TclError:
                pass
            self._ai_test_poll = None
        if getattr(self, "_fitting_poll", None) is not None:
            try:
                self.after_cancel(self._fitting_poll)
            except tk.TclError:
                pass
            self._fitting_poll = None
        if getattr(self, "_mind_poll", None) is not None:
            try:
                self.after_cancel(self._mind_poll)
            except tk.TclError:
                pass
            self._mind_poll = None
        if getattr(self, "_update_poll", None) is not None:
            try:
                self.after_cancel(self._update_poll)
            except tk.TclError:
                pass
            self._update_poll = None
        super().destroy()

    def _save(self):
        # 当前生效模式的薪资必须可解析且大于 0；另一字段仅存档，保持回退逻辑
        active_var = self.hourly_var if self.mode_var.get() == "时薪" else self.monthly_var
        try:
            active = float(active_var.get())
        except ValueError:
            messagebox.showwarning("WorkTimer", "生效中的薪资请输入合法数字", parent=self)
            return
        if active <= 0:
            messagebox.showwarning("WorkTimer", "生效中的薪资必须大于 0", parent=self)
            return
        monthly = self._to_float(self.monthly_var.get(), 10000)
        hourly = self._to_float(self.hourly_var.get(), 57.47)
        try:
            payday = int(self.payday_var.get().strip())
            if not 1 <= payday <= 31:
                raise ValueError
        except ValueError:
            messagebox.showwarning("WorkTimer", "发薪日请填 1~31 的整数", parent=self)
            return
        try:
            reminder_min = int(self.reminder_interval_var.get().strip())
            if not 5 <= reminder_min <= 240:
                raise ValueError
        except ValueError:
            messagebox.showwarning(
                "WorkTimer", "健康提醒间隔请填 5~240 的整数（分钟）", parent=self)
            return
        try:
            ai_timeout = int(float(self.ai_timeout_var.get().strip()))
        except ValueError:
            messagebox.showwarning(
                "WorkTimer", "AI 超时请填 5~60 的整数（秒）", parent=self)
            return
        ai_cfg = pet_ai.clean_ai_config({
            "enabled": bool(self.ai_enabled_var.get()),
            "provider": self.ai_provider_var.get(),
            "base_url": self.ai_base_var.get(),
            "model": self.ai_model_var.get(),
            "api_key": self.ai_key_var.get(),
            "timeout_s": ai_timeout,
            "chat_reply_length": self.ai_reply_length_var.get(),
        })
        if ai_cfg["base_url"]:
            try:
                pet_ai.validate_base_url(ai_cfg["base_url"])
            except pet_ai.AIError as exc:
                messagebox.showwarning("WorkTimer", str(exc), parent=self)
                return
        if ai_cfg["enabled"] and not pet_ai.is_ai_configured(ai_cfg):
            messagebox.showwarning(
                "WorkTimer",
                "启用 AI 后请填写模型名和 API Key（本地模型可留空 Key）",
                parent=self)
            return

        quiet_start = self.mind_quiet_start_var.get().strip()
        quiet_end = self.mind_quiet_end_var.get().strip()
        if (parse_hhmm(quiet_start, -1) < 0
                or parse_hhmm(quiet_end, -1) < 0):
            messagebox.showwarning(
                "WorkTimer",
                "安静时段请使用 HH:MM，例如 23:00 - 07:00",
                parent=self)
            return
        try:
            thought_interval = int(
                self.mind_thought_interval_var.get().strip())
            if not (pet_mind.THOUGHT_INTERVAL_MIN_S
                    <= thought_interval
                    <= pet_mind.THOUGHT_INTERVAL_MAX_S):
                raise ValueError
        except ValueError:
            messagebox.showwarning(
                "WorkTimer", "碎碎念间隔请填 10~3600 的整数（秒）",
                parent=self)
            return
        mind_cfg = pet_mind.clean_mind_config({
            "enabled": bool(self.mind_enabled_var.get()),
            "ai_heartbeat_enabled": bool(self.mind_heartbeat_var.get()),
            "heartbeat_per_day": self.mind_heartbeat_day_var.get(),
            "heartbeat_idle_min": self.mind_idle_var.get(),
            "thought_interval_s": thought_interval,
            "quiet_start": quiet_start,
            "quiet_end": quiet_end,
            "auto_pool_supplement": bool(self.mind_supplement_var.get()),
            "pool_cooldown_min": self.mind_pool_cooldown_var.get(),
        })

        fitting_cfg = self._fitting_cfg_from_fields()
        if fitting_cfg["base_url"]:
            try:
                fitting_cfg["base_url"] = fitting_room_client.validate_base_url(
                    fitting_cfg["base_url"])
            except fitting_room_client.FittingRoomError as exc:
                messagebox.showwarning("WorkTimer", str(exc), parent=self)
                return
        elif fitting_cfg["token"]:
            messagebox.showwarning(
                "WorkTimer", "填写个人令牌时也需要填写试衣间服务器地址",
                parent=self)
            return

        new_cfg = dict(self.app.cfg)
        new_cfg.update({
            "pay_mode": "monthly" if self.mode_var.get() == "月薪" else "hourly",
            "monthly_salary": monthly,
            "hourly_salary": hourly,
            "work_start": self.start_var.get().strip() or "09:00",
            "work_end": self.end_var.get().strip() or "18:00",
            "lunch_start": self.lunch1_var.get().strip() or "12:00",
            "lunch_end": self.lunch2_var.get().strip() or "13:00",
            "weekend_mode": "single" if "单休" in self.weekend_var.get() else "double",
            "rest_day": "sat" if "休周六" in self.weekend_var.get() else "sun",
            "payday": payday,
            "use_holiday_api": self.api_var.get(),
            "reminder_enabled": bool(self.reminder_var.get()),
            "reminder_interval_min": reminder_min,
            "ai": ai_cfg,
            "mind": mind_cfg,
            "fitting_room": fitting_cfg,
        })
        # 校验时间格式
        for key in ("work_start", "work_end", "lunch_start", "lunch_end"):
            if parse_hhmm(new_cfg[key], -1) < 0:
                messagebox.showwarning("WorkTimer", f"时间格式不正确：{new_cfg[key]}\n请使用 HH:MM，例如 09:30", parent=self)
                return

        self.app.apply_config(new_cfg)
        self.destroy()

    @staticmethod
    def _to_float(text, fallback):
        try:
            return float(text)
        except ValueError:
            return fallback


# ---------------------------------------------------------------- 健康提醒

class ReminderDialog(tk.Toplevel):
    """健康提醒：置顶模态弹窗，必须点击按钮（或关闭窗口）才消失。"""

    def __init__(self, app: FloatingWindow, tip, on_done):
        super().__init__(app.root)
        self.app = app
        self._on_done = on_done
        self._finished = False

        self.title("WorkTimer · 健康提醒")
        self.configure(bg=BG, padx=20, pady=16)
        self.resizable(False, False)
        self.transient(app.root)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self._dismiss)
        self.bind("<Escape>", lambda _e: self._dismiss())

        tk.Label(self, text="该休息一下啦", bg=BG, fg=ACCENT,
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
        tk.Label(self, text=tip, bg=BG, fg=FG, wraplength=320, justify="left",
                 font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(10, 6))
        tk.Label(self, text="起身活动、喝口水，让眼睛和肩颈放松一下。",
                 bg=BG, fg=GRAY,
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w")

        btns = tk.Frame(self, bg=BG)
        btns.pack(fill="x", pady=(14, 0))
        tk.Button(btns, text=f"{REMINDER_SNOOZE_MIN} 分钟后再提醒",
                  command=self._snooze, bg="#3a4048", fg=FG, relief="flat",
                  font=("Microsoft YaHei UI", 9)).pack(side="right", padx=(8, 0))
        tk.Button(btns, text="知道啦，去活动一下", command=self._dismiss,
                  bg=ACCENT, fg="#111", relief="flat",
                  font=("Microsoft YaHei UI", 9, "bold")).pack(side="right")

        # 屏幕居中
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = max(0, (self.winfo_screenwidth() - w) // 2)
        y = max(0, (self.winfo_screenheight() - h) // 2)
        self.geometry(f"+{x}+{y}")

        # Windows 提示音；其它平台静默降级
        try:
            if sys.platform == "win32":
                import winsound
                winsound.MessageBeep()
        except Exception:
            pass

        try:
            self.grab_set()
        except tk.TclError:
            pass
        try:
            self.lift()
            self.focus_force()
        except tk.TclError:
            pass

    def _snooze(self):
        self._finish("snooze")

    def _dismiss(self):
        self._finish("dismiss")

    def _finish(self, action):
        if self._finished:
            return
        self._finished = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        cb, self._on_done = self._on_done, None
        try:
            self.destroy()
        except tk.TclError:
            pass
        if cb is not None:
            try:
                cb(action)
            except Exception:
                pass


# ---------------------------------------------------------------- 提成记录

class BonusDialog(tk.Toplevel):
    """提成记录：按笔记录、按日期归属月份，兼顾快速记账与明细管理。"""

    def __init__(self, app: FloatingWindow):
        super().__init__(app.root)
        self.app = app
        self.month = date.today().strftime("%Y-%m")

        self.title("WorkTimer 提成记录")
        self.configure(bg=BG, padx=16, pady=12)
        self.resizable(False, False)
        self.transient(app.root)
        self.attributes("-topmost", True)
        self.grab_set()

        # 月份导航 + 合计
        head = tk.Frame(self, bg=BG)
        head.pack(fill="x")
        tk.Button(head, text="◀", width=2, command=lambda: self._shift_month(-1),
                  bg="#3a4048", fg=FG, relief="flat").pack(side="left")
        self.month_lbl = tk.Label(head, bg=BG, fg=FG,
                                  font=("Microsoft YaHei UI", 10, "bold"))
        self.month_lbl.pack(side="left", padx=10)
        tk.Button(head, text="▶", width=2, command=lambda: self._shift_month(1),
                  bg="#3a4048", fg=FG, relief="flat").pack(side="left")
        self.total_lbl = tk.Label(head, bg=BG, fg=GREEN,
                                  font=("Microsoft YaHei UI", 10, "bold"))
        self.total_lbl.pack(side="right")

        # 记一笔表单
        form = tk.Frame(self, bg=BG)
        form.pack(fill="x", pady=(10, 6))
        tk.Label(form, text="金额", fg=FG, bg=BG).pack(side="left")
        self.amount_var = tk.StringVar()
        tk.Entry(form, textvariable=self.amount_var, width=8, bg="#2a2f38",
                 fg=FG, insertbackground=FG, relief="flat").pack(side="left", padx=(4, 8))
        tk.Label(form, text="日期", fg=FG, bg=BG).pack(side="left")
        self.date_var = tk.StringVar()
        tk.Entry(form, textvariable=self.date_var, width=11, bg="#2a2f38",
                 fg=FG, insertbackground=FG, relief="flat").pack(side="left", padx=(4, 8))
        tk.Label(form, text="备注", fg=FG, bg=BG).pack(side="left")
        self.note_var = tk.StringVar()
        tk.Entry(form, textvariable=self.note_var, width=9, bg="#2a2f38",
                 fg=FG, insertbackground=FG, relief="flat").pack(side="left", padx=(4, 8))
        tk.Button(form, text="记一笔", command=self._add, bg=ACCENT, fg="#111",
                  relief="flat", font=("Microsoft YaHei UI", 9, "bold")
                  ).pack(side="left")
        self.bind("<Return>", lambda e: self._add())

        # 当月记录滚动列表
        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(wrap, width=340, height=190, bg=CARD,
                                highlightthickness=0, bd=0)
        bar = tk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.rows = tk.Frame(self.canvas, bg=CARD)
        self.canvas.create_window(0, 0, anchor="nw", window=self.rows)
        self.rows.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        for w in (self.canvas, self.rows):
            w.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(
                -1 if e.delta > 0 else 1, "units"))

        tk.Label(self, text="提成按记录日期归入对应月份；跨月补录时把日期改成所属月份即可。",
                 fg=GRAY, bg=BG, font=("Microsoft YaHei UI", 8)).pack(
                     anchor="w", pady=(6, 0))

        self.update_idletasks()
        x = app.root.winfo_x() + 40
        y = app.root.winfo_y() + 40
        self.geometry(f"+{x}+{y}")
        self._reload()

    # ---- 月份导航 ----
    def _shift_month(self, delta):
        y, m = int(self.month[:4]), int(self.month[5:])
        m += delta
        if m < 1:
            y, m = y - 1, 12
        elif m > 12:
            y, m = y + 1, 1
        self.month = f"{y:04d}-{m:02d}"
        self._reload()

    def _month_records(self):
        return [r for r in self.app.cfg.get("commissions", ())
                if r["date"].startswith(self.month)]

    def _reload(self):
        recs = self._month_records()
        self.month_lbl.config(text=f"{self.month[:4]}年{self.month[5:]}月")
        self.total_lbl.config(text=f"合计 ¥{sum(r['amount'] for r in recs):,.2f}")
        today_str = date.today().strftime("%Y-%m-%d")
        self.date_var.set(today_str if today_str.startswith(self.month)
                          else f"{self.month}-01")
        for w in self.rows.winfo_children():
            w.destroy()
        for rec in reversed(recs):
            row = tk.Frame(self.rows, bg=CARD)
            row.pack(fill="x", padx=8, pady=2)
            tk.Label(row, text=rec["date"][5:], fg=GRAY, bg=CARD, width=6,
                     anchor="w", font=("Microsoft YaHei UI", 9)).pack(side="left")
            tk.Label(row, text=f"¥{rec['amount']:,.2f}", fg=GREEN, bg=CARD,
                     width=11, anchor="w",
                     font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
            tk.Label(row, text=rec.get("note", ""), fg=FG, bg=CARD, anchor="w",
                     font=("Microsoft YaHei UI", 9)).pack(
                         side="left", fill="x", expand=True)
            tk.Button(row, text="删除", command=lambda r=rec: self._delete(r),
                      bg="#3a4048", fg=FG, relief="flat",
                      font=("Microsoft YaHei UI", 8)).pack(side="right")
        self.canvas.yview_moveto(0)

    # ---- 增删 ----
    def _add(self):
        try:
            amount = float(self.amount_var.get().strip())
        except ValueError:
            messagebox.showwarning("WorkTimer", "金额请输入数字", parent=self)
            return
        if amount <= 0:
            messagebox.showwarning("WorkTimer", "金额必须大于 0", parent=self)
            return
        date_txt = self.date_var.get().strip()
        try:
            datetime.strptime(date_txt, "%Y-%m-%d")
        except ValueError:
            messagebox.showwarning(
                "WorkTimer", "日期格式应为 YYYY-MM-DD，例如 2026-11-12", parent=self)
            return
        recs = self.app.cfg.setdefault("commissions", [])
        recs.append({"date": date_txt, "amount": amount,
                     "note": self.note_var.get().strip()})
        recs.sort(key=lambda r: r["date"])
        save_config(self.app.cfg)
        self.amount_var.set("")
        self.note_var.set("")
        self.month = date_txt[:7]
        self._reload()
        try:
            self.app._refresh()
        except tk.TclError:
            pass
        pet = getattr(self.app, "pet", None)
        if pet is not None:
            try:
                pet._say(f"提成 +¥{amount:,.0f}！", priority=2)
            except Exception:
                pass

    def _delete(self, rec):
        recs = self.app.cfg.get("commissions", [])
        for i, r in enumerate(recs):
            if r is rec:
                del recs[i]
                break
        else:
            return
        save_config(self.app.cfg)
        self._reload()
        try:
            self.app._refresh()
        except tk.TclError:
            pass


# ---------------------------------------------------------------- 桌宠库

P_KINDS = (("全部", ""), ("角色", "character"),
           ("生物", "creature"), ("物品", "object"))
P_VIBES = (("全部", ""), ("温馨", "cozy"), ("平静", "calm"),
           ("俏皮", "playful"), ("欢快", "cheerful"), ("专注", "focused"),
           ("顽皮", "mischievous"), ("英勇", "heroic"), ("酷炫", "edgy"),
           ("神秘", "mystical"), ("治愈", "wholesome"),
           ("混乱", "chaotic"), ("忧郁", "melancholic"))
P_SORTS = (("最热", "installed"), ("人气", "popular"),
           ("最新", "recent"), ("名称", "alpha"))
P_KIND_CN = {v: k for k, v in P_KINDS if v}
P_ERROR = "#ff8a80"


class PetdexDialog(tk.Toplevel):
    """桌宠库：搜索/筛选 petdex.dev 的桌宠，下载转换并立即切换。"""

    def __init__(self, app: FloatingWindow):
        super().__init__(app.root)
        self.app = app
        self._closed = False
        self._gen = 0
        self._queue = queue.Queue()
        self._poll_id = None
        self._debounce_id = None
        self._busy = False
        if petdex is None:
            self.withdraw()
            messagebox.showwarning(
                "WorkTimer",
                "桌宠库需要 Pillow 才能下载/转换素材。\n"
                "请运行：py -3.11 -m pip install -r requirements.txt",
                parent=app.root)
            self.destroy()
            return
        self._thumb_bytes = {}      # slug -> bytes（空串 = 无图，不再重试）
        self._thumb_photos = {}     # slug -> PhotoImage
        self._row_thumbs = {}       # slug -> Label
        self._row_buttons = {}      # slug -> (安装按钮, 是否可安装)
        self._installing_slug = None  # 正在安装的 slug（跨列表重建保留）
        self._install_text = ""     # 当前安装阶段文字
        self._local_photos = {}     # 文件路径 -> PhotoImage
        self._installed = {}        # 目录名 -> info
        self._page_data = None
        self._page = 0
        self._cursors = [0]

        self.title("WorkTimer 桌宠库")
        self.configure(bg=BG, padx=14, pady=10)
        self.resizable(False, False)
        self.transient(app.root)
        self.attributes("-topmost", True)

        # 搜索行
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x")
        tk.Label(top, text="搜索", bg=BG, fg=FG,
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        self.q_var = tk.StringVar()
        ent = tk.Entry(top, textvariable=self.q_var, width=22, bg="#2a2f38",
                       fg=FG, insertbackground=FG, relief="flat")
        ent.pack(side="left", padx=(6, 10))
        ent.bind("<Return>", lambda e: self._first_page())
        self.q_var.trace_add("write", lambda *_: self._debounce())
        self.installed_only = tk.BooleanVar(value=False)
        tk.Checkbutton(top, text="只看已安装", variable=self.installed_only,
                       command=self._first_page, bg=BG, fg=FG,
                       selectcolor="#2a2f38", activebackground=BG,
                       activeforeground=FG,
                       font=("Microsoft YaHei UI", 8)).pack(side="right")
        tk.Button(top, text="刷新", command=self._first_page, bg="#3a4048",
                  fg=FG, relief="flat",
                  font=("Microsoft YaHei UI", 8)).pack(side="right", padx=(0, 8))

        # 筛选行
        filt = tk.Frame(self, bg=BG)
        filt.pack(fill="x", pady=(8, 6))
        self.kind_var = tk.StringVar(value=P_KINDS[0][0])
        self.vibe_var = tk.StringVar(value=P_VIBES[0][0])
        self.sort_var = tk.StringVar(value=P_SORTS[0][0])
        self._kind_map = dict(P_KINDS)
        self._vibe_map = dict(P_VIBES)
        self._sort_map = dict(P_SORTS)
        for label, var, options in (("类型", self.kind_var, P_KINDS),
                                    ("气质", self.vibe_var, P_VIBES),
                                    ("排序", self.sort_var, P_SORTS)):
            tk.Label(filt, text=label, bg=BG, fg=GRAY,
                     font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(0, 3))
            self._option_menu(filt, var, options,
                              self._first_page).pack(side="left", padx=(0, 10))

        # 结果滚动区
        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(wrap, width=590, height=370, bg=CARD,
                                highlightthickness=0, bd=0)
        bar = tk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.rows = tk.Frame(self.canvas, bg=CARD)
        self._rows_item = self.canvas.create_window(0, 0, anchor="nw",
                                                    window=self.rows)
        self.rows.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfig(
            self._rows_item, width=e.width))
        self.canvas.bind("<MouseWheel>", self._on_wheel)

        # 翻页 + 状态
        nav = tk.Frame(self, bg=BG)
        nav.pack(fill="x", pady=(6, 0))
        self.prev_btn = tk.Button(nav, text="◀ 上一页", command=self._prev_page,
                                  bg="#3a4048", fg=FG, relief="flat",
                                  font=("Microsoft YaHei UI", 8))
        self.prev_btn.pack(side="left")
        self.page_lbl = tk.Label(nav, text="", bg=BG, fg=GRAY,
                                 font=("Microsoft YaHei UI", 8))
        self.page_lbl.pack(side="left", padx=8)
        self.next_btn = tk.Button(nav, text="下一页 ▶", command=self._next_page,
                                  bg="#3a4048", fg=FG, relief="flat",
                                  font=("Microsoft YaHei UI", 8))
        self.next_btn.pack(side="left")
        self.status_lbl = tk.Label(nav, text="", bg=BG, fg=GRAY, anchor="e",
                                   font=("Microsoft YaHei UI", 8))
        self.status_lbl.pack(side="right")

        tk.Label(self, text="素材来自 petdex.dev，版权归原作者；下载后保存在程序目录的 assets/pets/ 下。",
                 bg=BG, fg=GRAY, font=("Microsoft YaHei UI", 7)).pack(
                     anchor="w", pady=(6, 0))

        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        x = max(20, min(app.root.winfo_x() + 20, sw - 660))
        y = max(20, min(app.root.winfo_y() + 20, sh - 590))
        self.geometry(f"620x560+{x}+{y}")

        self._refresh_installed()
        self._first_page()
        self._poll_id = self.after(80, self._poll)

    # ---- 小部件 ----
    @staticmethod
    def _option_menu(parent, var, options, command):
        menu = tk.OptionMenu(parent, var, *[label for label, _ in options],
                             command=lambda _v: command())
        menu.config(bg="#2a2f38", fg=FG, activebackground="#33414f",
                    activeforeground=FG, relief="flat", highlightthickness=0,
                    font=("Microsoft YaHei UI", 8))
        menu["menu"].config(bg="#2a2f38", fg=FG)
        return menu

    @staticmethod
    def _button(parent, text, command, accent=False):
        return tk.Button(
            parent, text=text, command=command, relief="flat",
            bg=ACCENT if accent else "#3a4048",
            fg="#111" if accent else FG,
            font=("Microsoft YaHei UI", 8, "bold" if accent else "normal"),
            padx=6, pady=2)

    def _on_wheel(self, event):
        try:
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        except tk.TclError:
            pass

    def _bind_wheel(self, widget):
        widget.bind("<MouseWheel>", self._on_wheel)
        for child in widget.winfo_children():
            self._bind_wheel(child)

    def _status(self, text, color=GRAY):
        try:
            self.status_lbl.config(text=text, fg=color)
        except tk.TclError:
            pass

    def _after_switch(self, ok, err, display, done_text=None):
        """切皮肤完成回调：桌宠开着时由后台加载完成后触发。"""
        if self._closed:
            return
        try:
            if ok:
                self._status(done_text or f"已切换为 {display}", GREEN)
                pet = getattr(self.app, "pet", None)
                if pet is not None:
                    try:
                        pet._say("你好呀！", priority=2)
                    except Exception:
                        pass
            else:
                self._status(f"切换失败，已保留原桌宠：{err}" if err
                             else "切换失败，已保留原桌宠", P_ERROR)
            self._rerender_current()
        except tk.TclError:
            pass

    # ---- 数据刷新 ----
    def _refresh_installed(self):
        try:
            self._installed = {info["id"]: info
                               for info in petdex.list_installed()}
        except Exception:
            self._installed = {}

    def _debounce(self):
        if self._debounce_id:
            try:
                self.after_cancel(self._debounce_id)
            except tk.TclError:
                pass
        self._debounce_id = self.after(350, self._first_page)

    def _first_page(self):
        if self.installed_only.get():
            self._show_installed()
        else:
            self._fetch_page(0, reset=True)

    def _fetch_page(self, cursor, reset=False):
        if reset:
            self._cursors = [0]
            self._page = 0
        self._gen += 1
        gen = self._gen
        self._page_data = None
        self._clear_rows()
        self._status("搜索中…")
        self.page_lbl.config(text="")
        params = {
            "q": self.q_var.get(),
            "kinds": (self._kind_map.get(self.kind_var.get(), ""),),
            "vibes": (self._vibe_map.get(self.vibe_var.get(), ""),),
            "sort": self._sort_map.get(self.sort_var.get(), "installed"),
        }
        threading.Thread(target=self._search_worker,
                         args=(gen, params, cursor), daemon=True).start()

    def _search_worker(self, gen, params, cursor):
        try:
            page = petdex.search(cursor=cursor, limit=30, **params)
        except Exception as exc:
            self._queue.put(("search_err", gen, str(exc)))
        else:
            self._queue.put(("search_ok", gen, page))

    def _prev_page(self):
        if self._page <= 0:
            return
        self._page -= 1
        self._cursors.pop()
        self._fetch_page(self._cursors[-1])

    def _next_page(self):
        page = self._page_data
        if page is None or page.next_cursor is None:
            return
        self._cursors.append(page.next_cursor)
        self._page += 1
        self._fetch_page(page.next_cursor)

    # ---- 队列轮询 ----
    def _poll(self):
        if self._closed:
            return
        try:
            while True:
                self._handle(self._queue.get_nowait())
        except queue.Empty:
            pass
        except tk.TclError:
            return
        if not self._closed:
            try:
                self._poll_id = self.after(80, self._poll)
            except tk.TclError:
                pass

    def _handle(self, msg):
        kind = msg[0]
        if kind == "search_ok":
            _, gen, page = msg
            if gen == self._gen:
                self._render_results(page)
        elif kind == "search_err":
            _, gen, err = msg
            if gen == self._gen:
                self._status(f"搜索失败：{err}", P_ERROR)
        elif kind == "thumb":
            _, gen, slug, data = msg
            if gen == self._gen:
                self._apply_thumb(slug, data)
        elif kind == "progress":
            _, _gen, slug, text = msg
            if not self._closed and slug == self._installing_slug:
                self._install_text = text
                self._set_row_install_state(slug)
        elif kind == "install_ok":
            _, _gen, slug, name, display = msg
            if slug != self._installing_slug:
                return
            self._busy = False
            self._installing_slug = None
            self._install_text = ""
            self._refresh_installed()
            self._refresh_install_buttons()
            self._rerender_current()
            self._status(f"正在切换到 {display}…", ACCENT)
            self.app.apply_skin(
                name, on_done=lambda ok, err, d=display: self._after_switch(
                    ok, err, d, f"已安装并切换到 {d}"))
        elif kind == "install_err":
            _, _gen, slug, _display, err = msg
            if slug != self._installing_slug:
                return
            self._busy = False
            self._installing_slug = None
            self._install_text = ""
            self._status(f"安装失败：{err}", P_ERROR)
            self._refresh_install_buttons()

    # ---- 结果渲染 ----
    def _clear_rows(self):
        for widget in self.rows.winfo_children():
            widget.destroy()
        self._row_thumbs = {}
        self._row_buttons = {}

    def _set_row_install_state(self, slug):
        """把当前安装状态同步到某一行按钮（行可能已被重建）。"""
        entry = self._row_buttons.get(slug)
        if entry is None:
            return
        btn, can_install = entry
        if slug == self._installing_slug:
            text, enabled = (self._install_text or "准备中…"), False
        elif self._busy:
            text, enabled = "安装并使用", False
        else:
            text, enabled = "安装并使用", can_install
        try:
            btn.config(text=text, state="normal" if enabled else "disabled")
        except tk.TclError:
            pass

    def _refresh_install_buttons(self):
        for slug in list(self._row_buttons):
            self._set_row_install_state(slug)

    def _render_results(self, page):
        self._page_data = page
        self._clear_rows()
        self.canvas.yview_moveto(0)
        for pet in page.pets:
            self._build_search_row(pet)
        self.page_lbl.config(text=f"第 {self._page + 1} 页 · 共 {page.total} 只")
        self.prev_btn.config(state="normal" if self._page > 0 else "disabled")
        self.next_btn.config(
            state="normal" if page.next_cursor is not None else "disabled")
        if page.pets:
            self._status(f"本页 {len(page.pets)} 只")
        else:
            self._status("没有找到匹配的桌宠")
        pending = [p.slug for p in page.pets
                   if p.slug not in self._thumb_bytes]
        if pending:
            gen = self._gen
            threading.Thread(target=self._thumb_worker,
                             args=(gen, pending), daemon=True).start()

    def _thumb_worker(self, gen, slugs):
        """缩略图并发抓取（最多 6 路），结果仍经队列回主线程渲染。"""
        def one(slug):
            if self._closed or gen != self._gen:
                return
            self._queue.put(("thumb", gen, slug, petdex.fetch_thumb(slug)))

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(one, slugs))

    def _apply_thumb(self, slug, data):
        self._thumb_bytes[slug] = data or b""
        if not data or slug in self._thumb_photos:
            return
        try:
            from PIL import Image, ImageTk
            img = Image.open(io.BytesIO(data))
            img.load()
            img = img.convert("RGBA")
            img.thumbnail((72, 72), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(img, master=self)
        except Exception:
            return
        self._thumb_photos[slug] = photo
        label = self._row_thumbs.get(slug)
        if label is not None:
            try:
                label.config(image=photo, text="")
            except tk.TclError:
                pass

    def _local_photo(self, path):
        if not path:
            return None
        if path in self._local_photos:
            return self._local_photos[path]
        photo = None
        try:
            from PIL import Image, ImageTk
            img = Image.open(path)
            img.load()
            img = img.convert("RGBA")
            img.thumbnail((72, 72), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(img, master=self)
        except Exception:
            photo = None
        self._local_photos[path] = photo
        return photo

    def _thumb_holder(self, row, text, photo=None):
        holder = tk.Frame(row, width=84, height=84, bg=TROUGH)
        holder.pack(side="left", padx=(4, 8), pady=4)
        holder.pack_propagate(False)
        label = tk.Label(holder, bg=TROUGH, fg=GRAY, text=text,
                         font=("Microsoft YaHei UI", 18, "bold"))
        label.pack(fill="both", expand=True)
        if photo is not None:
            label.config(image=photo, text="")
        return label

    def _build_search_row(self, pet):
        try:
            dir_name = petdex.skin_dir_name(pet.slug)
        except Exception:
            dir_name = None
        installed = bool(dir_name and dir_name in self._installed)
        current = installed and self.app.cfg.get("pet_skin") == dir_name

        row = tk.Frame(self.rows, bg=CARD)
        row.pack(fill="x", padx=6, pady=3)
        thumb = self._thumb_holder(row, (pet.display_name or "?")[:1],
                                   self._thumb_photos.get(pet.slug))
        self._row_thumbs[pet.slug] = thumb

        info = tk.Frame(row, bg=CARD)
        info.pack(side="left", fill="x", expand=True)
        tk.Label(info, text=pet.display_name, bg=CARD, fg=FG, anchor="w",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
        kind = P_KIND_CN.get(pet.kind, pet.kind or "?")
        tk.Label(info, text=f"{pet.author or '未知作者'} · {kind} · "
                            f"{self._count_text(pet.installs)} 次安装",
                 bg=CARD, fg=GRAY, anchor="w",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w")
        tk.Button(info, text="查看详情 ↗", relief="flat", bg=CARD, fg=ACCENT,
                  padx=0, font=("Microsoft YaHei UI", 8),
                  command=lambda u=pet.page_url: webbrowser.open(u)).pack(anchor="w")

        btns = tk.Frame(row, bg=CARD)
        btns.pack(side="right", padx=(4, 4))
        if installed:
            if current:
                tk.Button(btns, text="使用中", state="disabled", bg="#2f353f",
                          fg=GRAY, disabledforeground=GRAY, relief="flat",
                          font=("Microsoft YaHei UI", 8)).pack(fill="x")
            else:
                self._button(btns, "使用",
                             lambda i=dir_name, d=pet.display_name: self._use(i, d),
                             accent=True).pack(fill="x")
            self._button(btns, "删除",
                         lambda i=dir_name, d=pet.display_name: self._delete(i, d)
                         ).pack(fill="x", pady=(4, 0))
        else:
            btn = self._button(btns, "安装并使用",
                               lambda p=pet: self._install(p), accent=True)
            btn.config(disabledforeground="#111")
            btn.pack(fill="x")
            self._row_buttons[pet.slug] = (btn, bool(dir_name))
            self._set_row_install_state(pet.slug)
        self._bind_wheel(row)

    @staticmethod
    def _count_text(n):
        return f"{n / 10000:.1f}万" if n >= 10000 else str(n)

    def _show_installed(self):
        self._gen += 1
        self._clear_rows()
        self._refresh_installed()
        current = self.app.cfg.get("pet_skin") or ""
        builtin_thumb = ""
        try:
            from pet_skin import find_skin_dir
            base = find_skin_dir()
            if base:
                candidate = os.path.join(base, "mini.png")
                builtin_thumb = candidate if os.path.isfile(candidate) else ""
        except Exception:
            pass

        self._build_local_row("", "小鲸娘", "内置皮肤", "", builtin_thumb,
                              current == "", builtin=True)
        entries = sorted(self._installed.values(),
                         key=lambda i: i.get("display_name", ""))
        for info in entries:
            skin_id = info["id"]
            sub = "已安装"
            if info.get("author"):
                sub = f"{info['author']} · 已安装"
            if info.get("error"):
                sub = f"清单损坏：{info['error']}"
            self._build_local_row(skin_id, info.get("display_name", skin_id),
                                  sub, info.get("page", ""), info.get("thumb", ""),
                                  current == skin_id, builtin=False,
                                  broken=bool(info.get("error")))
        self.prev_btn.config(state="disabled")
        self.next_btn.config(state="disabled")
        self.page_lbl.config(text="本地")
        self._status(f"已安装 {len(entries) + 1} 只")

    def _build_local_row(self, skin_id, display, sub, page_url, thumb_path,
                         current, builtin=False, broken=False):
        row = tk.Frame(self.rows, bg=CARD)
        row.pack(fill="x", padx=6, pady=3)
        self._thumb_holder(row, (display or "?")[:1],
                           self._local_photo(thumb_path))
        info = tk.Frame(row, bg=CARD)
        info.pack(side="left", fill="x", expand=True)
        tk.Label(info, text=display, bg=CARD, fg=FG, anchor="w",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
        tk.Label(info, text=sub, bg=CARD, fg=P_ERROR if broken else GRAY,
                 anchor="w", font=("Microsoft YaHei UI", 8)).pack(anchor="w")
        if page_url:
            tk.Button(info, text="查看详情 ↗", relief="flat", bg=CARD, fg=ACCENT,
                      padx=0, font=("Microsoft YaHei UI", 8),
                      command=lambda u=page_url: webbrowser.open(u)
                      ).pack(anchor="w")

        btns = tk.Frame(row, bg=CARD)
        btns.pack(side="right", padx=(4, 4))
        if current:
            tk.Button(btns, text="使用中", state="disabled", bg="#2f353f",
                      fg=GRAY, disabledforeground=GRAY, relief="flat",
                      font=("Microsoft YaHei UI", 8)).pack(fill="x")
        elif not broken:
            self._button(btns, "使用",
                         lambda i=skin_id, d=display: self._use(i, d),
                         accent=True).pack(fill="x")
        if not builtin and not broken:
            self._button(btns, "删除",
                         lambda i=skin_id, d=display: self._delete(i, d)
                         ).pack(fill="x", pady=(4, 0))
        self._bind_wheel(row)

    def _rerender_current(self):
        if self.installed_only.get():
            self._show_installed()
        elif self._page_data is not None:
            self._render_results(self._page_data)

    # ---- 操作 ----
    def _install(self, pet):
        if self._busy:
            return
        self._busy = True
        self._installing_slug = pet.slug
        self._install_text = "准备中…"
        self._refresh_install_buttons()
        gen = self._gen
        thumb = self._thumb_bytes.get(pet.slug) or None

        def work():
            try:
                name, display = petdex.install(
                    pet, thumb_bytes=thumb,
                    progress=lambda msg: self._queue.put(
                        ("progress", gen, pet.slug, msg)))
            except Exception as exc:
                self._queue.put(
                    ("install_err", gen, pet.slug, pet.display_name, str(exc)))
            else:
                self._queue.put(("install_ok", gen, pet.slug, name, display))

        threading.Thread(target=work, daemon=True).start()

    def _use(self, skin_id, display):
        if self._busy:
            return
        self._status(f"正在切换到 {display}…", ACCENT)
        self.app.apply_skin(
            skin_id, on_done=lambda ok, err, d=display:
            self._after_switch(ok, err, d))
        self._rerender_current()

    def _delete(self, skin_id, display):
        if self._busy:
            return
        choice = messagebox.askyesnocancel(
            "WorkTimer",
            f"删除「{display}」？\n\n"
            "是：删除桌宠，并删除聊天记录、长期记忆、台词和碎碎念缓存\n"
            "否：仅删除桌宠，保留缓存\n"
            "取消：不删除任何内容",
            parent=self, default="cancel")
        if choice is None:          # 取消 或 右上角 X
            return
        drop_cache = choice is True
        meta = None
        if drop_cache:
            try:
                from pet_skin import resolve_skin_dir
                skin_dir = resolve_skin_dir(skin_id)
                if skin_dir:
                    meta = pet_ai.character_meta(
                        skin_dir, display_name=display)
            except Exception:
                meta = None
        try:
            petdex.uninstall(skin_id)
        except Exception as exc:
            self._status(str(exc), P_ERROR)
            return
        if self.app.cfg.get("pet_skin") == skin_id:
            self.app.apply_skin("")
        note = ""
        if drop_cache:
            if meta is not None and pet_ai.delete_character_cache(meta):
                note = "，已删除缓存"
            else:
                note = "，缓存删除失败"
        self._refresh_installed()
        self._status(f"已删除 {display}{note}")
        self._rerender_current()

    # ---- 生命周期 ----
    def destroy(self):
        if self._closed:
            return
        self._closed = True
        self._gen += 1
        for aid in (self._poll_id, self._debounce_id):
            if aid:
                try:
                    self.after_cancel(aid)
                except tk.TclError:
                    pass
        self._poll_id = self._debounce_id = None
        super().destroy()


# ---------------------------------------------------------------- 入口

def main():
    if not single_instance.ensure_single():
        return
    log_dir = os.path.dirname(CONFIG_PATH)
    crash_log.install(log_dir)
    root = tk.Tk()
    crash_log.hook_tk(root, log_dir)
    FloatingWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
