"""AstrBot 生理状态插件。

给机器人一副真的身体：饱食、水分、精力、困意、情绪、体温、疼痛、周期，
全部随真实时间衰减，落盘到每个会话一个 json。

分工：难的判断交给模型（吃了什么药、扭到哪儿、有多疼），
通用的交给引擎（时间衰减、耦合、派生值、边界）。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import time
from typing import Any, Optional

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, register

try:
    from astrbot.api import AstrBotConfig
except Exception:  # pragma: no cover
    AstrBotConfig = dict  # type: ignore

try:
    from astrbot.api.web import json_response, request as web_request
except Exception:  # pragma: no cover
    json_response = None
    web_request = None

try:  # 新版
    from astrbot.api.provider import ProviderRequest
except Exception:  # pragma: no cover
    ProviderRequest = Any  # type: ignore

from .physio.engine import act, describe, fresh, load, prompt_text, save, tick
from .physio.lexicon import DEFAULT_RULES, match_rules
from .physio.narrate import narrate, worth_narrating
from .physio.vitals import vitals_of

# R18 关闭时从 state / 面板快照里剔除的字段。
R18_KEYS = ("intimacy", "fluid", "stage", "stageAt", "peakAt", "overPeak",
            "arousal", "libido", "tender")
# R18 关闭时从事件流里过滤掉的 kind。
R18_EVENT_KINDS = {"intimacy", "fill", "clean", "sense", "taste", "smell", "heat"}
# 这些 kind 的 note 是自由文本也相对安全，其余 kind 的 note 在 R18 关闭时清空。
SAFE_NOTE_KINDS = {
    "eat", "drink", "coffee", "sleep", "wake", "keep_sleeping", "relax", "pet",
    "praise", "scold", "painkiller", "period", "protect", "test", "conceive",
    "birth", "medicine", "activity", "toilet", "env", "clock", "set",
    "cry", "laugh", "vomit", "sick", "shower", "brush",
}

PLUGIN_NAME = "astrbot_plugin_physio"
VERSION = "0.5.5"
DAY = 86_400_000


def _data_dir() -> str:
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_data_path  # type: ignore
        base = get_astrbot_data_path()
    except Exception:
        base = os.path.join(os.getcwd(), "data")
    path = os.path.join(base, "plugin_data", PLUGIN_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def _session_key(event: AstrMessageEvent) -> str:
    for attr in ("unified_msg_origin", "session_id", "session"):
        v = getattr(event, attr, None)
        if isinstance(v, str) and v:
            return "".join(c if c.isalnum() or c in "-_" else "_" for c in v)[:80]
    return "default"


def _tz_offset_min(name: str) -> Optional[int]:
    """把 IANA 时区名转成 UTC−本地 的分钟数；失败返回 None。"""
    try:
        import zoneinfo
        from datetime import datetime

        off = datetime.now(zoneinfo.ZoneInfo(name)).utcoffset()
        if off is not None:
            return -int(off.total_seconds() // 60)
    except Exception:
        return None
    return None


@register(PLUGIN_NAME, "白龙娘", "给机器人一副真的身体：饱食、水分、精力、情绪、体温、疼痛、周期", VERSION)
class PhysioPlugin(Star):
    def __init__(self, context: Context, config: "AstrBotConfig" = None):
        super().__init__(context)
        self.config = config if config is not None else {}
        self._dir = _data_dir()
        self._states: dict[str, dict] = {}
        self._last_hits: dict[str, dict] = {}
        self._last_text: dict[str, tuple] = {}
        self._last_save: dict[str, float] = {}
        self._dirty: set[str] = set()
        self._narrate_at: dict[str, float] = {}
        self._narrate_cache: dict[str, tuple] = {}
        self._history: dict[str, list] = {}
        logger.info(f"[physio] 数据目录 {self._dir}")
        self._register_web_apis(context)

    # ── 配置读取 ──────────────────────────────────────────

    def _cfg(self, key: str, default):
        cfg = getattr(self, "config", None)
        if cfg is None:
            return default
        try:
            v = cfg.get(key, default)
        except Exception:
            return default
        return default if v is None else v

    def _cfg_bool(self, key: str, default: bool = True) -> bool:
        v = self._cfg(key, default)
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() in ("1", "true", "yes", "on")
        return bool(v)

    def _cfg_int(self, key: str, default: int, lo: Optional[int] = None, hi: Optional[int] = None) -> int:
        try:
            v = int(self._cfg(key, default))
        except Exception:
            v = default
        if lo is not None:
            v = max(lo, v)
        if hi is not None:
            v = min(hi, v)
        return v

    def _cfg_str(self, key: str, default: str = "") -> str:
        v = self._cfg(key, default)
        return str(v).strip() if v is not None else default

    def _apply_config(self, s: dict) -> None:
        clock = s.setdefault("clock", {})
        tz = self._cfg_str("timezone", "")
        if tz:
            off = _tz_offset_min(tz)
            if off is not None:
                clock["tzOffsetMinutes"] = off
        # 只有配置值变化时才覆盖，避免把 clock 动作手动关掉的生物钟又打开。
        cur = self._cfg_bool("auto_sleep", True)
        if clock.get("autoFromConfig") != cur:
            clock["auto"] = cur
            clock["autoFromConfig"] = cur
        # 自动生病默认关，交给模型判断；这里把配置落到 state，engine 才能看见。
        s["autoSick"] = self._cfg_bool("auto_sick", False)

    def _history_limit(self) -> int:
        return self._cfg_int("event_history_limit", 40, 10, 200)

    def _r18(self) -> bool:
        return self._cfg_bool("enable_r18", True)

    def _rules(self) -> list:
        raw = self._cfg_str("keyword_rules", "")
        if not raw:
            return DEFAULT_RULES
        try:
            data = json.loads(raw)
        except Exception:
            logger.warning("[physio] keyword_rules 不是合法 JSON，回退内置关键词表")
            return DEFAULT_RULES
        if not isinstance(data, list):
            return DEFAULT_RULES
        out = []
        for r in data:
            if not isinstance(r, dict):
                continue
            action = str(r.get("action") or "").strip()
            words = r.get("words")
            if not action or not isinstance(words, list):
                continue
            clean = [str(w).strip() for w in words if str(w).strip()]
            if not clean:
                continue
            raw_cd = r.get("cooldown")
            if raw_cd is None or raw_cd == "":
                cooldown = 60
            else:
                try:
                    cooldown = int(raw_cd)
                except Exception:
                    cooldown = 60
            out.append({
                "id": str(r.get("id") or action),
                "label": str(r.get("label") or action),
                "action": action,
                "cooldown": max(0, cooldown),
                "words": clean,
            })
        return out or DEFAULT_RULES

    # ── 状态存取 ──────────────────────────────────────────

    def _file(self, key: str) -> str:
        safe = re.sub(r"[^\w.-]", "_", str(key or "default")).strip(".")[:80] or "default"
        return os.path.join(self._dir, safe + ".json")

    def _state(self, event: AstrMessageEvent) -> dict:
        key = _session_key(event)
        s = self._states.get(key)
        if s is None:
            s = load(self._file(key))
            self._states[key] = s
            self._trim_cache()
        self._apply_config(s)
        return s

    def _trim_cache(self) -> None:
        """会话和关键词缓存都有上限，长期运行不无限涨。"""
        while len(self._states) > 200:
            old_key = next(iter(self._states))
            old = self._states.pop(old_key)
            try:
                save(self._file(old_key), old)
            except Exception:
                pass
        for bucket in (self._last_text, self._last_hits, self._narrate_at,
                       self._narrate_cache, self._history):
            while len(bucket) > 400:
                bucket.pop(next(iter(bucket)), None)

    def _persist(self, event: AstrMessageEvent) -> None:
        key = _session_key(event)
        s = self._states.get(key)
        if s is None:
            return
        now = time.monotonic()
        # 一秒内合并写盘，避免每轮消息都同步落一次 JSON。
        if now - self._last_save.get(key, 0.0) < 1.0:
            if key not in self._dirty:
                self._dirty.add(key)
                try:
                    asyncio.get_running_loop().call_later(1.0, self._flush_one, key)
                except Exception:
                    pass
            return
        self._write(key, s)

    def _write(self, key: str, s: dict) -> None:
        self._last_save[key] = time.monotonic()
        self._dirty.discard(key)
        r = save(self._file(key), s)
        if not r.get("ok"):
            logger.warning(f"[physio] 落盘失败: {r.get('error')}")

    def _flush_one(self, key: str) -> None:
        s = self._states.get(key)
        if s is None:
            self._dirty.discard(key)
            return
        self._write(key, s)

    # ── WebUI 面板后端 ────────────────────────────────────

    def _register_web_apis(self, context: Context) -> None:
        try:
            context.register_web_api(
                f"/{PLUGIN_NAME}/state", self.api_state, ["GET"], "读取生理状态"
            )
            context.register_web_api(
                f"/{PLUGIN_NAME}/act", self.api_act, ["POST"], "执行生理动作"
            )
            context.register_web_api(
                f"/{PLUGIN_NAME}/sessions", self.api_sessions, ["GET"], "列出会话"
            )
            context.register_web_api(
                f"/{PLUGIN_NAME}/session", self.api_delete_session, ["DELETE"], "删除会话"
            )
            context.register_web_api(
                f"/{PLUGIN_NAME}/reset", self.api_reset, ["POST"], "重置会话"
            )
            context.register_web_api(
                f"/{PLUGIN_NAME}/export", self.api_export, ["GET"], "导出会话"
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[physio] 注册 Web API 失败: {e}")

    def _sessions(self) -> list:
        out = []
        try:
            for name in os.listdir(self._dir):
                if name.endswith(".json"):
                    out.append(name[:-5])
        except Exception:
            pass
        return sorted(out)

    def _redact_events(self, evs) -> list:
        out = []
        for e in evs or []:
            if not isinstance(e, dict):
                continue
            if e.get("kind") in R18_EVENT_KINDS:
                continue
            e = dict(e)
            if e.get("kind") not in SAFE_NOTE_KINDS:
                e["note"] = ""
            out.append(e)
        return out

    def _redact_state(self, s: dict) -> dict:
        """R18 关闭时给整份 state 做脱敏副本，供导出使用。"""
        out = dict(s)
        for k in R18_KEYS:
            out.pop(k, None)
        out["events"] = self._redact_events(s.get("events"))
        senses = dict(s.get("senses") or {})
        senses["log"] = []
        env = dict(senses.get("env") or {})
        env["what"] = ""
        env["smell"] = ""
        senses["env"] = env
        out["senses"] = senses
        marks = out.get("marks")
        if isinstance(marks, list):
            out["marks"] = [m for m in marks if isinstance(m, dict)
                            and m.get("kind") not in ("hickey", "bite", "rope")]
        return out

    def _redact_snapshot(self, data: dict) -> dict:
        """R18 关闭时给面板快照做脱敏，保证 /state 也不泄露亲密状态。"""
        out = dict(data)
        out.pop("fluid", None)
        out.pop("intimacy", None)
        vals = dict(out.get("values") or {})
        for k in ("arousal", "libido", "tender"):
            vals.pop(k, None)
        out["values"] = vals
        ws = dict(out.get("words") or {})
        for k in ("arousal", "libido", "tender"):
            ws.pop(k, None)
        out["words"] = ws
        out["events"] = self._redact_events(out.get("events"))
        out["redacted"] = True
        return out

    def _snapshot(self, key: str) -> dict:
        s = self._states.get(key)
        if s is None:
            s = load(self._file(key))
            self._states[key] = s
        self._apply_config(s)
        now = int(time.time() * 1000)
        tick(s, now)
        d = describe(s, now, r18=self._r18())
        n = d["数值"]
        data = {
            "session": key,
            "config": {
                "refreshSeconds": self._cfg_int("panel_refresh_seconds", 15, 5, 300),
                "enableR18": self._r18(),
            },
            "clock": d["clock"],
            "asleep": d["asleep"],
            "headline": d["headline"],
            "feels": d["feels"],
            "illness": d["illnessLine"],
            "sickRisk": d.get("sickRisk"),
            "vitals": d.get("vitals"),
            "surface": d.get("surface"),
            "tips": d.get("tips"),
            "env": d["envLine"],
            "envTemp": (s.get("env") or {}).get("temp"),
            "cycle": d["cycleLine"],
            "cycleExtra": d["cycleExtra"],
            "sleep": d["sleepQualityLine"],
            "impression": d["impressionLine"],
            "moodBias": d["moodBias"],
            "moodBiasWord": d["moodBiasWord"],
            "painSources": d["painSources"],
            "fluid": d["fluid"],
            "intimacy": d["intimacy"],
            "events": list(reversed(s.get("events") or []))[:20],
            "values": {k: (round(v, 1) if k == "temp" else v) for k, v in n.items()},
            "words": d["词"],
        }
        if not self._r18():
            data = self._redact_snapshot(data)
        data["trend"] = self._trend(key, s, now, d)
        return data

    def _trend(self, key: str, s: dict, now: int, d: dict) -> dict:
        """面板用：最近 24 小时体温/心率（内存环形缓冲，不落盘）+ 7 天睡眠柱。"""
        buf = self._history.setdefault(key, [])
        if not buf or now - int(buf[-1].get("t") or 0) >= 5 * 60_000:
            v = d.get("vitals") or {}
            num = d.get("数值") or {}
            buf.append({"t": now, "temp": num.get("temp"), "hr": v.get("hr")})
        cutoff = now - 24 * 3_600_000
        while buf and int(buf[0].get("t") or 0) < cutoff:
            buf.pop(0)
        if len(buf) > 300:
            del buf[: len(buf) - 300]
        return {"points": list(buf), "sleep": self._sleep_bars(s, now)}

    def _sleep_bars(self, s: dict, now: int) -> list:
        """最近 7 个 24 小时桶里各睡了几小时，从 sleepLog + 当前睡眠现算。"""
        logs = []
        for e in s.get("sleepLog") or []:
            if not isinstance(e, dict):
                continue
            try:
                logs.append((float(e.get("from")), float(e.get("to"))))
            except (TypeError, ValueError):
                continue
        if s.get("sleepSince") is not None:
            try:
                logs.append((float(s.get("sleepSince")), float(now)))
            except (TypeError, ValueError):
                pass
        bars = []
        for i in range(7):
            a = now - (7 - i) * DAY
            b = a + DAY
            total = 0.0
            for frm, to in logs:
                lo = max(a, frm)
                hi = min(b, to)
                if hi > lo:
                    total += hi - lo
            bars.append({
                "label": "今天" if i == 6 else f"{7 - i - 1}天前",
                "hours": round(total / 3_600_000, 1),
            })
        return bars

    async def api_state(self, **kwargs):
        try:
            session = ""
            if web_request is not None:
                session = web_request.query.get("session", "") or ""
            if not session:
                keys = self._sessions()
                session = keys[0] if keys else "default"
            data = self._snapshot(session)
            if json_response:
                return json_response({"ok": True, "sessions": self._sessions(), "data": data})
            return {"ok": True, "sessions": self._sessions(), "data": data}
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[physio] 读状态失败: {e}")
            return {"ok": False, "error": str(e)}

    async def api_sessions(self, **kwargs):
        return {"ok": True, "sessions": self._sessions()}

    def _key_of(self, session: str) -> str:
        return os.path.basename(self._file(session))[:-5]

    async def api_delete_session(self, **kwargs):
        try:
            session = ""
            if web_request is not None:
                session = web_request.query.get("session", "") or ""
            if not session:
                return {"ok": False, "error": "缺少 session"}
            key = self._key_of(session)
            self._states.pop(key, None)
            path = self._file(key)
            for p in (path, path + ".bak"):
                if os.path.exists(p):
                    os.remove(p)
            return {"ok": True, "message": f"已删除 {key}", "sessions": self._sessions()}
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[physio] 删除会话失败: {e}")
            return {"ok": False, "error": str(e)}

    async def api_reset(self, **kwargs):
        try:
            payload = {}
            if web_request is not None:
                payload = await web_request.json(default={}) or {}
            session = str(payload.get("session") or "")
            if not session:
                return {"ok": False, "error": "缺少 session"}
            key = self._key_of(session)
            s = fresh(int(time.time() * 1000))
            self._apply_config(s)
            self._states[key] = s
            r = save(self._file(key), s)
            if not r.get("ok"):
                return {"ok": False, "error": r.get("error")}
            return {"ok": True, "message": f"已重置 {key}", "data": self._snapshot(key)}
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[physio] 重置会话失败: {e}")
            return {"ok": False, "error": str(e)}

    async def api_export(self, **kwargs):
        try:
            session = ""
            if web_request is not None:
                session = web_request.query.get("session", "") or ""
            if not session:
                return {"ok": False, "error": "缺少 session"}
            key = self._key_of(session)
            s = self._states.get(key)
            if s is None:
                s = load(self._file(key))
            state = s
            redacted = False
            if not self._r18():
                state = self._redact_state(s)
                redacted = True
            return {"ok": True, "session": key, "state": state, "redacted": redacted}
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[physio] 导出会话失败: {e}")
            return {"ok": False, "error": str(e)}

    async def api_act(self, **kwargs):
        try:
            payload = {}
            if web_request is not None:
                payload = await web_request.json(default={}) or {}
            session = str(payload.get("session") or "default")
            key = self._key_of(session)
            action = str(payload.get("action") or "status")
            if action in ("intimacy", "fill") and not self._r18():
                return {"ok": False, "error": "亲密类动作已被插件配置关闭"}
            s = self._states.get(key)
            if s is None:
                s = load(self._file(key))
                self._states[key] = s
            self._apply_config(s)
            now = int(time.time() * 1000)
            opts = {
                "now": now,
                "historyLimit": self._history_limit(),
                "note": payload.get("note") or "",
                "what": payload.get("what") or "",
                "eventKind": payload.get("kind") or "",
                "changes": payload.get("changes") if isinstance(payload.get("changes"), dict) else None,
                "level": payload.get("level"),
                "minutes": payload.get("minutes"),
                "setField": payload.get("field") or "",
                "setValue": payload.get("value"),
                "light": payload.get("light"),
                "noise": payload.get("noise"),
                "ambientTemp": payload.get("ambientTemp"),
                # 下面这些之前漏了，面板按钮不受影响，但 API 调用会丢
                "stage": payload.get("stage"),
                "arousal": payload.get("arousal"),
                "protectedFlag": payload.get("protected"),
                "amount": payload.get("amount"),
                "severity": payload.get("severity"),
                "days": payload.get("days"),
                "markKind": payload.get("markKind") or "",
                "markPos": payload.get("markPos") or "",
                "like": payload.get("like"),
                "sight": payload.get("sight") or "",
                "smell": payload.get("smell") or "",
                "taste": payload.get("taste") or "",
                "feel": payload.get("feel") or "",
                "source": "webui",
            }
            r = act(s, action, opts)
            save(self._file(key), s)
            text = r.get("text") or ""
            if action == "status" and r.get("ok") is not False:
                # engine 的 status 分支不产文本，补一句和工具返回一致的状态句
                d = describe(s, now, r18=self._r18())
                n = d["数值"]
                text = (
                    f"{d['headline']}。体温 {n['temp']}°C · 压力 {n['stress']} ·"
                    f" {d['illnessLine']}。{d['envLine']}。{d['cycleLine']}。"
                )
            return {
                "ok": r.get("ok") is not False,
                "message": text,
                "data": self._snapshot(key),
            }
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[physio] WebUI 动作失败: {e}")
            return {"ok": False, "error": str(e)}

    # ── 每轮身体播报 ──────────────────────────────────────

    # ── 体征旁白（独立模型，可关） ────────────────────────

    async def _llm_once(self, event: AstrMessageEvent, spec: str, prompt: str, system: str) -> str:
        """用指定的 provider 说一句话。spec 是 provider id，"" 表示当前会话默认。"""
        ctx = self.context
        pid = (spec or "").strip()
        if pid.lower() in ("default", "current", "默认"):
            pid = ""
        # 新接口：llm_generate(chat_provider_id, prompt, system_prompt) -> LLMResponse
        gen = getattr(ctx, "llm_generate", None)
        if callable(gen):
            try:
                resp = await gen(chat_provider_id=(pid or None), prompt=prompt, system_prompt=system)
                txt = getattr(resp, "completion_text", None) or getattr(resp, "text", None)
                if txt:
                    return str(txt)
            except Exception:
                pass
        # 旧接口兜底：get_using_provider(umo).text_chat(...)
        try:
            prov = None
            gup = getattr(ctx, "get_using_provider", None)
            if callable(gup):
                try:
                    prov = gup(event.unified_msg_origin)
                except TypeError:
                    prov = gup()
                if inspect.isawaitable(prov):
                    prov = await prov
            if prov is not None and hasattr(prov, "text_chat"):
                resp = await prov.text_chat(prompt=prompt, contexts=[], system_prompt=system)
                return str(getattr(resp, "completion_text", "") or "")
        except Exception:
            pass
        return ""

    def _narrate_scene(self, s: dict, now: int) -> str:
        """给旁白模型的场景一句话：她刚才在干嘛、有没有刚被人碰过、醒着睡着。"""
        from .physio.engine import EVENT_LABEL

        parts = []
        if s.get("sleepSince") is not None:
            parts.append("正睡着")
        last = s.get("last") or {}
        best = None
        for k, at in last.items():
            try:
                t = int(at or 0)
            except (TypeError, ValueError):
                continue
            age = (now - t) / 60_000.0
            if 0 <= age <= 30 and (best is None or t > best[1]):
                best = (k, t)
        if best:
            word = EVENT_LABEL.get(best[0], best[0])
            mins = max(1, int((now - best[1]) / 60_000))
            # 分钟数要分桶：签名带进缓存键，逐分钟变动会让旁白缓存永远命中不了
            if mins <= 3:
                parts.append(f"刚刚{word}")
            elif mins < 20:
                parts.append(f"十几分钟前{word}")
            else:
                parts.append(f"半小时内{word}")
        act = (s.get("activity") or {}).get("recent") or {}
        lvl = act.get("level")
        try:
            lvl = int(lvl or 0)
        except (TypeError, ValueError):
            lvl = 0
        if lvl >= 2:
            parts.append("在动来动去")
        return "，".join(parts[:3])

    async def _narrate_vitals(self, event: AstrMessageEvent, s: dict, now: int) -> str:
        """体征到了值得说一句的程度，就交给指定模型写一句旁白；失败返回空串。"""
        spec = self._cfg_str("vitals_narrator", "").strip()
        if not spec or spec.lower() in ("off", "none", "关", "false", "0"):
            return ""
        key = _session_key(event)
        v = vitals_of(s, now, r18=self._r18())
        if not worth_narrating(v):
            return ""
        scene = self._narrate_scene(s, now)
        # 同一体征+场景签名在缓存有效期内直接复用，省一次模型调用
        sig = (v.get("hrLevel"), v.get("breathLevel"), v.get("thermal"),
               scene, s.get("sleepSince") is not None)
        cached = self._narrate_cache.get(key)
        if cached and cached[0] == sig and now - cached[1] < 300_000:
            return cached[2]
        interval = self._cfg_int("vitals_narrator_interval", 45, 5, 600)
        if now - self._narrate_at.get(key, 0) < interval * 1000:
            return ""

        async def call(prompt: str, system: str) -> str:
            return await self._llm_once(event, spec, prompt, system)

        text = await narrate(v, call, scene=scene)
        if text:
            self._narrate_at[key] = now
            self._narrate_cache[key] = (sig, now, text)
        return text

    @filter.on_llm_request()
    async def inject_body(self, event: AstrMessageEvent, req: "ProviderRequest"):
        if not self._cfg_bool("enable_prompt_injection", True):
            return
        try:
            s = self._state(event)
            now_ms = int(time.time() * 1000)
            tick(s, now_ms)
            text = prompt_text(s, now_ms, r18=self._r18())
            # 独立旁白：交给（可单独配置的）模型把体征说成一句人话。
            try:
                note = await self._narrate_vitals(event, s, now_ms)
                if note:
                    text = text + "\n体征旁白（另一模型据体征写的，可顺着用）：" + note
            except Exception:
                pass
            target = self._cfg_str("injection_target", "both").strip().lower()
            if target not in ("system", "part", "both"):
                target = "both"
            if target in ("system", "both"):
                base = getattr(req, "system_prompt", "") or ""
                req.system_prompt = (base + "\n\n" + text) if base else text
            # 有些版本 on_llm_request 之后还会被人格覆盖，额外塞一份到用户内容里兜底。
            # 用临时 TextPart，不写进会话历史；旧版没有这个字段就跳过。
            parts = getattr(req, "extra_user_content_parts", None) if target in ("part", "both") else None
            if isinstance(parts, list):
                try:
                    from astrbot.core.agent.message import TextPart

                    part = TextPart(text=text)
                    mark = getattr(part, "mark_as_temp", None)
                    if callable(mark):
                        part = mark()
                    parts.append(part)
                except Exception:
                    pass
            self._persist(event)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[physio] 注入身体失败: {e}")

    # ── 关键词自动反应 ────────────────────────────────────

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_message(self, event: AstrMessageEvent):
        if not self._cfg_bool("enable_keyword", True):
            return
        try:
            text = getattr(event, "message_str", "") or ""
            if not text:
                return
            key = _session_key(event)
            now = int(time.time() * 1000)
            prev = self._last_text.get(key)
            if prev and prev[0] == text and now - prev[1] < 3000:
                return
            self._last_text[key] = (text, now)

            hits = match_rules(text, self._rules(), now, self._last_hits.setdefault(key, {}))
            if not hits:
                return
            s = self._state(event)
            for hit in hits:
                if hit["cooled"]:
                    continue
                rule = hit["rule"]
                if rule["action"] in ("intimacy", "fill") and not self._r18():
                    continue
                r = act(s, rule["action"], {
                    "now": now,
                    "historyLimit": self._history_limit(),
                    "source": "keyword",
                })
                if r.get("ok") is False:
                    continue
                self._last_hits[key][rule["id"]] = now
                self._persist(event)
                return
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[physio] 关键词处理失败: {e}")

    # ── 工具 ──────────────────────────────────────────────

    @filter.llm_tool(name="physio")
    async def physio(
        self,
        event: AstrMessageEvent,
        action: str,
        kind: str = "",
        what: str = "",
        changes: Optional[dict] = None,
        note: str = "",
        minutes: int = 0,
        level: int = 0,
        field: str = "",
        value: float = 0,
        stage: int = -1,
        arousal: float = -1,
        protected: Optional[bool] = None,
        amount: float = 0,
        severity: float = -1,
        days: int = 0,
        mark_kind: str = "",
        mark_where: str = "",
        light: str = "",
        noise: str = "",
        ambient_temp: float = -999,
    ):
        """查看或改变你自己的生理状态。

        action=status 只看；eat/drink/coffee/sleep/wake/relax/pet/painkiller/heat/period/
        conceive/birth/protect/test/clean/fill/cry/laugh/vomit 是固定动作；sick 是主动生病，
        kind 传 cold/gastro/migraine/hangover 选病种，severity 给多重、days 给几天——
        什么时候病、病多重、病几天，都由你自己判断，插件不会替你抽签；
        event 是通用事件，用于吃药、吃东西、受伤、闻到气味这类需要你自己判断的事。

        Args:
            action(string): 要做什么。status 查看 / eat 吃 / drink 喝 / coffee 咖啡 / medicine 吃药 / activity 活动 / toilet 厕所 / env 改环境 / sleep 睡 / wake 醒 / relax 摸鱼 / pet 被摸头 / painkiller 止痛药 / heat 热水袋 / period 记月经 / conceive 备孕 / birth 生产 / protect 换避孕方式 / test 验孕 / intimacy 亲密 / sense 感官 / set 改数值 / event 通用事件 / clean 清理 / fill 灌入 / cry 哭 / laugh 笑 / vomit 呕吐 / sick 生病 / shower 洗澡 / brush 刷牙 / mark 留痕
            kind(string): event 用。类别：eat 吃 / drink 喝 / medicine 吃药 / injury 受伤 / sense 感官 / activity 活动 / other 其他。sick 动作也用 kind 指定病种：cold 感冒 / gastro 肠胃炎 / migraine 偏头痛 / hangover 宿醉
            what(string): event 用。发生了什么，例如「一碗牛肉面」「扭到脚踝」「布洛芬」
            changes(object): event 用。这件事让身体加减多少，例如 {"sat": 28, "hyd": 8}。只写增量；不传就按类别取平均
            note(string): 一句话细节，例如「汤很烫」
            minutes(number): sleep 睡多久（分钟），默认 240
            level(number): activity 用。1 轻 / 2 中 / 3 剧烈
            field(string): set 用。要改的字段：sat/hyd/energy/mood/drowsy/cramps/tender/libido/nausea/arousal/temp/stress/joy/anger/sadness/fear
            value(number): set 用。目标值
            stage(number): intimacy 用。0 没开始 / 1 调情 / 2 前戏 / 3 性交中 / 4 到了 / 5 事后
            arousal(number): intimacy 用。唤起 0-100
            protected(boolean): intimacy 用。这一回有没有做措施
            amount(number): fill 用。灌进来多少
            severity(number): sick 用。刚病倒时有多种（1-100），不传默认 8
            days(number): sick 用。大概病几天（1-30），不传按病种模板随机
            mark_kind(string): mark 用。痕迹种类：hickey 吻痕 / bite 咬痕 / scratch 抓痕 / bruise 淤青 / lip 嘴唇破了 / rope 勒痕 / other 其他
            mark_where(string): mark 用。落在哪：neck 脖子 / clavicle 锁骨 / shoulder 肩 / back 背 / waist 腰 / thigh 大腿 / wrist 手腕；不传按种类默认
            light(string): env 用。bright / normal / dark
            noise(string): env 用。quiet / normal / loud
            ambient_temp(number): env 用。环境温度 °C
        """
        s = self._state(event)
        now = int(time.time() * 1000)

        if action in ("intimacy", "fill") and not self._r18():
            return "亲密类动作已被插件配置关闭。"

        if action == "status":
            tick(s, now)
            self._persist(event)
            d = describe(s, now, r18=self._r18())
            n = d["数值"]
            return (
                f"{d['headline']}。体温 {n['temp']}°C（{d['词']['temp']}）· 压力 {n['stress']}"
                f"（{d['词']['stress']}）· 喜怒哀惧 {n['joy']}/{n['anger']}/{n['sadness']}/{n['fear']}。"
                f"胃 {n['gut']} · 膀胱 {n['bladder']} · 注意力 {n['focus']} · 疼痛 {n['pain']} · 酸痛 {n['soreness']}。"
                f"{d['illnessLine']}。{d['envLine']}。{d['cycleLine']}。"
            )

        if isinstance(changes, str):
            try:
                changes = json.loads(changes)
            except Exception:
                changes = None

        opts = {
            "now": now,
            "historyLimit": self._history_limit(),
            "note": note,
            "what": what,
            "changes": changes if isinstance(changes, dict) else None,
            "eventKind": kind,
            "minutes": minutes or None,
            "level": level or None,
            "setField": field,
            "setValue": value,
            "stage": stage if stage >= 0 else None,
            "arousal": arousal if arousal >= 0 else None,
            "protectedFlag": protected,
            "amount": amount or None,
            "severity": severity if severity >= 0 else None,
            "days": days or None,
            "markKind": mark_kind or "",
            "markPos": mark_where or "",
            "light": light or None,
            "noise": noise or None,
            "ambientTemp": ambient_temp if ambient_temp > -100 else None,
            "source": "tool",
        }
        r = act(s, action, opts)
        self._persist(event)
        if r.get("ok") is False:
            return r.get("text") or "没做成"
        d = describe(s, now, r18=self._r18())
        return f"{r.get('text')}。现在：{d['headline']}"

    # ── 收尾 ──────────────────────────────────────────────

    async def terminate(self):
        for key in list(self._dirty):
            self._flush_one(key)
        for key, s in list(self._states.items()):
            save(self._file(key), s)
        self._states.clear()
