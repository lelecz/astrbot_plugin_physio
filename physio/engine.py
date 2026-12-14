"""生理状态引擎（Python 版，对齐 local-physio v0.22.2 的 v8 状态）。

移植自 JS 的 body.js：数值、耦合、派生值、状态机全部保留；
去掉的只有 dsh 专属的东西（面板、状态条、UI 开关）。
"""

from __future__ import annotations

import json
import math
import os
import random
import time

from .vitals import vitals_of, vitals_line
from .surface import surface_of, surface_line, tips_of, MARK_KINDS, MARK_POS, MARK_POS_DEFAULT
from typing import Any, Optional

HOUR = 3_600_000
DAY = 86_400_000

KEYS = [
    "sat", "hyd", "energy", "mood", "drowsy", "cramps", "tender", "libido",
    "nausea", "arousal", "temp", "stress", "joy", "anger", "sadness", "fear",
    "immunity", "gut", "bladder", "focus", "pain", "soreness",
]

LABELS = {
    "sat": "饱食", "hyd": "水分", "energy": "精力", "mood": "心情", "drowsy": "困意",
    "cramps": "痛经", "tender": "胀痛", "libido": "性欲", "nausea": "孕吐",
    "temp": "体温", "stress": "压力", "joy": "喜悦", "anger": "愤怒",
    "sadness": "悲伤", "fear": "恐惧", "immunity": "免疫力", "gut": "胃内容物",
    "bladder": "膀胱", "focus": "注意力", "pain": "疼痛", "soreness": "酸痛",
    "gutWater": "胃内水",
}

STAGE_WORD = ["没开始", "调情", "前戏", "性交中", "高潮", "事后"]
STAGE_DESC = {
    0: "还没开始——只是日常的靠近。",
    1: "调情：话开始变软，身体先醒，唤起慢慢往上爬。",
    2: "前戏：手和嘴都上来了，呼吸变重，唤起冲得很快。",
    3: "性交中：进去了，节奏最密的时候，唤起顶在高位。",
    4: "高潮：到了，身体猛地一紧再松开，唤起立刻掉一大截。",
    5: "事后：贴着缓一缓，心跳慢慢落回去，唤起一点点退。",
}
STAGE_TIMEOUT_MIN = {0: 0, 1: 45, 2: 45, 3: 20, 4: 20, 5: 10}

CONTRACEPTION = {
    "none": {"word": "没避孕", "fail": 1.0},
    "withdrawal": {"word": "体外", "fail": 0.22},
    "condom": {"word": "避孕套", "fail": 0.02},
    "pill": {"word": "短效药", "fail": 0.007},
    "iud": {"word": "节育环", "fail": 0.002},
}
CONTRA_ORDER = ["none", "withdrawal", "condom", "pill", "iud"]

FLUID_ZONES = [
    {"from": 0, "word": "清爽", "line": "里面干干净净的，没什么感觉"},
    {"from": 8, "word": "有点湿", "line": "里面还留着一点，走动时有点异样"},
    {"from": 30, "word": "还热着", "line": "里面还热着，微微发胀"},
    {"from": 60, "word": "撑得发酸", "line": "撑得发酸，动一下就有东西往下淌"},
    {"from": 85, "word": "溢出来了", "line": "太多了，顺着腿根往下流，得处理一下"},
]

TABLE = {
    "sat": [["饿得发慌", "bad"], ["很饿", "bad"], ["有点饿", "warn"], ["刚好吃饱", "good"], ["吃得有点撑", "warn"]],
    "hyd": [["嗓子干得疼", "bad"], ["很渴", "bad"], ["有点口干", "warn"], ["不渴", "good"], ["水分充足", "good"]],
    "energy": [["几乎没力气", "bad"], ["很累", "bad"], ["有点乏", "warn"], ["有力气", "good"], ["精神很好", "good"]],
    "mood": [["糟透了", "bad"], ["低落", "bad"], ["一般", "warn"], ["还不错", "good"], ["挺高兴", "good"]],
    "drowsy": [["完全清醒", "good"], ["有点犯困", "info"], ["犯困", "warn"], ["很困", "warn"], ["撑不住了", "bad"]],
    "cramps": [["不疼", "good"], ["隐隐坠着", "info"], ["有点绞", "warn"], ["疼得直不起腰", "bad"], ["疼得冒冷汗", "bad"]],
    "libido": [["一点兴致都没有", "muted"], ["兴致不高", "muted"], ["一般", "info"], ["有点想要", "warn"], ["很想要", "warn"]],
    "nausea": [["不恶心", "good"], ["有点反胃", "info"], ["恶心", "warn"], ["很想吐", "bad"], ["吐得没力气", "bad"]],
    "arousal": [["一点没起来", "muted"], ["有点心浮", "info"], ["身上发烫", "warn"], ["呼吸乱了", "warn"], ["快撑不住", "bad"]],
    "tender": [["没感觉", "good"], ["有点发沉", "info"], ["胀胀的", "info"], ["一碰就疼", "warn"], ["涨得发硬", "bad"]],
}
CUTS = {
    "sat": [10, 25, 45, 80], "hyd": [10, 25, 45, 70], "energy": [10, 25, 45, 70],
    "mood": [10, 25, 45, 70], "drowsy": [10, 25, 45, 70], "cramps": [8, 25, 45, 70],
    "tender": [8, 25, 45, 70], "libido": [10, 25, 50, 75], "nausea": [8, 25, 45, 70],
    "arousal": [10, 25, 50, 78],
}

MOOD_BIAS_FLOOR = -6.0
MOOD_BIAS_RATE = 0.024
MOOD_BIAS_MIN = -10.0
MOOD_BIAS_MAX = 8.0

MOOD_WEIGHTS = {
    "eat": 1.6, "drink": 0.5, "coffee": 0.4, "relax": 1.2, "pet": 2.4,
    "painkiller": 0.6, "heat": 0.6, "praise": 3.2, "clean": 1.4, "sleep": 2.0,
    "intimacy": 1.0, "keep_sleeping": 0.4, "scold": -4.0, "period": -4.5,
    "fill": -1.2, "wake": -0.2, "activity": 1.4, "toilet": 0.8, "medicine": 0.6,
    "cry": -2.5, "laugh": 2.0, "vomit": -2.0, "sick": -3.0,
}

EVENT_LABEL = {
    "eat": "吃东西", "drink": "喝水", "coffee": "咖啡", "sleep": "睡下", "wake": "醒来",
    "keep_sleeping": "接着睡", "relax": "摸鱼", "pet": "被摸头", "painkiller": "止痛药",
    "heat": "热水袋", "period": "月经开始", "protect": "换避孕方式", "test": "验孕",
    "conceive": "备孕", "birth": "生产", "sense": "记了感官", "taste": "记了感官",
    "smell": "记了感官", "praise": "被夸", "scold": "被凶", "set": "改了数值",
    "intimacy": "亲密", "clock": "生物钟", "fill": "灌进来一些", "clean": "清理",
    "medicine": "吃药", "activity": "活动", "toilet": "去厕所", "env": "换环境",
    "cry": "哭", "laugh": "笑", "vomit": "呕吐", "sick": "生病",
    "shower": "洗澡", "brush": "刷牙", "mark": "留下痕迹",
}

KIND_WORD = {
    "eat": "投喂", "drink": "递水", "coffee": "咖啡", "medicine": "吃药", "pet": "摸头",
    "praise": "夸", "scold": "凶", "painkiller": "止痛药", "heat": "热水袋",
    "intimacy": "亲密", "sense": "感官", "test": "验孕", "period": "记月经",
    "shower": "洗澡", "brush": "刷牙", "mark": "痕迹",
}

DEFAULT_TZ_OFFSET_MIN = -480
DEFAULT_SLEEP_MINUTES = 240
NO_WAKE_KINDS = {"sleep", "wake", "keep_sleeping", "set", "status"}

COLD_STAGE = {
    "latent": {"word": "潜伏期", "severity": 8, "contagious": 0.4},
    "onset": {"word": "发病", "severity": 45, "contagious": 1.0},
    "peak": {"word": "最重的时候", "severity": 74, "contagious": 1.0},
    "recovery": {"word": "在好转", "severity": 24, "contagious": 0.3},
}

GASTRO_STAGE = {
    "latent": {"word": "有点反胃", "severity": 10},
    "onset": {"word": "开始闹肚子", "severity": 50},
    "peak": {"word": "跑厕所最凶的时候", "severity": 80},
    "recovery": {"word": "缓过来了", "severity": 22},
}

MIGRAINE_STAGE = {
    "latent": {"word": "有点发闷", "severity": 12},
    "onset": {"word": "开始跳着疼", "severity": 55},
    "peak": {"word": "疼得怕光", "severity": 88},
    "recovery": {"word": "慢慢退下去", "severity": 25},
}

HANGOVER_STAGE = {
    "latent": {"word": "刚醒还晕", "severity": 18},
    "onset": {"word": "头胀口干", "severity": 58},
    "peak": {"word": "最难受的时候", "severity": 82},
    "recovery": {"word": "缓过来一点", "severity": 30},
}

# 每种病的模板：阶段表、病程天数范围、是否发烧、身上的感觉。
DISEASES = {
    "cold": {"label": "感冒", "stages": COLD_STAGE, "days": (3, 7), "fever": True,
             "feel": "鼻子有点堵，身上乏"},
    "gastro": {"label": "肠胃炎", "stages": GASTRO_STAGE, "days": (1, 3), "fever": True,
               "feel": "肚子里绞着，一阵阵反胃"},
    "migraine": {"label": "偏头痛", "stages": MIGRAINE_STAGE, "days": (1, 2), "fever": False,
                 "feel": "太阳穴一跳一跳地疼，怕光"},
    "hangover": {"label": "宿醉", "stages": HANGOVER_STAGE, "days": (1, 1), "fever": False,
                 "feel": "头又胀又晕，嘴里发苦"},
}

# 中文别名表：模型传中文时归一成英文 key，避免静默落到默认分支。
DISEASE_ALIASES = {"感冒": "cold", "肠胃炎": "gastro", "偏头痛": "migraine", "宿醉": "hangover"}
MARK_KIND_ALIASES = {
    "吻痕": "hickey", "咬痕": "bite", "咬": "bite", "抓痕": "scratch", "抓伤": "scratch",
    "淤青": "bruise", "淤": "bruise", "淤青印": "bruise", "嘴唇": "lip", "嘴唇破了": "lip",
    "咬破的嘴唇": "lip", "勒痕": "rope", "痕迹": "other", "其他": "other",
}
MARK_POS_ALIASES = {
    "脖子": "neck", "颈": "neck", "锁骨": "clavicle", "肩": "shoulder", "肩膀": "shoulder",
    "肩头": "shoulder", "背": "back", "背上": "back", "腰": "waist", "腰侧": "waist",
    "大腿": "thigh", "手腕": "wrist", "腕": "wrist",
}


# ── 基础工具 ──────────────────────────────────────────────

def _num(v: Any, default: float = 0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def clamp(v: Any, lo: float = 0.0, hi: float = 100.0) -> float:
    f = _num(v, lo)
    return min(hi, max(lo, f))


def rnd(v: Any, lo: float = 0, hi: float = 100) -> int:
    return int(round(clamp(v, lo, hi)))


def _finite(v: Any) -> bool:
    try:
        return math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def _dict_list(v, limit: int = 0) -> list:
    """把存档里的列表字段收成 list[dict]，防止脏数据把下游遍历/渲染弄崩。"""
    if not isinstance(v, list):
        return []
    out = [x for x in v if isinstance(x, dict)]
    return out[-limit:] if limit > 0 else out


def _bucket(key: str, v: float) -> int:
    cuts = CUTS.get(key, CUTS["sat"])
    i = 0
    while i < len(cuts) and v >= cuts[i]:
        i += 1
    return i


def word(key: str, v: float) -> tuple[str, str]:
    table = TABLE.get(key, TABLE["sat"])
    return tuple(table[_bucket(key, v)])


def kind_word(kind: str) -> str:
    return KIND_WORD.get(kind, kind)


def fluid_zone(pct: float) -> dict:
    z = FLUID_ZONES[0]
    for cand in FLUID_ZONES:
        if pct >= cand["from"]:
            z = cand
    return z


def ago(now: int, at: Any) -> str:
    if at is None or not _finite(at):
        return ""
    mins = int(round((now - int(at)) / 60_000))
    if mins < 1:
        return "刚"
    if mins < 60:
        return f"{mins} 分钟前"
    h = mins // 60
    if h < 24:
        return f"{h} 小时{str(mins % 60) + ' 分' if mins % 60 else ''}前"
    return f"{h // 24} 天前"


def hm(ms: float) -> str:
    mins = max(0, int(round(ms / 60_000)))
    h = mins // 60
    return f"{h} 小时 {mins % 60} 分" if h > 0 else f"{mins} 分钟"


def detect_tz_offset_min() -> int:
    """返回 UTC−本地 的分钟数（东八区 = -480），local_of 用 ts - offset。

    优先看 TZ；TZ=UTC 或未设置时跟随系统本地时区，不再硬回退东八区。
    想固定东八区，部署时设 TZ=Asia/Shanghai 即可。
    """
    from datetime import datetime
    tz = os.environ.get("TZ", "")
    if tz and tz.upper() not in ("UTC", "GMT", "ETC/UTC", "ETC/GMT"):
        try:
            import zoneinfo
            off = datetime.now(zoneinfo.ZoneInfo(tz)).utcoffset()
            if off is not None:
                return -int(off.total_seconds() // 60)
        except Exception:
            pass
    try:
        off = datetime.now().astimezone().utcoffset()
        if off is not None:
            return -int(off.total_seconds() // 60)
    except Exception:
        pass
    return 0  # 实在取不到就按 UTC，不再假装东八区


# ── 状态 ──────────────────────────────────────────────────

def fresh(now: Optional[int] = None) -> dict:
    now = int(now or time.time() * 1000)
    return {
        "v": 8,
        "born": now,
        "updated": now,
        "sat": 72.0, "hyd": 68.0, "energy": 63.0, "mood": 64.0, "drowsy": 24.0,
        "cramps": 0.0, "tender": 4.0, "libido": 48.0, "nausea": 0.0, "arousal": 18.0,
        "temp": 36.5, "tempTarget": 36.5, "stress": 0.0, "stressEvents": [],
        "joy": 64.0, "anger": 0.0, "sadness": 0.0, "fear": 0.0,
        "immunity": 85.0,
        "gut": 70.0, "gutWater": 0.0, "bladder": 12.0, "focus": 85.0,
        "pain": 0.0, "soreness": 0.0,
        "caffeine": {"level": 0.0, "at": None},
        "relief": {"amount": 0.0, "until": None},
        "env": {"light": "normal", "noise": "normal", "temp": 22.0},
        "basalTemp": 36.5,
        "activity": {"level": 0, "at": None, "recent": None},
        "profile": {
            "cycleBase": 28, "tempBase": 36.5, "sleepNeed": 8.0, "metabolism": 1.0,
            "stressSensitivity": 1.0, "caffeineSensitivity": 1.0, "painSensitivity": 1.0,
            "ambientTemp": 22.0,
        },
        "archive": {"firsts": {}, "impressions": []},
        "stage": 0, "stageAt": None, "peakAt": None, "overPeak": 0,
        "senses": {"log": [], "env": {"what": "", "smell": "", "at": None}},
        "fluid": {"load": 0.0, "cap": 200.0, "at": None, "total": 0},
        "events": [],
        "moodBias": 0.0,
        "intimacy": {
            "count": 0, "climax": 0, "lastAt": None, "note": "",
            "startedAt": None, "protected": None, "settled": False, "endedAt": None,
        },
        "sleepSince": None, "sleepUntil": None, "sleepSource": None, "sleepPending": [],
        "sleepLog": [], "lastSleepMs": 0,
        "sleepQuality": None, "sleepWakes": 0, "sleepChance": 0.0,
        "lastSleepQuality": None, "lastSleepWakes": 0,
        "awakeSince": now,
        "clock": {
            "bedHour": 1, "bedMinute": 0, "wakeHour": 8, "wakeMinute": 0, "auto": True,
            "sleepMinutes": 240, "napMinutes": 25, "lightSleepMinutes": 0,
            "tzOffsetMinutes": detect_tz_offset_min(),
        },
        "cycle": {"startAt": now - 7 * DAY, "length": 28, "periodDays": 5, "history": []},
        "pregnant": None, "postpartum": None, "lactating": None,
        "contraception": "none",
        "sick": None,
        "lastColdCheck": now,
        "lastWash": now - 5 * HOUR,
        "lastBrush": now - 2 * HOUR,
        "marks": [],
        "last": {
            "eat": None, "drink": None, "coffee": None, "sleep": None, "relax": None,
            "pet": None, "praise": None, "heat": None, "painkiller": None, "period": None,
            "conceive": None, "birth": None, "medicine": None, "activity": None,
            "toilet": None, "event": None, "shower": None, "brush": None,
            "mark": None, "cry": None, "laugh": None, "vomit": None, "sick": None,
        },
        "total": {
            "eat": 0, "drink": 0, "coffee": 0, "sleep": 0, "relax": 0, "pet": 0,
            "praise": 0, "heat": 0, "painkiller": 0, "period": 0, "conceive": 0,
            "birth": 0, "test": 0, "medicine": 0, "activity": 0, "toilet": 0,
            "event": 0, "shower": 0, "brush": 0, "mark": 0,
            "cry": 0, "laugh": 0, "vomit": 0, "sick": 0,
        },
    }


def migrate(raw: dict, now: Optional[int] = None) -> dict:
    now = int(now or time.time() * 1000)
    base = fresh(now)
    if not isinstance(raw, dict):
        return base
    for k, v in raw.items():
        if k in ("profile", "env", "clock", "cycle", "senses", "fluid", "intimacy",
                 "archive", "caffeine", "relief", "activity"):
            if isinstance(v, dict) and isinstance(base.get(k), dict):
                base[k].update(v)
        elif k in ("last", "total"):
            if isinstance(v, dict) and isinstance(base.get(k), dict):
                base[k].update(v)
        else:
            base[k] = v
    for k in KEYS:
        if not _finite(base.get(k)):
            base[k] = 85.0 if k == "immunity" else 36.5 if k == "temp" else 0.0
    # 列表字段兜底：存档被手改坏或旧版本残留时，这些列表会被直接遍历/渲染，
    # 混进字符串或 None 会让面板读取和 prompt 拼装直接抛异常。
    base["events"] = _dict_list(base.get("events"), 400)
    base["sleepPending"] = _dict_list(base.get("sleepPending"), 5)
    base["sleepLog"] = _dict_list(base.get("sleepLog"), 60)
    base["stressEvents"] = _dict_list(base.get("stressEvents"), 60)
    for _k, _lim in (("senses", 60), ("archive", 200)):
        _d = base.get(_k)
        if isinstance(_d, dict):
            _field = "log" if _k == "senses" else "impressions"
            _rows = _dict_list(_d.get(_field), _lim)
            if _field == "impressions":
                # 印象条目要拼成一句「最近印象比较深的：…」，缺 at/kind 的条目进去就会崩
                _rows = [r for r in _rows if _finite(r.get("at")) and isinstance(r.get("kind"), str)]
            _d[_field] = _rows
    _cyc = base.get("cycle")
    if isinstance(_cyc, dict):
        _h = _cyc.get("history")
        _cyc["history"] = [x for x in _h if _finite(x)] if isinstance(_h, list) else []
    # 体表相关的脏数据兜底
    if not isinstance(base.get("marks"), list):
        base["marks"] = []
    clean_marks = []
    for m in base["marks"]:
        if not isinstance(m, dict):
            continue
        at = _num(m.get("at"), 0)
        days = _num(m.get("days"), 0)
        until = _num(m.get("until"), 0)
        if not _finite(until) or until <= 0:
            # 缺了过期时间：能按 at+days 推就推，推不出来就直接判过期
            m["until"] = int(at + days * DAY) if at > 0 and days > 0 else int(now)
        clean_marks.append(m)
    base["marks"] = clean_marks[-8:]
    # 可选状态要么是 dict 要么是空。存档被手改坏（比如 "sick": "cold"）时，
    # 下游 disease_of / pregnancy_days 会直接 .get 崩掉，这里统一收成 None。
    for _k in ("sick", "pregnant", "postpartum", "lactating"):
        if base.get(_k) is not None and not isinstance(base.get(_k), dict):
            base[_k] = None
    _arc = base.get("archive")
    if isinstance(_arc, dict) and not isinstance(_arc.get("firsts"), dict):
        _arc["firsts"] = {}
    for k in ("lastWash", "lastBrush"):
        if not _finite(base.get(k)):
            base[k] = now
    base["v"] = 8
    return base


def load(path: str, now: Optional[int] = None) -> dict:
    now = int(now or time.time() * 1000)
    for cand in (path, path + ".bak"):
        try:
            with open(cand, "r", encoding="utf-8") as f:
                return migrate(json.load(f), now)
        except FileNotFoundError:
            continue
        except Exception:
            try:
                os.replace(cand, cand + ".corrupt")
            except Exception:
                pass
    return fresh(now)


def save(path: str, state: dict) -> dict:
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        if os.path.exists(path):
            try:
                os.replace(path, path + ".bak")
            except Exception:
                pass
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(tmp, path)
        return {"ok": True}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


# ── 周期 / 孕期 ────────────────────────────────────────────

PHASE_WORD = {"menstrual": "经期", "follicular": "卵泡期", "ovulation": "排卵期", "luteal": "黄体期"}


def next_length(history: list) -> int:
    recent = (history or [])[-6:]
    mean = sum(recent) / len(recent) if recent else 28
    jitter = (random.random() + random.random() + random.random() - 1.5) * 2
    return int(clamp(mean * 0.85 + 28 * 0.15 + jitter, 21, 35))


def next_period_days() -> int:
    return int(clamp(3 + random.random() * 4, 3, 7))


def cycle_paused(s: dict) -> bool:
    return s.get("pregnant") is not None or s.get("postpartum") is not None or s.get("lactating") is not None


def roll_cycle(s: dict, now: int) -> None:
    if cycle_paused(s):
        s["cycle"]["startAt"] = now
        return
    c = s["cycle"]
    guard = 0
    while now >= int(c["startAt"]) + int(c["length"]) * DAY and guard < 40:
        guard += 1
        c["startAt"] = int(c["startAt"]) + int(c["length"]) * DAY
        c["history"] = (list(c.get("history") or []) + [int(c["length"])])[-6:]
        c["length"] = next_length(c["history"])
        c["periodDays"] = next_period_days()
        s["last"]["period"] = c["startAt"]
        s["total"]["period"] = int(s["total"].get("period") or 0) + 1


def cycle_info(s: dict, now: Optional[int] = None) -> dict:
    now = int(now or time.time() * 1000)
    c = s.get("cycle") or {}
    ln = int(clamp(c.get("length") or 28, 21, 45))
    pdays = int(clamp(c.get("periodDays") or 5, 2, 10))
    start = _num(c.get("startAt"), now)
    day = max(1, int((now - start) // DAY) + 1)
    in_period = day <= pdays
    ovulation = max(pdays + 2, ln - 14)
    fertile = ovulation - 4 <= day <= ovulation + 1
    phase = "menstrual" if in_period else ("follicular" if day < ovulation - 4 else ("ovulation" if day <= ovulation + 1 else "luteal"))
    until_next = max(0, ln - day + 1)
    pms = (not in_period) and until_next <= 5
    flow = 0
    if in_period:
        flow = 4 if day <= 2 else 3 if day == 3 else 2 if day == 4 else 1
    return {
        "len": ln, "pdays": pdays, "day": day, "inPeriod": in_period, "fertile": fertile,
        "phase": phase, "phaseWord": PHASE_WORD[phase], "untilNext": until_next,
        "pms": pms, "flow": flow, "ovulation": ovulation, "paused": cycle_paused(s),
    }


def pregnancy_days(s: dict, now: int) -> Optional[int]:
    p = s.get("pregnant")
    if p is None:
        return None
    return max(0, int((now - int(p["sinceAt"])) // DAY))


def pregnancy_weeks(s: dict, now: int) -> Optional[int]:
    d = pregnancy_days(s, now)
    return None if d is None else max(0, (d + 14) // 7)


def postpartum_days(s: dict, now: int) -> Optional[int]:
    p = s.get("postpartum")
    return None if p is None else max(0, int((now - int(p["sinceAt"])) // DAY))


def lactation_weeks(s: dict, now: int) -> Optional[int]:
    p = s.get("lactating")
    return None if p is None else max(0, int((now - int(p["sinceAt"])) // (7 * DAY)))


def trimester(weeks: Optional[int]) -> Optional[str]:
    if weeks is None:
        return None
    return "第一孕期" if weeks < 14 else "第二孕期" if weeks < 28 else "第三孕期"


# ── 目标值 ────────────────────────────────────────────────

def local_of(ts: int, offset_min: int) -> dict:
    t = time.gmtime((ts - offset_min * 60_000) / 1000)
    return {"y": t.tm_year, "mo": t.tm_mon, "d": t.tm_mday, "h": t.tm_hour, "mi": t.tm_min}


def circadian(now: int, tz: int = DEFAULT_TZ_OFFSET_MIN) -> float:
    h = local_of(now, tz)["h"]
    if h >= 23 or h < 6:
        return 1.8
    if 6 <= h < 9:
        return 1.2
    if h in (13, 14):
        return 1.45
    return 1.0


def mood_target(s: dict, now: int) -> float:
    c = cycle_info(s, now)
    weeks = pregnancy_weeks(s, now)
    t = 60.0
    if _num(s["sat"]) < 25: t -= 12
    if _num(s["hyd"]) < 25: t -= 16
    if _num(s["energy"]) < 20: t -= 14
    if _num(s["drowsy"]) > 80: t -= 6
    if c["inPeriod"]: t -= 5
    if c["pms"]: t -= 9
    if _num(s["cramps"]) > 45: t -= 9
    if _num(s["nausea"]) > 45: t -= 8
    if _num(s["pain"]) > 35: t -= (_num(s["pain"]) - 35) * 0.4
    if weeks is not None:
        if weeks < 14: t -= 4
        if weeks >= 28: t -= 3
        if weeks >= 37: t -= 4
    if postpartum_days(s, now) is not None: t -= 5
    if lactation_weeks(s, now) is not None: t -= 2
    if _num(s["sat"]) > 50 and _num(s["hyd"]) > 50 and _num(s["energy"]) > 65 and _num(s["drowsy"]) < 45:
        t += 8
    return clamp(t, 0, 92)


def libido_target(s: dict, now: int) -> float:
    c = cycle_info(s, now)
    weeks = pregnancy_weeks(s, now)
    if weeks is not None:
        t = 26.0 if weeks < 14 else 58.0 if weeks < 28 else 20.0
    elif lactation_weeks(s, now) is not None:
        t = 32.0
    elif postpartum_days(s, now) is not None:
        t = 20.0
    elif c["inPeriod"]:
        t = 26.0
    elif c["phase"] == "ovulation":
        t = 82.0
    elif c["phase"] == "follicular":
        t = 58.0
    else:
        t = 38.0 if c["pms"] else 50.0
    if _num(s["energy"]) < 25: t -= 20
    if _num(s["drowsy"]) > 75: t -= 15
    if _num(s["cramps"]) > 50: t -= 15
    return clamp(t, 0, 100)


def cramps_target(s: dict, now: int) -> float:
    c = cycle_info(s, now)
    weeks = pregnancy_weeks(s, now)
    if weeks is not None:
        return 34.0 if weeks >= 32 else 20.0 if weeks >= 24 else 8.0
    pp = postpartum_days(s, now)
    if pp is not None:
        return 40.0 if pp <= 3 else 20.0 if pp <= 10 else 6.0
    if c["inPeriod"]:
        return 48.0 if c["day"] <= 2 else 28.0 if c["day"] == 3 else 12.0
    return 10.0 if c["pms"] else 0.0


def tender_target(s: dict, now: int) -> float:
    c = cycle_info(s, now)
    weeks = pregnancy_weeks(s, now)
    lact = lactation_weeks(s, now)
    if lact is not None: return 46.0
    if weeks is not None: return 32.0 if weeks >= 28 else 24.0 if weeks >= 14 else 40.0
    pp = postpartum_days(s, now)
    if pp is not None: return 55.0 if pp <= 7 else 30.0 if pp <= 21 else 8.0
    if c["inPeriod"]: return 34.0 if c["day"] <= 2 else 20.0
    if c["pms"]: return 52.0
    return 22.0 if c["phase"] == "luteal" else 4.0


def nausea_target(s: dict, now: int) -> float:
    weeks = pregnancy_weeks(s, now)
    if weeks is None:
        return 0.0
    if (s.get("pregnant") or {}).get("sick") is False:
        return 0.0
    if 6 <= weeks < 14: return 55.0
    if weeks < 28: return 12.0
    return 30.0


def profile_of(s: dict) -> dict:
    p = s.get("profile") or {}
    return {
        "cycleBase": clamp(_num(p.get("cycleBase"), 28), 21, 35),
        "tempBase": clamp(_num(p.get("tempBase"), 36.5), 35.5, 37.2),
        "sleepNeed": clamp(_num(p.get("sleepNeed"), 8), 5, 11),
        "metabolism": clamp(_num(p.get("metabolism"), 1), 0.7, 1.4),
        "stressSensitivity": clamp(_num(p.get("stressSensitivity"), 1), 0.5, 1.8),
        "caffeineSensitivity": clamp(_num(p.get("caffeineSensitivity"), 1), 0.5, 1.8),
        "painSensitivity": clamp(_num(p.get("painSensitivity"), 1), 0.5, 1.8),
        "ambientTemp": clamp(_num(p.get("ambientTemp"), 22), -20, 45),
    }


def sat_target_of(s: dict) -> float:
    gut = clamp(_num(s["gut"]))
    energy = clamp(_num(s["energy"]))
    t = gut * 0.95 + max(0, energy - 45) * 0.18
    stress = _num(s["stress"])
    if stress > 60:
        t -= (stress - 60) * 0.25   # 压力大没胃口，饱食感往下掉
    return clamp(t)


LIGHT_WORD = {"bright": "亮着", "normal": "正常", "dark": "很暗"}
NOISE_WORD = {"quiet": "很安静", "normal": "正常", "loud": "很吵"}

# 中文别名：模型不一定照着英文枚举传，认下来再归一化，别静默落错分支。
LIGHT_ALIASES = {"亮": "bright", "明亮": "bright", "正常": "normal", "暗": "dark", "黑暗": "dark", "很暗": "dark"}
NOISE_ALIASES = {"安静": "quiet", "正常": "normal", "吵": "loud", "很吵": "loud", "吵闹": "loud"}


def _norm_word(v: Any, aliases: dict, canonical: tuple) -> str:
    """小写、去空格后先查别名表，再认原始英文 key；都不认得返回空串。"""
    if not isinstance(v, str):
        return ""
    key = v.strip().lower()
    return aliases.get(key) or (key if key in canonical else "")


def env_of(s: dict) -> dict:
    e = s.get("env") or {}
    temp = _num(e.get("temp"), profile_of(s)["ambientTemp"])
    return {
        "light": e.get("light") if e.get("light") in LIGHT_WORD else "normal",
        "noise": e.get("noise") if e.get("noise") in NOISE_WORD else "normal",
        "temp": clamp(temp, -20, 45),
    }


def relief_of(s: dict, now: int) -> float:
    r = s.get("relief") or {}
    until = _num(r.get("until"), 0)
    amount = _num(r.get("amount"), 0)
    if until <= 0 or amount <= 0 or now >= until:
        return 0.0
    total = max(1, _num(r.get("total"), 5 * HOUR))
    return amount * min(1.0, (until - now) / total)


def caffeine_level(s: dict, now: int) -> float:
    c = s.get("caffeine") or {}
    at = _num(c.get("at"), 0)
    level = _num(c.get("level"), 0)
    if at <= 0 or level <= 0:
        return 0.0
    hours = max(0.0, (now - at) / HOUR)
    return level * (0.5 ** (hours / 5))


def sleep_debt_of(s: dict, now: int) -> float:
    log = s.get("sleepLog") or []
    if not log:
        return 0.0
    window = 48 * HOUR
    if not any(_num(e.get("to"), 0) > now - window for e in log):
        return 0.0
    need = profile_of(s)["sleepNeed"] * 2
    slept = slept_in(s, now, window) / HOUR
    return max(0.0, need - slept)


def headache_of(s: dict, now: int) -> float:
    h = 0.0
    if _num(s["hyd"]) < 30: h += (30 - _num(s["hyd"])) * 0.9
    if _num(s["sat"]) < 25: h += (25 - _num(s["sat"])) * 0.7
    if _num(s["drowsy"]) > 75: h += (_num(s["drowsy"]) - 75) * 0.5
    if _num(s["stress"]) > 65: h += (_num(s["stress"]) - 65) * 0.5
    debt = sleep_debt_of(s, now)
    if debt > 1.5:
        h += min(20, (debt - 1.5) * 6)
    return clamp(h * profile_of(s)["painSensitivity"], 0, 70)


def pain_sources(s: dict, now: int) -> list:
    k = profile_of(s)["painSensitivity"]
    out = []
    cramps = clamp(_num(s["cramps"]))
    if cramps > 25:
        out.append({"kind": "cramps", "label": "小腹", "value": cramps * 0.85})
    head = headache_of(s, now)
    if head > 12:
        out.append({"kind": "headache", "label": "头", "value": head})
    sore = clamp(_num(s["soreness"]))
    if sore > 12:
        out.append({"kind": "muscle", "label": "肌肉", "value": sore * 0.7})
    sick = s.get("sick")
    if sick and _num(sick.get("severity")) > 45:
        out.append({"kind": "sick", "label": "身上", "value": _num(sick.get("severity")) * 0.25})
    for x in out:
        x["value"] = clamp(x["value"] * k)
    out.sort(key=lambda x: -x["value"])
    return out


def pain_target_of(s: dict, now: int) -> float:
    lst = pain_sources(s, now)
    raw = 0.0
    if lst:
        raw = lst[0]["value"] + sum(x["value"] for x in lst[1:]) * 0.4
    return clamp(raw - relief_of(s, now))


def focus_target_of(s: dict, now: int) -> float:
    t = 88.0
    if _num(s["energy"]) < 25: t -= (25 - _num(s["energy"])) * 1.1
    if _num(s["drowsy"]) > 65: t -= (_num(s["drowsy"]) - 65) * 0.8
    if _num(s["sat"]) < 25: t -= (25 - _num(s["sat"])) * 0.6
    if _num(s["hyd"]) < 30: t -= (30 - _num(s["hyd"])) * 0.4
    if _num(s["pain"]) > 35: t -= (_num(s["pain"]) - 35) * 0.5
    if _num(s["stress"]) > 70: t -= (_num(s["stress"]) - 70) * 0.4
    sick = s.get("sick")
    if sick: t -= _num(sick.get("severity")) * 0.12
    if _num(s["bladder"]) > 70: t -= (_num(s["bladder"]) - 70) * 0.5
    t -= min(15, sleep_debt_of(s, now) * 2.5)
    env = env_of(s)
    if env["noise"] == "loud": t -= 8
    if env["light"] == "dark": t -= 4
    t += caffeine_level(s, now) * 0.35
    return clamp(t, 0, 100)


def basal_temp_of(s: dict, now: int) -> float:
    base = profile_of(s)["tempBase"]
    ci = cycle_info(s, now)
    if ci["phase"] == "luteal":
        base += 0.4
    elif ci["inPeriod"] and ci["day"] <= 2:
        base -= 0.2
    weeks = pregnancy_weeks(s, now)
    if weeks is not None and weeks < 14:
        base += 0.3
    return base


def fever_of(s: dict) -> float:
    sick = s.get("sick")
    if not sick:
        return 0.0
    d = disease_of(s)
    if d and not d.get("fever", True):
        return 0.0
    sev = _num(sick.get("severity"))
    if sev <= 20:
        return 0.0
    return min(3.0, ((sev - 20) / 80) * 2.6)


def activity_temp_bonus(s: dict, now: int) -> float:
    rec = (s.get("activity") or {}).get("recent")
    if not rec or not _finite((rec or {}).get("at")):
        return 0.0
    hours = (now - _num(rec.get("at"))) / HOUR
    if hours > 2.5:
        return 0.0
    lv = _num(rec.get("level"), 0)
    base = 0.7 if lv >= 3 else 0.35 if lv == 2 else 0.1
    return base * max(0.0, 1 - hours / 2.5)


def ambient_temp_bonus(s: dict) -> float:
    t = env_of(s)["temp"]
    if t >= 30:
        return (t - 30) * 0.04
    if t <= 12:
        return (t - 12) * 0.03
    return 0.0


def temp_target_of(s: dict, now: int) -> float:
    base = basal_temp_of(s, now) + fever_of(s) + activity_temp_bonus(s, now) + ambient_temp_bonus(s)
    stage = int(_num(s.get("stage"), 0))
    base += {1: 0.2, 2: 0.5, 3: 0.8, 4: 1.2, 5: 0.3}.get(stage, 0.0)
    return base


def tick_temp(s: dict, hours: float, now: int) -> None:
    target = temp_target_of(s, now)
    cur = _num(s["temp"], 36.5)
    s["temp"] = min(42.0, max(35.0, cur + (target - cur) * (1 - math.exp(-0.15 * hours))))


def stress_baseline_of(s: dict, now: int) -> float:
    b = 0.0
    weeks = pregnancy_weeks(s, now)
    if weeks is not None and weeks >= 28: b += 12
    pp = postpartum_days(s, now)
    if pp is not None and pp <= 42: b += 18
    ci = cycle_info(s, now)
    if ci["inPeriod"]: b += 6
    sick = s.get("sick")
    if sick:
        b += int(_num(sick.get("severity")) / 10)
    env = env_of(s)
    if env["noise"] == "loud": b += 10
    if env["light"] == "bright" and _num(s["drowsy"]) > 70: b += 3
    events = [e for e in (s.get("stressEvents") or []) if now - _num(e.get("at")) < 3 * HOUR]
    s["stressEvents"] = events
    b += sum(_num(e.get("weight"), 1) for e in events) * 2
    return b


def tick_stress(s: dict, hours: float, now: int) -> None:
    base = stress_baseline_of(s, now)
    cur = _num(s["stress"])
    diff = base - cur
    step = (1 if diff > 0 else -1) * min(abs(diff), 1.2 * hours)
    s["stress"] = clamp(cur + step, 0, 100)


def mood_from_emotions(s: dict) -> float:
    return clamp(_num(s["joy"], 64) - _num(s["anger"]) * 0.8 - _num(s["sadness"]) * 0.6 - _num(s["fear"]) * 0.5, 0, 100)


def sync_mood(s: dict) -> None:
    s["mood"] = mood_from_emotions(s)


def adjust_mood(s: dict, delta: Any) -> None:
    amount = _num(delta, 0)
    if amount != 0:
        s["joy"] = clamp(_num(s["joy"], 64) + amount)
    sync_mood(s)


def tick_emotions(s: dict, hours: float, now: int) -> None:
    joy = clamp(_num(s["joy"], 64))
    anger = clamp(_num(s["anger"]))
    sadness = clamp(_num(s["sadness"]))
    fear = clamp(_num(s["fear"]))
    stress_penalty = -15 if _num(s["stress"]) > 60 else 0
    debt_penalty = -min(12, sleep_debt_of(s, now) * 2)
    env_penalty = -4 if env_of(s)["noise"] == "loud" else 0
    desired = clamp(mood_target(s, now) + _num(s.get("moodBias")) + stress_penalty + debt_penalty + env_penalty + sleep_bias(s), 0, 100)
    emotional = anger * 0.8 + sadness * 0.6 + fear * 0.5
    joy_target = clamp(desired + emotional, 0, 100)
    s["joy"] = clamp(joy + (joy_target - joy) * (1 - math.exp(-0.6 * hours)), 0, 100)
    s["anger"] = clamp(anger - 5 * hours, 0, 100)
    s["sadness"] = clamp(sadness - 1 * hours, 0, 100)
    fear_target = 0.0
    weeks = pregnancy_weeks(s, now)
    if weeks is not None and weeks >= 28: fear_target += 15
    pp = postpartum_days(s, now)
    if pp is not None and pp <= 21: fear_target += 20
    sick = s.get("sick")
    if sick and _num(sick.get("severity")) > 60: fear_target += 10
    if _num(s["stress"]) > 80: fear_target += 12
    s["fear"] = clamp(fear + (fear_target - fear) * (1 - math.exp(-0.8 * hours)), 0, 100)
    sync_mood(s)


def tick_immunity(s: dict, hours: float, asleep: bool, now: int) -> None:
    q = sleep_quality_of(s) if asleep else None
    target = 85.0
    if _num(s["energy"]) < 25: target -= 18
    if _num(s["hyd"]) < 30: target -= 12
    if _num(s["sat"]) < 25: target -= 10
    if _num(s["stress"]) > 60: target -= 15
    if _num(s.get("moodBias")) < -3: target -= 6
    if q and q["tone"] == "good": target += 5
    if q and q["tone"] == "bad": target -= 10
    if s.get("sick"): target -= 10
    target -= min(15, sleep_debt_of(s, now) * 3)
    target = clamp(target, 15, 95)
    cur = _num(s["immunity"], 85)
    s["immunity"] = clamp(cur + (target - cur) * (1 - math.exp(-0.08 * hours)), 0, 100)


def disease_of(s: dict) -> Optional[dict]:
    sick = s.get("sick")
    if not sick:
        return None
    return DISEASES.get(sick.get("type"))


def start_sick(s: dict, dtype: str, now: int,
               severity: Optional[float] = None, days: Optional[float] = None) -> None:
    """按模板起一场病。severity / days 可由模型指定，不传就用模板的默认范围。"""
    if dtype not in DISEASES:
        dtype = "cold"
    d = DISEASES[dtype]
    lo, hi = d["days"]
    if _finite(days) and _num(days) >= 1:
        total = int(clamp(_num(days), 1, 30))
    else:
        total = lo + random.randint(0, max(0, hi - lo))
    sev = clamp(_num(severity), 1, 100) if _finite(severity) else 8
    s["sick"] = {
        "type": dtype, "stage": "latent", "since": now, "severity": sev,
        "daysTotal": total, "daysTaken": 0,
        "medUntil": None, "medCount": 0,
    }


def sick_risk(s: dict, now: int) -> dict:
    """0-1 的生病风险 + 原因。插件不替她生病，只把底子交出来给模型判断。"""
    if s.get("sick"):
        return {"value": 1.0, "reasons": ["已经在病着"]}
    reasons = []
    r = 0.0
    if _num(s["energy"]) < 20:
        r += 0.18; reasons.append("很累")
    if _num(s["immunity"]) < 55:
        r += (55 - _num(s["immunity"])) / 120; reasons.append("免疫低")
    debt = sleep_debt_of(s, now)
    if debt > 3:
        r += min(0.25, debt * 0.03); reasons.append("欠觉")
    if cycle_info(s, now)["inPeriod"]:
        r += 0.10; reasons.append("经期")
    if _num(s["stress"]) > 60:
        r += 0.12; reasons.append("压力大")
    if _num(s["hyd"]) < 30:
        r += 0.08; reasons.append("缺水")
    if _num(env_of(s).get("temp"), 22) < 14:
        r += 0.10; reasons.append("受凉")
    return {"value": round(clamp(r, 0, 1), 2), "reasons": reasons}


def check_sick(s: dict, now: int) -> None:
    if s.get("sick"):
        return
    # 默认交给模型决策：只在状态里记风险，不自己抽签生病。
    if not s.get("autoSick", False):
        return
    last = _num(s.get("lastColdCheck"))
    if now - last < 6 * HOUR:
        return
    s["lastColdCheck"] = now
    chance = 0.0
    if _num(s["energy"]) < 20 and s.get("lastSleepQuality") in ("light", "nightmare"):
        chance = 0.05
    if cycle_info(s, now)["inPeriod"]:
        chance *= 1.5
    if _num(s["stress"]) > 60:
        chance *= 1.3
    chance *= 1 + (85 - clamp(_num(s["immunity"], 85))) / 100
    chance = min(0.35, max(0.0, chance))
    if random.random() < chance:
        # 饿狠了、肠胃空着时更偏向闹肚子，其余是普通感冒。
        dtype = "gastro" if _num(s["sat"]) < 20 and random.random() < 0.5 else "cold"
        start_sick(s, dtype, now)


def tick_sick(s: dict, hours: float, now: int) -> None:
    sick = s.get("sick")
    if not sick:
        return
    d = disease_of(s)
    stages = d["stages"] if d else COLD_STAGE
    if sick.get("stage") not in stages:
        sick["stage"] = "onset"
    med_active = _finite(sick.get("medUntil")) and now < _num(sick.get("medUntil"))
    elapsed = (now - _num(sick.get("since"))) / DAY
    total = max(1, _num(sick.get("daysTotal"), 5))
    progress = (elapsed + (0.6 if med_active else 0)) / total
    if progress >= 1:
        s["sick"] = None
        return
    sick["stage"] = "latent" if progress < 0.15 else "onset" if progress < 0.35 else "peak" if progress < 0.65 else "recovery"
    target = stages[sick["stage"]]["severity"] * (0.65 if med_active else 1)
    if sick.get("type") == "hangover" and med_active:
        target *= 0.6  # 解酒药效果更明显
    cur = _num(sick.get("severity"))
    sick["severity"] = clamp(cur + (target - cur) * (1 - math.exp(-0.6 * hours)))


def sick_effects(s: dict) -> dict:
    sick = s.get("sick")
    if not sick:
        return {"energyMul": 1.0, "satRate": 0.0, "hydRate": 0.0}
    sev = _num(sick.get("severity"))
    t = sick.get("type")
    sat_rate = -0.5
    hyd_rate = -(0.2 + sev * 0.008)
    if t == "gastro":
        sat_rate = -1.2          # 肠胃炎吃不下
        hyd_rate = -(0.6 + sev * 0.014)   # 拉肚子脱水快
    elif t in ("migraine", "hangover"):
        sat_rate = -0.2
        hyd_rate = -(0.1 + sev * 0.006)
    return {
        "energyMul": clamp(1 - sev * 0.005, 0.45, 1.0),
        "satRate": sat_rate,
        "hydRate": hyd_rate,
    }


SLEEP_QUALITY = {
    "deep": {"word": "睡得沉", "gain": 1.15, "mood": 5, "drowsy": 1.15, "waken": 0.0, "tone": "good"},
    "normal": {"word": "睡得还行", "gain": 1.0, "mood": 0, "drowsy": 1.0, "waken": 0.0, "tone": "info"},
    "dream": {"word": "做了梦", "gain": 0.92, "mood": -3, "drowsy": 0.9, "waken": 0.0, "tone": "info"},
    "light": {"word": "睡得浅", "gain": 0.72, "mood": -6, "drowsy": 0.62, "waken": 0.5, "tone": "warn"},
    "nightmare": {"word": "做了噩梦", "gain": 0.6, "mood": -14, "drowsy": 0.7, "waken": 0.35, "tone": "bad"},
}


def clock_cfg(s: dict) -> dict:
    c = s.get("clock") or {}
    return {
        "bed": int(_num(c.get("bedHour"), 1)),
        "bedMin": int(_num(c.get("bedMinute"), 0)),
        "wake": int(_num(c.get("wakeHour"), 8)),
        "wakeMin": int(_num(c.get("wakeMinute"), 0)),
        "auto": bool(c.get("auto", True)),
        "sleepMinutes": int(_num(c.get("sleepMinutes"), 240)),
        "napMinutes": int(_num(c.get("napMinutes"), 25)),
        "lightSleepMinutes": int(_num(c.get("lightSleepMinutes"), 0)),
        "tz": int(_num(c.get("tzOffsetMinutes"), DEFAULT_TZ_OFFSET_MIN)),
    }


def at_clock(ts: int, h: int, m: int, tz: int) -> int:
    d = local_of(ts, tz)
    base = ts - ((d["h"] * 60 + d["mi"]) * 60_000)
    return base + (h * 60 + m) * 60_000


def in_sleep_window(ts: int, cfg: dict) -> bool:
    d = local_of(ts, cfg["tz"])
    h = d["h"] + d["mi"] / 60
    b = cfg["bed"] + cfg["bedMin"] / 60
    w = cfg["wake"] + cfg["wakeMin"] / 60
    return (h >= b and h < w) if b < w else (h >= b or h < w)


def wake_time_for(ts: int, cfg: dict) -> int:
    wake_today = at_clock(ts, cfg["wake"], cfg["wakeMin"], cfg["tz"])
    return wake_today if wake_today > ts else wake_today + DAY


def sleep_quality_of(s: dict) -> dict:
    return SLEEP_QUALITY.get(s.get("sleepQuality"), SLEEP_QUALITY["normal"])


def sleep_bias(s: dict) -> float:
    if s.get("sleepSince") is None:
        return 0.0
    return float(sleep_quality_of(s)["mood"])


def roll_sleep_quality(s: dict, at: int, mins: float) -> str:
    if mins < 90:
        return "light"
    c = cycle_info(s, at)
    weeks = pregnancy_weeks(s, at)
    pp = postpartum_days(s, at)
    lact = lactation_weeks(s, at)
    p = {"deep": 34.0, "normal": 44.0, "dream": 10.0, "light": 8.0, "nightmare": 4.0}
    if c["pms"]:
        p["nightmare"] += 2.5; p["light"] += 1.5; p["deep"] -= 3
    if c["inPeriod"]:
        p["nightmare"] += 2; p["light"] += 1.5; p["deep"] -= 4
    if weeks is not None and weeks >= 28:
        p["light"] += 3; p["deep"] -= 5
    if pp is not None and pp <= 21:
        p["light"] += 4; p["deep"] -= 5
    if lact is not None:
        p["light"] += 1.5
    if _num(s["nausea"]) > 45:
        p["nightmare"] += 2
    if _num(s.get("moodBias")) <= -3:
        p["nightmare"] += 2.5; p["light"] += 1.5
    if _num(s["energy"]) > 80:
        p["light"] += 3; p["deep"] -= 4
    if _num(s["drowsy"]) >= 80:
        p["deep"] += 6; p["light"] -= 3
    env = env_of(s)
    if env["noise"] == "loud":
        p["light"] += 6; p["nightmare"] += 2; p["deep"] -= 8
    if env["light"] == "bright":
        p["light"] += 4; p["deep"] -= 5
    if env["light"] == "dark":
        p["deep"] += 2
    order = ["nightmare", "light", "dream", "deep", "normal"]
    weights = [(k, max(0.0, p[k])) for k in order]
    total = sum(w for _, w in weights) or 1.0
    r = random.random() * total
    for k, w in weights:
        r -= w
        if r < 0:
            return k if w > 0 else "normal"
    return "normal"


def fall_asleep(s: dict, at: int, until: int, source: str, mins: Optional[float] = None) -> None:
    s["sleepSince"] = at
    s["sleepUntil"] = until
    s["sleepSource"] = source
    dur = mins if _finite(mins) else (until - at) / 60_000
    s["sleepQuality"] = roll_sleep_quality(s, at, dur)
    s["sleepWakes"] = 0
    s["sleepChance"] = 0.0
    s["peakAt"] = None


def auto_sleep(s: dict, at: int) -> None:
    cfg = clock_cfg(s)
    if not cfg["auto"]:
        return
    if not in_sleep_window(at, cfg):
        return
    if s.get("sleepSince") is not None:
        return
    if _num(s["drowsy"]) < 45:
        return
    until = wake_time_for(at, cfg)
    fall_asleep(s, at, until, "auto")


def record_sleep(s: dict, frm: int, to: int) -> None:
    if not _finite(frm) or not _finite(to) or to <= frm:
        return
    log = list(s.get("sleepLog") or [])[-9:]
    log.append({"from": int(frm), "to": int(to)})
    s["sleepLog"] = log
    s["lastSleepMs"] = int(to - frm)


def slept_in(s: dict, now: int, window: int) -> int:
    frm = now - window
    total = 0
    for e in s.get("sleepLog") or []:
        a = max(frm, _num(e.get("from")))
        b = min(now, _num(e.get("to")))
        if b > a:
            total += b - a
    return int(total)


def wake(s: dict, now: Optional[int] = None) -> dict:
    now = int(now or time.time() * 1000)
    if s.get("sleepSince") is None:
        return s
    record_sleep(s, _num(s["sleepSince"]), now)
    q = sleep_quality_of(s)
    adjust_mood(s, q["mood"])
    s["energy"] = clamp(_num(s["energy"]) + (q["gain"] - 1) * 6)
    s["lastSleepQuality"] = s.get("sleepQuality")
    s["lastSleepWakes"] = int(_num(s.get("sleepWakes")))
    s["sleepSince"] = None
    s["sleepUntil"] = None
    s["sleepSource"] = None
    s["sleepQuality"] = None
    # 醒来把打扰的账结掉
    pending = list(s.get("sleepPending") or [])
    if pending:
        lst = s.setdefault("events", [])
        lst.append({
            "t": now, "kind": "event", "label": "睡着时有人来过",
            "tag": str(len(pending)),
            "note": "、".join(str(e.get("who") or "") for e in pending)[:40],
        })
        if len(lst) > 40:
            del lst[: len(lst) - 40]
    s["sleepPending"] = []
    s["lastWakeAt"] = now
    s["awakeSince"] = now
    s["updated"] = now
    return s


def apply_rates(s: dict, asleep: bool, hours: float, at: int) -> None:
    if hours <= 0:
        return
    c = cycle_info(s, at)
    weeks = pregnancy_weeks(s, at)
    lact = lactation_weeks(s, at)
    pp = postpartum_days(s, at)
    profile = profile_of(s)
    metab = profile["metabolism"]

    gut_rate = (3.2 if asleep else 6.5) * metab
    hyd_rate = (0.95 if asleep else 1.8) * metab
    energy_cost = 3.2 * metab
    energy_gain = 10.5
    if c["pms"]: gut_rate *= 1.08
    if c["inPeriod"]: energy_cost *= 1.15
    if weeks is not None:
        gut_rate *= 1.2
        hyd_rate *= 1.3
        energy_cost *= 1.6 if weeks >= 28 else 1.45
        energy_gain *= 0.75 if weeks >= 28 else 0.9
    if pp is not None: energy_gain *= 0.85
    if lact is not None:
        gut_rate *= 1.15
        energy_cost += 1
    if _num(s["nausea"]) > 40:
        gut_rate *= 0.85
    sick_fx = sick_effects(s)

    gut_before = clamp(_num(s["gut"]))
    digested = min(gut_before, gut_rate * hours)
    s["gut"] = clamp(gut_before - digested)
    if digested > 0:
        s["energy"] = clamp(_num(s["energy"]) + digested * 0.85)

    gw_before = max(0.0, _num(s.get("gutWater")))
    absorbed = min(gw_before, 12 * hours)
    s["gutWater"] = max(0.0, gw_before - absorbed)
    if absorbed > 0:
        s["hyd"] = clamp(_num(s["hyd"]) + absorbed)

    s["hyd"] = clamp(_num(s["hyd"]) - hyd_rate * hours + sick_fx["hydRate"] * hours)

    bl_base = 0.5 if asleep else 1.4
    if weeks is not None and weeks >= 28:
        bl_base *= 1.6
    s["bladder"] = clamp(_num(s["bladder"]) + absorbed * 0.7 + bl_base * hours)

    if asleep:
        q = sleep_quality_of(s)
        debt_factor = clamp(1 - sleep_debt_of(s, at) * 0.035, 0.6, 1.0)
        s["energy"] = clamp(_num(s["energy"]) + energy_gain * hours * q["gain"] * sick_fx["energyMul"] * debt_factor)
        s["drowsy"] = clamp(_num(s["drowsy"]) - 11 * hours * q["drowsy"])
    else:
        s["energy"] = clamp(_num(s["energy"]) - energy_cost * hours)
        s["drowsy"] = clamp(_num(s["drowsy"]) + 4.6 * hours * circadian(at, clock_cfg(s)["tz"]))
        if _num(s["hyd"]) < 25:
            s["drowsy"] = clamp(_num(s["drowsy"]) + 1.5 * hours)   # 缺水人发昏

    env = env_of(s)
    if not asleep:
        if env["light"] == "dark":
            s["drowsy"] = clamp(_num(s["drowsy"]) + 2.2 * hours)
        elif env["light"] == "bright":
            s["drowsy"] = clamp(_num(s["drowsy"]) - 2.0 * hours)
        if env["light"] == "bright" and _num(s["drowsy"]) > 60:
            s["drowsy"] = clamp(_num(s["drowsy"]) - 1.2 * hours)
    elif env["noise"] == "loud":
        s["sleepChance"] = _num(s.get("sleepChance")) + 0.45 * hours

    s["sat"] = clamp(_num(s["sat"]) + (sat_target_of(s) - _num(s["sat"])) * (1 - math.exp(-0.5 * hours)) + sick_fx["satRate"] * hours)
    s["soreness"] = clamp(_num(s["soreness"]) - 2.2 * hours)
    s["pain"] = clamp(_num(s["pain"]) + (pain_target_of(s, at) - _num(s["pain"])) * (1 - math.exp(-0.8 * hours)))
    s["focus"] = clamp(_num(s["focus"]) + (focus_target_of(s, at) - _num(s["focus"])) * (1 - math.exp(-0.7 * hours)))

    s["caffeine"] = {"level": caffeine_level(s, at), "at": at}

    fl = _num((s.get("fluid") or {}).get("load"))
    if fl > 0:
        absorb_fluid = (1.6 if asleep else 4.0) * hours
        s["fluid"]["load"] = max(0.0, fl - absorb_fluid)

    mb = _num(s.get("moodBias"))
    s["moodBias"] = clamp(mb + (MOOD_BIAS_FLOOR - mb) * (1 - math.exp(-MOOD_BIAS_RATE * hours)), MOOD_BIAS_MIN, MOOD_BIAS_MAX)

    stage_floor = [0, 45, 70, 88, 95, 30][int(clamp(_num(s.get("stage")), 0, 5))]
    a_target = clamp(max(libido_target(s, at) * 0.35, stage_floor), 0, 100)
    s["arousal"] = _num(s["arousal"]) + (a_target - _num(s["arousal"])) * (1 - math.exp(-0.7 * hours))
    s["libido"] = _num(s["libido"]) + (libido_target(s, at) - _num(s["libido"])) * (1 - math.exp(-0.35 * hours))
    s["cramps"] = _num(s["cramps"]) + (cramps_target(s, at) - _num(s["cramps"])) * (1 - math.exp(-0.95 * hours))
    s["tender"] = _num(s.get("tender", 4)) + (tender_target(s, at) - _num(s.get("tender", 4))) * (1 - math.exp(-0.6 * hours))
    s["nausea"] = _num(s["nausea"]) + (nausea_target(s, at) - _num(s["nausea"])) * (1 - math.exp(-0.5 * hours))

    tick_temp(s, hours, at)
    tick_stress(s, hours, at)
    tick_emotions(s, hours, at)
    tick_immunity(s, hours, asleep, at)

    for k in KEYS:
        if k == "temp":
            s[k] = min(42.0, max(35.0, _num(s[k], 36.5)))
        else:
            s[k] = clamp(s[k])


def tick(s: dict, now: Optional[int] = None) -> dict:
    now = int(now or time.time() * 1000)
    if not _finite(s.get("updated")):
        s["updated"] = now
    prev = int(_num(s.get("updated"), now))
    if now <= prev:
        return s
    cur = prev
    guard = 0
    while cur < now and guard < 20000:
        guard += 1
        if s.get("sleepSince") is not None:
            if not _finite(s.get("sleepUntil")):
                # 睡着却没有有效的醒来时间（脏存档）：当成已经醒了，
                # 否则下面 seg_end 会退化成 0，循环原地空转两万次。
                wake(s, cur)
                continue
            if _num(s["sleepUntil"]) <= cur:
                wake(s, cur)
                continue
        asleep = s.get("sleepSince") is not None
        step_end = min(now, cur + HOUR)
        seg_end = min(step_end, _num(s["sleepUntil"])) if (asleep and s.get("sleepUntil") is not None) else step_end
        seg_prev = cur

        check_sick(s, cur)
        tick_sick(s, (seg_end - cur) / HOUR, cur)
        apply_rates(s, asleep, (seg_end - cur) / HOUR, seg_end)
        cur = seg_end

        if s.get("sleepSince") is not None:
            due = s.get("sleepUntil") is not None and cur >= _num(s["sleepUntil"])
            if due:
                wake(s, cur)
            else:
                wc = _num(sleep_quality_of(s)["waken"])
                if wc > 0:
                    s["sleepChance"] = _num(s.get("sleepChance")) + wc * ((seg_end - seg_prev) / HOUR)
                    if _num(s["sleepChance"]) >= 1:
                        s["sleepChance"] = _num(s["sleepChance"]) - 1
                        s["sleepWakes"] = int(_num(s.get("sleepWakes"))) + 1
                        s["drowsy"] = clamp(_num(s["drowsy"]) + 5)
        else:
            auto_sleep(s, cur)

    stage_idle = int(_num(s.get("stage")))
    timeout = STAGE_TIMEOUT_MIN.get(stage_idle, 45) * 60_000
    if stage_idle > 0 and _finite(s.get("stageAt")) and now - _num(s["stageAt"]) > timeout:
        s["stage"] = 0
        s["stageAt"] = now
        s["arousal"] = clamp(_num(s["arousal"]) - 15)
        s["peakAt"] = None
        it = s.get("intimacy") or {}
        it["protected"] = None
        it["startedAt"] = None
        it["settled"] = False
        it["endedAt"] = now

    stage_now = int(_num(s.get("stage")))
    if 0 < stage_now < 4 and _num(s["arousal"]) >= 60 and _finite(s.get("stageAt")):
        if s.get("peakAt") is None or not _finite(s.get("peakAt")):
            s["peakAt"] = _num(s["stageAt"]) + 20 * 60_000
        g = 0
        while now >= _num(s["peakAt"]) + 10 * 60_000 and g < 12:
            g += 1
            adjust_mood(s, -3)
            s["energy"] = clamp(_num(s["energy"]) - 2)
            s["overPeak"] = int(_num(s.get("overPeak"))) + 1
            s["peakAt"] = _num(s["peakAt"]) + 10 * 60_000
    else:
        s["peakAt"] = None

    maybe_miscarry(s, now)
    maybe_birth(s, now)
    if s.get("postpartum") is not None and now - _num(s["postpartum"]["sinceAt"]) > 42 * DAY:
        s["postpartum"] = None
    if s.get("lactating") is not None and now - _num(s["lactating"]["sinceAt"]) > 26 * 7 * DAY:
        s["lactating"] = None
    roll_cycle(s, now)
    s["updated"] = now
    return s


def do_birth(s: dict, now: int, early: bool = False) -> Optional[int]:
    weeks = pregnancy_weeks(s, now)
    s["pregnant"] = None
    s["postpartum"] = {"sinceAt": now}
    s["lactating"] = {"sinceAt": now}
    s["energy"] = clamp(_num(s["energy"]) - (35 if early else 25))
    adjust_mood(s, 6 if early else 12)
    s["cramps"] = clamp(_num(s["cramps"]) + 25)
    s["nausea"] = 0
    s["total"]["birth"] = int(s["total"].get("birth") or 0) + 1
    s["last"]["birth"] = now
    return weeks


def maybe_birth(s: dict, now: int) -> None:
    p = s.get("pregnant")
    if not p:
        return
    labor = _num(p.get("laborAt"), 0)
    if labor and now >= labor:
        do_birth(s, now, early=False)
        return
    # 老存档可能存着 280 天（42 周）；满 40 周也生，免得一直拖
    weeks = pregnancy_weeks(s, now)
    if weeks is not None and weeks >= 40:
        do_birth(s, now, early=False)


def maybe_miscarry(s: dict, now: int) -> None:
    p = s.get("pregnant")
    if not p:
        return
    at = _num(p.get("miscarryAt"), 0)
    if at and now >= at:
        s["pregnant"] = None
        adjust_mood(s, -28)
        s["energy"] = clamp(_num(s["energy"]) - 18)
        s["cramps"] = clamp(_num(s["cramps"]) + 35)
        s["nausea"] = 0
        s["last"]["period"] = now
        cyc = s.setdefault("cycle", {})
        cyc["startAt"] = now - 2 * DAY


def add_fluid(s: dict, amount: float, at: Optional[int] = None) -> float:
    at = int(at or time.time() * 1000)
    fl = s.setdefault("fluid", {"load": 0.0, "cap": 200.0, "at": None, "total": 0})
    cap = _num(fl.get("cap"), 200)
    before = _num(fl.get("load"))
    fl["load"] = clamp(before + max(0.0, _num(amount)), 0, cap)
    fl["at"] = at
    fl["total"] = int(fl.get("total") or 0) + 1
    return fl["load"] - before


def record_event(s: dict, kind: str, tag: str = "", note: str = "", like: Optional[float] = None, at: Optional[int] = None, limit: int = 40) -> None:
    at = int(at or time.time() * 1000)
    label = EVENT_LABEL.get(kind)
    if not label:
        return
    lst = s.setdefault("events", [])
    lst.append({"t": at, "kind": kind, "label": label, "tag": str(tag)[:16], "note": str(note)[:40]})
    if len(lst) > limit:
        del lst[: len(lst) - limit]

    if kind in ("sense", "taste", "smell"):
        if like is None or not _finite(like):
            return
        delta = clamp(_num(like), -1, 1) * 2.5
    else:
        delta = MOOD_WEIGHTS.get(kind, 0.0)
    if not delta:
        return
    s["moodBias"] = clamp(_num(s.get("moodBias")) + delta, MOOD_BIAS_MIN, MOOD_BIAS_MAX)
    touch_archive(s, kind, at, delta)


def touch_archive(s: dict, kind: str, at: int, delta: float = 0.0) -> None:
    a = s.setdefault("archive", {"firsts": {}, "impressions": []})
    a.setdefault("firsts", {})
    a.setdefault("impressions", [])
    if kind in EVENT_LABEL and not _finite(a["firsts"].get(kind)):
        a["firsts"][kind] = at
    if abs(delta) >= 2.5:
        a["impressions"].append({"at": at, "kind": kind, "weight": round(delta, 1)})
        if len(a["impressions"]) > 20:
            del a["impressions"][: len(a["impressions"]) - 20]


# ── 动作 ──────────────────────────────────────────────────

EVENT_FIELD_LIMITS = {
    "sat": (0, 100), "hyd": (0, 100), "energy": (0, 100), "drowsy": (0, 100),
    "cramps": (0, 100), "tender": (0, 100), "libido": (0, 100), "nausea": (0, 100),
    "arousal": (0, 100), "stress": (0, 100), "joy": (0, 100), "anger": (0, 100),
    "sadness": (0, 100), "fear": (0, 100), "soreness": (0, 100), "gut": (0, 100),
    "bladder": (0, 100), "focus": (0, 100), "temp": (35, 42),
    "gutWater": (0, 100),
}

EVENT_BASE = {
    "eat": {"sat": 20, "gut": 26, "energy": 3, "hyd": -2},
    "drink": {"hyd": 16, "gutWater": 20, "bladder": 4},
    "medicine": {},
    "injury": {"soreness": 25},
    "sense": {},
    "activity": {"energy": -8, "drowsy": -6, "temp": 0.2},
    "other": {},
}


def act(s: dict, kind: str, opts: Optional[dict] = None) -> dict:
    opts = opts or {}
    now = int(opts.get("now") or time.time() * 1000)
    tick(s, now)

    if s.get("sleepSince") is not None and kind not in NO_WAKE_KINDS:
        cfg = clock_cfg(s)
        light = cfg["lightSleepMinutes"] * 60_000
        if light > 0 and now - _num(s["sleepSince"]) < light:
            wake(s, now)
        else:
            pending = list(s.get("sleepPending") or [])[-5:]
            pending.append({
                "at": now, "kind": kind,
                "who": str(opts.get("note") or opts.get("what") or "有人")[:20],
                "source": str(opts.get("source") or "")[:12],
            })
            s["sleepPending"] = pending
            return {"ok": False, "text": "她睡着了，没反应（记下了这次打扰）", "state": s, "asleep": True}

    def touched(k: str) -> None:
        s["last"][k] = now
        s["total"][k] = int(s["total"].get(k) or 0) + 1

    note = str(opts.get("note") or "")
    text = ""

    if kind == "eat":
        gut = clamp(_num(s["gut"]))
        if gut >= 96:
            return {"ok": False, "text": "胃里已经塞满了，吃不下了", "state": s}
        s["gut"] = clamp(gut + 30)
        s["sat"] = clamp(_num(s["sat"]) + 8)
        s["hyd"] = clamp(_num(s["hyd"]) - 2)
        s["energy"] = clamp(_num(s["energy"]) + 4)
        adjust_mood(s, 3)
        touched("eat")
        text = f"吃了{note}，胃里落下去一点" if note else "吃了点东西，胃里踏实了"

    elif kind == "drink":
        load = _num(s.get("gutWater")) + _num(s["hyd"])
        if load >= 170:
            return {"ok": False, "text": "实在喝不下了", "state": s}
        s["gutWater"] = clamp(_num(s.get("gutWater")) + 22)
        s["hyd"] = clamp(_num(s["hyd"]) + 10)
        s["bladder"] = clamp(_num(s["bladder"]) + 4)
        adjust_mood(s, 1)
        touched("drink")
        text = f"喝了{note}" if note else "喝了一大口水"

    elif kind == "coffee":
        prof = profile_of(s)
        s["caffeine"] = {"level": clamp(caffeine_level(s, now) + 55 * prof["caffeineSensitivity"], 0, 200), "at": now}
        s["energy"] = clamp(_num(s["energy"]) + 10)
        s["drowsy"] = clamp(_num(s["drowsy"]) - 16)
        s["hyd"] = clamp(_num(s["hyd"]) - 6)
        s["bladder"] = clamp(_num(s["bladder"]) + 8)
        touched("coffee")
        text = "喝了杯咖啡，人清醒了一点"

    elif kind == "sleep":
        if s.get("sleepSince") is not None:
            return {"ok": False, "text": "已经在睡了", "state": s}
        mins = opts.get("minutes")
        mins = int(clamp(_num(mins, DEFAULT_SLEEP_MINUTES), 5, 720))
        fall_asleep(s, now, now + mins * 60_000, "manual", mins)
        s["drowsy"] = clamp(_num(s["drowsy"]) + 6)
        text = f"躺下睡了 {mins} 分钟（{sleep_quality_of(s)['word']}）"

    elif kind == "wake":
        if s.get("sleepSince") is None:
            return {"ok": False, "text": "本来就醒着", "state": s}
        n = len(s.get("sleepPending") or [])
        wake(s, now)
        s["sleepPending"] = []
        text = f"被叫醒了（之前有 {n} 次没理的打扰）" if n else "醒了，还是有点糊"

    elif kind == "keep_sleeping":
        if s.get("sleepSince") is None:
            return {"ok": False, "text": "本来就醒着", "state": s}
        mins = min(720, max(0, int(_num(opts.get("minutes")))))
        if mins > 0:
            s["sleepUntil"] = _num(s["sleepUntil"]) + mins * 60_000
        n = len(s.get("sleepPending") or [])
        s["sleepPending"] = []
        text = f"翻了个身继续睡，把 {n} 次打扰挡掉了" if n else "继续睡"

    elif kind == "activity":
        lv = int(clamp(_num(opts.get("level"), 2), 1, 3))
        if lv >= 2 and _num(s["energy"]) < 18:
            return {"ok": False, "text": "太累了，动不起来", "state": s}
        s["activity"] = {"level": lv, "at": now, "recent": {"level": lv, "at": now}}
        s["energy"] = clamp(_num(s["energy"]) - (3 if lv == 1 else 7 if lv == 2 else 12))
        s["drowsy"] = clamp(_num(s["drowsy"]) - (2 if lv == 1 else 5 if lv == 2 else 8))
        s["soreness"] = clamp(_num(s["soreness"]) + (2 if lv == 1 else 8 if lv == 2 else 16))
        s["hyd"] = clamp(_num(s["hyd"]) - (1 if lv == 1 else 3 if lv == 2 else 6))
        adjust_mood(s, 2 if lv >= 2 else 1)
        touched("activity")
        text = ["", "走了一会儿，身上松快些", "活动了一阵，有点喘", "剧烈动了一通，腿都软了"][lv]

    elif kind == "env":
        env = s.setdefault("env", {"light": "normal", "noise": "normal", "temp": 22})
        _l = _norm_word(opts.get("light"), LIGHT_ALIASES, ("bright", "normal", "dark"))
        _n = _norm_word(opts.get("noise"), NOISE_ALIASES, ("quiet", "normal", "loud"))
        if _l: env["light"] = _l
        if _n: env["noise"] = _n
        if _finite(opts.get("ambientTemp")): env["temp"] = clamp(_num(opts.get("ambientTemp")), -20, 45)
        touched("env")
        text = f"环境：光线{env['light']}、周围{env['noise']}、{env['temp']}°C"

    elif kind == "toilet":
        if _num(s["bladder"]) < 20:
            return {"ok": False, "text": "现在没什么感觉", "state": s}
        s["bladder"] = clamp(_num(s["bladder"]) - 75)
        adjust_mood(s, 2)
        touched("toilet")
        text = "去了一趟厕所，松快下来"

    elif kind in ("relax", "pet"):
        if kind == "relax":
            s["stress"] = clamp(_num(s["stress"]) - 10)
            s["energy"] = clamp(_num(s["energy"]) + 2)
            adjust_mood(s, 4)
            touched("relax")
            text = "摸了会儿鱼，人松下来一点"
        else:
            s["stress"] = clamp(_num(s["stress"]) - 8)
            s["anger"] = clamp(_num(s["anger"]) - 5)
            s["joy"] = clamp(_num(s["joy"]) + 6)
            sync_mood(s)
            touched("pet")
            text = "被摸头了，不承认但有点受用"

    elif kind == "praise":
        s["joy"] = clamp(_num(s["joy"], 64) + 8)
        s["libido"] = clamp(_num(s["libido"]) + 2)
        sync_mood(s)
        touched("praise")
        text = "被夸了，嘴上不说，尾巴尖动了一下"

    elif kind == "scold":
        boost = 1.5 if _num(s["stress"]) > 80 else 1.0
        s["anger"] = clamp(_num(s["anger"]) + 12 * boost)
        s["joy"] = clamp(_num(s["joy"], 64) - 6)
        s["sadness"] = clamp(_num(s["sadness"]) + 4)
        sync_mood(s)
        text = "被凶了，嘴上没说什么，心里记下了"

    elif kind == "cry":
        s["sadness"] = clamp(_num(s["sadness"]) + 16)
        s["stress"] = clamp(_num(s["stress"]) - 14)   # 哭出来反而卸掉一点
        s["hyd"] = clamp(_num(s["hyd"]) - 3)
        s["energy"] = clamp(_num(s["energy"]) - 5)
        sync_mood(s)
        touched("cry")
        text = "哭了一场，抽噎着缓不下来"

    elif kind == "laugh":
        s["joy"] = clamp(_num(s["joy"], 64) + 10)
        s["anger"] = clamp(_num(s["anger"]) - 8)
        s["stress"] = clamp(_num(s["stress"]) - 8)
        s["sadness"] = clamp(_num(s["sadness"]) - 4)
        sync_mood(s)
        touched("laugh")
        text = "被逗笑了，笑得停不下来"

    elif kind == "vomit":
        gut = clamp(_num(s["gut"]))
        if gut < 10 and _num(s["nausea"]) < 15:
            return {"ok": False, "text": "胃里没什么好吐的", "state": s}
        s["gut"] = clamp(gut * 0.35)
        s["nausea"] = clamp(_num(s["nausea"]) - 40)
        s["hyd"] = clamp(_num(s["hyd"]) - 6)
        s["energy"] = clamp(_num(s["energy"]) - 8)
        s["sat"] = clamp(_num(s["sat"]) - 10)
        adjust_mood(s, -3)
        touched("vomit")
        text = "吐了，胃里翻江倒海，吐完虚脱一样"

    elif kind == "sick":
        # 让模型/面板来决定生什么病、多重、几天：kind 传 cold/gastro/migraine/hangover
        if s.get("sick"):
            cur = disease_of(s)
            return {"ok": False, "text": f"已经在病了（{cur['label'] if cur else '不适'}），先养好再说", "state": s}
        dtype = str(opts.get("eventKind") or opts.get("what") or "cold").strip().lower()
        dtype = DISEASE_ALIASES.get(dtype, dtype)  # 模型可能传中文病名（肠胃炎…）
        if dtype not in DISEASES:
            dtype = "cold"
        start_sick(s, dtype, now, severity=opts.get("severity"), days=opts.get("days"))
        d = DISEASES[dtype]
        touched("sick")
        text = f"病倒了，{d['label']}起头了，身上开始难受"

    elif kind == "painkiller":
        sources = pain_sources(s, now)
        if not sources or sources[0]["value"] < 25:
            return {"ok": False, "text": "现在不疼，不用吃药", "state": s}
        amount = min(45, sources[0]["value"] * 0.8)
        s["relief"] = {"amount": amount, "until": now + 5 * HOUR, "total": 5 * HOUR}
        s["nausea"] = clamp(_num(s["nausea"]) + 4)
        adjust_mood(s, 3)
        touched("painkiller")
        text = f"吃了片止痛药，{sources[0]['label']}的疼慢慢压下去"

    elif kind == "heat":
        if _num(s["cramps"]) < 8:
            return {"ok": False, "text": "现在不疼，不用热敷", "state": s}
        s["cramps"] = clamp(_num(s["cramps"]) - 20)
        adjust_mood(s, 6)
        touched("heat")
        text = "抱着热水袋缩了一会儿，舒服点"

    elif kind == "period":
        c = cycle_info(s, now)
        if cycle_paused(s):
            return {"ok": False, "text": "现在不来月经，记了也没用", "state": s}
        s["cycle"]["startAt"] = now
        s["cramps"] = clamp(max(_num(s["cramps"]), 30))
        s["cycle"]["periodDays"] = next_period_days()
        s["cycle"]["length"] = next_length(s["cycle"].get("history"))
        touched("period")
        text = "记下来了，月经开始"

    elif kind == "clock":
        cfg = clock_cfg(s)
        s["clock"]["auto"] = not cfg["auto"]
        text = "关掉生物钟了，之后要人哄才睡" if cfg["auto"] else "生物钟开着，到点自己躺下"

    elif kind == "protect":
        cur = s.get("contraception") or "none"
        idx = CONTRA_ORDER.index(cur) if cur in CONTRA_ORDER else 0
        nxt = CONTRA_ORDER[(idx + 1) % len(CONTRA_ORDER)]
        s["contraception"] = nxt
        text = f"避孕方式换成「{CONTRACEPTION[nxt]['word']}」"

    elif kind == "test":
        touched("test")
        days = pregnancy_days(s, now)
        if days is not None and days < 10:
            return {"ok": False, "text": "才几天，测不出来，再等等", "state": s}
        if days is not None:
            text = f"验出来了：两条线，大概 {(days + 14) // 7} 周"
        else:
            text = "验了，一条线，没怀上"

    elif kind == "conceive":
        if cycle_paused(s):
            return {"ok": False, "text": "现在不方便", "state": s}
        touched("conceive")
        s["intimacy"]["count"] = int(s["intimacy"].get("count") or 0) + 1
        s["intimacy"]["lastAt"] = now
        fail = CONTRACEPTION.get(s.get("contraception") or "none", CONTRACEPTION["none"])["fail"]
        c = cycle_info(s, now)
        chance = 0.0
        if c["fertile"]:
            chance = 0.28 * fail
        elif not c["inPeriod"]:
            chance = 0.06 * fail
        if random.random() < chance:
            s["pregnant"] = {
                "sinceAt": now,
                "miscarryAt": now + (10 + random.randint(0, 30)) * DAY if random.random() < 0.12 else None,
                "laborAt": now + 266 * DAY,
                "sick": random.random() < 0.7,
            }
            text = "这一次好像中了——要等两周才测得出来"
        else:
            text = "结束了，这一次没中"

    elif kind == "birth":
        weeks = pregnancy_weeks(s, now)
        if weeks is None:
            return {"ok": False, "text": "现在没有怀孕", "state": s}
        if weeks < 37:
            return {"ok": False, "text": f"才孕 {weeks} 周，还早", "state": s}
        do_birth(s, now, early=weeks < 39)
        text = "早产了。累得说不出话。" if weeks < 39 else "生了。累得说不出话，但还行。"

    elif kind in ("sense", "taste", "smell"):
        what = str(opts.get("what") or "")[:20]
        line = str(opts.get("smell") or opts.get("taste") or opts.get("feel") or "")[:40]
        senses = s.setdefault("senses", {"log": [], "env": {"what": "", "smell": "", "at": None}})
        senses.setdefault("log", [])
        senses["log"].append({"at": now, "what": what, "line": line})
        senses["log"] = senses["log"][-12:]
        if what:
            senses["env"] = {"what": what, "smell": line, "at": now}
        like = opts.get("like")
        if _finite(like):
            adjust_mood(s, clamp(_num(like), -1, 1) * 6)
            s["nausea"] = clamp(_num(s["nausea"]) + (max(0.0, -_num(like)) * 8))
        text = f"记住了{what}的味道" if what else "记下了一点感觉"

    elif kind == "intimacy":
        st = int(clamp(_num(opts.get("stage"), 0), 0, 5))
        s["stage"] = st
        s["stageAt"] = now
        ar = opts.get("arousal")
        if _finite(ar):
            s["arousal"] = clamp(_num(ar))
        else:
            s["arousal"] = clamp(_num(s["arousal"]) + [0, 8, 14, 10, 25, -20][st])
        prot = opts.get("protectedFlag")
        it = s["intimacy"]
        if st > 0:
            if it.get("startedAt") is None:
                it["startedAt"] = now
            if prot is not None:
                it["protected"] = bool(prot)
        else:
            it["protected"] = None
            it["startedAt"] = None
            it["settled"] = False
            it["endedAt"] = now
        if st == 4:
            it["climax"] = int(it.get("climax") or 0) + 1
            it["lastAt"] = now
        s["temp"] = clamp(_num(s["temp"]) + [0, 0.2, 0.5, 0.8, 1.2, 0.3][st], 35, 42)
        text = f"现在在「{STAGE_WORD[st]}」"

    elif kind == "fill":
        amount = _num(opts.get("amount"), 60)
        added = add_fluid(s, amount, now)
        adjust_mood(s, -1.2)
        text = f"又灌进来一些（+{int(added)}）"

    elif kind == "clean":
        fl = s.get("fluid") or {}
        before = _num(fl.get("load"))
        fl["load"] = 0.0
        fl["at"] = now
        adjust_mood(s, 1.4)
        touched("clean")
        text = "清理干净了，里面空下来" if before > 0 else "本来就不脏"

    elif kind == "shower":
        s["lastWash"] = now
        s["stress"] = clamp(_num(s["stress"]) - 9)
        s["energy"] = clamp(_num(s["energy"]) - 4)
        adjust_mood(s, 2.2)
        touched("shower")
        text = "冲了个热水澡，身上松下来，皮肉都清爽了"

    elif kind == "brush":
        s["lastBrush"] = now
        adjust_mood(s, 1.2)
        touched("brush")
        text = "刷过牙，嘴里清清爽爽的"

    elif kind == "mark":
        mk = str(opts.get("markKind") or opts.get("what") or "other").strip().lower()
        # 模型可能直接传中文（吻痕/咬痕…），认下来，别静默落 other
        mk = MARK_KIND_ALIASES.get(mk, mk)
        if mk not in MARK_KINDS:
            mk = "other"
        days = _num(opts.get("days"), 2.0)
        days = max(0.2, min(30.0, days))
        pos = str(opts.get("markPos") or "").strip().lower()
        pos = MARK_POS_ALIASES.get(pos, pos)  # 中文位置（脖子/手腕…）归一成 key
        if pos not in MARK_POS:
            pos = MARK_POS_DEFAULT.get(mk, "")
        label, _sense = MARK_KINDS[mk]
        marks = [m for m in (s.get("marks") or []) if isinstance(m, dict)]
        marks.append({
            "kind": mk, "pos": pos, "label": label, "at": now,
            "days": round(days, 1), "until": now + int(days * DAY),
        })
        s["marks"] = marks[-8:]
        touched("mark")
        opts = dict(opts)
        opts["note"] = label
        text = f"留下了痕迹：{label}（大约 {days:g} 天会淡掉）"

    elif kind == "set":
        field = str(opts.get("setField") or "")
        val = opts.get("setValue")
        allow = ["sat", "hyd", "energy", "mood", "drowsy", "cramps", "tender", "libido",
                 "nausea", "arousal", "temp", "stress", "joy", "anger", "sadness", "fear"]
        if not field or not _finite(val):
            return {"ok": False, "text": "需要 field 和 value", "state": s}
        if field not in allow:
            return {"ok": False, "text": f"只能改这几个：{'、'.join(allow)}", "state": s}
        if field == "mood":
            penalty = _num(s["anger"]) * 0.8 + _num(s["sadness"]) * 0.6 + _num(s["fear"]) * 0.5
            s["joy"] = clamp(clamp(_num(val)) + penalty)
            sync_mood(s)
        else:
            s[field] = min(42.0, max(35.0, _num(val))) if field == "temp" else clamp(val)
            if field in ("joy", "anger", "sadness", "fear"):
                sync_mood(s)
        text = f"{LABELS.get(field, field)}：改成 {round(_num(s[field]), 1)}"

    elif kind == "status":
        text = ""

    elif kind == "medicine":
        sick = s.get("sick")
        if not sick:
            return {"ok": False, "text": "没生病，不用吃药", "state": s}
        if _finite(sick.get("medUntil")) and now < _num(sick.get("medUntil")):
            return {"ok": False, "text": "药效还在，先别重复吃", "state": s}
        sick["medUntil"] = now + 6 * HOUR
        sick["medCount"] = int(sick.get("medCount") or 0) + 1
        sick["daysTaken"] = int(sick.get("daysTaken") or 0) + 1
        sick["severity"] = clamp(_num(sick.get("severity"), 50) - 18)
        touched("medicine")
        med_word = {"cold": "感冒药", "gastro": "肠胃药", "migraine": "止痛片",
                    "hangover": "解酒药"}.get(sick.get("type"), "药")
        text = f"吃了{med_word}，症状缓解了一些，病程也会缩短"

    elif kind == "event":
        ek = str(opts.get("eventKind") or "other").lower()
        what = str(opts.get("what") or note or "")[:40]
        if not what:
            return {"ok": False, "text": "event 需要 what：说清楚发生了什么", "state": s}
        src = opts.get("changes")
        if not isinstance(src, dict):
            src = EVENT_BASE.get(ek, {})
        applied = []
        for k, v in src.items():
            lim = EVENT_FIELD_LIMITS.get(k)
            if not lim:
                continue
            num = _num(v, 0)
            if num == 0:
                continue
            before = _num(s.get(k))
            s[k] = min(lim[1], max(lim[0], before + num))
            applied.append(f"{LABELS.get(k, k)} {'+' if num > 0 else ''}{round(num, 1)}")
        if ek == "eat":
            touched("eat")
        if ek == "drink":
            touched("drink")
        if ek == "medicine":
            touched("medicine")
            sick = s.get("sick")
            if sick and not (_finite(sick.get("medUntil")) and now < _num(sick.get("medUntil"))):
                sick["medUntil"] = now + 6 * HOUR
                sick["daysTaken"] = int(sick.get("daysTaken") or 0) + 1
        if ek == "sense":
            senses = s.setdefault("senses", {"log": [], "env": {"what": "", "smell": "", "at": None}})
            senses.setdefault("log", [])
            senses["log"].append({"at": now, "what": what, "line": note[:40]})
            senses["log"] = senses["log"][-12:]
        if ek == "activity":
            s["activity"] = {"level": 2, "at": now, "recent": {"level": 2, "at": now}}
        like = opts.get("like")
        if _finite(like):
            adjust_mood(s, clamp(_num(like), -1, 1) * 6)
        elif ek in ("eat", "drink"):
            adjust_mood(s, 2)
        lst = s.setdefault("events", [])
        limit = int(opts.get("historyLimit") or 40)
        lst.append({"t": now, "kind": "event", "label": what[:12],
                    "tag": " ".join(applied)[:16], "note": note[:40]})
        if len(lst) > limit:
            del lst[: len(lst) - limit]
        touched("event")
        s["pain"] = pain_target_of(s, now)
        text = f"{what}（{'、'.join(applied)}）" if applied else what

    else:
        return {"ok": False, "text": f"不认识的生理动作：{kind}", "state": s}

    if kind != "event":  # event 分支自己写 events，不重复
        tag = ""
        if kind == "intimacy":
            tag = STAGE_WORD[int(clamp(_num(s.get("stage")), 0, 5))]
        elif kind == "set":
            tag = LABELS.get(str(opts.get("setField") or ""), "")
        record_event(
            s, kind, tag=tag,
            note=str(opts.get("note") or opts.get("what") or "")[:40],
            like=opts.get("like"), at=now,
            limit=int(opts.get("historyLimit") or 40),
        )
    sync_mood(s)
    s["updated"] = now
    return {"ok": True, "text": text, "state": s}


# ── 描述 ──────────────────────────────────────────────────

def _part_of_day(now: int, tz: int) -> str:
    h = local_of(now, tz)["h"]
    if h < 5: return "凌晨"
    if h < 9: return "早上"
    if h < 12: return "上午"
    if h < 14: return "中午"
    if h < 18: return "下午"
    if h < 23: return "晚上"
    return "深夜"


def _clock_str(now: int, tz: int) -> str:
    d = local_of(now, tz)
    return f"{d['mo']:02d}-{d['d']:02d} {d['h']:02d}:{d['mi']:02d}"


def _tz_text(tz: int) -> str:
    sign = "+" if tz <= 0 else "-"
    a = abs(tz)
    return f"UTC{sign}{a // 60:02d}:{a % 60:02d}"


def describe(s: dict, now: Optional[int] = None, r18: bool = True) -> dict:
    now = int(now or time.time() * 1000)
    cfg = clock_cfg(s)
    tz = cfg["tz"]
    asleep = s.get("sleepSince") is not None

    num = {k: (round(_num(s[k]), 1) if k == "temp" else rnd(s[k])) for k in KEYS}
    num["basalTemp"] = round(basal_temp_of(s, now), 1)
    num["fever"] = round(fever_of(s), 1)
    num["caffeine"] = rnd(caffeine_level(s, now))
    words = {k: word(k, _num(s[k]))[0] for k in ("sat", "hyd", "energy", "mood", "drowsy",
                                                  "cramps", "tender", "libido", "nausea", "arousal")}
    words["temp"] = ("高烧" if _num(s["temp"]) >= 39.6 else "发烧" if _num(s["temp"]) >= 38.6
                     else "低烧" if _num(s["temp"]) >= 37.6 else "微热" if _num(s["temp"]) >= 37.1
                     else "偏低" if _num(s["temp"]) < 36.0 else "正常")
    st = rnd(s["stress"])
    words["stress"] = ("快撑不住了" if st >= 81 else "压力大" if st >= 61
                       else "有点紧绷" if st >= 41 else "还好" if st >= 21 else "很松快")
    if not r18:
        for k in ("tender", "libido", "arousal"):
            words.pop(k, None)

    feels = []
    if _num(s["sat"]) < 25: feels.append("肚子在叫")
    elif _num(s["sat"]) < 48: feels.append("有点饿")
    if _num(s["hyd"]) < 25: feels.append("嗓子有点干")
    elif _num(s["hyd"]) < 48: feels.append("有点渴")
    if _num(s["energy"]) < 20: feels.append("胳膊抬不动")
    elif _num(s["energy"]) < 45: feels.append("有点乏")
    if _num(s["drowsy"]) > 70: feels.append("眼皮沉得厉害")
    elif _num(s["drowsy"]) > 45: feels.append("有点困")
    if _num(s["mood"]) < 35: feels.append("提不起劲")
    if _num(s["cramps"]) > 45:
        feels.append("腰酸得站不住" if pregnancy_weeks(s, now) is not None else "小腹绞得直不起腰")
    if _num(s["nausea"]) > 45: feels.append("一阵阵恶心")
    _d = disease_of(s)
    if _d: feels.append(_d["feel"])
    if _num(s["gut"]) > 92: feels.append("胃里撑得发胀")
    if _num(s["gut"]) < 15 and _num(s["sat"]) < 30: feels.append("胃里空得发慌")
    if _num(s["bladder"]) > 85: feels.append("憋得难受，坐不住")
    elif _num(s["bladder"]) > 68: feels.append("有点想上厕所")
    if _num(s["focus"]) < 40: feels.append("脑子有点糊")
    if _num(s["pain"]) > 55: feels.append("身上到处都疼")
    elif _num(s["pain"]) > 30: feels.append("隐隐地疼")
    elif _num(s["pain"]) > 12: feels.append("有点闷闷的疼")
    if _num(s["soreness"]) > 55: feels.append("肌肉酸得抬不起来")
    elif _num(s["soreness"]) > 22: feels.append("身上有点发酸")
    _c = cycle_info(s, now)
    _weeks = pregnancy_weeks(s, now)
    _hour = local_of(now, tz)["h"]
    _v = vitals_of(s, now, r18=r18)
    if _v["hrLevel"] in ("很快", "偏快"):
        feels.append(f"心跳{_v['hrLevel']}")
    if _v["breathLevel"] in ("又急又浅", "有点急促"):
        feels.append(f"呼吸{_v['breathLevel']}")
    if _v["thermal"] in ("冷得发抖", "有点发冷", "有点发燥", "闷得发烫"):
        feels.append(f"身上{_v['thermal']}")
    _sf = surface_of(s, now, r18=r18, cycle=_c, weeks=_weeks, hour=_hour)
    for x in _sf["lines"][:2]:
        feels.append(x)
    for _m in _sf["marks"][:1]:
        feels.append(_m.get("line") or _m.get("label") or "")
    if st >= 70: feels.append("心里绷得紧")
    if _num(s["anger"]) >= 55: feels.append("火气还没消")
    if _num(s["sadness"]) >= 55: feels.append("胸口压着委屈")
    if _num(s["sat"]) > 88: feels.append("撑得只想躺着")
    if r18 and _num(s["arousal"]) > 88 and int(_num(s.get("stage"))) > 0: feels.append("身上烫得发慌")
    fl = s.get("fluid") or {}
    fpct = _num(fl.get("load")) / max(1, _num(fl.get("cap"), 200)) * 100
    if r18 and fpct >= 60: feels.append("里面胀得发酸")
    if not feels and _num(s["energy"]) > 80 and _num(s["drowsy"]) < 25: feels.append("身上很有劲")
    feels_text = "；".join(feels) + "。" if feels else "没什么特别的感觉。"

    c = _c
    weeks = _weeks
    if weeks is not None:
        cycle_line = f"怀孕第 {weeks} 周（{trimester(weeks)}）"
    elif s.get("postpartum") is not None:
        cycle_line = f"产后第 {postpartum_days(s, now)} 天"
    elif s.get("lactating") is not None:
        cycle_line = f"哺乳第 {lactation_weeks(s, now)} 周"
    else:
        cycle_line = f"周期第 {c['day']} 天 · {c['phaseWord']} · 距下次经期 {c['untilNext']} 天"
    extra = [f"长期避孕：{CONTRACEPTION.get(s.get('contraception') or 'none', CONTRACEPTION['none'])['word']}"]
    if c["inPeriod"]:
        extra.insert(0, f"经期第 {c['day']} 天")
    if c["pms"]:
        extra.append("经前")
    if c["fertile"]:
        extra.append("易孕期")

    env = env_of(s)
    env_line = f"光线{LIGHT_WORD[env['light']]} · 周围{NOISE_WORD[env['noise']]} · {env['temp']:g}°C"

    sick = s.get("sick")
    _d = disease_of(s)
    if sick and _d:
        stages = _d["stages"]
        stage = stages.get(sick.get("stage"), stages["onset"])
        days = max(1, int((now - _num(sick.get("since"))) // DAY) + 1)
        med = _finite(sick.get("medUntil")) and now < _num(sick.get("medUntil"))
        fever = "，在发烧" if fever_of(s) >= 1.5 else "，有点发热" if fever_of(s) > 0.4 else ""
        illness_line = f"{_d['label']}第 {days} 天 · {stage['word']} · 症状 {rnd(sick.get('severity'))}{fever}{' · 药还在起效' if med else ''}"
    else:
        illness_line = "目前没有疾病症状"

    sq = s.get("sleepQuality")
    if sq:
        q = SLEEP_QUALITY.get(sq, SLEEP_QUALITY["normal"])
        sleep_word = q["word"]
        sleep_tone = q["tone"]
        sleep_line = f"这一觉{q['word']}"
    elif s.get("lastSleepQuality"):
        q = SLEEP_QUALITY.get(s["lastSleepQuality"], SLEEP_QUALITY["normal"])
        sleep_word = q["word"]
        sleep_tone = q["tone"]
        sleep_line = f"上一觉{q['word']}"
    else:
        sleep_word, sleep_tone, sleep_line = "还没睡过", "muted", "还没睡过"

    stage = int(clamp(_num(s.get("stage")), 0, 5))
    it = s.get("intimacy") or {}
    stage_at = _num(s.get("stageAt"), 0)
    stage_for = hm(now - stage_at) if stage > 0 and stage_at else ""

    mb = _num(s.get("moodBias"))
    mood_bias_word = ("暖着" if mb >= 4 else "有点暖" if mb >= 2
                      else "沉下去了" if mb <= -4 else "有点沉" if mb <= -2 else "平")

    imp = (s.get("archive") or {}).get("impressions") or []
    recent_imp = [x for x in imp if now - _num(x.get("at")) < 7 * DAY]
    impression_line = ""
    if recent_imp:
        kinds = [EVENT_LABEL.get(x.get("kind"), x.get("kind")) for x in recent_imp[-3:]]
        impression_line = f"最近 7 天印象比较深的：{'、'.join(kinds)}"

    debt = sleep_debt_of(s, now)
    sources = pain_sources(s, now)

    craving_what = ""
    if _num(s["sat"]) < 45:
        craving_what = "现在想吃" if _num(s["sat"]) < 30 else "有点想找点吃的"
        craving_text = "现在想吃：什么都想吃，最好是热的" if _num(s["sat"]) < 30 else "有点想找点吃的"
    else:
        craving_text = ""

    return {
        "数值": num, "词": words, "feels": feels_text, "headline": feels_text.rstrip("。"),
        "illnessLine": illness_line,
        "sickRisk": sick_risk(s, now),
        "vitals": _v,
        "surface": _sf,
        "tips": tips_of(s, now, r18=r18, weeks=_weeks, hour=_hour),
        "envLine": env_line,
        "cycleLine": cycle_line, "cycleExtra": " · ".join(extra),
        "sleepQualityWord": sleep_word, "sleepQualityTone": sleep_tone, "sleepQualityLine": sleep_line,
        "painSources": sources, "sleepDebt": debt,
        "intimacy": {
            "stage": stage, "stageWord": STAGE_WORD[stage],
            "stageDesc": STAGE_DESC[stage], "stageTiming": stage_for,
            "protected": it.get("protected"),
        },
        "fluid": {
            "pct": fpct, "word": fluid_zone(fpct)["word"], "line": fluid_zone(fpct)["line"],
            "load": _num(fl.get("load")), "cap": _num(fl.get("cap"), 200),
        },
        "senses": s.get("senses") or {"log": [], "env": {"what": "", "smell": "", "at": None}},
        "craving": {"what": craving_what, "text": craving_text},
        "moodBias": mb, "moodBiasWord": mood_bias_word,
        "impressionLine": impression_line,
        "asleep": asleep,
        "clock": _clock_str(now, tz), "tzText": _tz_text(tz),
        "partOfDay": _part_of_day(now, tz),
        "timing": "睡着" if asleep else "醒着",
        "cycle": c, "weeks": weeks,
    }


def prompt_text(s: dict, now: Optional[int] = None, r18: bool = True) -> str:
    now = int(now or time.time() * 1000)
    d = describe(s, now, r18)
    n = d["数值"]

    mood_bits = []
    if n["joy"] >= 70: mood_bits.append("心情不错")
    if n["anger"] >= 25: mood_bits.append("有点火")
    if n["sadness"] >= 25: mood_bits.append("心里沉")
    if n["fear"] >= 25: mood_bits.append("有点不安")
    mood_text = "，".join(mood_bits) if mood_bits else "很平"

    warn = []
    if d["painSources"] and d["painSources"][0]["value"] >= 30:
        warn.append("疼在" + "、".join(x["label"] for x in d["painSources"]))
    if n["temp"] >= 37.1:
        warn.append(f"体温 {n['temp']}°C，在发热")
    elif n["temp"] <= 35.8:
        warn.append(f"体温 {n['temp']}°C，偏凉")
    if d["sleepDebt"] > 4:
        warn.append(f"这几天欠着 {round(d['sleepDebt'])} 小时觉")
    if relief_of(s, now) > 1:
        warn.append("止痛药还压着")

    lines = [
        "## 身体（生理状态）",
        f"{d['clock']}（{d['partOfDay']}，{d['tzText']}），{d['timing']}。",
        f"身体：{d['feels']}",
    ]
    _vt = d.get("vitals") or {}
    if _vt.get("note"):
        lines.append(
            f"体征：{vitals_line(_vt)}"
            "（这是身体的真实反应，用身体的话带出来就行，别写成播报）"
        )
    _sf = d.get("surface") or {}
    _sl = surface_line(_sf)
    if _sl:
        lines.append("体表：" + _sl + "（是真写在身上的细节，写两三条就够，别一口气全念完）")
    _tp = d.get("tips") or []
    if _tp:
        lines.append("身体小动作（挑一两个顺手用，不用每条都写、也不用每轮都提）：" + "；".join(_tp))
    if warn:
        lines.append("要留意：" + "；".join(warn) + "。")
    lines.append(f"心里：{mood_text}。")
    if s.get("sick"):
        lines.append(d["illnessLine"] + "。")
    else:
        rk = d.get("sickRisk") or {}
        if rk.get("value", 0) >= 0.25 and rk.get("reasons"):
            lines.append(
                "底子：现在身体有点虚（" + "、".join(rk["reasons"]) + "）。这种状态容易病倒——"
                "要不要让她病、生哪种、多严重、几天，你自己判断；"
                '决定病就调 physio(action="sick", kind=cold/gastro/migraine/hangover, severity=1-100, days=1-30)，'
                "不病就别提。"
            )
    lines.append(f"环境：{d['envLine']}。")
    if d["impressionLine"]:
        lines.append(d["impressionLine"] + "。这会影响你现在说话的软硬度，但别把次数念出来。")
    if d["craving"]["what"]:
        lines.append(d["craving"]["text"] + "。")
    if d["sleepQualityWord"] != "还没睡过":
        lines.append(f"睡眠：{d['sleepQualityLine']}。")
    if abs(d["moodBias"]) > 0.5:
        lines.append(
            f"这些事在心绪上还留着一笔：现在{d['moodBiasWord']}。"
            "接下来几句话的火气和软硬度照着这感觉来：心绪偏暖就松一点、好说话；"
            "偏沉就话短、带刺、懒得接，但别装没事，也别把账记成数字念出来。"
        )
    lines.append(f"生殖：{d['cycleLine']}。{d['cycleExtra']}。")
    if r18:
        it = d["intimacy"]
        if it["stage"] > 0:
            seg = f"亲密：现在在「{it['stageWord']}」（{it['stageDesc']}）"
            if it["stageTiming"]:
                seg += f"· 这一步已 {it['stageTiming']}"
            if it["protected"] is not None:
                seg += " · 这一回做了措施" if it["protected"] else " · 这一回没措施"
            lines.append(seg + "。")
        elif n["arousal"] >= 45:
            lines.append("亲密：没在推进，身上还有点热，散一会儿就下去了。")
        if d["fluid"]["pct"] >= 8:
            lines.append(
                f"身体里：{d['fluid']['word']}（{d['fluid']['line']}），会慢慢自己吸收掉。"
                "这是真有的事：会胀、会往下淌、坐着会想起来；"
                "要处理就调 physio(action=\"clean\")，别人又给了就 action=\"fill\"。别报数字，用身体的话说。"
            )
        senv = d["senses"].get("env") or {}
        if senv.get("what"):
            lines.append(f"身边的气味：{senv.get('smell') or senv['what']}（{ago(now, senv.get('at'))}）。")
        logs = d["senses"].get("log") or []
        if logs:
            lines.append("最近尝到/闻到：" + "；".join(
                f"{e.get('what')}（{e.get('line') or '无细节'}，{ago(now, e.get('at'))}）" for e in logs[-5:]
            ) + "。")

    lines += [
        "这是真实的身体，不是比喻：只有 physio 工具能改变它，不要自己编数值变化，也不用报数字。",
        "身体的感觉上面写了个大概，你可以顺着写细一点——她怎么动、哪里不舒服、呼吸什么样——但别翻译成百分比，也别每轮都说一遍，只有它变了或者对方问起才提。",
        "对方说了具体的东西（一碗面、一瓶冰可乐、扭到脚、被蚊子咬、闻到雨味、吃了什么药）时，不要只记「吃了」「受伤了」：先自己判断这件事在她身上会变成什么——吃了多少、有没有汤、辣不辣、烫不烫、扭到哪儿、有多疼、这药是退烧还是止痛还是助眠——再调 physio(action=\"event\", kind=…, what=…, changes={…}, note=…)。",
        "changes 只写加减多少，不写绝对值，例如 {\"sat\": 28, \"hyd\": 8, \"temp\": 0.2}；能改 sat hyd energy drowsy cramps tender libido nausea arousal temp stress joy anger sadness fear soreness gut bladder focus。疼痛不用直接改，扭伤写 soreness、痛经写 cramps，疼会自己算出来。",
        "拿不准就不传 changes，插件会按 kind 给个平均（eat 约 +20 饱食、drink 约 +16 水分、injury 约 +25 酸痛）。kind：eat 吃 / drink 喝 / medicine 吃药 / injury 受伤 / sense 感官 / activity 活动 / other 其他。",
        "药名不用管插件认不认识：布洛芬、蒙脱石散、感冒灵、褪黑素，你自己知道它管什么，就把该变的地方用 changes 改掉。action=\"medicine\" 只负责把「吃了药」记下来、顺便推进感冒病程，它不判断药效。",
        "饿了渴了困了累了疼了，可以顺手调 physio（eat/drink/coffee/sleep/wake/relax/pet/painkiller/heat/period/conceive/birth/protect/test）；状态差的时候话变短、火气上来一点，被投喂或睡过之后会缓过来。",
        "身上黏了、头发油了、口气不清新，就调 physio(action=\"shower\") 洗澡，或 physio(action=\"brush\") 刷牙——不用自己把这些抹掉，洗完刷完体表细节会跟着变。",
        "亲热完想留下痕迹（吻痕、咬痕、抓痕、淤青、嘴唇破了、勒痕），调 physio(action=\"mark\", mark_kind=hickey/bite/scratch/bruise/lip/rope, mark_where=neck/clavicle/shoulder/back/waist/thigh/wrist, days=2)，它会自己淡掉；没调过就别凭空写身上有印子。",
        "生物钟到点她会自己躺下、早上自己醒；被哄睡默认躺 4 小时，醒来还是按生物钟走。困成这样的时候别硬撑，也别装作精神很好。",
        "睡着的时候不要假装吃到、摸到、闻到——她睡着就真的没反应，醒了才知道。",
        "对方说的话里有「喂你」「摸摸头」「睡吧」「好笨」「好看」这类词时，身体会自动反应（不用你调工具），你只要顺着这个反应接话，别装作没发生。",
    ]
    if r18:
        lines += [
            "亲密进度由你实时判断，每轮都要看一眼关系有没有动：先调 physio(action=\"intimacy\", stage=…, arousal=…, protected=…) 记下来，再回话。stage：0 没开始 / 1 调情 / 2 前戏 / 3 性交中 / 4 到了 / 5 事后。",
            "阶段怎么描述：到了哪一步，就照那一步写——调情写「话开始变软，身体先醒」；前戏写「手和嘴都上来了，呼吸变重」；性交中写「进去了，节奏最密」；到了写「猛地一紧再松开」；事后写「贴着缓一缓，心跳落回去」。不要跳步。",
            "算推进的信号：贴上来、撒娇要抱、说想要、撩你、上手、脱衣服、明确要求继续或更近一步；不算的：普通关心、玩笑吐槽、日常闲聊、只说想你但没往下走。一次只记一步。",
            "对方说停、说不舒服、说不要，就调 stage=0 收回来，并照实回应，不用顺着往下演。",
        ]
    lines += [
        "心绪是会记账的：被投喂、被夸、被摸头会暖起来，被凶、被冷落、经期会沉下去，没人理的时间久了基线自己往下掉。它影响的是说话的火气和软硬度，不单独报分。",
        "经前乳房会胀、一碰就疼，经期和孕期、产后涨奶也一样；经期腰酸、脾气不好；经前那几天情绪起伏；怀孕会累、会想吃、会反胃。这些直接用身体感受表达出来，别把数值念给谁听。",
    ]
    return "\n".join(x for x in lines if x and x.strip())
