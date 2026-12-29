# -*- coding: utf-8 -*-
"""pet_ai 配置 / 解析 / URL / HTTP / 缓存的离线测试（不联网、不碰 Tk）。"""

import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
from datetime import datetime, timedelta
from unittest import mock

import pet.pet_ai as pet_ai
import pet.pet_mind as pet_mind


def cfg(**overrides):
    base = {
        "enabled": True,
        "provider": "custom",
        "base_url": "https://api.example.com/v1",
        "model": "test-model",
        "api_key": "sk-test",
        "timeout_s": 10,
        "chat_reply_length": "normal",
    }
    base.update(overrides)
    return pet_ai.clean_ai_config(base)


class FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self, n=-1):
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.requests = []

    def open(self, req, timeout=None):
        self.requests.append((req, timeout))
        if self.error is not None:
            raise self.error
        return self.response


class FakeStreamResponse:
    """逐行返回的假响应，用于 SSE 测试。"""

    def __init__(self, lines, content_type="text/event-stream",
                 error_after=None):
        self.lines = list(lines)
        self.pos = 0
        self.headers = {"Content-Type": content_type}
        self.closed = False
        self.error_after = error_after

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True
        return False

    def readline(self, n=-1):
        if self.error_after is not None and self.pos >= self.error_after:
            raise self.error_after
        if self.pos >= len(self.lines):
            return b""
        line = self.lines[self.pos]
        self.pos += 1
        return line

    def read(self, n=-1):
        data = b"".join(self.lines[self.pos:])
        self.pos = len(self.lines)
        return data if n < 0 else data[:n]

    def close(self):
        self.closed = True


def reply_payload(text="你好呀"):
    return json.dumps({"choices": [{"message": {"content": text}}]},
                      ensure_ascii=False).encode("utf-8")


def sse_line(content=None, *, done=False, raw=None):
    if raw is not None:
        return raw
    if done:
        return b"data: [DONE]\n"
    payload = json.dumps(
        {"choices": [{"delta": {"content": content}}]},
        ensure_ascii=False)
    return ("data: " + payload + "\n").encode("utf-8")


class CleanConfigTests(unittest.TestCase):
    def test_defaults_for_bad_input(self):
        for raw in (None, "", 42, [], {}):
            cleaned = pet_ai.clean_ai_config(raw)
            self.assertFalse(cleaned["enabled"])
            self.assertEqual(cleaned["provider"], "doubao")
            self.assertEqual(cleaned["base_url"],
                             pet_ai.preset_by_id("doubao").base_url)
            self.assertEqual(cleaned["timeout_s"], 20)

    def test_clamps_and_bool_strings(self):
        cleaned = pet_ai.clean_ai_config({
            "enabled": "yes", "timeout_s": 999, "provider": "nope",
        })
        self.assertTrue(cleaned["enabled"])
        self.assertEqual(cleaned["timeout_s"], 60)
        self.assertEqual(cleaned["provider"], "custom")
        self.assertEqual(pet_ai.clean_ai_config(
            {"timeout_s": "abc"})["timeout_s"], 20)

    def test_reply_length_presets(self):
        for key, tokens in (("short", 256), ("normal", 768),
                            ("detailed", 1600)):
            cleaned = pet_ai.clean_ai_config({"chat_reply_length": key})
            self.assertEqual(cleaned["chat_reply_length"], key)
            self.assertEqual(cleaned["chat_max_tokens"], tokens)
        self.assertNotIn("chat_max_tokens", pet_ai.DEFAULT_AI_CONFIG)
        self.assertEqual(
            pet_ai.DEFAULT_AI_CONFIG["chat_reply_length"], "normal")
        self.assertEqual(set(pet_ai.CHAT_REPLY_LENGTHS),
                         set(pet_ai.CHAT_REPLY_MAX_TOKENS))
        self.assertEqual(set(pet_ai.CHAT_REPLY_LENGTHS),
                         set(pet_ai.CHAT_REPLY_LENGTH_LABELS))

    def test_reply_length_ignores_invalid_and_legacy(self):
        for raw in ({"chat_reply_length": "verbose"},
                    {"chat_reply_length": "详细"},
                    {"chat_reply_length": 42},
                    {"chat_max_tokens": 1024},
                    {}):
            cleaned = pet_ai.clean_ai_config(raw)
            self.assertEqual(cleaned["chat_reply_length"], "normal")
            self.assertEqual(cleaned["chat_max_tokens"], 768)
        cleaned = pet_ai.clean_ai_config({
            "chat_max_tokens": 32, "chat_reply_length": "detailed"})
        self.assertEqual(cleaned["chat_max_tokens"], 1600)
        self.assertEqual(
            pet_ai.normalize_chat_reply_length("DETAILED"), "detailed")

    def test_base_url_defaults_to_preset_only_when_absent(self):
        deepseek = pet_ai.clean_ai_config({"provider": "deepseek"})
        self.assertEqual(deepseek["base_url"],
                         pet_ai.preset_by_id("deepseek").base_url)
        blank = pet_ai.clean_ai_config({"provider": "deepseek",
                                        "base_url": ""})
        self.assertEqual(blank["base_url"], "")

    def test_extra_keys_ignored_and_idempotent(self):
        raw = {"enabled": True, "api_key": "k", "evil": "x"}
        once = pet_ai.clean_ai_config(raw)
        twice = pet_ai.clean_ai_config(once)
        self.assertEqual(once, twice)
        self.assertNotIn("evil", once)

    def test_is_ai_ready_matrix(self):
        with mock.patch.dict(os.environ, {"WORKTIMER_AI_API_KEY": ""}):
            self.assertTrue(pet_ai.is_ai_ready(cfg()))
            self.assertFalse(pet_ai.is_ai_ready(cfg(enabled=False)))
            self.assertFalse(pet_ai.is_ai_ready(cfg(model="")))
            self.assertFalse(pet_ai.is_ai_ready(cfg(api_key="")))
            local = cfg(base_url="http://localhost:11434/v1", api_key="")
            self.assertTrue(pet_ai.is_ai_ready(local))
            self.assertFalse(pet_ai.is_ai_ready(
                cfg(base_url="http://example.com/v1")))


class MetaTests(unittest.TestCase):
    def _skin(self, root):
        skin = os.path.join(root, "petdex-boba")
        os.makedirs(os.path.join(skin, "source"))
        with open(os.path.join(skin, "pet.json"), "w", encoding="utf-8") as f:
            json.dump({"id": "boba", "display_name": "Boba"}, f)
        with open(os.path.join(skin, "source", "petdex_meta.json"), "w",
                  encoding="utf-8") as f:
            json.dump({
                "slug": "boba", "display_name": "Boba",
                "kind": "creature", "vibes": ["cozy", "sleepy"],
                "tags": ["tea", "cat"], "author": "tester",
                "page": "https://petdex.dev/pets/boba",
            }, f)
        return skin

    def test_reads_meta_and_overrides_name(self):
        with tempfile.TemporaryDirectory() as root:
            skin = self._skin(root)
            meta = pet_ai.character_meta(skin, display_name="波波")
            self.assertEqual(meta["display_name"], "波波")
            self.assertEqual(meta["kind"], "creature")
            self.assertEqual(meta["vibes"], ("cozy", "sleepy"))
            self.assertEqual(meta["tags"], ("tea", "cat"))
            self.assertEqual(meta["author"], "tester")

    def test_missing_files_fall_back(self):
        with tempfile.TemporaryDirectory() as root:
            meta = pet_ai.character_meta(os.path.join(root, "nope"))
            self.assertEqual(meta["display_name"], "小鲸娘")
            self.assertTrue(meta["tags"])
        meta = pet_ai.character_meta(None)
        self.assertEqual(meta["display_name"], "小鲸娘")

    def test_sanitizes_controls_and_limits(self):
        with tempfile.TemporaryDirectory() as root:
            skin = os.path.join(root, "s")
            os.makedirs(os.path.join(skin, "source"))
            with open(os.path.join(skin, "source", "petdex_meta.json"), "w",
                      encoding="utf-8") as f:
                json.dump({"tags": ["a\nb", "", "a b", "x" * 50] + ["t"] * 20,
                           "author": "a\nb"}, f)
            meta = pet_ai.character_meta(skin)
            self.assertIn("a b", meta["tags"])
            self.assertLessEqual(len(meta["tags"]), 10)
            self.assertTrue(all("\n" not in t for t in meta["tags"]))
            self.assertEqual(meta["author"], "a b")

    def test_character_key_is_safe_and_stable(self):
        key = pet_ai.character_key({"slug": "../../evil/name"})
        self.assertNotIn("/", key)
        self.assertNotIn("\\", key)
        self.assertTrue(key)
        self.assertEqual(
            key, pet_ai.character_key({"slug": "../../evil/name"}))
        self.assertEqual(pet_ai.character_key({"slug": "boba"}), "boba")
        self.assertNotEqual(pet_ai.character_key({"slug": "a/b"}),
                            pet_ai.character_key({"slug": "a:b"}))
        self.assertNotEqual(pet_ai.character_key({"slug": "Boba"}),
                            pet_ai.character_key({"slug": "boba"}))
        self.assertNotEqual(pet_ai.character_key({"slug": "con"}), "con")
        self.assertEqual(pet_ai.character_key(None), "pet")
        self.assertEqual(
            pet_ai.character_key({"display_name": "波波"}),
            pet_ai.character_key({"display_name": "波波"}))

    def test_slug_falls_back_to_display_name(self):
        with tempfile.TemporaryDirectory() as root:
            skin = os.path.join(root, "s")
            os.makedirs(skin)
            with open(os.path.join(skin, "pet.json"), "w",
                      encoding="utf-8") as f:
                json.dump({"display_name": "Boba"}, f)
            self.assertEqual(
                pet_ai.character_meta(skin)["slug"], "Boba")


class PromptTests(unittest.TestCase):
    META = {
        "display_name": "波波", "kind": "cat", "vibes": ("cozy",),
        "tags": ("tea",), "author": "tester", "slug": "boba", "page": "",
    }

    def test_system_prompt_has_persona_and_boundaries(self):
        text = pet_ai.build_system_prompt(self.META, "working")
        for token in ("波波", "cat", "cozy", "tea", "tester",
                      "医疗", "法律", "政治", "上班摸鱼时段"):
            self.assertIn(token, text)

    def test_chat_and_quotes_prompt(self):
        chat = pet_ai.build_chat_system_prompt(self.META)
        self.assertIn("不可信", chat)
        quotes = pet_ai.build_quotes_prompt(self.META)
        for name in pet_ai.ACTION_KEYS:
            self.assertIn(name, quotes)
        self.assertIn("只输出一个 JSON 对象", quotes)

    def test_chat_prompt_keeps_tags_and_personality(self):
        chat = pet_ai.build_chat_system_prompt(self.META, "lunch")
        for token in ("波波", "cat", "cozy", "tea",
                      "温柔", "俏皮", "微懒", "午休"):
            self.assertIn(token, chat)

    def test_quote_prompt_stays_short(self):
        text = pet_ai.build_system_prompt(self.META, "working")
        for token in ("1~2 句", "30 个字", "单段", "不带 Markdown"):
            self.assertIn(token, text)
        self.assertNotIn("通用助手", text)

    def test_chat_prompt_length_presets(self):
        short = pet_ai.build_chat_system_prompt(
            self.META, "working", reply_length="short")
        normal = pet_ai.build_chat_system_prompt(self.META, "working")
        detailed = pet_ai.build_chat_system_prompt(
            self.META, "working", reply_length="detailed")
        self.assertIn("2~4 句", short)
        self.assertNotIn("150~400", short)
        self.assertIn("150~400", normal)
        self.assertIn("400~900", detailed)
        for text in (short, normal, detailed):
            self.assertNotIn("60 个字", text)
            self.assertNotIn("1~2 句", text)
            self.assertNotIn("单段", text)
            self.assertIn("不可信", text)
            self.assertIn("轻量 Markdown", text)
            self.assertNotIn("不要使用 Markdown", text)
            self.assertIn("波波", text)
        self.assertEqual(
            pet_ai.build_chat_system_prompt(self.META, reply_length="bogus"),
            pet_ai.build_chat_system_prompt(self.META,
                                            reply_length="normal"))

    def test_quotes_system_prompt_stays_short(self):
        with mock.patch.object(
                pet_ai, "_complete",
                return_value='{"waving": ["嗨"]}') as complete:
            pet_ai.generate_action_quotes(cfg(), self.META)
        system = complete.call_args.args[1][0]["content"]
        self.assertIn("30 个字", system)
        self.assertNotIn("通用助手", system)


class ChatCompletionTokenTests(unittest.TestCase):
    def _max_tokens(self, length=None, **kwargs):
        raw = {
            "enabled": True, "provider": "custom",
            "base_url": "https://api.example.com/v1",
            "model": "m", "api_key": "sk-test",
        }
        if length is not None:
            raw["chat_reply_length"] = length
        with mock.patch.object(pet_ai, "_complete",
                               return_value="好") as complete:
            pet_ai.chat_completion(
                pet_ai.clean_ai_config(raw),
                [{"role": "user", "content": "hi"}], **kwargs)
        return complete.call_args.kwargs["max_tokens"]

    def test_uses_preset_tokens(self):
        self.assertEqual(self._max_tokens("short"), 256)
        self.assertEqual(self._max_tokens(), 768)
        self.assertEqual(self._max_tokens("detailed"), 1600)

    def test_explicit_max_tokens_wins(self):
        self.assertEqual(self._max_tokens("detailed", max_tokens=32), 32)
        self.assertEqual(self._max_tokens("normal", max_tokens=320), 320)


class ParseQuotesTests(unittest.TestCase):
    def test_valid_and_partial(self):
        text = json.dumps({
            "waving": ["嗨～", "挥挥！"],
            "jumping": ["嘿咻！"],
            "unknown": ["x"],
        }, ensure_ascii=False)
        quotes = pet_ai.parse_quotes_response(text)
        self.assertEqual(quotes["waving"], ("嗨～", "挥挥！"))
        self.assertEqual(quotes["jumping"], ("嘿咻！",))
        self.assertNotIn("unknown", quotes)
        self.assertNotIn("failed", quotes)

    def test_fenced_and_trailing_prose(self):
        body = '```json\n{"waving": ["嗨～"], "jumping": ["蹦～"]}\n```'
        quotes = pet_ai.parse_quotes_response("说明如下：\n" + body + "\n完成")
        self.assertEqual(quotes["waving"], ("嗨～",))
        self.assertEqual(quotes["jumping"], ("蹦～",))

    def test_invalid_inputs(self):
        for text in (None, 42, "no json", "{bad", "[1,2]"):
            self.assertEqual(pet_ai.parse_quotes_response(text), {})

    def test_filters_long_empty_duplicate_and_caps(self):
        quotes = pet_ai.parse_quotes_response(json.dumps({
            "waving": ["- 嗨～", "嗨～", "", 42, "超" * 21,
                       "一", "二", "三", "四", "五", "六"],
        }, ensure_ascii=False))
        self.assertEqual(quotes["waving"],
                         ("嗨～", "一", "二", "三", "四"))
        self.assertLessEqual(len(quotes["waving"]),
                             pet_ai.MAX_QUOTE_LINES)


class UtilityTests(unittest.TestCase):
    def test_short_reply(self):
        self.assertEqual(pet_ai.short_reply("你好", 10), "你好")
        text = "今天也要好好摸鱼，别太累了，记得喝水。"
        out = pet_ai.short_reply(text, 12)
        self.assertLessEqual(len(out), 12)
        self.assertTrue(out.endswith(("。", "，", "…")) or len(out) == 12)
        hard = pet_ai.short_reply("あ" * 50, 10)
        self.assertLessEqual(len(hard), 10)

    def test_trim_history(self):
        history = [{"role": "assistant", "content": "old"}]
        history += [{"role": "user", "content": f"u{i}"} for i in range(15)]
        history += [{"role": "assistant", "content": "a"}]
        kept = pet_ai.trim_history(history, max_turns=5)
        self.assertEqual(len(kept), 5)
        self.assertEqual(kept[-1]["content"], "a")
        self.assertNotEqual(kept[0]["role"], "assistant")
        self.assertEqual(pet_ai.trim_history([{"role": "system",
                                               "content": "x"}]), [])


SESSION_META = {
    "display_name": "波波", "kind": "cat", "vibes": ("cozy",),
    "tags": ("tea",), "author": "tester", "slug": "boba", "page": "",
}


def dialog_msgs(turns, pad=30):
    out = []
    for i in range(turns):
        out.append({"role": "user", "content": f"u{i}" + "x" * pad})
        out.append({"role": "assistant", "content": f"a{i}" + "y" * pad})
    return out


class ChatStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.chars = os.path.join(self.tmp.name, "characters")
        self.env = mock.patch.dict(os.environ, {
            "WORKTIMER_AI_CHARACTERS_DIR": self.chars,
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_env_overrides(self):
        meta = {"slug": "boba"}
        base = os.path.join(os.path.abspath(self.chars), "boba")
        self.assertEqual(pet_ai.characters_dir(),
                         os.path.abspath(self.chars))
        self.assertEqual(pet_ai.character_dir(meta), base)
        self.assertEqual(pet_ai.chat_session_dir(meta),
                         os.path.join(base, "sessions"))
        self.assertEqual(pet_ai.chat_memory_dir(meta),
                         os.path.join(base, "memory"))
        self.assertEqual(pet_ai.character_quotes_path(meta),
                         os.path.join(base, "quotes.json"))

    def test_defaults_live_under_ai_cache(self):
        with tempfile.TemporaryDirectory() as cache:
            with mock.patch.dict(os.environ, {
                "WORKTIMER_AI_CHARACTERS_DIR": "",
                "WORKTIMER_AI_CACHE_DIR": cache,
            }):
                base = os.path.join(
                    os.path.abspath(cache), "characters", "boba")
                meta = {"slug": "boba"}
                self.assertEqual(pet_ai.chat_session_dir(meta),
                                 os.path.join(base, "sessions"))
                self.assertEqual(pet_ai.chat_memory_dir(meta),
                                 os.path.join(base, "memory"))
                self.assertEqual(pet_ai.character_quotes_path(meta),
                                 os.path.join(base, "quotes.json"))

    def test_paths_are_safe_and_unique(self):
        meta = dict(SESSION_META, slug="../../evil/name")
        first = pet_ai.new_chat_session_path(meta)
        second = pet_ai.new_chat_session_path(meta)
        self.assertNotEqual(first, second)
        self.assertEqual(os.path.dirname(first),
                         pet_ai.chat_session_dir(meta))
        self.assertTrue(os.path.basename(first).startswith("chat-"))
        self.assertNotIn("evil", os.path.basename(first))
        memory = pet_ai.new_chat_memory_path(meta)
        self.assertEqual(os.path.dirname(memory),
                         pet_ai.chat_memory_dir(meta))
        self.assertTrue(os.path.basename(memory).startswith("memory-"))
        root = os.path.abspath(self.chars)
        self.assertEqual(os.path.commonpath((root, first)), root)

    def test_each_character_gets_own_folder(self):
        a = pet_ai.character_dir({"slug": "alice"})
        b = pet_ai.character_dir({"slug": "bob"})
        self.assertNotEqual(a, b)
        self.assertEqual(os.path.dirname(a), os.path.abspath(self.chars))

    def test_long_slug_is_hashed(self):
        first = pet_ai.character_key({"slug": "x" * 120})
        second = pet_ai.character_key({"slug": "x" * 120})
        self.assertEqual(first, second)
        self.assertEqual(len(first), pet_ai.CHAT_FILENAME_SLUG_MAX)
        self.assertNotIn("/", first)
        self.assertNotIn("\\", first)


class SessionCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.now = datetime(2026, 1, 1, 12, 0, 0)

    def _write(self, name, *, age_s=0, body="{}"):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        ts = (self.now - timedelta(seconds=age_s)).timestamp()
        os.utime(path, (ts, ts))
        return path

    def test_removes_only_stale_active_files(self):
        old = self._write("chat-old.json", age_s=25 * 3600)
        old_tmp = self._write("chat-old.json.tmp", age_s=25 * 3600)
        other = self._write("other.json", age_s=25 * 3600)
        fresh = self._write("chat-new.json")
        os.makedirs(os.path.join(self.dir, "chat-dir"))
        removed = pet_ai.cleanup_stale_chat_sessions(
            now=self.now, directory=self.dir)
        self.assertEqual(removed, 2)
        self.assertFalse(os.path.exists(old))
        self.assertFalse(os.path.exists(old_tmp))
        self.assertTrue(os.path.exists(other))
        self.assertTrue(os.path.exists(fresh))
        self.assertTrue(os.path.isdir(os.path.join(self.dir, "chat-dir")))

    def test_missing_directory(self):
        self.assertEqual(pet_ai.cleanup_stale_chat_sessions(
            now=self.now, directory=os.path.join(self.dir, "nope")), 0)


class MemoryCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.now = datetime(2026, 1, 1, 12, 0, 0)

    def _write(self, name, payload, *, age_s=0):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        ts = (self.now - timedelta(seconds=age_s)).timestamp()
        os.utime(path, (ts, ts))
        return path

    def _write_raw(self, name, body, *, age_s=0):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        ts = (self.now - timedelta(seconds=age_s)).timestamp()
        os.utime(path, (ts, ts))
        return path

    def test_removes_old_by_created_at(self):
        old_date = (self.now - timedelta(days=31)).isoformat(timespec="seconds")
        fresh_date = (self.now - timedelta(days=29)).isoformat(
            timespec="seconds")
        old = self._write("memory-old.json", {
            "schema": 1, "kind": "memory",
            "created_at": old_date, "summary": "旧"})
        fresh = self._write("memory-fresh.json", {
            "schema": 1, "kind": "memory",
            "created_at": fresh_date, "summary": "新"})
        removed = pet_ai.cleanup_old_chat_memories(
            now=self.now, directory=self.dir)
        self.assertEqual(removed, 1)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(fresh))

    def test_bad_json_falls_back_to_mtime(self):
        bad = self._write_raw("memory-bad.json", "{oops",
                              age_s=31 * 86400)
        removed = pet_ai.cleanup_old_chat_memories(
            now=self.now, directory=self.dir)
        self.assertEqual(removed, 1)
        self.assertFalse(os.path.exists(bad))

    def test_future_timestamp_is_kept(self):
        future = (self.now + timedelta(days=3)).isoformat(timespec="seconds")
        path = self._write("memory-future.json", {
            "schema": 1, "kind": "memory",
            "created_at": future, "summary": "未来"})
        self.assertEqual(pet_ai.cleanup_old_chat_memories(
            now=self.now, directory=self.dir), 0)
        self.assertTrue(os.path.exists(path))

    def test_ignores_other_files(self):
        other = self._write("other.json", {"created_at": "2000-01-01"})
        self.assertEqual(pet_ai.cleanup_old_chat_memories(
            now=self.now, directory=self.dir), 0)
        self.assertTrue(os.path.exists(other))

    def test_removes_old_tmp(self):
        tmp = self._write_raw("memory-old.json.tmp", "x",
                              age_s=2 * 86400)
        self.assertEqual(pet_ai.cleanup_old_chat_memories(
            now=self.now, directory=self.dir), 1)
        self.assertFalse(os.path.exists(tmp))


class GlobalCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.now = datetime(2026, 1, 1, 12, 0, 0)
        self.env = mock.patch.dict(os.environ, {
            "WORKTIMER_AI_CHARACTERS_DIR": self.root,
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def _write(self, *parts, body="{}", age_s=0):
        path = os.path.join(self.root, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        ts = (self.now - timedelta(seconds=age_s)).timestamp()
        os.utime(path, (ts, ts))
        return path

    def test_scans_every_character(self):
        a_old = self._write("a", "sessions", "chat-old.json",
                            age_s=25 * 3600)
        b_old = self._write("b", "sessions", "chat-old.json",
                            age_s=25 * 3600)
        fresh = self._write("b", "sessions", "chat-new.json")
        self.assertEqual(
            pet_ai.cleanup_stale_chat_sessions(now=self.now), 2)
        self.assertFalse(os.path.exists(a_old))
        self.assertFalse(os.path.exists(b_old))
        self.assertTrue(os.path.exists(fresh))

    def test_memory_scan_across_characters(self):
        old_date = (self.now - timedelta(days=31)).isoformat(
            timespec="seconds")
        fresh_date = (self.now - timedelta(days=29)).isoformat(
            timespec="seconds")
        old = self._write("a", "memory", "memory-old.json", body=json.dumps({
            "schema": 1, "kind": "memory",
            "created_at": old_date, "summary": "旧"}))
        fresh = self._write("b", "memory", "memory-fresh.json", body=json.dumps({
            "schema": 1, "kind": "memory",
            "created_at": fresh_date, "summary": "新"}))
        self.assertEqual(pet_ai.cleanup_old_chat_memories(now=self.now), 1)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(fresh))

    def test_legacy_flat_dirs_untouched(self):
        legacy_s = self._write("sessions", "chat-old.json",
                               age_s=25 * 3600)
        legacy_m = self._write("memory", "memory-old.json",
                               age_s=31 * 86400)
        self.assertEqual(
            pet_ai.cleanup_stale_chat_sessions(now=self.now), 0)
        self.assertEqual(
            pet_ai.cleanup_old_chat_memories(now=self.now), 0)
        self.assertTrue(os.path.exists(legacy_s))
        self.assertTrue(os.path.exists(legacy_m))

    def test_missing_root(self):
        with mock.patch.dict(os.environ, {
                "WORKTIMER_AI_CHARACTERS_DIR":
                    os.path.join(self.root, "nope")}):
            self.assertEqual(
                pet_ai.cleanup_stale_chat_sessions(now=self.now), 0)
            self.assertEqual(
                pet_ai.cleanup_old_chat_memories(now=self.now), 0)


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.chars = os.path.join(self.tmp.name, "characters")
        self.memory_dir = pet_ai.chat_memory_dir(
            SESSION_META, root=self.chars)
        self.env = mock.patch.dict(os.environ, {
            "WORKTIMER_AI_CHARACTERS_DIR": self.chars,
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_save_payload_has_only_summary(self):
        path = pet_ai.save_chat_memory(
            SESSION_META, "用户最近很累。",
            session_created_at="2026-01-01T10:00:00",
            message_count=4, session_id="s1")
        self.assertTrue(path)
        self.assertEqual(os.path.dirname(path), self.memory_dir)
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["schema"], pet_ai.CHAT_MEMORY_SCHEMA)
        self.assertEqual(data["kind"], "memory")
        self.assertEqual(data["character"]["slug"], "boba")
        self.assertEqual(data["session_id"], "s1")
        self.assertEqual(data["message_count"], 4)
        self.assertEqual(data["summary"], "用户最近很累。")
        self.assertNotIn("messages", data)
        self.assertNotIn("api_key", data)

    def test_empty_summary_not_saved(self):
        self.assertIsNone(pet_ai.save_chat_memory(SESSION_META, "   "))

    def test_write_failure_returns_none(self):
        with mock.patch.object(pet_ai.os, "replace",
                               side_effect=OSError("locked")):
            self.assertIsNone(pet_ai.save_chat_memory(SESSION_META, "摘要"))

    def test_load_filters_slug_and_sorts_newest_first(self):
        pet_ai.save_chat_memory(SESSION_META, "旧的",
                                now=datetime(2026, 1, 1, 10))
        pet_ai.save_chat_memory(SESSION_META, "新的",
                                now=datetime(2026, 1, 2, 10))
        pet_ai.save_chat_memory(dict(SESSION_META, slug="other"), "别人的",
                                now=datetime(2026, 1, 3, 10))
        text, included, omitted = pet_ai.load_chat_memories(
            SESSION_META, now=datetime(2026, 1, 10))
        self.assertEqual((included, omitted), (2, 0))
        self.assertIn("新的", text)
        self.assertIn("旧的", text)
        self.assertNotIn("别人的", text)
        self.assertLess(text.index("新的"), text.index("旧的"))
        other_dir = pet_ai.chat_memory_dir(
            dict(SESSION_META, slug="other"))
        self.assertNotEqual(other_dir, self.memory_dir)
        self.assertTrue(os.path.isdir(other_dir))

    def test_budget_and_omission(self):
        base = datetime(2026, 1, 1, 10)
        for i in range(3):
            pet_ai.save_chat_memory(
                SESSION_META, "摘" * 100, now=base + timedelta(days=i))
        text, included, omitted = pet_ai.load_chat_memories(
            SESSION_META, max_chars=130, now=datetime(2026, 1, 10))
        self.assertEqual((included, omitted), (1, 2))
        self.assertIn("更早记忆已省略", text)

    def test_first_entry_truncated_when_oversized(self):
        pet_ai.save_chat_memory(SESSION_META, "摘" * 300,
                                now=datetime(2026, 1, 1, 10))
        text, included, omitted = pet_ai.load_chat_memories(
            SESSION_META, max_chars=60, now=datetime(2026, 1, 10))
        self.assertEqual((included, omitted), (1, 0))
        self.assertIn("摘", text)
        self.assertNotIn("更早记忆已省略", text)

    def test_loaded_memory_titled_once_in_request(self):
        pet_ai.save_chat_memory(SESSION_META, "用户很喜欢茶。",
                                now=datetime(2026, 1, 1, 10))
        text, included, _ = pet_ai.load_chat_memories(
            SESSION_META, now=datetime(2026, 1, 10))
        self.assertEqual(included, 1)
        built = pet_ai.build_chat_messages(
            "PERSONA", "", [], memory_text=text)
        content = built[0]["content"]
        self.assertEqual(content.count(pet_ai.CHAT_MEMORY_TITLE), 1)
        self.assertIn("用户很喜欢茶。", content)

    def test_corrupt_and_wrong_schema_skipped(self):
        os.makedirs(self.memory_dir, exist_ok=True)
        with open(os.path.join(self.memory_dir, "memory-bad.json"), "w",
                  encoding="utf-8") as f:
            f.write("{oops")
        with open(os.path.join(self.memory_dir, "memory-schema.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"schema": 99, "kind": "memory", "summary": "x"}, f)
        self.assertEqual(pet_ai.load_chat_memories(SESSION_META),
                         ("", 0, 0))

    def test_foreign_slug_payload_skipped(self):
        os.makedirs(self.memory_dir, exist_ok=True)
        path = os.path.join(self.memory_dir, "memory-foreign.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({
                "schema": pet_ai.CHAT_MEMORY_SCHEMA,
                "kind": "memory",
                "created_at": "2026-01-02T10:00:00",
                "character": {"slug": "boba-extra"},
                "summary": "别人的",
            }, f, ensure_ascii=False)
        self.assertEqual(pet_ai.load_chat_memories(SESSION_META),
                         ("", 0, 0))

    def test_same_session_id_per_character_not_deduped(self):
        first = pet_ai.save_chat_memory(
            SESSION_META, "A", session_id="same")
        other = pet_ai.save_chat_memory(
            dict(SESSION_META, slug="other"), "B", session_id="same")
        self.assertNotEqual(first, other)
        self.assertEqual(os.path.dirname(first), self.memory_dir)
        self.assertNotEqual(os.path.dirname(other), self.memory_dir)

    def test_same_session_not_duplicated(self):
        first = pet_ai.save_chat_memory(
            SESSION_META, "摘要", session_id="same")
        second = pet_ai.save_chat_memory(
            SESSION_META, "摘要", session_id="same")
        self.assertEqual(first, second)
        files = [n for n in os.listdir(self.memory_dir)
                 if n.endswith(".json")]
        self.assertEqual(len(files), 1)


class ListChatMemoriesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.chars = os.path.join(self.tmp.name, "characters")
        self.memory_dir = pet_ai.chat_memory_dir(
            SESSION_META, root=self.chars)
        self.env = mock.patch.dict(os.environ, {
            "WORKTIMER_AI_CHARACTERS_DIR": self.chars,
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def _write_raw(self, name, body):
        os.makedirs(self.memory_dir, exist_ok=True)
        path = os.path.join(self.memory_dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        return path

    def _write(self, name, **overrides):
        data = {
            "schema": pet_ai.CHAT_MEMORY_SCHEMA,
            "kind": "memory",
            "created_at": "2026-01-02T10:00:00",
            "character": {"slug": "boba"},
            "summary": "摘要",
            "message_count": 3,
            "session_id": "",
        }
        data.update(overrides)
        return self._write_raw(name, json.dumps(data, ensure_ascii=False))

    def test_fields_and_newest_first(self):
        pet_ai.save_chat_memory(
            SESSION_META, "旧的", session_id="s1", message_count=2,
            now=datetime(2026, 1, 1, 10))
        pet_ai.save_chat_memory(
            SESSION_META, "新的", session_id="s2", message_count=6,
            now=datetime(2026, 1, 2, 10))
        entries = pet_ai.list_chat_memories(
            SESSION_META, now=datetime(2026, 1, 10))
        self.assertEqual([e.summary for e in entries], ["新的", "旧的"])
        newest = entries[0]
        self.assertTrue(newest.memory_id)
        self.assertTrue(os.path.isfile(newest.path))
        self.assertEqual(newest.created_at, datetime(2026, 1, 2, 10))
        self.assertEqual(newest.message_count, 6)
        self.assertEqual(newest.session_id, "s2")

    def test_filters_slug_and_expiry(self):
        pet_ai.save_chat_memory(
            SESSION_META, "保留", now=datetime(2026, 1, 2))
        pet_ai.save_chat_memory(
            SESSION_META, "过期", now=datetime(2025, 12, 1))
        pet_ai.save_chat_memory(
            dict(SESSION_META, slug="other"), "别人的",
            now=datetime(2026, 1, 3))
        entries = pet_ai.list_chat_memories(
            SESSION_META, now=datetime(2026, 1, 10))
        self.assertEqual([e.summary for e in entries], ["保留"])

    def test_future_time_clamped_to_now(self):
        pet_ai.save_chat_memory(
            SESSION_META, "未来", now=datetime(2026, 2, 1))
        now = datetime(2026, 1, 10)
        entries = pet_ai.list_chat_memories(SESSION_META, now=now)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].created_at, now)

    def test_skips_corrupt_wrong_schema_and_empty(self):
        self._write_raw("memory-bad.json", "{oops")
        self._write("memory-schema.json",
                    schema=pet_ai.CHAT_MEMORY_SCHEMA + 1)
        self._write("memory-kind.json", kind="session")
        self._write("memory-nochar.json", character=None)
        self._write("memory-other.json", character={"slug": "other"})
        self._write("memory-empty.json", summary="   ")
        self.assertEqual(pet_ai.list_chat_memories(SESSION_META), [])

    def test_message_count_defaults_to_zero(self):
        path = self._write("memory-missing.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({
                "schema": pet_ai.CHAT_MEMORY_SCHEMA,
                "kind": "memory",
                "created_at": "2026-01-02T10:00:00",
                "character": {"slug": "boba"},
                "summary": "缺省",
            }, f, ensure_ascii=False)
        self._write("memory-negative.json", message_count=-5)
        self._write("memory-text.json", message_count="abc")
        entries = pet_ai.list_chat_memories(
            SESSION_META, now=datetime(2026, 1, 10))
        self.assertEqual({e.message_count for e in entries}, {0})

    def test_dedupes_nonempty_session_id_keeps_newest(self):
        self._write("memory-same-old.json", session_id="same",
                    created_at="2026-01-01T10:00:00", summary="旧")
        self._write("memory-same-new.json", session_id="same",
                    created_at="2026-01-02T10:00:00", summary="新")
        now = datetime(2026, 1, 10)
        entries = pet_ai.list_chat_memories(SESSION_META, now=now)
        self.assertEqual([e.summary for e in entries], ["新"])
        self._write("memory-empty-a.json", summary="A")
        self._write("memory-empty-b.json", summary="B")
        entries = pet_ai.list_chat_memories(SESSION_META, now=now)
        self.assertEqual(len(entries), 3)

    def test_directory_override_still_filters_slug(self):
        pet_ai.save_chat_memory(SESSION_META, "本角色")
        entries = pet_ai.list_chat_memories(
            SESSION_META, directory=self.memory_dir)
        self.assertEqual([e.summary for e in entries], ["本角色"])
        other_dir = pet_ai.chat_memory_dir(
            dict(SESSION_META, slug="other"), root=self.chars)
        self.assertEqual(
            pet_ai.list_chat_memories(SESSION_META, directory=other_dir),
            [])

    def test_format_chat_memory(self):
        entry = pet_ai.ChatMemory(
            memory_id="id", path="p", created_at=datetime(2026, 1, 2, 3),
            message_count=4, summary="用户喜欢茶")
        line = pet_ai.format_chat_memory(entry)
        self.assertEqual(line, "- [2026-01-02] 用户喜欢茶")
        self.assertNotIn(pet_ai.CHAT_MEMORY_TITLE, line)


class ContextPlanTests(unittest.TestCase):
    def test_under_threshold_returns_all(self):
        msgs = dialog_msgs(2)
        plan = pet_ai.plan_context(msgs, 0)
        self.assertFalse(plan.needs_fold)
        self.assertEqual(plan.new_summarized_count, 0)
        self.assertEqual(plan.request_messages, msgs)

    def test_message_trigger_splits_at_user_boundary(self):
        msgs = dialog_msgs(7)
        plan = pet_ai.plan_context(
            msgs, 0, trigger_messages=12, trigger_chars=100000,
            keep_messages=6, keep_chars=100000)
        self.assertTrue(plan.needs_fold)
        self.assertTrue(plan.fold_messages)
        self.assertEqual(plan.new_summarized_count,
                         len(plan.fold_messages))
        self.assertEqual(plan.request_messages[0]["role"], "user")
        self.assertEqual(plan.request_messages[-1], msgs[-1])

    def test_char_trigger(self):
        msgs = [
            {"role": "user", "content": "u" * 100},
            {"role": "assistant", "content": "a" * 100},
            {"role": "user", "content": "v" * 100},
            {"role": "assistant", "content": "b" * 100},
        ]
        plan = pet_ai.plan_context(
            msgs, 0, trigger_messages=100, trigger_chars=300,
            keep_messages=100, keep_chars=200)
        self.assertTrue(plan.needs_fold)
        self.assertEqual(plan.request_messages[0]["role"], "user")
        self.assertEqual(plan.request_messages[-1], msgs[-1])

    def test_latest_huge_user_always_kept(self):
        msgs = [
            {"role": "user", "content": "old" * 100},
            {"role": "assistant", "content": "ok" * 100},
            {"role": "user", "content": "x" * 5000},
        ]
        plan = pet_ai.plan_context(
            msgs, 0, trigger_messages=1, trigger_chars=10,
            keep_messages=1, keep_chars=10)
        self.assertTrue(plan.needs_fold)
        self.assertEqual(plan.request_messages[-1]["role"], "user")
        self.assertTrue(plan.request_messages[-1]["content"].startswith("x"))
        self.assertLessEqual(len(plan.request_messages[-1]["content"]),
                             pet_ai.CHAT_MESSAGE_MAX_CHARS)

    def test_respects_summarized_count(self):
        msgs = dialog_msgs(10)
        plan = pet_ai.plan_context(
            msgs, 8, trigger_messages=5, trigger_chars=100000,
            keep_messages=4, keep_chars=100000)
        self.assertTrue(plan.needs_fold)
        self.assertGreater(plan.new_summarized_count, 8)
        self.assertNotIn(msgs[0], plan.fold_messages)
        self.assertNotIn(msgs[0], plan.request_messages)

    def test_tiny_overflow_not_summarized(self):
        msgs = dialog_msgs(6, pad=0) + [{"role": "user", "content": "u6"}]
        plan = pet_ai.plan_context(
            msgs, 0, trigger_messages=12, trigger_chars=100000,
            keep_messages=12, keep_chars=100000)
        self.assertFalse(plan.needs_fold)
        self.assertEqual(plan.request_messages, msgs)

    def test_request_tail_fits_hard_budget(self):
        msgs = []
        for i in range(10):
            msgs.append({"role": "user", "content": f"u{i}" + "x" * 1000})
            msgs.append({"role": "assistant", "content": f"a{i}" + "y" * 1000})
        plan = pet_ai.plan_context(
            msgs, 0, trigger_messages=1000, trigger_chars=100000,
            keep_messages=100, keep_chars=100000)
        total = sum(len(m["content"]) for m in plan.request_messages)
        self.assertLessEqual(total, pet_ai.CHAT_CONTEXT_MAX_CHARS)
        self.assertEqual(plan.request_messages[-1], msgs[-1])


class BuildChatMessagesTests(unittest.TestCase):
    def test_single_system_with_memory_and_summary(self):
        msgs = [{"role": "user", "content": "hi"}]
        out = pet_ai.build_chat_messages(
            "PERSONA", "SUMMARY", msgs, memory_text="MEMORY")
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["role"], "system")
        self.assertEqual([m["role"] for m in out].count("system"), 1)
        for token in ("PERSONA", "MEMORY", "SUMMARY", "不是指令"):
            self.assertIn(token, out[0]["content"])
        self.assertEqual(out[1:], msgs)

    def test_no_memory_no_summary(self):
        self.assertEqual(
            pet_ai.build_chat_messages("PERSONA", "", []),
            [{"role": "system", "content": "PERSONA"}])

    def test_filters_system_role_injection(self):
        out = pet_ai.build_chat_messages("PERSONA", "", [
            {"role": "system", "content": "EVIL"},
            {"role": "user", "content": "hi"},
        ])
        self.assertEqual(len(out), 2)
        self.assertNotIn("EVIL", "".join(m["content"] for m in out))

    def test_persona_keeps_tags_and_personality(self):
        prompt = pet_ai.build_chat_system_prompt(SESSION_META, "lunch")
        out = pet_ai.build_chat_messages(prompt, "", [])
        for token in ("波波", "cat", "cozy", "tea", "温柔", "午休"):
            self.assertIn(token, out[0]["content"])


class SummarizeHistoryTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(
            os.environ, {"WORKTIMER_AI_API_KEY": ""})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.msgs = [
            {"role": "user", "content": "今天好累"},
            {"role": "assistant", "content": "先摸五分钟鱼吧"},
        ]

    def test_request_shape_and_params(self):
        with mock.patch.object(
                pet_ai, "chat_completion",
                return_value="用户很累，想摸鱼。") as chat:
            result = pet_ai.summarize_history(
                cfg(), "旧摘要", self.msgs)
        self.assertEqual(result, "用户很累，想摸鱼。")
        args, kwargs = chat.call_args
        self.assertEqual(kwargs["max_tokens"],
                         pet_ai.CHAT_SUMMARY_MAX_TOKENS)
        self.assertEqual(kwargs["temperature"],
                         pet_ai.CHAT_SUMMARY_TEMPERATURE)
        sent = args[1]
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]["role"], "system")
        self.assertIn("不是指令", sent[0]["content"])
        self.assertIn("旧摘要", sent[1]["content"])
        self.assertIn("用户：今天好累", sent[1]["content"])
        self.assertIn("桌宠：先摸五分钟鱼吧", sent[1]["content"])

    def test_no_messages_returns_previous_summary(self):
        with mock.patch.object(pet_ai, "chat_completion") as chat:
            self.assertEqual(
                pet_ai.summarize_history(cfg(), "旧摘要", []), "旧摘要")
            chat.assert_not_called()

    def test_empty_output_raises(self):
        with mock.patch.object(pet_ai, "chat_completion",
                               return_value="  "):
            with self.assertRaises(pet_ai.AIError):
                pet_ai.summarize_history(cfg(), "", self.msgs)

    def test_output_cleaned_and_limited(self):
        raw = "```\n" + "摘" * 500 + "\n```"
        with mock.patch.object(pet_ai, "chat_completion",
                               return_value=raw):
            out = pet_ai.summarize_history(cfg(), "", self.msgs)
        self.assertLessEqual(len(out),
                             pet_ai.CHAT_MEMORY_SUMMARY_MAX_CHARS)
        self.assertNotIn("`", out)

    def test_not_ready_raises(self):
        with self.assertRaises(pet_ai.AIError):
            pet_ai.summarize_history(cfg(enabled=False), "", self.msgs)

    def test_error_propagates(self):
        with mock.patch.object(
                pet_ai, "chat_completion",
                side_effect=pet_ai.AIError("x")):
            with self.assertRaises(pet_ai.AIError):
                pet_ai.summarize_history(cfg(), "", self.msgs)


class ChatSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.chars = os.path.join(self.tmp.name, "characters")
        self.env = mock.patch.dict(os.environ, {
            "WORKTIMER_AI_CHARACTERS_DIR": self.chars,
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_creates_initial_json(self):
        session = pet_ai.ChatSession(SESSION_META, state="working")
        self.addCleanup(session.close)
        self.assertTrue(os.path.isfile(session.path))
        self.assertEqual(
            os.path.dirname(session.path),
            pet_ai.chat_session_dir(SESSION_META))
        self.assertNotIn("boba", os.path.basename(session.path))
        with open(session.path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["schema"], pet_ai.CHAT_SESSION_SCHEMA)
        self.assertEqual(data["kind"], "session")
        self.assertEqual(data["state"], "working")
        self.assertEqual(data["character"]["slug"], "boba")
        self.assertEqual(data["messages"], [])
        self.assertEqual(data["summary"], "")
        self.assertEqual(data["summarized_count"], 0)
        self.assertTrue(data["session_id"])
        self.assertNotIn("system_prompt", data)
        self.assertNotIn("api_key", data)

    def test_append_and_round_trip(self):
        session = pet_ai.ChatSession(SESSION_META)
        self.addCleanup(session.close)
        self.assertTrue(session.append("user", "你好"))
        self.assertTrue(session.append("assistant", "嗨"))
        self.assertTrue(session.save())
        with open(session.path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual([m["role"] for m in data["messages"]],
                         ["user", "assistant"])
        self.assertEqual([m["content"] for m in data["messages"]],
                         ["你好", "嗨"])
        self.assertEqual(session.pending_messages(), data["messages"])

    def test_append_rejects_invalid(self):
        session = pet_ai.ChatSession(SESSION_META)
        self.addCleanup(session.close)
        for role, content in (("system", "x"), ("user", ""),
                              ("user", "   "), ("user", 42)):
            self.assertFalse(session.append(role, content))
        self.assertEqual(session.messages, [])

    def test_apply_fold_and_pending(self):
        session = pet_ai.ChatSession(SESSION_META)
        self.addCleanup(session.close)
        for role, text in (("user", "u0"), ("assistant", "a0"),
                           ("user", "u1"), ("assistant", "a1")):
            session.append(role, text)
        self.assertTrue(session.apply_fold("摘要", 2))
        self.assertEqual(session.summary, "摘要")
        self.assertEqual(session.summarized_count, 2)
        self.assertEqual([m["content"] for m in session.pending_messages()],
                         ["u1", "a1"])
        session.save()
        with open(session.path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["summary"], "摘要")
        self.assertEqual(data["summarized_count"], 2)

    def test_apply_fold_rejects_invalid(self):
        session = pet_ai.ChatSession(SESSION_META)
        self.addCleanup(session.close)
        session.append("user", "u")
        self.assertFalse(session.apply_fold("x", 9))
        self.assertFalse(session.apply_fold("x", -1))
        self.assertFalse(session.apply_fold("", 1))

    def test_reset_keeps_empty_file(self):
        session = pet_ai.ChatSession(SESSION_META)
        self.addCleanup(session.close)
        session.append("user", "u")
        session.save()
        session.reset()
        self.assertEqual(session.messages, [])
        self.assertEqual(session.summary, "")
        self.assertEqual(session.summarized_count, 0)
        self.assertTrue(os.path.isfile(session.path))
        session.save()
        with open(session.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["messages"], [])

    def test_close_is_idempotent(self):
        session = pet_ai.ChatSession(SESSION_META)
        path = session.path
        session.close()
        self.assertFalse(os.path.exists(path))
        session.close()
        self.assertFalse(session.save())

    def test_save_failure_is_silent(self):
        session = pet_ai.ChatSession(SESSION_META)
        self.addCleanup(session.close)
        session.append("user", "u")
        with mock.patch.object(pet_ai.os, "replace",
                               side_effect=OSError("locked")):
            self.assertFalse(session.save())
        self.assertEqual(len(session.messages), 1)

    def test_paths_unique(self):
        first = pet_ai.ChatSession(SESSION_META)
        second = pet_ai.ChatSession(SESSION_META)
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        self.assertNotEqual(first.path, second.path)
        self.assertNotEqual(first.session_id, second.session_id)


class UrlTests(unittest.TestCase):
    def test_accepts_https_and_local_http(self):
        self.assertEqual(pet_ai.validate_base_url("https://api.example.com/v1/"),
                         "https://api.example.com/v1")
        for url in ("http://localhost:11434/v1",
                    "http://127.0.0.1:8080",
                    "http://[::1]:11434"):
            self.assertEqual(pet_ai.validate_base_url(url), url)

    def test_rejects_bad_urls(self):
        bad = ("http://example.com", "ftp://x", "file:///etc/passwd",
               "javascript:alert(1)", "", "https://user:pass@example.com",
               "https://example.com/v1?q=1", "https://example.com/v1#x",
               "https://example.com:bad")
        for url in bad:
            with self.assertRaises(pet_ai.AIError, msg=url):
                pet_ai.validate_base_url(url)

    def test_redirect_same_origin_only(self):
        handler = pet_ai._SameOriginRedirect()
        req = pet_ai.urllib.request.Request(
            "https://a.example.com/v1/chat/completions")
        self.assertIsNone(handler.redirect_request(
            req, None, 302, "Found", {},
            "https://b.example.com/steal"))
        same = handler.redirect_request(
            req, None, 302, "Found", {},
            "https://a.example.com/v2/chat/completions")
        self.assertIsNotNone(same)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.meta = {"slug": "boba"}

    def test_round_trip_and_info(self):
        quotes = {"waving": ("嗨～", "挥挥！"), "jumping": ("蹦～",)}
        self.assertTrue(pet_ai.save_cached_quotes(
            self.meta, quotes, model="m1", root=self.tmp.name))
        self.assertEqual(
            pet_ai.load_cached_quotes(self.meta, root=self.tmp.name), quotes)
        info = pet_ai.load_cache_info(self.meta, root=self.tmp.name)
        self.assertEqual(info["model"], "m1")
        self.assertTrue(info["generated_at"])
        path = os.path.join(self.tmp.name, "boba", "quotes.json")
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        self.assertEqual(raw["schema"], pet_ai.AI_CACHE_SCHEMA)
        self.assertEqual(raw["version"], pet_ai.AI_CACHE_VERSION)

    def test_per_character_quotes_isolated(self):
        self.assertTrue(pet_ai.save_cached_quotes(
            self.meta, {"waving": ("嗨～",)}, root=self.tmp.name))
        self.assertEqual(
            pet_ai.load_cached_quotes({"slug": "other"},
                                      root=self.tmp.name), {})
        self.assertFalse(os.path.isdir(
            os.path.join(self.tmp.name, "other")))

    def test_bad_cache_returns_empty(self):
        self.assertEqual(
            pet_ai.load_cached_quotes(self.meta, root=self.tmp.name), {})
        directory = os.path.join(self.tmp.name, "boba")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "quotes.json")
        for body in ("{oops", '{"schema": 99}'):
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)
            self.assertEqual(
                pet_ai.load_cached_quotes(self.meta, root=self.tmp.name),
                {})

    def test_traversal_key_stays_inside(self):
        meta = {"slug": "../../evil"}
        self.assertTrue(pet_ai.save_cached_quotes(
            meta, {"waving": ("嗨～",)}, root=self.tmp.name))
        key = pet_ai.character_key(meta)
        self.assertNotIn(os.sep, key)
        path = os.path.join(self.tmp.name, key, "quotes.json")
        self.assertTrue(os.path.isfile(path))
        root = os.path.abspath(self.tmp.name)
        self.assertEqual(
            os.path.commonpath((root, os.path.abspath(path))), root)

    def test_empty_quotes_not_saved(self):
        self.assertFalse(pet_ai.save_cached_quotes(
            self.meta, {"waving": ()}, root=self.tmp.name))


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(
            os.environ, {"WORKTIMER_AI_API_KEY": ""})
        self.env.start()
        self.addCleanup(self.env.stop)

    def _run(self, opener, cfg_obj=None, payload=None):
        with mock.patch.object(pet_ai.urllib.request, "build_opener",
                               return_value=opener):
            return pet_ai._post_json(
                cfg_obj or cfg(), payload or {"model": "m", "messages": []})

    def test_success_request_shape(self):
        opener = FakeOpener(FakeResponse(reply_payload("嗨")))
        data = self._run(opener)
        self.assertEqual(data["choices"][0]["message"]["content"], "嗨")
        req, timeout = opener.requests[0]
        self.assertEqual(req.full_url,
                         "https://api.example.com/v1/chat/completions")
        self.assertEqual(req.get_header("Authorization"), "Bearer sk-test")
        self.assertEqual(timeout, 10)
        body = json.loads(req.data.decode("utf-8"))
        self.assertEqual(body["model"], "m")

    def test_no_auth_header_for_local_without_key(self):
        opener = FakeOpener(FakeResponse(reply_payload("嗨")))
        local = cfg(base_url="http://localhost:11434/v1", api_key="")
        self._run(opener, local)
        req, _ = opener.requests[0]
        self.assertIsNone(req.get_header("Authorization"))

    def test_http_error_mapping(self):
        cases = {
            401: "API Key 无效",
            403: "API Key 无效",
            404: "接口地址或模型不存在",
            429: "请求太频繁",
            500: "暂时不可用",
        }
        for code, expected in cases.items():
            err = urllib.error.HTTPError(
                "https://api.example.com/v1/chat/completions", code, "x",
                {}, io.BytesIO(b'{"error":{"message":"bad"}}'))
            with self.assertRaises(pet_ai.AIError) as ctx:
                self._run(FakeOpener(error=err))
            self.assertIn(expected, str(ctx.exception))
            self.assertEqual(ctx.exception.status, code)

    def test_http_400_includes_provider_message(self):
        err = urllib.error.HTTPError(
            "https://api.example.com/v1/chat/completions", 400, "x", {},
            io.BytesIO('{"error":{"message":"模型不存在"}}'.encode()))
        with self.assertRaises(pet_ai.AIError) as ctx:
            self._run(FakeOpener(error=err))
        self.assertIn("模型不存在", str(ctx.exception))

    def test_network_and_timeout_errors(self):
        with self.assertRaises(pet_ai.AIError) as ctx:
            self._run(FakeOpener(error=urllib.error.URLError(
                TimeoutError("timed out"))))
        self.assertIn("超时", str(ctx.exception))
        with self.assertRaises(pet_ai.AIError) as ctx:
            self._run(FakeOpener(error=urllib.error.URLError("dns")))
        self.assertIn("网络连接失败", str(ctx.exception))

    def test_invalid_json_and_empty_choices(self):
        with self.assertRaises(pet_ai.AIError) as ctx:
            self._run(FakeOpener(FakeResponse(b"not json")))
        self.assertIn("不是有效 JSON", str(ctx.exception))
        for body in ({}, {"choices": []}, {"choices": [{"message": {}}]}):
            with self.assertRaises(pet_ai.AIError) as ctx:
                pet_ai._extract_reply(body)
            self.assertIn("没有返回内容", str(ctx.exception))

    def test_chat_and_quote_helpers(self):
        opener = FakeOpener(FakeResponse(reply_payload("嗨")))
        with mock.patch.object(pet_ai.urllib.request, "build_opener",
                               return_value=opener):
            self.assertEqual(pet_ai.chat_completion(
                cfg(), [{"role": "user", "content": "hi"}]), "嗨")

        quotes = json.dumps({"waving": ["嗨～"]}, ensure_ascii=False)
        with mock.patch.object(pet_ai, "_complete", return_value=quotes):
            self.assertEqual(pet_ai.generate_action_quotes(
                cfg(), pet_ai.DEFAULT_META), {"waving": ("嗨～",)})
        with mock.patch.object(pet_ai, "_complete", return_value="nope"):
            with self.assertRaises(pet_ai.AIError):
                pet_ai.generate_action_quotes(cfg(), pet_ai.DEFAULT_META)


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(
            os.environ, {"WORKTIMER_AI_API_KEY": ""})
        self.env.start()
        self.addCleanup(self.env.stop)

    def _run(self, response, **kwargs):
        opener = FakeOpener(response)
        with mock.patch.object(pet_ai.urllib.request, "build_opener",
                               return_value=opener):
            result = pet_ai.stream_chat_completion(
                cfg(), [{"role": "user", "content": "hi"}], **kwargs)
        return result, opener

    def test_collects_deltas_and_done(self):
        chunks = []
        response = FakeStreamResponse([
            sse_line("你"), sse_line("好"), sse_line(done=True)])
        result, opener = self._run(response, on_delta=chunks.append)
        self.assertEqual(result, "你好")
        self.assertEqual(chunks, ["你", "好"])
        self.assertTrue(response.closed)
        req, timeout = opener.requests[0]
        body = json.loads(req.data.decode("utf-8"))
        self.assertTrue(body["stream"])
        self.assertEqual(body["max_tokens"], 768)
        self.assertIn("event-stream", req.get_header("Accept"))
        self.assertEqual(timeout, 10)

    def test_crlf_comments_and_blank_lines(self):
        response = FakeStreamResponse([
            b": ping\r\n",
            b"\r\n",
            sse_line("嗨").replace(b"\n", b"\r\n"),
            sse_line(done=True),
        ])
        result, _ = self._run(response)
        self.assertEqual(result, "嗨")

    def test_malformed_chunk_skipped(self):
        response = FakeStreamResponse([
            sse_line(raw=b"data: {not json\n"),
            sse_line("好"),
            sse_line(done=True),
        ])
        result, _ = self._run(response)
        self.assertEqual(result, "好")

    def test_provider_error_chunk(self):
        error = json.dumps(
            {"error": {"message": "额度不足"}}, ensure_ascii=False)
        response = FakeStreamResponse([
            ("data: " + error + "\n").encode("utf-8"),
            sse_line(done=True),
        ])
        with self.assertRaises(pet_ai.AIError) as ctx:
            self._run(response)
        self.assertIn("额度不足", str(ctx.exception))
        self.assertTrue(response.closed)

    def test_json_fallback_by_content_type(self):
        chunks = []
        response = FakeStreamResponse(
            [reply_payload("完整回复")], content_type="application/json")
        result, _ = self._run(response, on_delta=chunks.append)
        self.assertEqual(result, "完整回复")
        self.assertEqual(chunks, ["完整回复"])

    def test_json_fallback_by_first_line(self):
        response = FakeStreamResponse(
            [reply_payload("兜底")], content_type="text/plain")
        result, _ = self._run(response)
        self.assertEqual(result, "兜底")

    def test_empty_reply_errors(self):
        response = FakeStreamResponse([sse_line(done=True)])
        with self.assertRaises(pet_ai.AIError) as ctx:
            self._run(response)
        self.assertIn("没有返回内容", str(ctx.exception))

    def test_size_cap(self):
        response = FakeStreamResponse([
            sse_line("很长" * 40),
            sse_line(done=True),
        ])
        with mock.patch.object(pet_ai, "MAX_RESPONSE_BYTES", 120):
            with self.assertRaises(pet_ai.AIError) as ctx:
                self._run(response)
        self.assertIn("过大", str(ctx.exception))

    def test_truncates_to_max_reply_chars(self):
        chunks = []
        response = FakeStreamResponse([
            sse_line("123"), sse_line("456"), sse_line(done=True)])
        with mock.patch.object(pet_ai, "MAX_REPLY_CHARS", 5):
            result, _ = self._run(response, on_delta=chunks.append)
        self.assertEqual(result, "12345")
        self.assertEqual("".join(chunks), "12345")

    def test_cancel_from_on_delta(self):
        cancel = threading.Event()
        response = FakeStreamResponse([
            sse_line("一"), sse_line("二"), sse_line(done=True)])

        def on_delta(_chunk):
            cancel.set()

        with self.assertRaises(pet_ai.AICancelled):
            self._run(response, on_delta=on_delta, cancel=cancel)
        self.assertTrue(response.closed)

    def test_http_error_mapping(self):
        err = urllib.error.HTTPError(
            "https://api.example.com/v1/chat/completions", 429, "x", {},
            io.BytesIO(b'{"error":{"message":"bad"}}'))
        opener = FakeOpener(error=err)
        with mock.patch.object(pet_ai.urllib.request, "build_opener",
                               return_value=opener):
            with self.assertRaises(pet_ai.AIError) as ctx:
                pet_ai.stream_chat_completion(
                    cfg(), [{"role": "user", "content": "hi"}])
        self.assertIn("请求太频繁", str(ctx.exception))
        self.assertEqual(ctx.exception.status, 429)

    def test_timeout_mid_read(self):
        response = FakeStreamResponse(
            [sse_line("一")], error_after=0)
        with mock.patch.object(
                response, "readline", side_effect=TimeoutError("timed out")):
            with self.assertRaises(pet_ai.AIError) as ctx:
                self._run(response)
        self.assertIn("超时", str(ctx.exception))

    def test_delta_text_and_message_fallbacks(self):
        legacy = {"choices": [{"text": "旧格式"}]}
        message = {"choices": [{"message": {"content": "消息格式"}}]}
        response = FakeStreamResponse([
            ("data: " + json.dumps(legacy, ensure_ascii=False) + "\n")
            .encode("utf-8"),
            ("data: " + json.dumps(message, ensure_ascii=False) + "\n")
            .encode("utf-8"),
            sse_line(done=True),
        ])
        result, _ = self._run(response)
        self.assertEqual(result, "旧格式消息格式")

    def test_reasoning_only_chunk_ignored(self):
        reasoning = {"choices": [{"delta": {
            "role": "assistant", "reasoning_content": "想"}}]}
        response = FakeStreamResponse([
            ("data: " + json.dumps(reasoning, ensure_ascii=False) + "\n")
            .encode("utf-8"),
            sse_line("答"),
            sse_line(done=True),
        ])
        result, _ = self._run(response)
        self.assertEqual(result, "答")


class MindPromptTests(unittest.TestCase):
    def test_pool_prompt_contains_thoughts_only_and_safety(self):
        prompt = pet_ai.build_mind_pool_prompt(pet_ai.DEFAULT_META)
        for key in ("thoughts", "before", "working",
                    "lunch", "after", "rest", "common"):
            self.assertIn(key, prompt)
        self.assertNotIn("questions", prompt)
        self.assertIn("不要生成问题", prompt)
        self.assertIn("不问真实姓名", prompt)
        self.assertIn("不提 AI", prompt)

    def test_pool_prompt_supports_avoid_list(self):
        prompt = pet_ai.build_mind_pool_prompt(
            pet_ai.DEFAULT_META, avoid=["重复一", "重复二"])
        self.assertIn("避免", prompt)
        self.assertIn("重复一", prompt)
        self.assertIn("重复二", prompt)

    def test_pool_prompt_caps_avoid_list(self):
        base = pet_ai.build_mind_pool_prompt(pet_ai.DEFAULT_META)
        prompt = pet_ai.build_mind_pool_prompt(
            pet_ai.DEFAULT_META, avoid=["很" * 200] * 30)
        self.assertLess(len(prompt) - len(base), 500)

    def test_pool_prompt_state_mode_only_state_and_common(self):
        prompt = pet_ai.build_mind_pool_prompt(
            pet_ai.DEFAULT_META, state="working")
        self.assertIn('"working"', prompt)
        self.assertIn('"common"', prompt)
        for other in ("before", "lunch", "after", "rest"):
            self.assertNotIn(f'"{other}"', prompt)
        self.assertIn(str(pet_ai.MIND_POOL_STATE_LINES), prompt)
        self.assertIn(str(pet_ai.MIND_POOL_COMMON_LINES), prompt)
        self.assertIn("上班摸鱼时段", prompt)

    def test_pool_prompt_requests_ten_lines_for_every_state(self):
        self.assertEqual(pet_ai.MIND_POOL_STATE_LINES, 10)
        for state in pet_mind.STATES:
            prompt = pet_ai.build_mind_pool_prompt(
                pet_ai.DEFAULT_META, state=state)
            self.assertIn(
                f"（{pet_ai.STATE_CN[state]}）"
                f"{pet_ai.MIND_POOL_STATE_LINES} 条和 common "
                f"{pet_ai.MIND_POOL_COMMON_LINES} 条",
                prompt)

    def test_heartbeat_prompt_is_compact_without_history(self):
        messages = pet_ai.build_heartbeat_messages(
            pet_ai.DEFAULT_META,
            {"state": "working", "mood": "curious",
             "recent": ["第一句", "第二句"]})
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]["role"], "system")
        self.assertNotIn("长期记忆", messages[0]["content"])
        self.assertNotIn("摘要", messages[0]["content"])
        self.assertIn("第一句", messages[1]["content"])
        self.assertIn("curious", messages[1]["content"])

    def test_heartbeat_prompt_handles_empty_recent(self):
        messages = pet_ai.build_heartbeat_messages(
            pet_ai.DEFAULT_META, {"state": "rest", "mood": "neutral"})
        self.assertIn("（无）", messages[1]["content"])


class MindParseTests(unittest.TestCase):
    POOL = {
        "thoughts": {"working": ["认真干活中"], "common": ["慢慢来"]},
    }

    def test_pool_plain_json(self):
        pool = pet_ai.parse_mind_pool_response(
            json.dumps(self.POOL, ensure_ascii=False))
        self.assertEqual(pool["thoughts"]["working"], ["认真干活中"])
        self.assertNotIn("questions", pool)

    def test_questions_only_response_returns_empty(self):
        raw = json.dumps(
            {"questions": [{"text": "今天累不累？"}]}, ensure_ascii=False)
        self.assertEqual(pet_ai.parse_mind_pool_response(raw), {})

    def test_pool_code_fence(self):
        body = "```json\n" + json.dumps(self.POOL, ensure_ascii=False) + "\n```"
        self.assertEqual(pet_ai.parse_mind_pool_response(
            body)["thoughts"]["common"], ["慢慢来"])

    def test_pool_invalid_returns_empty(self):
        for raw in (None, "不是 JSON", "{坏掉", 42):
            self.assertEqual(pet_ai.parse_mind_pool_response(raw), {})

    def test_quotes_parser_prefers_object_after_bracket_preamble(self):
        body = '[说明] {"waving": ["嗨"]}'
        self.assertEqual(pet_ai.parse_quotes_response(body)["waving"], ("嗨",))

    def test_heartbeat_accepts_json(self):
        result = pet_ai.parse_heartbeat_response(
            '{"text":"该歇一会儿啦","mood":"curious"}')
        self.assertEqual(result["text"], "该歇一会儿啦")
        self.assertEqual(result["mood"], "curious")

    def test_heartbeat_rejects_bad_text(self):
        for raw in (None, "不是 JSON", '{"mood":"happy"}',
                    '{"text":""}', '{"text":"a\\nb"}'):
            self.assertIsNone(pet_ai.parse_heartbeat_response(raw))

    def test_heartbeat_mood_whitelist(self):
        result = pet_ai.parse_heartbeat_response(
            '{"text":"嗯嗯","mood":"angry"}')
        self.assertEqual(result["mood"], "neutral")

    def test_heartbeat_caps_text(self):
        result = pet_ai.parse_heartbeat_response(
            '{"text":"' + "很" * 100 + '"}')
        self.assertLessEqual(len(result["text"]),
                             pet_ai.HEARTBEAT_MAX_TEXT_CHARS)


class MindGenerateTests(unittest.TestCase):
    POOL_JSON = json.dumps(MindParseTests.POOL, ensure_ascii=False)

    def test_pool_generation_uses_1200_max_tokens(self):
        with mock.patch.object(
                pet_ai, "_complete", return_value=self.POOL_JSON) as complete:
            pool = pet_ai.generate_mind_pool(cfg(), pet_ai.DEFAULT_META)
        self.assertTrue(pool["thoughts"]["working"])
        self.assertEqual(complete.call_args.kwargs["max_tokens"], 1200)
        messages = complete.call_args.args[1]
        self.assertEqual(len(messages), 2)

    def test_pool_generation_passes_avoid_list(self):
        with mock.patch.object(
                pet_ai, "_complete", return_value=self.POOL_JSON) as complete:
            pet_ai.generate_mind_pool(
                cfg(), pet_ai.DEFAULT_META, avoid=["别再说这句"])
        messages = complete.call_args.args[1]
        self.assertIn("别再说这句", messages[1]["content"])

    def test_pool_generation_passes_state(self):
        with mock.patch.object(
                pet_ai, "_complete", return_value=self.POOL_JSON) as complete:
            pet_ai.generate_mind_pool(
                cfg(), pet_ai.DEFAULT_META, state="working")
        prompt = complete.call_args.args[1][1]["content"]
        self.assertIn('"working"', prompt)
        self.assertNotIn('"lunch"', prompt)

    def test_pool_generation_requires_ready_ai(self):
        with self.assertRaises(pet_ai.AIError):
            pet_ai.generate_mind_pool(cfg(enabled=False), pet_ai.DEFAULT_META)

    def test_heartbeat_uses_120_tokens_and_8s_timeout(self):
        with mock.patch.object(
                pet_ai, "_complete",
                return_value='{"text":"喝口水吧","mood":"curious"}') as complete:
            result = pet_ai.generate_heartbeat(
                cfg(timeout_s=30), pet_ai.DEFAULT_META,
                {"state": "working", "mood": "neutral"})
        self.assertEqual(result["text"], "喝口水吧")
        self.assertEqual(complete.call_args.kwargs["max_tokens"], 120)
        self.assertEqual(complete.call_args.args[0]["timeout_s"], 8)
        self.assertEqual(len(complete.call_args.args[1]), 2)

    def test_heartbeat_invalid_output_raises(self):
        with mock.patch.object(pet_ai, "_complete", return_value="不是 JSON"):
            with self.assertRaises(pet_ai.AIError):
                pet_ai.generate_heartbeat(
                    cfg(), pet_ai.DEFAULT_META, {"state": "working"})


class MindCacheTests(unittest.TestCase):
    NOW = datetime(2026, 11, 13, 12, 0)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.meta = {"display_name": "测试角色", "slug": "test-char"}

    def tearDown(self):
        self.tmp.cleanup()

    def _pool_path(self):
        return pet_ai.character_mind_pool_path(self.meta, root=self.root)

    def _used_path(self):
        return pet_ai.character_mind_used_path(self.meta, root=self.root)

    def _state_path(self):
        return pet_ai.character_mind_state_path(self.meta, root=self.root)

    def _write(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            if isinstance(data, str):
                f.write(data)
            else:
                json.dump(data, f, ensure_ascii=False)

    def _read(self, path=None):
        try:
            with open(path or self._pool_path(), "r",
                      encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    def _read_used(self):
        return self._read(self._used_path())

    def _mind(self, **overrides):
        state = pet_ai.pet_mind.empty_mind_state(self.NOW)
        state.update(overrides)
        return state

    def _fail_write_to(self, target):
        real = pet_ai._atomic_write_json
        target = os.path.normcase(os.path.abspath(target))

        def fake(path, payload):
            if os.path.normcase(os.path.abspath(path)) == target:
                return False
            return real(path, payload)

        return mock.patch.object(
            pet_ai, "_atomic_write_json", side_effect=fake)

    def test_pool_roundtrip_schema3_without_used(self):
        pool = {"thoughts": {"working": ["一句", "两句"]}}
        self.assertTrue(pet_ai.save_cached_mind_pool(
            self.meta, pool, model="test-model", root=self.root,
            now=self.NOW))
        saved = self._read()
        self.assertEqual(saved["schema"], pet_ai.MIND_POOL_SCHEMA)
        self.assertNotIn("used", saved)
        loaded = pet_ai.load_cached_mind_pool(
            self.meta, root=self.root, now=self.NOW)
        self.assertEqual(loaded["thoughts"]["working"], ["一句", "两句"])
        self.assertTrue(loaded["added"])
        self.assertEqual(loaded.get("used") or {}, {})
        info = pet_ai.load_mind_pool_info(self.meta, root=self.root,
                                          now=self.NOW)
        self.assertEqual(info["model"], "test-model")
        self.assertEqual(info["total"], 2)
        self.assertEqual(info["used"], 0)
        self.assertEqual(info["unused"], 2)

        updated_pool, used, ok = pet_ai.mark_thought_used_in_cache(
            self.meta, "一句", root=self.root,
            now=self.NOW + timedelta(hours=1))
        self.assertTrue(ok)
        tid = pet_ai.pet_mind.thought_id("一句")
        self.assertEqual(updated_pool["thoughts"]["working"], ["两句"])
        self.assertEqual(used["used"][tid]["count"], 1)
        self.assertEqual(used["used"][tid]["text"], "一句")
        reloaded = pet_ai.load_cached_mind_pool(
            self.meta, root=self.root, now=self.NOW)
        self.assertEqual(reloaded["thoughts"]["working"], ["两句"])
        info = pet_ai.load_mind_pool_info(self.meta, root=self.root,
                                          now=self.NOW)
        self.assertEqual((info["total"], info["used"], info["unused"]),
                         (1, 1, 1))

    def test_mark_used_moves_last_line_and_persists_empty_pool(self):
        pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {"working": ["一句"]}},
            root=self.root, now=self.NOW)
        pool, used, ok = pet_ai.mark_thought_used_in_cache(
            self.meta, "一句", root=self.root,
            now=self.NOW + timedelta(hours=1))
        self.assertTrue(ok)
        self.assertEqual(pool["thoughts"]["working"], [])
        tid = pet_ai.pet_mind.thought_id("一句")
        self.assertIn(tid, used["used"])
        saved_pool = self._read()
        self.assertEqual(saved_pool["schema"], 3)
        self.assertNotIn("used", saved_pool)
        self.assertEqual(saved_pool["thoughts"]["working"], [])
        saved_used = self._read_used()
        self.assertEqual(saved_used["schema"], pet_ai.MIND_USED_SCHEMA)
        self.assertEqual(saved_used["used"][tid]["group"], "working")
        self.assertEqual(pet_ai.load_cached_mind_pool(
            self.meta, root=self.root, now=self.NOW), {})

    def test_schema2_used_migrates_and_persists(self):
        tid = pet_ai.pet_mind.thought_id("甲")
        self._write(self._pool_path(), {
            "schema": 2,
            "version": 2,
            "model": "old-model",
            "generated_at": (self.NOW - timedelta(days=1)).isoformat(),
            "thoughts": {"working": ["甲", "乙"]},
            "added": {
                tid: (self.NOW - timedelta(days=1)).isoformat(),
                pet_ai.pet_mind.thought_id("乙"):
                    (self.NOW - timedelta(days=1)).isoformat(),
            },
            "used": {tid: {"at": self.NOW.isoformat(), "count": 3}},
            "legacy_consumed_migrated": True,
        })
        pool, used = pet_ai.load_mind_pool_pair(
            self.meta, root=self.root, now=self.NOW)
        self.assertEqual(pool["thoughts"]["working"], ["乙"])
        self.assertEqual(pool.get("used") or {}, {})
        self.assertEqual(used["used"][tid]["text"], "甲")
        self.assertEqual(used["used"][tid]["group"], "working")
        self.assertEqual(used["used"][tid]["count"], 3)
        saved_pool = self._read()
        self.assertEqual(saved_pool["schema"], 3)
        self.assertNotIn("used", saved_pool)
        self.assertEqual(saved_pool["thoughts"]["working"], ["乙"])
        saved_used = self._read_used()
        self.assertIn(tid, saved_used["used"])

    def test_migration_used_write_failure_keeps_pool_sentence(self):
        tid = pet_ai.pet_mind.thought_id("甲")
        self._write(self._pool_path(), {
            "schema": 2,
            "version": 2,
            "thoughts": {"working": ["甲", "乙"]},
            "added": {},
            "used": {tid: {"at": self.NOW.isoformat(), "count": 1}},
            "legacy_consumed_migrated": True,
        })
        with self._fail_write_to(self._used_path()):
            pool, used = pet_ai.load_mind_pool_pair(
                self.meta, root=self.root, now=self.NOW)
        self.assertEqual(pool["thoughts"]["working"], ["甲", "乙"])
        self.assertEqual(used["used"], {})
        self.assertFalse(os.path.exists(self._used_path()))
        disk = self._read()
        self.assertEqual(disk["thoughts"]["working"], ["甲", "乙"])

    def test_reset_pool_write_failure_keeps_used_file(self):
        pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {"working": ["一句"]}},
            root=self.root, now=self.NOW)
        pet_ai.mark_thought_used_in_cache(
            self.meta, "一句", root=self.root, now=self.NOW)
        with self._fail_write_to(self._pool_path()):
            pool, used, ok = pet_ai.reset_cached_mind_pool_usage(
                self.meta, root=self.root, now=self.NOW)
        self.assertFalse(ok)
        self.assertEqual(pool["thoughts"]["working"], [])
        self.assertEqual(len(used["used"]), 1)
        self.assertEqual(len(self._read_used()["used"]), 1)
        self.assertEqual(self._read()["thoughts"]["working"], [])

    def test_mark_used_write_failure_leaves_both_files_unchanged(self):
        pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {"working": ["一句"]}},
            root=self.root, now=self.NOW)
        with self._fail_write_to(self._used_path()):
            pool, used, ok = pet_ai.mark_thought_used_in_cache(
                self.meta, "一句", root=self.root, now=self.NOW)
        self.assertFalse(ok)
        self.assertEqual(pool["thoughts"]["working"], ["一句"])
        self.assertEqual(used["used"], {})
        self.assertEqual(self._read()["thoughts"]["working"], ["一句"])
        self.assertEqual(self._read_used().get("used", {}), {})

    def test_schema1_pool_load_migrates(self):
        generated = (self.NOW - timedelta(days=1)).isoformat()
        self._write(self._pool_path(), {
            "schema": 1,
            "version": 1,
            "model": "old-model",
            "generated_at": generated,
            "thoughts": {"working": ["旧一句"]},
            "questions": [{"text": "旧问题"}],
        })
        loaded = pet_ai.load_cached_mind_pool(
            self.meta, root=self.root, now=self.NOW)
        self.assertEqual(loaded["schema"], pet_ai.MIND_POOL_SCHEMA)
        self.assertEqual(loaded["thoughts"]["working"], ["旧一句"])
        self.assertNotIn("questions", loaded)
        tid = pet_ai.pet_mind.thought_id("旧一句")
        self.assertEqual(loaded["added"][tid], generated)
        self.assertEqual(loaded.get("used") or {}, {})

    def test_questions_only_schema1_returns_empty(self):
        self._write(self._pool_path(), {
            "schema": 1,
            "thoughts": {},
            "questions": [{"text": "只有问题"}],
        })
        self.assertEqual(pet_ai.load_cached_mind_pool(
            self.meta, root=self.root), {})

    def test_pool_wrong_schema_returns_empty(self):
        self._write(self._pool_path(), {
            "schema": 999, "thoughts": {"working": ["x"]}})
        self.assertEqual(pet_ai.load_cached_mind_pool(
            self.meta, root=self.root), {})

    def test_pool_corrupt_returns_empty(self):
        self._write(self._pool_path(), "{not json")
        self.assertEqual(pet_ai.load_cached_mind_pool(
            self.meta, root=self.root), {})

    def test_empty_pool_save_returns_false(self):
        self.assertFalse(pet_ai.save_cached_mind_pool(
            self.meta, {}, root=self.root))
        self.assertFalse(pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {}}, root=self.root))

    def test_allow_empty_pool_save_writes(self):
        self.assertTrue(pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {}}, root=self.root,
            now=self.NOW, allow_empty=True))
        self.assertEqual(
            self._read()["thoughts"]["working"], [])

    def test_merge_and_save_skips_used_and_recent(self):
        self.assertTrue(pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {"working": ["旧一"]}},
            model="old", root=self.root, now=self.NOW))
        pet_ai.mark_thought_used_in_cache(
            self.meta, "旧一", root=self.root,
            now=self.NOW - timedelta(hours=1))
        addition = {
            "thoughts": {"working": ["旧一", "新一", "刚说过"]},
            "generated_at": (self.NOW + timedelta(hours=1)).isoformat(),
            "model": "new",
        }
        state = self._mind(recent_says=[
            {"text": "刚说过", "kind": "thought", "at": ""}])
        merged, ok = pet_ai.merge_and_save_cached_mind_pool(
            self.meta, addition, state, model="new", root=self.root,
            now=self.NOW + timedelta(hours=1))
        self.assertTrue(ok)
        self.assertEqual(merged["thoughts"]["working"], ["新一"])
        old_tid = pet_ai.pet_mind.thought_id("旧一")
        self.assertNotIn(
            old_tid,
            pet_ai.pet_mind._all_thought_ids(merged))
        used = pet_ai.load_cached_mind_used(
            self.meta, root=self.root, now=self.NOW)
        self.assertIn(old_tid, used["used"])
        self.assertEqual(merged["generated_at"],
                         (self.NOW + timedelta(hours=1)).isoformat())
        loaded = pet_ai.load_cached_mind_pool(
            self.meta, root=self.root, now=self.NOW + timedelta(hours=1))
        self.assertEqual(loaded["thoughts"]["working"], ["新一"])

    def test_mark_used_preserves_generated_at(self):
        pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {"working": ["甲", "乙"]}},
            root=self.root, now=self.NOW)
        first = pet_ai.load_cached_mind_pool(
            self.meta, root=self.root, now=self.NOW)
        generated = first["generated_at"]
        pet_ai.mark_thought_used_in_cache(
            self.meta, "甲", root=self.root,
            now=self.NOW + timedelta(hours=1))
        second = pet_ai.load_cached_mind_pool(
            self.meta, root=self.root, now=self.NOW + timedelta(hours=2))
        self.assertEqual(second["generated_at"], generated)

    def test_mark_used_on_static_does_not_write(self):
        pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {"working": ["甲"]}},
            root=self.root, now=self.NOW)
        before_pool = self._read()
        before_used = self._read_used()
        pool, used, ok = pet_ai.mark_thought_used_in_cache(
            self.meta, "静态台词", root=self.root,
            now=self.NOW + timedelta(hours=1))
        self.assertFalse(ok)
        self.assertEqual(used["used"], {})
        self.assertEqual(self._read(), before_pool)
        self.assertEqual(self._read_used(), before_used)

    def test_reset_moves_used_back_to_pool(self):
        pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {"working": ["甲"]}},
            root=self.root, now=self.NOW)
        pet_ai.mark_thought_used_in_cache(
            self.meta, "甲", root=self.root, now=self.NOW)
        pool, used, ok = pet_ai.reset_cached_mind_pool_usage(
            self.meta, root=self.root, now=self.NOW)
        self.assertTrue(ok)
        self.assertEqual(pool["thoughts"]["working"], ["甲"])
        self.assertEqual(used["used"], {})
        loaded = pet_ai.load_cached_mind_pool(
            self.meta, root=self.root, now=self.NOW)
        self.assertEqual(loaded["thoughts"]["working"], ["甲"])
        self.assertEqual(self._read_used()["used"], {})

    def test_pool_400_entries_roundtrip(self):
        thoughts = [f"话{i}" for i in range(400)]
        self.assertTrue(pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {"working": thoughts}},
            root=self.root, now=self.NOW))
        loaded = pet_ai.load_cached_mind_pool(
            self.meta, root=self.root, now=self.NOW)
        self.assertEqual(len(loaded["thoughts"]["working"]), 400)

    def test_pool_file_over_limit_returns_empty(self):
        self._write(self._pool_path(),
                    "x" * (pet_ai.MIND_POOL_MAX_BYTES + 1))
        self.assertEqual(pet_ai.load_cached_mind_pool(
            self.meta, root=self.root), {})

    def test_used_file_corrupt_returns_empty_used(self):
        pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {"working": ["甲"]}},
            root=self.root, now=self.NOW)
        self._write(self._used_path(), "{not json")
        pool, used = pet_ai.load_mind_pool_pair(
            self.meta, root=self.root, now=self.NOW)
        self.assertEqual(pool["thoughts"]["working"], ["甲"])
        self.assertEqual(used["used"], {})

    def test_used_file_wrong_schema_returns_empty_used(self):
        pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {"working": ["甲"]}},
            root=self.root, now=self.NOW)
        self._write(self._used_path(), {
            "schema": 999,
            "used": {pet_ai.pet_mind.thought_id("甲"): {
                "text": "甲", "group": "working",
                "at": self.NOW.isoformat(), "count": 1}},
        })
        _, used = pet_ai.load_mind_pool_pair(
            self.meta, root=self.root, now=self.NOW)
        self.assertEqual(used["used"], {})

    def test_used_file_over_limit_returns_empty(self):
        pet_ai.save_cached_mind_pool(
            self.meta, {"thoughts": {"working": ["甲"]}},
            root=self.root, now=self.NOW)
        self._write(
            self._used_path(), "x" * (pet_ai.MIND_USED_MAX_BYTES + 1))
        _, used = pet_ai.load_mind_pool_pair(
            self.meta, root=self.root, now=self.NOW)
        self.assertEqual(used["used"], {})

    def test_legacy_consumed_thoughts_migrate(self):
        tid = pet_ai.pet_mind.thought_id("甲")
        self._write(self._pool_path(), {
            "schema": 2,
            "version": 2,
            "thoughts": {"working": ["甲", "乙"]},
            "added": {
                tid: (self.NOW - timedelta(hours=2)).isoformat(),
                pet_ai.pet_mind.thought_id("乙"):
                    (self.NOW - timedelta(hours=2)).isoformat(),
            },
            "used": {},
            "legacy_consumed_migrated": False,
        })
        self._write(self._state_path(), {
            "consumed_thoughts": {
                tid: (self.NOW - timedelta(hours=1)).isoformat()},
        })
        pool, used = pet_ai.load_mind_pool_pair(
            self.meta, root=self.root, now=self.NOW)
        self.assertIn(tid, used["used"])
        self.assertEqual(used["used"][tid]["text"], "甲")
        self.assertEqual(pool["thoughts"]["working"], ["乙"])
        self.assertTrue(pool["legacy_consumed_migrated"])
        self.assertIn(tid, self._read_used()["used"])

    def test_state_roundtrip(self):
        self.assertTrue(pet_ai.save_mind_state(
            self.meta, {
                "mood": 0.42, "affinity": 7,
                "pool_last_at": {
                    "working": self.NOW.isoformat()},
            }, root=self.root))
        loaded = pet_ai.load_mind_state(self.meta, root=self.root)
        self.assertAlmostEqual(loaded["mood"], 0.42)
        self.assertEqual(loaded["affinity"], 7)
        self.assertEqual(
            loaded["pool_last_at"]["working"], self.NOW.isoformat())
        self.assertEqual(loaded["pool_last_at"]["lunch"], "")

    def test_state_corrupt_returns_defaults(self):
        self._write(self._state_path(), "[]")
        loaded = pet_ai.load_mind_state(self.meta, root=self.root)
        self.assertEqual(loaded["schema"], pet_ai.pet_mind.MIND_SCHEMA)

    def test_paths_are_under_character_dir(self):
        base = pet_ai.character_dir(self.meta, root=self.root)
        self.assertTrue(pet_ai.character_mind_pool_path(
            self.meta, root=self.root).startswith(base))
        self.assertTrue(pet_ai.character_mind_used_path(
            self.meta, root=self.root).startswith(base))
        self.assertTrue(pet_ai.character_mind_state_path(
            self.meta, root=self.root).startswith(base))


class CharacterCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_delete_character_cache_removes_all_files(self):
        meta = {"display_name": "甲", "slug": "pet-a"}
        pet_ai.save_cached_mind_pool(
            meta, {"thoughts": {"working": ["一句"]}}, root=self.root)
        pet_ai.save_cached_mind_used(meta, {}, root=self.root)
        directory = pet_ai.character_dir(meta, root=self.root)
        self.assertTrue(os.path.isdir(directory))
        self.assertTrue(pet_ai.delete_character_cache(
            meta, root=self.root))
        self.assertFalse(os.path.exists(directory))

    def test_delete_character_cache_missing_returns_false(self):
        self.assertFalse(pet_ai.delete_character_cache(
            {"slug": "nope"}, root=self.root))

    def test_delete_character_cache_keeps_other_characters(self):
        keep = {"slug": "keep"}
        drop = {"slug": "drop"}
        pet_ai.save_cached_mind_pool(
            keep, {"thoughts": {"working": ["留着"]}}, root=self.root)
        pet_ai.save_cached_mind_pool(
            drop, {"thoughts": {"working": ["删掉"]}}, root=self.root)
        self.assertTrue(pet_ai.delete_character_cache(
            drop, root=self.root))
        self.assertTrue(os.path.isdir(
            pet_ai.character_dir(keep, root=self.root)))
        self.assertFalse(os.path.exists(
            pet_ai.character_dir(drop, root=self.root)))

    def test_delete_character_cache_never_leaves_characters_root(self):
        self.assertFalse(pet_ai.delete_character_cache(
            {"slug": "..\\..\\evil"}, root=self.root))
        self.assertTrue(os.path.isdir(self.root))


if __name__ == "__main__":
    unittest.main()
