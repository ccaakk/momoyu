# -*- coding: utf-8 -*-
"""设置窗口的动作与异步任务：AI 连接测试、试衣间测试 / 列表、检查更新、生成碎碎念、薪资折算提示。

均为普通函数，第一个参数是 settings_dialog.SettingsDialog 实例（duck typing）；
依赖的窗口变量（dlg.ai_base_var 等）由 settings_pages / settings_agent 创建。

不 import work_timer（避免反向依赖）；parse_hhmm / days_per_month / pet_window_open
在此保留与 work_timer 一致的小副本。异步任务用 daemon 线程 + dlg.after 轮询队列，
窗口销毁时由 SettingsDialog.destroy 取消定时器。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import messagebox

import core.app_update as app_update  # 检查更新（纯标准库，仅点击时联网）
import fitting_room.fitting_room_client as fitting_room_client  # 试衣间客户端（纯标准库，仅操作时联网）
import fitting_room.fitting_room_dialog as fitting_room_dialog  # 试衣间桌宠窗口（Tk）
import pet.pet_ai as pet_ai  # AI 接入（纯标准库，仅操作时联网）
import pet.pet_mind as pet_mind  # 心智 / 碎碎念（纯逻辑）
import settings.settings_theme as theme  # 设置窗口配色常量
import version  # 应用版本号
from settings.settings_save import parse_hhmm  # 与 work_timer.parse_hhmm 一致的 HH:MM 解析


def days_per_month(weekend_mode: str) -> float:
    """月计薪天数：双休 21.75 / 单休 26.08（与 work_timer.days_per_month 一致）。"""
    rest_per_week = 1 if weekend_mode == "single" else 2
    return (365 - 52 * rest_per_week) / 12


def pet_window_open(app) -> bool:
    """桌宠窗口是否已打开且未关闭（与 work_timer.pet_window_open 一致）。"""
    pet = getattr(app, "pet", None)
    return pet is not None and not getattr(pet, "_closed", True)


def _to_float(text: object, fallback: float) -> float:
    """尽力转 float，失败返回 fallback。"""
    try:
        return float(text)
    except (TypeError, ValueError):
        return fallback


# ---------------------------------------------------------------- 薪资折算提示

def sync_mode_fields(dlg) -> None:
    """按薪资模式切可编辑性：不生效的框只读显示折算值，指针提示不可编辑。"""
    hourly_mode = dlg.mode_var.get() == "时薪"
    ro_entry = dlg.monthly_entry if hourly_mode else dlg.hourly_entry
    rw_entry = dlg.hourly_entry if hourly_mode else dlg.monthly_entry
    rw_entry.config(state="normal", cursor="")
    ro_entry.config(state="readonly")
    for name in ("no", "X_cursor"):
        try:
            ro_entry.config(cursor=name)
            break
        except tk.TclError:
            continue
    update_tip(dlg)


def update_tip(dlg) -> None:
    """刷新薪资折算提示，并把折算值写入不生效的输入框。"""
    if dlg._updating:
        return
    dlg._updating = True
    try:
        start = parse_hhmm(dlg.start_var.get(), -1)
        end = parse_hhmm(dlg.end_var.get(), -1)
        l1 = parse_hhmm(dlg.lunch1_var.get(), -1)
        l2 = parse_hhmm(dlg.lunch2_var.get(), -1)
        dpm = days_per_month(
            "single" if "单休" in dlg.weekend_var.get() else "double")
        if start < 0 or end < 0 or end <= start:
            hours = 8.0
            time_txt = (f"月计薪 {dpm:.2f} 天；上下班时间可自由填写，"
                        "支持非 8 小时制（格式 HH:MM）")
        else:
            lunch = (max(0, min(end, l2) - max(start, l1))
                     if l1 >= 0 and l2 > l1 else 0)
            hours = (end - start - lunch) / 60
            time_txt = f"月计薪 {dpm:.2f} 天，每日净工作 {hours:.2f} 小时"
        if hours <= 0:
            hours = 8.0
        if dlg.mode_var.get() == "时薪":
            eff = _to_float(dlg.hourly_var.get(), 0)
            dlg.monthly_var.set(f"{eff * dpm * hours:.2f}")
            src = "时薪模式：直接采用输入值"
        else:
            monthly = _to_float(dlg.monthly_var.get(), 0)
            eff = monthly / dpm / hours
            dlg.hourly_var.set(f"{eff:.2f}")
            src = f"月薪模式：月薪 ÷ {dpm:.2f} ÷ {hours:.2f} 折算"
        dlg.tip_lbl.config(
            text=f"{time_txt}\n{src}，当前有效时薪 ¥{eff:,.2f}/小时")
    finally:
        dlg._updating = False


# ---------------------------------------------------------------- AI 接入

def ai_cfg_from_fields(dlg, *, enabled: bool = True) -> dict:
    """从 AI 页字段收集配置（enabled=False 时不检查是否已配置完整）。"""
    return pet_ai.clean_ai_config({
        "enabled": enabled,
        "provider": dlg.ai_provider_var.get(),
        "base_url": dlg.ai_base_var.get(),
        "model": dlg.ai_model_var.get(),
        "api_key": dlg.ai_key_var.get(),
        "timeout_s": dlg.ai_timeout_var.get(),
        "chat_reply_length": dlg.ai_reply_length_var.get(),
    })


def apply_ai_preset(dlg, preset, reset_base: bool = True,
                    set_model: bool = True) -> None:
    """套用服务预设：更新 provider、按钮文字、示例地址 / 模型与提示。"""
    dlg.ai_provider_var.set(preset.id)
    dlg.ai_preset_btn.config(text=preset.name)
    if reset_base and preset.base_url:
        dlg.ai_base_var.set(preset.base_url)
    if set_model and preset.suggested_model:
        dlg.ai_model_var.set(preset.suggested_model)
    dlg.ai_model_hint.config(text=preset.model_hint)
    dlg.ai_doc_btn.config(state="normal" if preset.docs_url else "disabled")


def refresh_ai_edit_state(dlg) -> None:
    """总开关：勾选后可编辑 AI 配置，未勾选则整块置灰。"""
    editable = bool(dlg.ai_enabled_var.get())
    state = "normal" if editable else "disabled"
    for widget in getattr(dlg, "_ai_edit_widgets", []):
        try:
            widget.config(state=state)
        except tk.TclError:
            pass
    if editable:
        preset = pet_ai.preset_by_id(dlg.ai_provider_var.get())
        dlg.ai_doc_btn.config(state="normal" if preset.docs_url else "disabled")
    else:
        try:
            dlg.ai_test_lbl.config(text="")
        except tk.TclError:
            pass


def open_ai_docs(dlg) -> None:
    """在浏览器打开当前预设的接入文档链接（无 docs_url 时无动作）。"""
    preset = pet_ai.preset_by_id(dlg.ai_provider_var.get())
    if preset.docs_url:
        webbrowser.open(preset.docs_url)


def toggle_ai_key(dlg) -> None:
    """切换 API Key 输入框明文 / 掩码显示。"""
    dlg.ai_key_entry.config(show="" if dlg.ai_key_show_var.get() else "*")


def set_ai_reply_length(dlg, key: str) -> None:
    """设置回复长度并同步下拉按钮文字。"""
    key = pet_ai.normalize_chat_reply_length(key)
    dlg.ai_reply_length_var.set(key)
    dlg.ai_reply_btn.config(text=pet_ai.CHAT_REPLY_LENGTH_LABELS[key])


def test_ai(dlg) -> None:
    """测试 AI 连接：后台线程请求，主线程轮询结果到标签。"""
    if dlg._ai_testing:
        return
    cfg = ai_cfg_from_fields(dlg, enabled=True)
    try:
        pet_ai.validate_base_url(cfg["base_url"])
    except pet_ai.AIError as exc:
        dlg.ai_test_lbl.config(text=str(exc), fg=theme.DANGER)
        return
    if not pet_ai.is_ai_configured(cfg):
        dlg.ai_test_lbl.config(
            text="请填写模型名和 API Key（本地模型可留空 Key）", fg=theme.DANGER)
        return
    dlg._ai_testing = True
    dlg.ai_test_btn.config(state="disabled")
    dlg.ai_test_lbl.config(text="正在连接…", fg=theme.ACCENT)

    def worker():
        try:
            reply = pet_ai.chat_completion(
                cfg, [{"role": "user", "content": "请只回复：连接成功"}],
                max_tokens=32)
        except pet_ai.AIError as exc:
            dlg._ai_queue.put(("err", str(exc)))
        except Exception:
            dlg._ai_queue.put(("err", "连接失败，请稍后再试。"))
        else:
            dlg._ai_queue.put(("ok", reply))

    threading.Thread(target=worker, daemon=True).start()
    dlg._ai_test_poll = dlg.after(100, lambda: poll_ai_test(dlg))


def poll_ai_test(dlg) -> None:
    """轮询 AI 测试线程的结果（100ms 一次，直到拿到结果）。"""
    try:
        kind, message = dlg._ai_queue.get_nowait()
    except queue.Empty:
        dlg._ai_test_poll = dlg.after(100, lambda: poll_ai_test(dlg))
        return
    dlg._ai_testing = False
    dlg._ai_test_poll = None
    try:
        dlg.ai_test_btn.config(state="normal")
        if kind == "ok":
            dlg.ai_test_lbl.config(
                text=f"连接成功：{pet_ai.short_reply(message, 20)}",
                fg=theme.GREEN)
        else:
            dlg.ai_test_lbl.config(
                text=f"连接失败：{pet_ai.short_reply(message, 60)}",
                fg=theme.DANGER)
    except tk.TclError:
        pass


# ---------------------------------------------------------------- 试衣间桌宠

def toggle_fitting_token(dlg) -> None:
    """切换试衣间个人令牌输入框明文 / 掩码显示。"""
    dlg.fitting_token_entry.config(
        show="" if dlg.fitting_token_show_var.get() else "*")


def fitting_cfg_from_fields(dlg) -> dict:
    """从试衣间页字段收集试衣间配置（地址 / 令牌 / 后台更新检查开关与间隔）。"""
    return fitting_room_client.clean_fitting_config({
        "base_url": dlg.fitting_base_var.get(),
        "token": dlg.fitting_token_var.get(),
        "auto_update_check": dlg.fitting_auto_update_var.get(),
        "auto_update_check_hours": dlg.fitting_auto_update_hours_var.get(),
    })


def open_fitting_page(dlg) -> None:
    """在浏览器打开试衣间「桌宠」页（地址非法时在按钮旁提示）。"""
    try:
        url = fitting_room_client.pet_page_url(
            fitting_room_client.effective_config(fitting_cfg_from_fields(dlg)))
    except fitting_room_client.FittingRoomError as exc:
        dlg.fitting_test_lbl.config(text=str(exc), fg=theme.DANGER)
        return
    webbrowser.open(url)


def test_fitting(dlg) -> None:
    """测试试衣间连接：后台线程请求皮肤数量，主线程轮询结果到标签。"""
    if dlg._fitting_testing:
        return
    cfg = fitting_room_client.effective_config(fitting_cfg_from_fields(dlg))
    try:
        fitting_room_client.validate_base_url(cfg["base_url"])
    except fitting_room_client.FittingRoomError as exc:
        dlg.fitting_test_lbl.config(text=str(exc), fg=theme.DANGER)
        return
    dlg._fitting_testing = True
    dlg.fitting_test_btn.config(state="disabled")
    dlg.fitting_test_lbl.config(text="正在连接…", fg=theme.ACCENT)

    def worker():
        try:
            count = fitting_room_client.test_connection(cfg)
        except fitting_room_client.FittingRoomError as exc:
            dlg._fitting_queue.put(("err", str(exc)))
        except Exception:
            dlg._fitting_queue.put(("err", "连接失败，请稍后再试。"))
        else:
            dlg._fitting_queue.put(("ok", count))

    threading.Thread(target=worker, daemon=True).start()
    dlg._fitting_poll = dlg.after(100, lambda: poll_fitting_test(dlg))


def poll_fitting_test(dlg) -> None:
    """轮询试衣间测试线程的结果。"""
    try:
        kind, payload = dlg._fitting_queue.get_nowait()
    except queue.Empty:
        dlg._fitting_poll = dlg.after(100, lambda: poll_fitting_test(dlg))
        return
    dlg._fitting_testing = False
    dlg._fitting_poll = None
    try:
        dlg.fitting_test_btn.config(state="normal")
        if kind == "ok":
            dlg.fitting_test_lbl.config(
                text=f"连接成功：共 {payload} 个桌宠皮肤", fg=theme.GREEN)
        else:
            dlg.fitting_test_lbl.config(
                text=f"连接失败：{payload}", fg=theme.DANGER)
    except tk.TclError:
        pass


def open_fitting_list(dlg) -> None:
    """打开（或复用已有）试衣间桌宠窗口并刷新皮肤列表。"""
    cfg = fitting_room_client.effective_config(fitting_cfg_from_fields(dlg))
    try:
        fitting_room_client.validate_base_url(cfg["base_url"])
    except fitting_room_client.FittingRoomError as exc:
        dlg.fitting_test_lbl.config(text=str(exc), fg=theme.DANGER)
        return
    for win in dlg.app.root.winfo_children():
        if isinstance(win, fitting_room_dialog.FittingRoomDialog):
            try:
                win.deiconify()
                win.lift()
                win.focus_force()
            except tk.TclError:
                pass
            win.update_cfg(cfg)
            return
    fitting_room_dialog.FittingRoomDialog(dlg.app, cfg=cfg)


# ---------------------------------------------------------------- 版本与更新

def check_update(dlg) -> None:
    """检查 npm registry 上的最新 momoyu 版本（仅点击时联网，后台线程）。"""
    if dlg._update_checking:
        return
    dlg._update_checking = True
    dlg.update_btn.config(state="disabled")
    dlg.update_lbl.config(text="正在检查…", fg=theme.ACCENT)
    current = version.APP_VERSION

    def worker():
        try:
            latest = app_update.fetch_latest_version()
            newer = app_update.is_newer(latest, current)
        except app_update.UpdateError as exc:
            dlg._update_queue.put(("err", str(exc)))
        except Exception:
            dlg._update_queue.put(("err", "检查更新失败，请稍后再试。"))
        else:
            dlg._update_queue.put(("ok", (latest, newer)))

    threading.Thread(target=worker, daemon=True).start()
    dlg._update_poll = dlg.after(100, lambda: poll_update(dlg))


def poll_update(dlg) -> None:
    """轮询检查更新结果并展示。"""
    try:
        kind, payload = dlg._update_queue.get_nowait()
    except queue.Empty:
        dlg._update_poll = dlg.after(100, lambda: poll_update(dlg))
        return
    dlg._update_checking = False
    dlg._update_poll = None
    try:
        dlg.update_btn.config(state="normal")
        if kind != "ok":
            dlg.update_lbl.config(text=payload, fg=theme.DANGER)
            return
        latest, newer = payload
        if newer:
            dlg.update_lbl.config(text=f"发现新版本 v{latest}", fg=theme.ACCENT)
            messagebox.showinfo(
                "WorkTimer",
                f"发现新版本 v{latest}（当前 v{version.APP_VERSION}）。\n\n"
                "更新命令：\n  momoyu update\n或\n"
                "  npm install -g momoyu@latest\n\n"
                "更新后重新运行 momoyu 即可使用新版本。",
                parent=dlg)
        else:
            dlg.update_lbl.config(text=f"已是最新版本 v{latest}", fg=theme.GREEN)
    except tk.TclError:
        pass


# ---------------------------------------------------------------- 碎碎念生成 / 重置

def _mind_state_for_pool(dlg, now: datetime):
    """取当前心智状态（桌宠活着时用内存副本），并标记一次补充尝试。"""
    meta = dlg.app._pet_meta()
    pet = dlg.app.pet
    pet_alive = pet is not None and not getattr(pet, "_closed", True)
    try:
        mind = (dict(getattr(pet, "_mind", {}) or {})
                if pet_alive else pet_ai.load_mind_state(meta))
    except Exception:
        mind = pet_mind.empty_mind_state(now)
    state = getattr(dlg.app, "_last_state", "working")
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
    return meta, mind, state, pet, pet_alive


def generate_mind_pool(dlg) -> None:
    """生成当前时段的碎碎念并并入缓存池（先本地前置检查，再后台请求）。"""
    if getattr(dlg, "_mind_busy", False):
        return
    if not pet_window_open(dlg.app):
        dlg.mind_status_lbl.config(
            text="桌宠未打开：先打开桌宠再生成（已避免无谓的 Token 消耗）",
            fg=theme.DANGER)
        return
    if not dlg.mind_enabled_var.get():
        dlg.mind_status_lbl.config(
            text="请先启用陪伴，避免无谓的 Token 消耗", fg=theme.DANGER)
        return
    cfg = ai_cfg_from_fields(dlg, enabled=True)
    try:
        pet_ai.validate_base_url(cfg["base_url"])
    except pet_ai.AIError as exc:
        dlg.mind_status_lbl.config(text=str(exc), fg=theme.DANGER)
        return
    if not pet_ai.is_ai_configured(cfg):
        dlg.mind_status_lbl.config(
            text="请填写模型名和 API Key（本地模型可留空 Key）",
            fg=theme.DANGER)
        return
    meta, mind, state, pet, pet_alive = _mind_state_for_pool(
        dlg, datetime.now())
    dlg._mind_busy = True
    dlg.mind_pool_btn.config(state="disabled")
    state_name = pet_ai.STATE_CN.get(state, state)
    dlg.mind_status_lbl.config(
        text=f"正在生成「{state_name}」碎碎念…", fg=theme.ACCENT)
    dlg._mind_pending_meta = meta
    dlg._mind_pending_mind = dict(mind)
    dlg._mind_pending_model = str(cfg.get("model") or "")
    try:
        before = pet_ai.load_mind_pool_info(meta)
        dlg._mind_pending_before = int(before.get("total") or 0)
    except Exception:
        dlg._mind_pending_before = 0
    try:
        avoid = pet._mind_pool_avoid() if pet_alive else []
    except Exception:
        avoid = []

    def worker():
        try:
            addition = pet_ai.generate_mind_pool(
                cfg, meta, avoid=avoid, state=state)
        except pet_ai.AIError as exc:
            dlg._mind_queue.put(("err", str(exc)))
        except Exception:
            dlg._mind_queue.put(("err", "生成失败，请稍后再试。"))
        else:
            dlg._mind_queue.put(("ok", addition))

    threading.Thread(target=worker, daemon=True).start()
    dlg._mind_poll = dlg.after(100, lambda: poll_mind_pool(dlg))


def poll_mind_pool(dlg) -> None:
    """轮询碎碎念生成结果，并入缓存池并刷新桌宠的台词池。"""
    dlg._mind_poll = None
    try:
        msg = dlg._mind_queue.get_nowait()
    except queue.Empty:
        dlg._mind_poll = dlg.after(100, lambda: poll_mind_pool(dlg))
        return
    dlg._mind_busy = False
    try:
        dlg.mind_pool_btn.config(
            state="normal" if pet_window_open(dlg.app) else "disabled")
    except tk.TclError:
        return
    if msg[0] == "ok":
        addition = msg[1]
        meta = getattr(dlg, "_mind_pending_meta", None)
        mind = getattr(dlg, "_mind_pending_mind", None)
        model = getattr(dlg, "_mind_pending_model", "")
        before = getattr(dlg, "_mind_pending_before", 0)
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
        text = (f"已并入 {added} 条（未用池 {total} 条 / "
                f"{pet_mind.POOL_MAX_ENTRIES}）")
        if not ok:
            text += "（缓存写入失败）"
        dlg.mind_status_lbl.config(text=text, fg=theme.GREEN if ok else theme.DANGER)
        pet = dlg.app.pet
        if pet is not None and not getattr(pet, "_closed", True):
            try:
                pet.reload_mind_pool()
            except Exception:
                pass
    else:
        dlg.mind_status_lbl.config(
            text="失败：" + pet_ai.short_reply(str(msg[1]), 60),
            fg=theme.DANGER)


def reset_mind_state(dlg) -> None:
    """确认后重置当前桌宠的心情、好感与碎碎念记录。"""
    if not messagebox.askyesno(
            "WorkTimer", "重置当前桌宠的心情、好感和碎碎念记录？",
            parent=dlg):
        return
    meta = dlg.app._pet_meta()
    try:
        ok = pet_ai.save_mind_state(meta, pet_mind.empty_mind_state())
    except Exception:
        ok = False
    pet = dlg.app.pet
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
        dlg.mind_status_lbl.config(
            text="已重置" if ok else "重置失败",
            fg=theme.GREEN if ok else theme.DANGER)
    except tk.TclError:
        pass


__all__ = [
    "days_per_month",
    "pet_window_open",
    "sync_mode_fields",
    "update_tip",
    "ai_cfg_from_fields",
    "apply_ai_preset",
    "refresh_ai_edit_state",
    "open_ai_docs",
    "toggle_ai_key",
    "set_ai_reply_length",
    "test_ai",
    "poll_ai_test",
    "toggle_fitting_token",
    "fitting_cfg_from_fields",
    "open_fitting_page",
    "test_fitting",
    "poll_fitting_test",
    "open_fitting_list",
    "check_update",
    "poll_update",
    "generate_mind_pool",
    "poll_mind_pool",
    "reset_mind_state",
]