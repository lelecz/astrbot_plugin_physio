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

import time
from typing import Optional

HOUR = 3_600_000
DAY = 86_400_000

# 留下的痕迹：kind -> (标签, 一句描述)
MARK_KINDS = {
    "hickey": ("吻痕", "脖子侧面那块印子还没消，衣领一蹭就发烫"),
    "bite": ("咬痕", "肩头上那圈牙印，指腹按一下会缩"),
    "scratch": ("抓痕", "背上几道浅浅的抓痕，穿衣服时有点刺"),
    "bruise": ("淤青", "腿上那块淤青，压下去闷闷地疼"),
    "lip": ("嘴唇破了", "下唇咬破一小块，说话碰到会缩一下"),
    "rope": ("勒痕", "手腕上一圈浅浅的勒痕，还没退"),
    "other": ("一道痕迹", "身上多了点说不清的痕迹，自己知道在哪"),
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
        out.append(m)
    return out


def surface_of(s: dict, now: Optional[int] = None, r18: bool = True) -> dict:
    """脸色 / 嗓子 / 眼睛 / 身上 / 头发 / 口气 / 痕迹，加一句汇总。"""
    now = int(now or time.time() * 1000)
    n = lambda k, d=0.0: _num(s.get(k), d)  # noqa: E731

    temp = n("temp", 36.5)
    energy = _clamp(n("energy"), 0, 100)
    hyd = _clamp(n("hyd"), 0, 100)
    drowsy = _clamp(n("drowsy"), 0, 100)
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

    lines = [x for x in (face, voice, eyes, skin, hair, breath) if x]
    return {
        "face": face, "voice": voice, "eyes": eyes, "skin": skin,
        "hair": hair, "breath": breath,
        "marks": marks,
        "lines": lines,
    }


# 微动作：按状态给几个「身体在做什么」的候选。
# 用分数排序而不是随机，保证同一状态下 prompt 稳定，不抖。
def tips_of(s: dict, now: Optional[int] = None, r18: bool = True, limit: int = 3) -> list:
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
    for m in sf.get("marks") or []:
        line = m.get("line") or m.get("label")
        if line:
            bits.append(line)
    return "；".join(bits) + "。" if bits else ""
