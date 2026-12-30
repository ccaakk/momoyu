# -*- coding: utf-8 -*-
"""settings_save 纯逻辑单元测试（无 Tk / 无网络）。"""

from __future__ import annotations

import copy
import unittest

import pet.pet_ai as pet_ai
import settings.settings_save as settings_save

BASE_CFG = {
    "pay_mode": "monthly",
    "monthly_salary": 10000.0,
    "hourly_salary": 57.47,
    "commissions": [{"date": "2026-12-01", "amount": 50.0, "note": "x"}],
    "pet_skin": "fitting-1",
    "unknown_key": {"keep": True},
}


def _fields(**overrides) -> dict:
    fields = {
        "pay_mode": "monthly",
        "monthly_salary": "12000",
        "hourly_salary": "60",
        "work_start": "09:30",
        "work_end": "18:30",
        "lunch_start": "12:00",
        "lunch_end": "13:30",
        "weekend_mode": "double",
        "rest_day": "sun",
        "payday": "15",
        "use_holiday_api": True,
        "reminder_enabled": False,
        "reminder_interval_min": "45",
        "ai": {
            "enabled": False,
            "provider": "doubao",
            "base_url": "https://ark.cn-beijing.volces.com/api/v3",
            "model": "",
            "api_key": "",
            "timeout_s": "30",
            "chat_reply_length": "normal",
        },
        "mind": {
            "enabled": True,
            "ai_heartbeat_enabled": True,
            "heartbeat_per_day": "2",
            "heartbeat_idle_min": "5",
            "thought_interval_s": "60",
            "quiet_start": "23:00",
            "quiet_end": "07:00",
            "auto_pool_supplement": True,
            "pool_cooldown_min": "30",
        },
        "fitting_room": {"base_url": "", "token": "",
                         "auto_update_check": False,
                         "auto_update_check_hours": "6"},
        "agent_watch": {"enabled": False, "confirm": False,
                        "style": "powershell"},
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(fields.get(key), dict):
            merged = dict(fields[key])
            merged.update(value)
            fields[key] = merged
        else:
            fields[key] = value
    return fields


class ParseHhmmTests(unittest.TestCase):
    def test_valid_and_invalid(self):
        self.assertEqual(settings_save.parse_hhmm("09:30", -1), 570)
        self.assertEqual(settings_save.parse_hhmm(" 0:00 ", -1), 0)
        self.assertEqual(settings_save.parse_hhmm("23:59", -1), 1439)
        for bad in ("24:00", "12:60", "9", "", "aa:bb", None, 930):
            self.assertEqual(settings_save.parse_hhmm(bad, -1), -1)
        self.assertEqual(settings_save.parse_hhmm("bad", 480), 480)


class BuildNewConfigTests(unittest.TestCase):
    def test_valid_roundtrip_and_preserves_unknown_keys(self):
        base = copy.deepcopy(BASE_CFG)
        cfg, err = settings_save.build_new_config(_fields(), base)
        self.assertEqual(err, "")
        self.assertIsNotNone(cfg)
        self.assertEqual(base, BASE_CFG)  # 不修改传入的 base_cfg
        self.assertEqual(cfg["pay_mode"], "monthly")
        self.assertEqual(cfg["monthly_salary"], 12000.0)
        self.assertEqual(cfg["hourly_salary"], 60.0)
        self.assertEqual(cfg["work_start"], "09:30")
        self.assertEqual(cfg["work_end"], "18:30")
        self.assertEqual(cfg["lunch_start"], "12:00")
        self.assertEqual(cfg["lunch_end"], "13:30")
        self.assertEqual(cfg["weekend_mode"], "double")
        self.assertEqual(cfg["rest_day"], "sun")
        self.assertEqual(cfg["payday"], 15)
        self.assertIs(cfg["use_holiday_api"], True)
        self.assertIs(cfg["reminder_enabled"], False)
        self.assertEqual(cfg["reminder_interval_min"], 45)
        self.assertEqual(cfg["unknown_key"], {"keep": True})
        self.assertEqual(cfg["pet_skin"], "fitting-1")
        self.assertEqual(cfg["commissions"], BASE_CFG["commissions"])
        self.assertEqual(cfg["ai"]["timeout_s"], 30)
        self.assertEqual(cfg["mind"]["thought_interval_s"], 60)
        self.assertEqual(cfg["mind"]["quiet_start"], "23:00")
        self.assertEqual(cfg["fitting_room"],
                         {"base_url": "", "token": "",
                          "auto_update_check": False,
                          "auto_update_check_hours": 6})
        self.assertEqual(cfg["agent_watch"],
                         {"enabled": False, "confirm": False,
                          "style": "powershell"})

    def test_hourly_mode_and_single_weekend_mapping(self):
        fields = _fields(pay_mode="hourly", hourly_salary="88.5",
                         weekend_mode="single", rest_day="sat",
                         agent_watch={"enabled": True, "confirm": True})
        cfg, err = settings_save.build_new_config(fields, {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["pay_mode"], "hourly")
        self.assertEqual(cfg["hourly_salary"], 88.5)
        self.assertEqual(cfg["weekend_mode"], "single")
        self.assertEqual(cfg["rest_day"], "sat")
        self.assertEqual(cfg["agent_watch"],
                         {"enabled": True, "confirm": True,
                          "style": "powershell"})

    def test_agent_confirm_normalization(self):
        cfg, _err = settings_save.build_new_config(
            _fields(agent_watch={"enabled": True, "confirm": "yes"}), {})
        self.assertEqual(cfg["agent_watch"],
                         {"enabled": True, "confirm": False,
                          "style": "powershell"})
        cfg, _err = settings_save.build_new_config(
            _fields(agent_watch={"enabled": False, "confirm": True}), {})
        self.assertEqual(cfg["agent_watch"],
                         {"enabled": False, "confirm": True,
                          "style": "powershell"})
        for style, expected in (("dark", "dark"), ("light", "light"),
                                ("neon", "powershell"), (None, "powershell")):
            cfg, _err = settings_save.build_new_config(
                _fields(agent_watch={"enabled": True, "confirm": True,
                                     "style": style}), {})
            self.assertEqual(cfg["agent_watch"]["style"], expected, style)

    def test_unknown_option_values_normalize(self):
        fields = _fields(pay_mode="???", weekend_mode="weird", rest_day="x",
                         agent_watch={"enabled": "yes", "confirm": "true"})
        cfg, _err = settings_save.build_new_config(fields, {})
        self.assertEqual(cfg["pay_mode"], "monthly")
        self.assertEqual(cfg["weekend_mode"], "double")
        self.assertEqual(cfg["rest_day"], "sun")
        self.assertEqual(cfg["agent_watch"],
                         {"enabled": False, "confirm": False,
                          "style": "powershell"})

    def test_active_salary_invalid_or_nonpositive(self):
        cfg, err = settings_save.build_new_config(
            _fields(monthly_salary="abc"), {})
        self.assertIsNone(cfg)
        self.assertEqual(err, "生效中的薪资请输入合法数字")
        cfg, err = settings_save.build_new_config(
            _fields(pay_mode="hourly", hourly_salary=""), {})
        self.assertIsNone(cfg)
        self.assertEqual(err, "生效中的薪资请输入合法数字")
        cfg, err = settings_save.build_new_config(
            _fields(monthly_salary="0"), {})
        self.assertIsNone(cfg)
        self.assertEqual(err, "生效中的薪资必须大于 0")
        cfg, err = settings_save.build_new_config(
            _fields(monthly_salary="-5"), {})
        self.assertEqual(err, "生效中的薪资必须大于 0")

    def test_inactive_salary_falls_back_to_default(self):
        cfg, err = settings_save.build_new_config(
            _fields(monthly_salary="12000", hourly_salary="nope"), {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["hourly_salary"], 57.47)
        cfg, err = settings_save.build_new_config(
            _fields(pay_mode="hourly", hourly_salary="80", monthly_salary="bad"),
            {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["monthly_salary"], 10000.0)

    def test_payday_out_of_range(self):
        for bad in ("0", "32", "abc", "", None, "  "):
            cfg, err = settings_save.build_new_config(_fields(payday=bad), {})
            self.assertIsNone(cfg)
            self.assertEqual(err, "发薪日请填 1~31 的整数")
        cfg, err = settings_save.build_new_config(_fields(payday=" 31 "), {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["payday"], 31)

    def test_reminder_interval_out_of_range(self):
        for bad in ("4", "241", "x", None):
            cfg, err = settings_save.build_new_config(
                _fields(reminder_interval_min=bad), {})
            self.assertIsNone(cfg)
            self.assertEqual(err, "健康提醒间隔请填 5~240 的整数（分钟）")
        cfg, err = settings_save.build_new_config(
            _fields(reminder_interval_min=5), {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["reminder_interval_min"], 5)

    def test_ai_timeout_invalid(self):
        for bad in ("abc", "", None, "inf"):
            cfg, err = settings_save.build_new_config(
                _fields(ai={"timeout_s": bad}), {})
            self.assertIsNone(cfg)
            self.assertEqual(err, "AI 超时请填 5~60 的整数（秒）")

    def test_ai_timeout_float_string_and_clamping(self):
        cfg, err = settings_save.build_new_config(
            _fields(ai={"timeout_s": "20.9"}), {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["ai"]["timeout_s"], 20)
        cfg, err = settings_save.build_new_config(
            _fields(ai={"timeout_s": "999"}), {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["ai"]["timeout_s"], 60)

    def test_ai_enabled_requires_model_and_key(self):
        cfg, err = settings_save.build_new_config(
            _fields(ai={"enabled": True, "model": "", "api_key": ""}), {})
        self.assertIsNone(cfg)
        self.assertEqual(err,
                         "启用 AI 后请填写模型名和 API Key（本地模型可留空 Key）")
        cfg, err = settings_save.build_new_config(
            _fields(ai={"enabled": True, "model": "m", "api_key": "sk-1"}), {})
        self.assertEqual(err, "")
        self.assertTrue(cfg["ai"]["enabled"])
        # 停用时留空不报错
        cfg, err = settings_save.build_new_config(
            _fields(ai={"enabled": False}), {})
        self.assertEqual(err, "")

    def test_ai_invalid_base_url(self):
        cfg, err = settings_save.build_new_config(
            _fields(ai={"base_url": "http://example.com/v1"}), {})
        self.assertIsNone(cfg)
        self.assertIn("https://", err)
        self.assertEqual(err, str(_ai_error("http://example.com/v1")))

    def test_ai_base_url_kept_as_entered(self):
        # 沿用旧行为：校验合法性但不改写（clean_ai_config 只去首尾空白）
        cfg, err = settings_save.build_new_config(
            _fields(ai={"base_url": " https://api.example.com/v1/ "}), {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["ai"]["base_url"], "https://api.example.com/v1/")

    def test_quiet_time_invalid(self):
        for bad in ({"quiet_start": "25:00"}, {"quiet_end": "7"},
                    {"quiet_start": ""}):
            cfg, err = settings_save.build_new_config(_fields(mind=bad), {})
            self.assertIsNone(cfg)
            self.assertEqual(err, "安静时段请使用 HH:MM，例如 23:00 - 07:00")

    def test_thought_interval_out_of_range(self):
        for bad in ("9", "3601", "x", None):
            cfg, err = settings_save.build_new_config(
                _fields(mind={"thought_interval_s": bad}), {})
            self.assertIsNone(cfg)
            self.assertEqual(err, "碎碎念间隔请填 10~3600 的整数（秒）")
        cfg, err = settings_save.build_new_config(
            _fields(mind={"thought_interval_s": "3600",
                          "quiet_start": "22:30", "quiet_end": "06:15"}), {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["mind"]["thought_interval_s"], 3600)
        self.assertEqual(cfg["mind"]["quiet_start"], "22:30")
        self.assertEqual(cfg["mind"]["quiet_end"], "06:15")

    def test_fitting_token_without_base_url(self):
        cfg, err = settings_save.build_new_config(
            _fields(fitting_room={"base_url": "", "token": "tok"}), {})
        self.assertIsNone(cfg)
        self.assertEqual(err, "填写个人令牌时也需要填写试衣间服务器地址")

    def test_fitting_invalid_base_url(self):
        cfg, err = settings_save.build_new_config(
            _fields(fitting_room={"base_url": "http://example.com",
                                  "token": "tok"}), {})
        self.assertIsNone(cfg)
        self.assertIn("https://", err)

    def test_fitting_valid(self):
        cfg, err = settings_save.build_new_config(
            _fields(fitting_room={"base_url": "https://fit.example.com/",
                                  "token": " tok "}), {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["fitting_room"],
                         {"base_url": "https://fit.example.com", "token": "tok",
                          "auto_update_check": False,
                          "auto_update_check_hours": 6})

    def test_fitting_auto_update_fields(self):
        cfg, err = settings_save.build_new_config(
            _fields(fitting_room={"base_url": "https://fit.example.com",
                                  "token": "tok", "auto_update_check": True,
                                  "auto_update_check_hours": "12"}), {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["fitting_room"]["auto_update_check"], True)
        self.assertEqual(cfg["fitting_room"]["auto_update_check_hours"], 12)
        # 非法间隔回退默认 6，布尔宽松解析
        cfg, err = settings_save.build_new_config(
            _fields(fitting_room={"auto_update_check": "off",
                                  "auto_update_check_hours": "abc"}), {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["fitting_room"]["auto_update_check"], False)
        self.assertEqual(cfg["fitting_room"]["auto_update_check_hours"], 6)
        cfg, err = settings_save.build_new_config(
            _fields(fitting_room={"auto_update_check_hours": 500}), {})
        self.assertEqual(cfg["fitting_room"]["auto_update_check_hours"], 168)
        # 字段缺省时沿用 base 里已保存的开关与间隔
        base = {"fitting_room": {"base_url": "https://fit.example.com",
                                 "token": "tok", "auto_update_check": True,
                                 "auto_update_check_hours": 24}}
        legacy = _fields(fitting_room={"base_url": "https://fit.example.com",
                                       "token": "tok"})
        del legacy["fitting_room"]["auto_update_check"]
        del legacy["fitting_room"]["auto_update_check_hours"]
        cfg, err = settings_save.build_new_config(legacy, base)
        self.assertEqual(err, "")
        self.assertEqual(cfg["fitting_room"]["auto_update_check"], True)
        self.assertEqual(cfg["fitting_room"]["auto_update_check_hours"], 24)

    def test_time_format_error(self):
        for key, bad in (("work_start", "9点"), ("work_end", "24:00"),
                         ("lunch_start", "12:99"), ("lunch_end", "noon")):
            cfg, err = settings_save.build_new_config(_fields(**{key: bad}), {})
            self.assertIsNone(cfg)
            self.assertIn("时间格式不正确", err)
            self.assertIn(bad, err)
            self.assertIn("HH:MM", err)

    def test_blank_times_use_defaults(self):
        cfg, err = settings_save.build_new_config(
            _fields(work_start=" ", work_end="", lunch_start="",
                    lunch_end="  "), {})
        self.assertEqual(err, "")
        self.assertEqual(cfg["work_start"], "09:00")
        self.assertEqual(cfg["work_end"], "18:00")
        self.assertEqual(cfg["lunch_start"], "12:00")
        self.assertEqual(cfg["lunch_end"], "13:00")

    def test_bad_field_containers_do_not_raise(self):
        fields = _fields(ai=None, mind="x", fitting_room=[], agent_watch="no")
        cfg, err = settings_save.build_new_config(fields, None)
        self.assertEqual(err, "")
        self.assertEqual(cfg["ai"]["enabled"], False)
        self.assertEqual(cfg["fitting_room"]["token"], "")
        self.assertEqual(cfg["agent_watch"],
                         {"enabled": False, "confirm": False,
                          "style": "powershell"})
        cfg, err = settings_save.build_new_config(None, {})
        self.assertIsNone(cfg)
        self.assertIn("薪资", err)

    def test_error_order_salary_first(self):
        fields = _fields(monthly_salary="bad", payday="99",
                         reminder_interval_min="0")
        _cfg, err = settings_save.build_new_config(fields, {})
        self.assertEqual(err, "生效中的薪资请输入合法数字")
        fields = _fields(payday="99", reminder_interval_min="0")
        _cfg, err = settings_save.build_new_config(fields, {})
        self.assertEqual(err, "发薪日请填 1~31 的整数")


def _ai_error(url: str) -> pet_ai.AIError:
    try:
        pet_ai.validate_base_url(url)
    except pet_ai.AIError as exc:
        return exc
    raise AssertionError("expected AIError")


if __name__ == "__main__":
    unittest.main()