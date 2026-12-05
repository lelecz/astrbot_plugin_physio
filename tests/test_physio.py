"""不依赖 AstrBot 运行时的冒烟测试。

用 unittest，零第三方依赖；在导入插件前伪造最小的 astrbot 模块，
覆盖配置读取、事件条数上限、prompt 注入兜底、面板运维接口和面板静态结构。
"""

import asyncio
import json
import os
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
    act, fresh, record_event, save,
)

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

    def test_bad_json_falls_back(self):
        p = m.PhysioPlugin(m.Context(), {"keyword_rules": "{not json"})
        self.assertEqual(p._rules(), m.DEFAULT_RULES)

    def test_empty_uses_default(self):
        p = m.PhysioPlugin(m.Context(), {})
        self.assertEqual(p._rules(), m.DEFAULT_RULES)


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


if __name__ == "__main__":
    unittest.main(verbosity=2)
