"""生命体征：心跳、呼吸、体感冷热。

设计原则（对应「完整但不复杂」）：
- 全部是**纯派生**——从现有 22 个指标现算，不新增存储、不新增 tick、不进存档。
- 只输出「体感语言」，不出数值表：返回值里既有给面板/调试用的数字，也有给模型看的中文感受。
- 本模块不 import engine，避免循环依赖；只读 state 字典里的既有字段。
- 旁白模板 NARRATE_PROMPT 是给「另一个模型」用的独立入口，主引擎不关心它怎么被调用。
"""

from __future__ import annotations

import math
import time
from typing import Optional

HOUR = 3_600_000


def _num(v, d=0.0) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return d
    if math.isnan(f) or math.isinf(f):
        return d
    return f


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _recent_activity_level(s: dict, now: int) -> float:
    """最近 90 分钟内的活动强度衰减到 0，用来给心率和呼吸加成。"""
    act = s.get("activity") or {}
    rec = act.get("recent") or {}
    at = _num(rec.get("at"), 0)
    if at <= 0:
        return 0.0
    age_h = (now - at) / HOUR
    if age_h < 0 or age_h > 1.5:
        return 0.0
    return _clamp(_num(rec.get("level"), 0), 0, 3) * (1 - age_h / 1.5)


def _caffeine_now(s: dict, now: int) -> float:
    c = s.get("caffeine") or {}
    at = _num(c.get("at"), 0)
    lvl = _num(c.get("level"), 0)
    if at <= 0 or lvl <= 0:
        return 0.0
    hrs = (now - at) / HOUR
    if hrs < 0:
        return lvl
    return max(0.0, lvl * math.exp(-hrs / 5.0))  # 半衰约 3.5h


def vitals_of(s: dict, now: Optional[int] = None, r18: bool = True) -> dict:
    """算心率 / 呼吸 / 体感冷热，返回数字 + 分级词 + 一句中文感受。

    r18=False 时不把 arousal（唤起）算进心率与体感——否则能从「心跳很快」反推唤起值。
    """
    now = int(now or time.time() * 1000)
    asleep = s.get("sleepSince") is not None
    profile = s.get("profile") or {}
    metab = _clamp(_num(profile.get("metabolism"), 1.0), 0.7, 1.4)

    temp = _num(s.get("temp"), 36.5)
    arousal = _clamp(_num(s.get("arousal")), 0, 100) if r18 else 0.0
    stress = _clamp(_num(s.get("stress")), 0, 100)
    energy = _clamp(_num(s.get("energy")), 0, 100)
    hyd = _clamp(_num(s.get("hyd")), 0, 100)
    act_lvl = _recent_activity_level(s, now)
    caff = _caffeine_now(s, now)
    env = s.get("env") or {}
    env_t = _num(env.get("temp"), 22.0)

    # ── 心率 bpm ──────────────────────────────
    hr = 66 + (metab - 1.0) * 12
    hr += arousal * 0.30
    hr += max(0.0, stress - 50) * 0.28
    hr += max(0.0, temp - 36.8) * 9.0            # 发烧/体温高
    hr += act_lvl * 14
    hr += _clamp(caff * 0.10, 0, 12)
    if energy < 25:
        hr += 4                                   # 身体虚，代偿性偏快
    if asleep:
        hr -= 10
    hr = _clamp(hr, 52, 150)
    if hr >= 110:
        hr_level = "很快"
    elif hr >= 92:
        hr_level = "偏快"
    elif hr >= 78:
        hr_level = "略快"
    elif hr >= 62:
        hr_level = "平稳"
    else:
        hr_level = "偏慢"

    # ── 呼吸 次/分 + 深浅 ─────────────────────
    br = 14 + (metab - 1.0) * 3
    br += arousal * 0.055
    br += max(0.0, stress - 55) * 0.06
    br += max(0.0, temp - 37.0) * 2.2
    br += act_lvl * 3.2
    if asleep:
        br -= 2
    br = _clamp(br, 8, 34)
    # 鼻腔堵（感冒）会变浅、要靠嘴
    sick = s.get("sick") or {}
    congested = sick.get("type") == "cold" and _num(sick.get("severity")) > 35
    if br >= 24:
        br_level = "又急又浅"
    elif br >= 19:
        br_level = "有点急促"
    elif br <= 11:
        br_level = "又慢又深"
    else:
        br_level = "匀匀的"
    if congested and br_level in ("匀匀的", "又慢又深"):
        br_level = "有点堵，不太顺"

    # ── 体感冷热 ─────────────────────────────
    # 体感 = 环境温度为主，叠加核心体温偏离、发烧、脱水发凉
    felt = env_t + (temp - 36.6) * 8.0
    if hyd < 30:
        felt -= 2.0                               # 脱水人发凉
    if arousal > 70:
        felt += 2.5                               # 唤起身上发烫
    if stress > 70:
        felt += 1.2
    if felt < 14:
        thermal = "冷得发抖"
    elif felt < 19:
        thermal = "有点发冷"
    elif felt <= 25:
        thermal = "不冷不热"
    elif felt <= 29:
        thermal = "有点发燥"
    else:
        thermal = "闷得发烫"

    # ── 一句中文体感 ─────────────────────────
    bits = []
    if hr_level in ("很快", "偏快"):
        bits.append(f"心跳{hr_level}")
    if br_level in ("又急又浅", "有点急促", "有点堵，不太顺"):
        bits.append(f"呼吸{br_level}")
    if thermal in ("冷得发抖", "有点发冷", "有点发燥", "闷得发烫"):
        bits.append(f"身上{thermal}")
    note = "，".join(bits) + "。" if bits else ""

    return {
        "hr": int(round(hr)), "hrLevel": hr_level,
        "breath": int(round(br)), "breathLevel": br_level,
        "thermal": thermal,
        "note": note,
    }


def vitals_line(v: dict) -> str:
    """给 prompt 用的确定性一行：事实描述，不出数字。"""
    if not v:
        return ""
    return (f"心跳{v.get('hrLevel', '平稳')}，呼吸{v.get('breathLevel', '匀匀的')}，"
            f"体感{v.get('thermal', '不冷不热')}。")


# 独立旁白：把这个交给「另一个模型」时用的系统提示。
# 只描述感受，不报数字，不推进剧情，一句话以内。
NARRATE_PROMPT = (
    "你在给一个虚拟角色写『身体此刻的感觉』，只写一句中文，不超过 30 字。"
    "规则：不写数字、不写心率/次数这类医学词；用第一人称的身体感受；"
    "只根据给定的体征，不编造新剧情、不回应任何人。"
    "例如：『心口咚咚地擂，喘得说半句得停一下。』"
)
