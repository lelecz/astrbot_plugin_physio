"""体表细节：脸色、嗓子、眼睛、身上、头发、口气、留下的痕迹。

设计原则跟 vitals.py 一样：
- **纯派生**。从既有状态现算，不新增 tick、不进主循环。
- 唯一需要新东西的是两个时间戳（lastWash 洗澡 / lastBrush 刷牙），
  它们只在动作里被写一次，和 last["eat"] 是一个性质。
- marks（痕迹）是唯一带过期的：显式 action="mark" 留下，自己会淡掉。
- 不 import engine，避免循环依赖；只读 state 字典。

输出的是「能写进对话的细节」，不是数字表。
"""

from __future__ import annotations

import math
import random
import time
from typing import Optional

HOUR = 3_600_000
DAY = 86_400_000

# 留下的痕迹：kind -> (标签, 谓语)。位置另算，见 MARK_POS。
# 谓语跟「…的吻痕」拼在一起读，所以不要再重复主语。
MARK_KINDS = {
    "hickey": ("吻痕", "还没消，碰一下会有点发烫"),
    "bite": ("咬痕", "还在，指腹按一下会缩"),
    "scratch": ("抓痕", "浅浅的，穿衣服时有点刺"),
    "bruise": ("淤青", "颜色深了一块，压下去闷闷地疼"),
    "lip": ("嘴唇破了", "破了一小块，说话碰到会缩一下"),
    "rope": ("勒痕", "浅浅的一圈，还没退干净"),
    "other": ("一道痕迹", "说不清怎么来的，自己知道在哪"),
}

# 痕迹能落的地方。空字符串表示按 kind 的默认位置。
MARK_POS = {
    "neck": "脖子侧面",
    "clavicle": "锁骨窝",
    "shoulder": "肩头",
    "back": "背上",
    "waist": "腰侧",
    "thigh": "大腿内侧",
    "wrist": "手腕",
}
MARK_POS_DEFAULT = {
    "hickey": "neck", "bite": "shoulder", "scratch": "back",
    "bruise": "thigh", "lip": "", "rope": "wrist", "other": "",
}


def _num(v, d: float = 0.0) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return d
    if f != f or f in (float("inf"), float("-inf")):
        return d
    return f


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _hours_since(s: dict, kind: str, now: int) -> Optional[float]:
    """距上次某动作过了几小时；没有记录返回 None。"""
    last = s.get("last") or {}
    at = _num(last.get(kind), 0)
    if at <= 0:
        return None
    h = (now - at) / HOUR
    return h if h >= 0 else 0.0


def _hours_since_ts(ts, now: int) -> Optional[float]:
    at = _num(ts, 0)
    if at <= 0:
        return None
    h = (now - at) / HOUR
    return h if h >= 0 else 0.0


def _caffeine_now(s: dict, now: int) -> float:
    """咖啡因余量：跟 vitals.py 同一套衰减，半衰约 3.5 小时。"""
    c = s.get("caffeine") or {}
    at = _num(c.get("at"), 0)
    lvl = _num(c.get("level"), 0)
    if at <= 0 or lvl <= 0:
        return 0.0
    hrs = (now - at) / HOUR
    if hrs < 0:
        return lvl
    return max(0.0, lvl * math.exp(-hrs / 5.0))


def _mark_line(m: dict, now: int) -> tuple[str, str]:
    """一条痕迹此刻该怎么说：按位置拼，再按剩余天数说「淡了/快没了」。"""
    kind = m.get("kind") if isinstance(m.get("kind"), str) else "other"
    if kind not in MARK_KINDS:
        kind = "other"
    label, sense = MARK_KINDS[kind]
    pos_key = m.get("pos") if isinstance(m.get("pos"), str) else ""
    if pos_key not in MARK_POS:
        pos_key = MARK_POS_DEFAULT.get(kind, "")
    pos = MARK_POS.get(pos_key, "身上")

    at = _num(m.get("at"), 0)
    until = _num(m.get("until"), 0)
    span = until - at if until > at else 0
    frac = (until - now) / span if span > 0 else 1.0

    if kind == "lip":
        if frac <= 0.3:
            return label, "下唇的破口快长好了，只剩一点结痂"
        if frac <= 0.6:
            return label, "下唇咬破的地方淡了，碰到还是会缩一下"
        return label, "下唇破了一小块，说话碰到会缩一下"
    if frac <= 0.3:
        return label, f"{pos}的{label}快看不见了，只剩一点印子"
    if frac <= 0.6:
        return label, f"{pos}的{label}淡下去一些，只剩浅浅一层"
    if kind == "other":
        return label, f"{pos}多了点说不清的痕迹，自己知道在哪"
    return label, f"{pos}的{label}{sense}"


def marks_of(s: dict, now: Optional[int] = None) -> list:
    """还没淡掉的痕迹。"""
    now = int(now or time.time() * 1000)
    out = []
    for m in s.get("marks") or []:
        if not isinstance(m, dict):
            continue
        until = _num(m.get("until"), 0)
        if until <= 0:
            # 没存过期时间就按 at+days 现推；推不出来当它已经淡掉了，别永远挂着。
            at = _num(m.get("at"), 0)
            days = _num(m.get("days"), 0)
            until = at + days * DAY if at > 0 and days > 0 else 0
        if until <= 0 or now >= until:
            continue
        label, line = _mark_line(m, now)
        mm = dict(m)
        mm["label"] = label
        mm["line"] = line
        pos = mm.get("pos")
        if not isinstance(pos, str) or pos not in MARK_POS:
            mm["pos"] = MARK_POS_DEFAULT.get(mm.get("kind"), "")
        out.append(mm)
    return out


def surface_of(s: dict, now: Optional[int] = None, r18: bool = True,
               cycle: Optional[dict] = None, weeks: Optional[int] = None,
               hour: Optional[int] = None) -> dict:
    """脸色 / 嗓子 / 眼睛 / 手脚 / 寒战 / 身上 / 头发 / 口气 / 痕迹，加一句汇总。"""
    now = int(now or time.time() * 1000)
    n = lambda k, d=0.0: _num(s.get(k), d)  # noqa: E731

    temp = n("temp", 36.5)
    energy = _clamp(n("energy"), 0, 100)
    hyd = _clamp(n("hyd"), 0, 100)
    drowsy = _clamp(n("drowsy"), 0, 100)
    cramps = _clamp(n("cramps"), 0, 100)
    tender = _clamp(n("tender"), 0, 100)
    arousal = _clamp(n("arousal"), 0, 100) if r18 else 0.0
    sick = s.get("sick") or {}
    sick_type = sick.get("type")
    cried_h = _hours_since(s, "cry", now)
    wash_h = _hours_since_ts(s.get("lastWash"), now)
    brush_h = _hours_since_ts(s.get("lastBrush"), now)

    face = ""
    if temp >= 38.2:
        face = "脸颊烧得通红，一摸烫手"
    elif temp >= 37.3:
        face = "脸颊有点发烫发红"
    elif energy < 22 and hyd < 32:
        face = "脸色发白，嘴唇也没什么血色"
    elif r18 and arousal >= 62:
        face = "脸颊泛着红，一直红到耳根"

    voice = ""
    if cried_h is not None and cried_h < 3:
        voice = "嗓子哭得有点哑，说话发虚"
    elif sick_type == "cold" and _num(sick.get("severity")) > 30:
        voice = "鼻音很重，说一句要吸一下鼻子"
    elif drowsy > 78:
        voice = "声音拖得黏黏的，字都黏在一起"
    elif n("sadness") >= 62:
        voice = "声音闷闷的，不太想出声"

    eyes = ""
    if cried_h is not None and cried_h < 2:
        eyes = "眼睛哭得有点肿，还带着水光"
    elif drowsy > 70:
        eyes = "眼睛发涩，眨得比平时慢"

    hands = ""
    if temp >= 38.2:
        hands = "手心烫得厉害，攥一会儿就出汗"
    elif hyd < 30:
        hands = "指尖凉凉的，搓也搓不热"
    elif energy < 22:
        hands = "手抬起来没什么力气，指尖有点发白"

    chill = ""
    if sick_type and _num(sick.get("severity")) >= 55:
        stage = sick.get("stage")
        if stage in ("latent", "onset") and temp >= 37.6:
            chill = "裹着被子还打寒战，牙齿轻轻磕"
        elif stage == "recovery" and temp >= 37.0:
            chill = "出了一层汗，额发黏在脸上"

    pms = ""
    if cycle and cycle.get("pms"):
        if tender >= 30:
            pms = "胸口涨得发沉，下巴还冒了一颗小痘"
        elif cramps >= 22:
            pms = "后腰酸得想用手撑着，下巴冒了颗小痘"
        else:
            pms = "下巴冒了一颗小痘，一碰有点疼"

    caff = ""
    lvl = _caffeine_now(s, now)
    asleep = s.get("sleepSince") is not None
    if lvl >= 130:
        caff = "心口跳得有点乱，手抖得端不稳杯子"
    elif lvl >= 85:
        caff = "手心有点潮，坐不太住"
    elif lvl >= 55 and not asleep and hour is not None and (hour >= 20 or hour < 3):
        caff = "躺下了脑子还在转，睡不踏实"

    skin = ""
    act_h = _hours_since(s, "activity", now)
    if wash_h is None or wash_h > 44:
        skin = "身上黏得难受，自己都闻得到"
    elif wash_h > 20:
        skin = "身上有点黏，想冲一下"
    elif wash_h > 8 and act_h is not None and act_h < 1.5:
        skin = "出了一层薄汗，背上凉凉的"

    hair = ""
    if wash_h is None or wash_h > 52:
        hair = "头发有点油了，几缕贴在额头上"
    elif wash_h > 30:
        hair = "头发有点乱，压着没梳"

    breath = ""
    if brush_h is None or brush_h > 14:
        breath = "口气不太清新，说话会下意识挡一下"

    marks = marks_of(s, now)
    if not r18:
        marks = [m for m in marks if m.get("kind") not in ("hickey", "bite", "rope")]

    lines = [x for x in (face, chill, voice, eyes, hands, pms, caff, skin, hair, breath) if x][:6]
    return {
        "face": face, "voice": voice, "eyes": eyes, "skin": skin,
        "hair": hair, "breath": breath,
        "hands": hands, "chill": chill, "pms": pms, "caffeine": caff,
        "marks": marks,
        "lines": lines,
    }


# 微动作：按状态给几个「身体在做什么」的候选。
# 用分数排序而不是随机，保证同一状态下 prompt 稳定，不抖。
def tips_of(s: dict, now: Optional[int] = None, r18: bool = True, limit: int = 3,
            weeks: Optional[int] = None, hour: Optional[int] = None) -> list:
    now = int(now or time.time() * 1000)
    n = lambda k, d=0.0: _num(s.get(k), d)  # noqa: E731
    sick = s.get("sick") or {}
    scored = []

    def add(score: float, text: str) -> None:
        if score > 0:
            scored.append((round(score, 3), text))

    drowsy = _clamp(n("drowsy"), 0, 100)
    if drowsy >= 55:
        add(drowsy / 100, "揉眼睛、掩着嘴打个哈欠")
    energy = _clamp(n("energy"), 0, 100)
    if energy <= 28:
        add(0.85, "靠着不动，说话都懒得抬手")
    cramps = _clamp(n("cramps"), 0, 100)
    if cramps >= 38:
        add(0.9, "蜷起来，手一直按着小腹")
    sat = _clamp(n("sat"), 0, 100)
    if sat <= 32:
        add(0.72, "下意识捂着肚子")
    hyd = _clamp(n("hyd"), 0, 100)
    if hyd <= 30:
        add(0.7, "舔一下干掉的嘴唇")
    stress = _clamp(n("stress"), 0, 100)
    if stress >= 58 or n("fear") >= 40:
        add(max(stress / 100, n("fear") / 100), "攥着衣角，手指绞在一起")
    anger = _clamp(n("anger"), 0, 100)
    if anger >= 48:
        add(anger / 100, "别开脸，抱着手臂")
    sadness = _clamp(n("sadness"), 0, 100)
    if sadness >= 48:
        add(sadness / 100, "低着头，用指节蹭一下眼角")
    if sick:
        add(0.8, "吸了吸鼻子，清一下嗓子")
    if weeks is not None and weeks >= 18:
        # 胎动按天固定：同一天内不会一会儿有一会儿没有，避免 prompt 抖。
        seed = int(_num(s.get("born"), 0)) // DAY + (now // DAY) * 7
        if random.Random(seed).random() < 0.85:
            add(0.58, "手轻轻按在小腹上，像被里面顶了一下")
    soreness = _clamp(n("soreness"), 0, 100)
    if soreness >= 48:
        add(0.6, "反手捶一下后腰")
    pain = _clamp(n("pain"), 0, 100)
    if pain >= 40:
        add(0.62, "皱着眉换了个姿势")
    temp = n("temp", 36.5)
    env = s.get("env") or {}
    if temp >= 37.4 or _num(env.get("temp"), 22) <= 17:
        add(0.66, "缩着脖子，把手往袖子里收")
    if r18:
        arousal = _clamp(n("arousal"), 0, 100)
        if arousal >= 48:
            add(arousal / 130, "咬一下下唇，把视线移开")
        if arousal >= 75:
            add(0.55, "腿不自觉地并了一下")

    # 兜底，让候选永远够数
    fallback = ["把垂下来的头发别到耳后", "捏着衣角搓了两下", "抱着膝盖坐得靠里一点",
                "揉一下发酸的手腕", "歪着头想事情"]

    scored.sort(key=lambda x: -x[0])
    out = []
    for _, t in scored:
        if t not in out:
            out.append(t)
        if len(out) >= limit:
            break
    for t in fallback:
        if len(out) >= 2:
            break
        if t not in out:
            out.append(t)
    return out[:max(2, limit)]


def surface_line(sf: dict) -> str:
    """给 prompt 用的一行体表细节。"""
    if not sf:
        return ""
    bits = list(sf.get("lines") or [])
    for m in (sf.get("marks") or [])[:2]:
        line = m.get("line") or m.get("label")
        if line:
            bits.append(line)
    return "；".join(bits) + "。" if bits else ""
