"""不依赖 AstrBot 运行时的冒烟测试。

用 unittest，零第三方依赖；在导入插件前伪造最小的 astrbot 模块，
覆盖配置读取、事件条数上限、prompt 注入兜底、面板运维接口和面板静态结构。
"""

import asyncio
import json
import os
import re
import sys
import tempfile
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG_PARENT = os.path.dirname(ROOT)
if PKG_PARENT not in sys.path:
    sys.path.insert(0, PKG_PARENT)


def _install_fake_astrbot():
    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")

    class _Logger:
        def info(self, *a, **k): pass
        def warning(self, *a, **k): pass
        def error(self, *a, **k): pass
        def debug(self, *a, **k): pass

    api.logger = _Logger()
    api.AstrBotConfig = dict

    event_mod = types.ModuleType("astrbot.api.event")

    class AstrMessageEvent:
        pass

    class _Filter:
        class EventMessageType:
            ALL = "all"

        def on_llm_request(self): return lambda f: f
        def event_message_type(self, *a, **k): return lambda f: f
        def llm_tool(self, *a, **k): return lambda f: f

    event_mod.AstrMessageEvent = AstrMessageEvent
    event_mod.filter = _Filter()

    star_mod = types.ModuleType("astrbot.api.star")

    class Context:
        def register_web_api(self, *a, **k): pass

    class Star:
        def __init__(self, context): self.context = context

    def register(*a, **k): return lambda c: c

    star_mod.Context = Context
    star_mod.Star = Star
    star_mod.register = register

    web_mod = types.ModuleType("astrbot.api.web")
    web_mod.json_response = None
    web_mod.request = None

    provider_mod = types.ModuleType("astrbot.api.provider")
    provider_mod.ProviderRequest = object

    core_mod = types.ModuleType("astrbot.core")
    agent_mod = types.ModuleType("astrbot.core.agent")
    message_mod = types.ModuleType("astrbot.core.agent.message")

    class TextPart:
        def __init__(self, text=""):
            self.text = text
            self.temp = False

        def mark_as_temp(self):
            self.temp = True
            return self

    message_mod.TextPart = TextPart
    agent_mod.message = message_mod
    core_mod.agent = agent_mod

    api.event = event_mod
    api.star = star_mod
    api.web = web_mod
    api.provider = provider_mod
    astrbot.api = api

    modules = {
        "astrbot": astrbot,
        "astrbot.api": api,
        "astrbot.api.event": event_mod,
        "astrbot.api.star": star_mod,
        "astrbot.api.web": web_mod,
        "astrbot.api.provider": provider_mod,
        "astrbot.core": core_mod,
        "astrbot.core.agent": agent_mod,
        "astrbot.core.agent.message": message_mod,
    }
    for name, mod in modules.items():
        sys.modules[name] = mod
    return modules


_install_fake_astrbot()

import astrbot_plugin_physio.main as m  # noqa: E402
from astrbot_plugin_physio.physio.engine import (  # noqa: E402
    act, describe, fresh, migrate, prompt_text, record_event, save, tick, fever_of, sick_risk,
    cycle_info,
)
from astrbot_plugin_physio.physio.surface import surface_of, tips_of  # noqa: E402

HOUR = 3_600_000
DAY = 86_400_000

# 不往仓库目录里写状态
m._data_dir = lambda: tempfile.mkdtemp(prefix="physio_test_")


class _Req:
    def __init__(self, query=None, body=None):
        self.query = query or {}
        self._body = body or {}

    async def json(self, default=None):
        return self._body


class _Ev:
    unified_msg_origin = "test_session"


class ConfigTests(unittest.TestCase):
    def make(self, cfg):
        return m.PhysioPlugin(m.Context(), cfg)

    def test_bool_and_clamp(self):
        p = self.make({
            "enable_keyword": False,
            "enable_r18": False,
            "event_history_limit": 500,
            "panel_refresh_seconds": 2,
            "timezone": "Asia/Shanghai",
        })
        self.assertFalse(p._cfg_bool("enable_keyword", True))
        self.assertFalse(p._r18())
        self.assertEqual(p._history_limit(), 200)
        self.assertEqual(p._cfg_int("panel_refresh_seconds", 15, 5, 300), 5)
        self.assertEqual(m._tz_offset_min("Asia/Shanghai"), -480)

    def test_apply_config(self):
        p = self.make({"auto_sleep": False, "timezone": "Asia/Shanghai"})
        s = fresh()
        p._apply_config(s)
        self.assertFalse(s["clock"]["auto"])
        self.assertEqual(s["clock"]["tzOffsetMinutes"], -480)

    def test_defaults(self):
        p = self.make({})
        self.assertTrue(p._cfg_bool("enable_keyword", True))
        self.assertEqual(p._history_limit(), 40)
        self.assertEqual(p._cfg_str("timezone"), "")

    def test_schema_file(self):
        path = os.path.join(ROOT, "_conf_schema.json")
        with open(path, encoding="utf-8") as f:
            schema = json.load(f)
        valid = {"string", "text", "int", "float", "bool", "object",
                 "list", "template_list", "file"}
        self.assertTrue(schema)
        for key, spec in schema.items():
            self.assertIn(spec["type"], valid, key)
            self.assertIn("default", spec, key)


class EngineLimitTests(unittest.TestCase):
    def test_record_event_limit(self):
        s = fresh()
        for i in range(100):
            record_event(s, "eat", note=str(i), limit=10)
        self.assertEqual(len(s["events"]), 10)
        self.assertEqual(s["events"][-1]["note"], "99")

    def test_act_event_limit(self):
        s = fresh()
        now = int(time.time() * 1000)
        for i in range(20):
            act(s, "event", {
                "eventKind": "eat", "what": f"面包{i}",
                "now": now, "historyLimit": 5,
            })
        self.assertEqual(len(s["events"]), 5)
        self.assertEqual(s["events"][-1]["label"], "面包19")


class DiseaseAndActionTests(unittest.TestCase):
    def test_new_actions_move_state(self):
        now = int(time.time() * 1000)
        s = fresh(now)
        before = s["sadness"]
        r = act(s, "cry", {"now": now})
        self.assertTrue(r["ok"])
        self.assertGreater(s["sadness"], before)
        r = act(s, "laugh", {"now": now})
        self.assertTrue(r["ok"])
        r = act(s, "vomit", {"now": now, })
        # 刚出生胃里有东西，能吐
        self.assertTrue(r["ok"])

    def test_vomit_rejects_empty_stomach(self):
        now = int(time.time() * 1000)
        s = fresh(now)
        s["gut"] = 0.0
        s["nausea"] = 0.0
        r = act(s, "vomit", {"now": now})
        self.assertFalse(r["ok"])

    def test_start_each_disease(self):
        now = int(time.time() * 1000)
        for dtype in ("cold", "gastro", "migraine", "hangover"):
            s = fresh(now)
            r = act(s, "sick", {"now": now, "eventKind": dtype})
            self.assertTrue(r["ok"], dtype)
            self.assertEqual(s["sick"]["type"], dtype)

    def test_sick_rejects_when_already_sick(self):
        now = int(time.time() * 1000)
        s = fresh(now)
        self.assertTrue(act(s, "sick", {"now": now})["ok"])
        self.assertFalse(act(s, "sick", {"now": now})["ok"])

    def test_disease_progresses_and_ends(self):
        now = int(time.time() * 1000)
        s = fresh(now)
        act(s, "sick", {"now": now, "eventKind": "cold"})
        s["sick"]["daysTotal"] = 2
        # 越过病程后应痊愈
        tick(s, now + 5 * 86400 * 1000)
        self.assertIsNone(s.get("sick"))

    def test_auto_sick_off_by_default(self):
        # 默认交给模型：底子再差长时间 tick 也不会自己生病
        now = 1_800_000_000_000
        s = fresh(now)
        self.assertFalse(s.get("autoSick", False))
        s["energy"] = 5.0
        s["immunity"] = 10.0
        s["stress"] = 95.0
        for h in range(0, 24 * 60, 6):
            tick(s, now + h * 3600 * 1000)
        self.assertIsNone(s.get("sick"))

    def test_auto_sick_on_can_trigger(self):
        # 用 mock 把概率钉死，验证「开了 autoSick 之后 check_sick 真的能让她病」
        from unittest import mock
        from physio import engine
        now = 1_800_000_000_000
        s = fresh(now)
        s["autoSick"] = True
        s["energy"] = 8.0
        s["immunity"] = 15.0
        s["stress"] = 95.0
        s["lastSleepQuality"] = "light"
        s["lastColdCheck"] = now - 7 * 3600 * 1000  # 越过 6 小时检查冷却
        with mock.patch.object(engine.random, "random", return_value=0.0), \
             mock.patch.object(engine.random, "randint", return_value=0):
            engine.check_sick(s, now)
        self.assertIsNotNone(s.get("sick"))

    def test_model_can_set_severity_and_days(self):
        now = 1_800_000_000_000
        s = fresh(now)
        r = act(s, "sick", {"now": now, "eventKind": "gastro", "severity": 72, "days": 2})
        self.assertTrue(r["ok"])
        self.assertEqual(s["sick"]["severity"], 72.0)
        self.assertEqual(s["sick"]["daysTotal"], 2)

    def test_sick_risk_reports_reasons(self):
        now = 1_800_000_000_000
        s = fresh(now)
        s["immunity"] = 20.0
        s["energy"] = 10.0
        rk = sick_risk(s, now)
        self.assertGreater(rk["value"], 0.2)
        self.assertIn("免疫低", rk["reasons"])

    def test_only_cold_and_gastro_fever(self):
        now = int(time.time() * 1000)
        for dtype, expect in (("cold", True), ("gastro", True), ("migraine", False), ("hangover", False)):
            s = fresh(now)
            act(s, "sick", {"now": now, "eventKind": dtype})
            s["sick"]["severity"] = 80.0
            got = fever_of(s) > 0.5
            self.assertEqual(got, expect, dtype)


class InjectionTests(unittest.TestCase):
    def test_disabled_keeps_prompt(self):
        p = m.PhysioPlugin(m.Context(), {"enable_prompt_injection": False})

        class Req:
            system_prompt = "base"

        req = Req()
        asyncio.run(p.inject_body(None, req))
        self.assertEqual(req.system_prompt, "base")

    def test_fallback_part_added(self):
        p = m.PhysioPlugin(m.Context(), {"enable_prompt_injection": True})
        p._dir = tempfile.mkdtemp(prefix="physio_inject_")
        p._states["test_session"] = fresh()

        class Req:
            system_prompt = "base"
            extra_user_content_parts = []

        req = Req()
        asyncio.run(p.inject_body(_Ev(), req))
        self.assertIn("身体", req.system_prompt)
        self.assertEqual(len(req.extra_user_content_parts), 1)
        part = req.extra_user_content_parts[0]
        self.assertTrue(getattr(part, "temp", False))
        self.assertIn("身体", part.text)


class OpsTests(unittest.TestCase):
    def setUp(self):
        self._old_req = m.web_request
        self.p = m.PhysioPlugin(m.Context(), {"event_history_limit": 10})
        self.p._dir = tempfile.mkdtemp(prefix="physio_ops_")
        s = fresh(int(time.time() * 1000))
        for i in range(30):
            record_event(s, "eat", note=f"e{i}", limit=10)
        self.p._states["s1"] = s
        save(self.p._file("s1"), s)

    def tearDown(self):
        m.web_request = self._old_req

    def test_export(self):
        m.web_request = _Req(query={"session": "s1"})
        r = asyncio.run(self.p.api_export())
        self.assertTrue(r.get("ok"))
        self.assertIsInstance(r.get("state"), dict)
        self.assertEqual(len(r["state"].get("events", [])), 10)

    def test_reset(self):
        m.web_request = _Req(body={"session": "s1"})
        r = asyncio.run(self.p.api_reset())
        self.assertTrue(r.get("ok"))
        self.assertEqual(len(self.p._states["s1"].get("events", [])), 0)
        self.assertIn("config", r.get("data") or {})

    def test_delete(self):
        m.web_request = _Req(query={"session": "s1"})
        r = asyncio.run(self.p.api_delete_session())
        self.assertTrue(r.get("ok"))
        self.assertFalse(os.path.exists(self.p._file("s1")))
        self.assertNotIn("s1", r.get("sessions") or [])

    def test_snapshot_has_config_and_events(self):
        self.p._states["default"] = fresh()
        snap = self.p._snapshot("default")
        self.assertIn("config", snap)
        self.assertIn("events", snap)


class KeywordTests(unittest.TestCase):
    def test_custom_rules(self):
        raw = json.dumps([{
            "id": "snack", "label": "投喂", "action": "eat",
            "cooldown": 10, "words": ["吃点", "来一口"],
        }], ensure_ascii=False)
        p = m.PhysioPlugin(m.Context(), {"keyword_rules": raw})
        rules = p._rules()
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["action"], "eat")
        self.assertEqual(rules[0]["words"], ["吃点", "来一口"])
        self.assertEqual(rules[0]["cooldown"], 10)

    def test_zero_cooldown_kept(self):
        raw = json.dumps([{
            "id": "snack", "action": "eat", "cooldown": 0, "words": ["吃点"],
        }], ensure_ascii=False)
        p = m.PhysioPlugin(m.Context(), {"keyword_rules": raw})
        self.assertEqual(p._rules()[0]["cooldown"], 0)

    def test_bad_json_falls_back(self):
        p = m.PhysioPlugin(m.Context(), {"keyword_rules": "{not json"})
        self.assertEqual(p._rules(), m.DEFAULT_RULES)

    def test_empty_uses_default(self):
        p = m.PhysioPlugin(m.Context(), {})
        self.assertEqual(p._rules(), m.DEFAULT_RULES)

    def test_keyword_r18_blocked(self):
        class Ev:
            unified_msg_origin = "kw_r18"
            message_str = "灌满"

        raw = json.dumps([{
            "id": "fill", "label": "灌满", "action": "fill",
            "cooldown": 0, "words": ["灌满"],
        }], ensure_ascii=False)
        p = m.PhysioPlugin(m.Context(), {
            "enable_keyword": True, "enable_r18": False, "keyword_rules": raw,
        })
        p._dir = tempfile.mkdtemp(prefix="physio_kw_r18_")
        p._states["kw_r18"] = fresh()
        asyncio.run(p.on_message(Ev()))
        self.assertEqual(p._states["kw_r18"]["fluid"]["load"], 0)

    def test_keyword_history_limit(self):
        class Ev:
            unified_msg_origin = "kw_hist"
            message_str = "摸摸"

        raw = json.dumps([{
            "id": "pet", "label": "摸头", "action": "pet",
            "cooldown": 0, "words": ["摸摸"],
        }], ensure_ascii=False)
        p = m.PhysioPlugin(m.Context(), {
            "enable_keyword": True, "enable_r18": True,
            "event_history_limit": 10, "keyword_rules": raw,
        })
        p._dir = tempfile.mkdtemp(prefix="physio_kw_hist_")
        p._states["kw_hist"] = fresh()
        for _ in range(15):
            p._last_text.clear()
            p._last_hits.clear()
            asyncio.run(p.on_message(Ev()))
        self.assertLessEqual(len(p._states["kw_hist"]["events"]), 10)


    def test_same_text_within_window_ignored(self):
        class Ev:
            unified_msg_origin = "kw_dup"
            message_str = "摸摸"

        raw = json.dumps([{
            "id": "pet", "label": "摸头", "action": "pet",
            "cooldown": 0, "words": ["摸摸"],
        }], ensure_ascii=False)
        p = m.PhysioPlugin(m.Context(), {"enable_keyword": True, "keyword_rules": raw})
        p._dir = tempfile.mkdtemp(prefix="physio_kw_dup_")
        p._states["kw_dup"] = fresh()
        asyncio.run(p.on_message(Ev()))
        asyncio.run(p.on_message(Ev()))
        self.assertEqual(len(p._states["kw_dup"]["events"]), 1)

    def test_same_text_after_window_triggers(self):
        class Ev:
            unified_msg_origin = "kw_dup2"
            message_str = "摸摸"

        raw = json.dumps([{
            "id": "pet", "label": "摸头", "action": "pet",
            "cooldown": 0, "words": ["摸摸"],
        }], ensure_ascii=False)
        p = m.PhysioPlugin(m.Context(), {"enable_keyword": True, "keyword_rules": raw})
        p._dir = tempfile.mkdtemp(prefix="physio_kw_dup2_")
        p._states["kw_dup2"] = fresh()
        asyncio.run(p.on_message(Ev()))
        # 手动把上次文本时间推到 3 秒前
        text, ts = p._last_text["kw_dup2"]
        p._last_text["kw_dup2"] = (text, ts - 5000)
        asyncio.run(p.on_message(Ev()))
        self.assertEqual(len(p._states["kw_dup2"]["events"]), 2)

    def test_trim_cache(self):
        p = m.PhysioPlugin(m.Context(), {})
        p._dir = tempfile.mkdtemp(prefix="physio_trim_")
        for i in range(210):
            p._states["s%d" % i] = fresh()
        p._trim_cache()
        self.assertLessEqual(len(p._states), 200)


class AutoSleepTests(unittest.TestCase):
    def test_manual_clock_not_overridden(self):
        p = m.PhysioPlugin(m.Context(), {"auto_sleep": True})
        s = fresh()
        p._apply_config(s)
        self.assertTrue(s["clock"]["auto"])

        s["clock"]["auto"] = False  # 模拟 clock 动作手动关闭
        p._apply_config(s)
        self.assertFalse(s["clock"]["auto"])

        p.config["auto_sleep"] = False  # 配置变了才允许覆盖
        p._apply_config(s)
        self.assertFalse(s["clock"]["auto"])

        p.config["auto_sleep"] = True
        p._apply_config(s)
        self.assertTrue(s["clock"]["auto"])


class ExportRedactionTests(unittest.TestCase):
    def setUp(self):
        self._old_req = m.web_request

    def tearDown(self):
        m.web_request = self._old_req

    def test_export_redacts_intimate_marks(self):
        p = m.PhysioPlugin(m.Context(), {"enable_r18": False})
        p._dir = tempfile.mkdtemp(prefix="physio_exp_mk_")
        s = fresh()
        now = int(time.time() * 1000)
        act(s, "mark", {"now": now, "markKind": "hickey", "days": 2})
        act(s, "mark", {"now": now, "markKind": "bruise", "days": 2})
        p._states["mk"] = s
        m.web_request = _Req(query={"session": "mk"})
        r = asyncio.run(p.api_export())
        kinds = [x.get("kind") for x in r["state"].get("marks") or []]
        self.assertNotIn("hickey", kinds)
        self.assertIn("bruise", kinds)

    def test_export_redacted_when_r18_off(self):
        p = m.PhysioPlugin(m.Context(), {"enable_r18": False})
        p._dir = tempfile.mkdtemp(prefix="physio_exp_")
        s = fresh()
        s["fluid"] = {"load": 60.0, "cap": 200.0, "at": None, "total": 1}
        s["intimacy"] = {"count": 3}
        p._states["s1"] = s
        m.web_request = _Req(query={"session": "s1"})
        r = asyncio.run(p.api_export())
        self.assertTrue(r.get("ok"))
        self.assertTrue(r.get("redacted"))
        self.assertNotIn("fluid", r["state"])
        self.assertNotIn("intimacy", r["state"])

    def test_export_redacts_events_and_senses(self):
        p = m.PhysioPlugin(m.Context(), {"enable_r18": False})
        p._dir = tempfile.mkdtemp(prefix="physio_exp3_")
        s = fresh()
        s["events"] = [
            {"t": 1, "kind": "fill", "label": "灌进来一些", "tag": "", "note": ""},
            {"t": 2, "kind": "eat", "label": "吃东西", "tag": "", "note": ""},
        ]
        s["senses"] = {
            "log": [{"what": "味道", "at": 1}],
            "env": {"what": "香水", "smell": "甜", "at": 1},
        }
        p._states["e1"] = s
        m.web_request = _Req(query={"session": "e1"})
        r = asyncio.run(p.api_export())
        self.assertTrue(r.get("redacted"))
        self.assertEqual([e["kind"] for e in r["state"]["events"]], ["eat"])
        self.assertEqual(r["state"]["senses"]["log"], [])
        self.assertEqual(r["state"]["senses"]["env"]["what"], "")
        self.assertEqual(r["state"]["senses"]["env"]["smell"], "")

    def test_export_full_when_r18_on(self):
        p = m.PhysioPlugin(m.Context(), {"enable_r18": True})
        p._dir = tempfile.mkdtemp(prefix="physio_exp2_")
        s = fresh()
        s["fluid"] = {"load": 60.0, "cap": 200.0, "at": None, "total": 1}
        p._states["s1"] = s
        m.web_request = _Req(query={"session": "s1"})
        r = asyncio.run(p.api_export())
        self.assertTrue(r.get("ok"))
        self.assertFalse(r.get("redacted"))
        self.assertIn("fluid", r["state"])


class SnapshotRedactionTests(unittest.TestCase):
    def test_state_redacted_when_r18_off(self):
        p = m.PhysioPlugin(m.Context(), {"enable_r18": False})
        p._dir = tempfile.mkdtemp(prefix="physio_snap_")
        s = fresh()
        s["intimacy"] = {"count": 2}
        s["fluid"] = {"load": 50.0, "cap": 200.0, "at": None, "total": 1}
        s["arousal"] = 95.0
        s["libido"] = 90.0
        s["tender"] = 60.0
        s["stage"] = 2
        s["events"] = [
            {"t": 1, "kind": "intimacy", "label": "亲密", "tag": "", "note": ""},
            {"t": 2, "kind": "eat", "label": "吃东西", "tag": "", "note": "一碗面"},
        ]
        p._states["snap"] = s
        data = p._snapshot("snap")
        self.assertNotIn("intimacy", data)
        self.assertNotIn("fluid", data)
        self.assertNotIn("arousal", data["values"])
        self.assertNotIn("libido", data["values"])
        self.assertNotIn("tender", data["values"])
        self.assertNotIn("arousal", data["words"])
        self.assertNotIn("libido", data["words"])
        self.assertNotIn("tender", data["words"])
        self.assertNotIn("身上烫得发慌", data["headline"])
        self.assertNotIn("身上烫得发慌", data["feels"])
        self.assertTrue(data.get("redacted"))
        self.assertEqual([e["kind"] for e in data["events"]], ["eat"])

    def test_state_full_when_r18_on(self):
        p = m.PhysioPlugin(m.Context(), {"enable_r18": True})
        p._dir = tempfile.mkdtemp(prefix="physio_snap2_")
        p._states["snap"] = fresh()
        data = p._snapshot("snap")
        self.assertIn("intimacy", data)
        self.assertIn("fluid", data)
        self.assertIn("arousal", data["values"])
        self.assertFalse(data.get("redacted", False))

    def test_describe_r18_off_strips_text(self):
        from physio.engine import describe

        s = fresh()
        s["arousal"] = 95.0
        s["libido"] = 90.0
        s["tender"] = 60.0
        s["stage"] = 2
        s["fluid"] = {"load": 150.0, "cap": 200.0, "at": None, "total": 1}
        d = describe(s, r18=False)
        for k in ("arousal", "libido", "tender"):
            self.assertNotIn(k, d["词"])
        self.assertNotIn("身上烫得发慌", d["feels"])
        self.assertNotIn("里面胀得发酸", d["feels"])

    def test_prompt_text_r18_off(self):
        from physio.engine import prompt_text

        s = fresh()
        s["arousal"] = 95.0
        s["stage"] = 2
        s["fluid"] = {"load": 150.0, "cap": 200.0, "at": None, "total": 1}
        text = prompt_text(s, r18=False)
        self.assertNotIn("亲密：", text)
        self.assertNotIn("身体里：", text)
        self.assertNotIn("stage=…", text)

    def test_event_note_redacted_for_free_kind(self):
        p = m.PhysioPlugin(m.Context(), {"enable_r18": False})
        s = fresh()
        s["events"] = [
            {"t": 1, "kind": "other", "label": "其他", "tag": "", "note": "灌满了"},
            {"t": 2, "kind": "eat", "label": "吃东西", "tag": "", "note": "一碗面"},
        ]
        r = p._redact_state(s)
        self.assertEqual(r["events"][0]["note"], "")
        self.assertEqual(r["events"][1]["note"], "一碗面")


class VitalsTests(unittest.TestCase):
    def test_calm_vitals_are_mild(self):
        from physio.vitals import vitals_of
        now = 1_800_000_000_000
        s = fresh(now)
        s["arousal"] = 5.0
        s["stress"] = 10.0
        v = vitals_of(s, now)
        self.assertLess(v["hr"], 85)
        self.assertIn(v["thermal"], ("不冷不热", "有点发燥", "有点发冷"))

    def test_arousal_raises_heart(self):
        from physio.vitals import vitals_of
        now = 1_800_000_000_000
        s = fresh(now)
        base = vitals_of(s, now)["hr"]
        s["arousal"] = 90.0
        self.assertGreater(vitals_of(s, now)["hr"], base)

    def test_fever_raises_temp_and_heart(self):
        from physio.vitals import vitals_of
        now = 1_800_000_000_000
        s = fresh(now)
        base = vitals_of(s, now)["hr"]
        s["temp"] = 39.0
        v = vitals_of(s, now)
        self.assertGreater(v["hr"], base)
        self.assertIn(v["thermal"], ("有点发燥", "闷得发烫"))

    def test_asleep_slows_heart(self):
        from physio.vitals import vitals_of
        now = 1_800_000_000_000
        s = fresh(now)
        awake = vitals_of(s, now)["hr"]
        s["sleepSince"] = now
        self.assertLess(vitals_of(s, now)["hr"], awake)

    def test_vitals_in_describe(self):
        from physio.engine import describe
        now = 1_800_000_000_000
        s = fresh(now)
        s["arousal"] = 95.0
        d = describe(s, now)
        self.assertIn("vitals", d)
        self.assertIn("hr", d["vitals"])


class NarrateTests(unittest.TestCase):
    def test_worth_narrating(self):
        from physio.narrate import worth_narrating
        self.assertFalse(worth_narrating({"hrLevel": "平稳", "breathLevel": "匀匀的", "thermal": "不冷不热"}))
        self.assertTrue(worth_narrating({"hrLevel": "很快", "breathLevel": "匀匀的", "thermal": "不冷不热"}))
        self.assertTrue(worth_narrating({"hrLevel": "平稳", "breathLevel": "匀匀的", "thermal": "冷得发抖"}))

    def test_clean_strips_digits_quotes(self):
        from physio.narrate import clean
        out = clean('"心跳100下，喘。"')
        self.assertNotIn('"', out)
        self.assertFalse(any(c.isdigit() for c in out))

    def test_narrate_skips_when_mild(self):
        import asyncio
        from physio.narrate import narrate
        called = {"n": 0}
        async def llm(p, s):
            called["n"] += 1
            return "x"
        out = asyncio.run(narrate({"hrLevel": "平稳", "breathLevel": "匀匀的", "thermal": "不冷不热"}, llm))
        self.assertEqual(out, "")
        self.assertEqual(called["n"], 0)

    def test_narrate_calls_and_cleans(self):
        import asyncio
        from physio.narrate import narrate
        async def llm(p, s):
            self.assertIn("心跳", p)
            return "心口咚咚地擂"
        out = asyncio.run(narrate({"hrLevel": "很快", "breathLevel": "匀匀的", "thermal": "不冷不热"}, llm))
        self.assertEqual(out, "心口咚咚地擂")

    def test_narrate_swallows_errors(self):
        import asyncio
        from physio.narrate import narrate
        async def llm(p, s):
            raise RuntimeError("boom")
        out = asyncio.run(narrate({"hrLevel": "很快", "breathLevel": "匀匀的", "thermal": "不冷不热"}, llm))
        self.assertEqual(out, "")


class SurfaceTests(unittest.TestCase):
    def _fresh(self):
        return fresh(int(time.time() * 1000))

    def test_surface_clean_after_shower(self):
        s = self._fresh()
        now = int(time.time() * 1000)
        act(s, "shower", {"now": now})
        sf = surface_of(s, now + HOUR, r18=True)
        self.assertEqual(sf["skin"], "")
        self.assertEqual(sf["hair"], "")

    def test_surface_grimy_when_never_washed(self):
        s = self._fresh()
        s["lastWash"] = 0
        now = int(time.time() * 1000)
        sf = surface_of(s, now, r18=True)
        self.assertIn("黏", sf["skin"])
        self.assertIn("油", sf["hair"])

    def test_shower_then_brush_updates(self):
        s = self._fresh()
        now = int(time.time() * 1000)
        act(s, "brush", {"now": now})
        from physio.surface import surface_of  # noqa: F401
        sf = surface_of(s, now, r18=True)
        self.assertEqual(sf["breath"], "")

    def test_cry_hoarse_voice_then_recover(self):
        s = self._fresh()
        now = int(time.time() * 1000)
        act(s, "cry", {"now": now})
        sf = surface_of(s, now, r18=True)
        self.assertTrue(sf["voice"])
        sf2 = surface_of(s, now + 4 * HOUR, r18=True)
        self.assertEqual(sf2["voice"], "")

    def test_mark_added_and_expires(self):
        s = self._fresh()
        now = int(time.time() * 1000)
        act(s, "mark", {"now": now, "markKind": "hickey", "days": 2})
        sf = surface_of(s, now, r18=True)
        self.assertEqual(len(sf["marks"]), 1)
        self.assertEqual(sf["marks"][0]["kind"], "hickey")
        # 到期自动消失
        sf2 = surface_of(s, now + 3 * DAY, r18=True)
        self.assertEqual(sf2["marks"], [])

    def test_mark_bad_kind_falls_back(self):
        s = self._fresh()
        now = int(time.time() * 1000)
        r = act(s, "mark", {"now": now, "markKind": "不认识的"})
        self.assertTrue(r.get("ok") is not False)
        self.assertTrue(surface_of(s, now, r18=True)["marks"])

    def test_mark_r18_off_hides_intimate_marks(self):
        s = self._fresh()
        now = int(time.time() * 1000)
        act(s, "mark", {"now": now, "markKind": "hickey", "days": 2})
        act(s, "mark", {"now": now, "markKind": "bruise", "days": 2})
        sf = surface_of(s, now, r18=False)
        kinds = [m["kind"] for m in sf["marks"]]
        self.assertNotIn("hickey", kinds)
        self.assertIn("bruise", kinds)

    def test_describe_and_prompt_contain_surface(self):
        s = self._fresh()
        s["lastWash"] = 0
        s["sat"] = 10.0
        now = int(time.time() * 1000)
        d = describe(s, now, r18=True)
        self.assertTrue(any("黏" in x for x in d["surface"]["lines"]))
        pt = prompt_text(s, now, r18=True)
        self.assertIn("体表：", pt)
        self.assertIn("身体小动作", pt)

    def test_tips_stable_and_bounded(self):
        s = self._fresh()
        now = int(time.time() * 1000)
        s["drowsy"] = 85.0
        s["cramps"] = 60.0
        t1 = tips_of(s, now, r18=True)
        t2 = tips_of(s, now, r18=True)
        self.assertEqual(t1, t2)
        self.assertTrue(2 <= len(t1) <= 3)

    def test_mark_event_note_has_label(self):
        s = self._fresh()
        now = int(time.time() * 1000)
        act(s, "mark", {"now": now, "markKind": "bite", "days": 1})
        ev = s["events"][-1]
        self.assertEqual(ev["kind"], "mark")
        self.assertEqual(ev["note"], "咬痕")

    def test_narrate_scene_bucketed_for_cache(self):
        p = m.PhysioPlugin(m.Context(), {})
        s = self._fresh()
        now = int(time.time() * 1000)
        act(s, "coffee", {"now": now - 7 * 60_000})
        a = p._narrate_scene(s, now)
        b = p._narrate_scene(s, now + 60_000)
        self.assertEqual(a, b)
        self.assertIn("十几分钟前", a)

    def test_migrate_keeps_marks_list(self):
        now = int(time.time() * 1000)
        raw = fresh(now)
        raw["marks"] = "坏了"
        m = migrate(raw, now)
        self.assertEqual(m["marks"], [])
        raw2 = fresh(now)
        raw2["marks"] = [{"kind": "lip", "until": now + DAY}]
        m2 = migrate(raw2, now)
        self.assertEqual(len(m2["marks"]), 1)

    def test_pms_surface_adds_detail(self):
        now = int(time.time() * 1000)
        s = self._fresh()
        s["cycle"] = {"startAt": now - 25 * DAY, "length": 28, "periodDays": 5, "history": []}
        s["tender"] = 45.0
        sf = surface_of(s, now, cycle=cycle_info(s, now), hour=14)
        self.assertIn("胸口", sf["pms"])
        self.assertIn("小痘", sf["pms"])
        self.assertIn(sf["pms"], sf["lines"])

    def test_caffeine_surface(self):
        now = int(time.time() * 1000)
        s = self._fresh()
        s["caffeine"] = {"level": 150.0, "at": now}
        sf = surface_of(s, now)
        self.assertIn("手抖", sf["caffeine"])

    def test_fetal_movement_tip(self):
        now = int(time.time() * 1000)
        s = self._fresh()
        found = False
        for day in range(0, 8):  # 不同日期 seed，至少一天能出现
            ts = now + day * DAY
            if any("小腹" in x for x in tips_of(s, ts, weeks=20)):
                found = True
                break
        self.assertTrue(found)
        # 未到中期不出现
        self.assertFalse(any("小腹" in x for x in tips_of(s, now, weeks=10)))

    def test_mark_position_and_fade(self):
        now = int(time.time() * 1000)
        s = self._fresh()
        act(s, "mark", {"now": now, "markKind": "hickey", "markPos": "waist", "days": 4})
        line = surface_of(s, now)["marks"][0]["line"]
        self.assertIn("腰侧", line)
        late = surface_of(s, now + 3 * DAY)["marks"][0]["line"]
        self.assertIn("快看不见", late)
        # 旧存档没 pos：按种类默认位置，不能崩
        s2 = self._fresh()
        s2["marks"] = [{"kind": "rope", "at": now, "days": 2, "until": now + DAY}]
        self.assertIn("手腕", surface_of(s2, now)["marks"][0]["line"])

    def test_event_drink_fills_gut_water(self):
        now = int(time.time() * 1000)
        s = self._fresh()
        act(s, "event", {"now": now, "eventKind": "drink", "what": "一杯水"})
        self.assertGreater(s["gutWater"], 0)


class TrendTests(unittest.TestCase):
    def test_snapshot_trend_points_and_bars(self):
        now = int(time.time() * 1000)
        p = m.PhysioPlugin(m.Context(), {})
        p._dir = tempfile.mkdtemp(prefix="physio_trend_")
        p._states["k"] = fresh(now)
        snap = p._snapshot("k")
        self.assertEqual(len(snap["trend"]["points"]), 1)
        self.assertEqual(len(snap["trend"]["sleep"]), 7)
        # 5 分钟内不重复采样，超过才加
        p._history["k"][-1]["t"] -= 10 * 60_000
        snap2 = p._snapshot("k")
        self.assertEqual(len(snap2["trend"]["points"]), 2)
        self.assertTrue(all("hours" in b for b in snap2["trend"]["sleep"]))


class RobustnessTests(unittest.TestCase):
    def test_prompt_action_examples_single_escaped(self):
        # 洗澡/刷牙/留痕三句示例曾经多了一层反斜杠，模型容易照抄成带 \ 的参数
        now = 1_800_000_000_000
        txt = prompt_text(fresh(now), now, r18=True)
        self.assertIn('action="shower"', txt)
        self.assertIn('action="brush"', txt)
        self.assertIn('action="mark"', txt)
        self.assertNotIn('action=\\"', txt)

    def test_migrate_sanitizes_dirty_lists(self):
        now = int(time.time() * 1000)
        raw = fresh(now)
        raw["events"] = ["坏了", None, {"kind": "eat", "at": now, "label": "吃了"}]
        raw["sleepPending"] = "x"
        raw["sleepLog"] = [1, {"at": now}]
        raw["senses"] = {"log": "oops", "env": {"what": "", "smell": "", "at": None}}
        raw["archive"] = {"firsts": {}, "impressions": ["坏", {"at": now, "kind": "eat"}]}
        raw["cycle"] = {"startAt": now, "length": 28, "periodDays": 5, "history": [28, "x", None]}
        clean = migrate(raw, now)
        self.assertEqual(len(clean["events"]), 1)
        self.assertEqual(clean["sleepPending"], [])
        self.assertEqual(clean["senses"]["log"], [])
        self.assertEqual(len(clean["archive"]["impressions"]), 1)
        self.assertEqual(clean["cycle"]["history"], [28])
        # 下游不能再崩：描述和 prompt 都要能正常拼出来
        self.assertIn("headline", describe(clean, now))
        prompt_text(clean, now, r18=True)

    def test_mark_without_until_expires(self):
        from astrbot_plugin_physio.physio.surface import marks_of
        now = 1_800_000_000_000
        raw = fresh(now)
        raw["marks"] = [{"kind": "lip", "at": now - DAY, "days": 1}]  # 早该淡了，却没写 until
        clean = migrate(raw, now)
        self.assertGreater(clean["marks"][0]["until"], 0)
        self.assertEqual(marks_of(clean, now), [])
        raw2 = fresh(now)
        raw2["marks"] = [{"kind": "lip"}]
        self.assertEqual(marks_of(migrate(raw2, now), now), [])

    def test_api_session_key_normalized(self):
        # 面板传非规范会话名时，内存 key 和磁盘文件必须落在同一个名字上，
        # 否则同一份存档会分裂成两份状态，收尾落盘时互相覆盖。
        p = m.PhysioPlugin(m.Context(), {})
        self.assertEqual(p._key_of("a/b"), "a_b")
        self.assertEqual(p._file("a/b"), p._file("a_b"))

    def test_persist_second_call_no_nameerror(self):
        # _persist 一秒内的第二次会走 call_later 分支；以前 main.py 漏了
        # import asyncio，这里会抛 NameError，工具连续调用直接失败。
        p = m.PhysioPlugin(m.Context(), {})
        p._dir = tempfile.mkdtemp(prefix="physio_persist_")

        class _E:
            unified_msg_origin = "persist_case"

        ev = _E()
        p._state(ev)
        p._persist(ev)
        p._persist(ev)  # 1 秒内第二次
        self.assertIn("persist_case", p._dirty)

    def test_tool_mark_kind_maps_to_marks(self):
        # prompt 让模型传 markKind，工具签名以前没有这个参数，
        # 参数被丢掉后所有痕迹都会落成 other。
        p = m.PhysioPlugin(m.Context(), {})
        p._dir = tempfile.mkdtemp(prefix="physio_mark_")

        class _E:
            unified_msg_origin = "mark_case"

        asyncio.run(p.physio(_E(), action="mark", mark_kind="hickey"))
        s = p._states["mark_case"]
        self.assertEqual(s["marks"][-1]["kind"], "hickey")

    def test_migrate_dirty_optional_states(self):
        # sick/pregnant/postpartum/lactating 被手改坏成非 dict 时，
        # 下游 disease_of / pregnancy_days 会 .get 崩掉。
        now = int(time.time() * 1000)
        raw = fresh(now)
        raw["sick"] = "cold"
        raw["pregnant"] = "yes"
        raw["postpartum"] = 1
        raw["lactating"] = []
        raw["archive"]["firsts"] = "坏"
        clean = migrate(raw, now)
        self.assertIsNone(clean["sick"])
        self.assertIsNone(clean["pregnant"])
        self.assertIsNone(clean["postpartum"])
        self.assertIsNone(clean["lactating"])
        self.assertEqual(clean["archive"]["firsts"], {})
        describe(clean, now)
        prompt_text(clean, now, r18=True)
        record_event(clean, "eat", note="x")  # touch_archive 不能再崩

    def test_migrate_bad_temp_defaults_body_temp(self):
        now = int(time.time() * 1000)
        raw = fresh(now)
        raw["temp"] = "坏"
        self.assertAlmostEqual(migrate(raw, now)["temp"], 36.5, places=1)

    def test_tick_invalid_sleep_until_does_not_spin(self):
        # sleepSince 有值但 sleepUntil 无效时，旧逻辑会让分段原地空转，
        # 循环两万次才退出。现在应该直接当成已经醒来。
        now = int(time.time() * 1000)
        raw = fresh(now - HOUR)
        raw["sleepSince"] = now - HOUR
        raw["sleepUntil"] = "坏"
        raw["updated"] = now - HOUR
        t0 = time.perf_counter()
        tick(raw, now)
        self.assertLess(time.perf_counter() - t0, 2.0)
        self.assertIsNone(raw["sleepSince"])
        self.assertEqual(raw["updated"], now)


class NarrateSceneTests(unittest.TestCase):
    def test_build_prompt_includes_scene(self):
        from physio.narrate import build_prompt
        p = build_prompt({"hrLevel": "很快", "breathLevel": "有点急促", "thermal": "有点发燥"},
                         scene="刚刚被摸头")
        self.assertIn("刚刚被摸头", p)

    def test_narrate_passes_scene(self):
        import asyncio
        from physio.narrate import narrate
        seen = {}
        async def llm(p, s):
            seen["p"] = p
            return "胸口擂鼓"
        out = asyncio.run(narrate({"hrLevel": "很快", "breathLevel": "匀匀的", "thermal": "不冷不热"},
                                  llm, scene="10分钟前刚吃咖啡"))
        self.assertEqual(out, "胸口擂鼓")
        self.assertIn("吃咖啡", seen["p"])


class RegressionTests(unittest.TestCase):
    def test_vitals_default_now_is_real_time(self):
        # 不传 now 时不能退化成 0（否则活动/咖啡因按 1970 算）
        from physio.vitals import vitals_of
        now = int(time.time() * 1000)  # 必须用真实当前时间，才和「不传 now」的默认值一致
        s = fresh(now)
        s["activity"] = {"level": 3, "at": now, "recent": {"level": 3, "at": now}}
        with_default = vitals_of(s)["hr"]
        with_now = vitals_of(s, now)["hr"]
        # 允许 1 bpm 抖动（两次调用之间 time.time() 会走一点点）
        self.assertLessEqual(abs(with_default - with_now), 1)

    def test_trim_cache_clears_narrate(self):
        import astrbot_plugin_physio.main as m
        plug = m.PhysioPlugin(m.Context(), {})
        plug._narrate_at = {f"k{i}": 1 for i in range(450)}
        plug._narrate_cache = {f"k{i}": ("a", 1, "t") for i in range(450)}
        plug._trim_cache()
        self.assertLessEqual(len(plug._narrate_at), 400)
        self.assertLessEqual(len(plug._narrate_cache), 400)


class SecurityTests(unittest.TestCase):
    def test_vitals_no_arousal_leak_when_r18_off(self):
        # R18 关闭时，唤起不能通过心率泄露出去
        from physio.engine import describe
        now = 1_800_000_000_000
        s1 = fresh(now); s1["arousal"] = 5.0
        s2 = fresh(now); s2["arousal"] = 95.0
        hr1 = describe(s1, now, r18=False)["vitals"]["hr"]
        hr2 = describe(s2, now, r18=False)["vitals"]["hr"]
        self.assertEqual(hr1, hr2)

    def test_vitals_arousal_still_works_when_r18_on(self):
        from physio.engine import describe
        now = 1_800_000_000_000
        s1 = fresh(now); s1["arousal"] = 5.0
        s2 = fresh(now); s2["arousal"] = 95.0
        hr1 = describe(s1, now, r18=True)["vitals"]["hr"]
        hr2 = describe(s2, now, r18=True)["vitals"]["hr"]
        self.assertGreater(hr2, hr1)

    def test_panel_escapes_model_text(self):
        # 面板必须对事件/标签文本转义，防 XSS
        path = os.path.join(ROOT, "views", "panel", "index.html")
        html = open(path, encoding="utf-8").read()
        self.assertIn("function esc(", html)
        # 事件流渲染必须过 esc
        self.assertIn("esc(e.note", html)
        self.assertIn("esc(e.label", html)


class PanelHtmlTests(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "views", "panel", "index.html")
        with open(path, encoding="utf-8") as f:
            self.html = f.read()

    def test_body_tag_not_inside_script(self):
        # AstrBot 用 replace("</body>", bridge + "</body>", 1) 注入，
        # 面板脚本里一旦出现字面量 </body>，bridge 会被插进脚本内部。
        lower = self.html.lower()
        for m in re.finditer(r"<script[^>]*>(.*?)</script>", lower, re.S):
            self.assertNotIn("</body>", m.group(1), "面板脚本内不能出现字面量 </body>")

    def test_first_body_tag_after_last_script(self):
        lower = self.html.lower()
        first = lower.find("</body>")
        last = lower.rfind("</script>")
        self.assertGreater(first, last, "第一个 </body> 必须在所有 </script> 之后")

    def test_bridge_read_lazily(self):
        # bridge 不能在脚本开头即时取值，必须在首次请求时惰性等待。
        self.assertNotIn("const bridge = window.AstrBotPluginView", self.html)
        self.assertIn("bridgeReady", self.html)


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = os.path.join(ROOT, "views", "panel", "index.html")
        with open(path, encoding="utf-8") as f:
            cls.html = f.read()

    def test_refresh_from_config(self):
        self.assertIn("let refreshSec", self.html)
        self.assertIn("refreshSec * 1000", self.html)
        self.assertIn("cfg.refreshSeconds", self.html)

    def test_ops_controls(self):
        for token in ('id="reset"', 'id="delete"', 'id="export"',
                      'id="events"', "doReset", "doDelete", "doExport"):
            self.assertIn(token, self.html)

    def test_api_fallback_serializes_body(self):
        # 没有 bridge 时的 fetch 兜底必须把 body 序列化并带 Content-Type，
        # 否则按钮/重置/删除会静默失效。
        self.assertIn("JSON.stringify(opts.body)", self.html)
        self.assertIn('"Content-Type": "application/json"', self.html)


class ModelDecisionTests(unittest.TestCase):
    """模型按 docstring 传参时会踩的坑：中文别名、大小写、docstring 残留。"""

    def test_mark_kind_chinese_alias(self):
        now = int(time.time() * 1000)
        s = fresh(now)
        r = act(s, "mark", {"now": now, "markKind": "吻痕"})
        self.assertTrue(r["ok"])
        self.assertEqual(s["marks"][-1]["kind"], "hickey")
        self.assertIn("吻痕", r["text"])

    def test_mark_kind_case_insensitive(self):
        now = int(time.time() * 1000)
        s = fresh(now)
        act(s, "mark", {"now": now, "markKind": "HicKey"})
        self.assertEqual(s["marks"][-1]["kind"], "hickey")

    def test_mark_pos_chinese_alias(self):
        now = int(time.time() * 1000)
        s = fresh(now)
        act(s, "mark", {"now": now, "markKind": "勒痕", "markPos": "手腕"})
        self.assertEqual(s["marks"][-1]["kind"], "rope")
        self.assertEqual(s["marks"][-1]["pos"], "wrist")

    def test_sick_kind_chinese_alias(self):
        now = int(time.time() * 1000)
        s = fresh(now)
        act(s, "sick", {"now": now, "eventKind": "肠胃炎", "days": 2})
        self.assertEqual(s["sick"]["type"], "gastro")
        self.assertEqual(s["sick"]["daysTotal"], 2)

    def test_env_chinese_words(self):
        now = int(time.time() * 1000)
        s = fresh(now)
        r = act(s, "env", {"now": now, "light": "暗", "noise": "安静"})
        self.assertTrue(r["ok"])
        self.assertEqual(s["env"]["light"], "dark")
        self.assertEqual(s["env"]["noise"], "quiet")

    def test_env_invalid_word_ignored(self):
        now = int(time.time() * 1000)
        s = fresh(now)
        act(s, "env", {"now": now, "light": "bright"})
        before = dict(s["env"])
        act(s, "env", {"now": now, "light": "乱写的"})
        self.assertEqual(s["env"]["light"], before["light"])

    def test_tool_docstring_no_str_quote_leftover(self):
        # docstring 里漏进来的字符串引号会原样发给模型
        doc = m.PhysioPlugin.physio.__doc__ or ""
        self.assertNotIn("——'", doc)
        self.assertNotIn("'什么时候病", doc)

    def test_api_act_status_returns_text(self):
        # engine 的 status 分支不产文本，API 层要自己补一句
        p = m.PhysioPlugin(m.Context(), {})
        p._dir = tempfile.mkdtemp(prefix="physio_md_")
        p._states["s1"] = fresh(int(time.time() * 1000))
        m.web_request = _Req(body={"session": "s1", "action": "status"})
        r = asyncio.run(p.api_act())
        self.assertTrue(r.get("ok"))
        self.assertTrue((r.get("message") or "").strip())


class KeywordRulesTests(unittest.TestCase):
    def test_keyword_shower_and_brush(self):
        from astrbot_plugin_physio.physio.lexicon import match_rules
        now = int(time.time() * 1000)
        shower = match_rules("我去洗个澡再来", None, now, {})
        self.assertTrue(any(h["rule"]["action"] == "shower" for h in shower))
        brush = match_rules("先去刷牙", None, now, {})
        self.assertTrue(any(h["rule"]["action"] == "brush" for h in brush))


if __name__ == "__main__":
    unittest.main(verbosity=2)
