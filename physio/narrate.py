"""体征旁白：把引擎算出的心跳/呼吸/冷热，交给一个模型说成一句人话。

为什么单独一个模块：
- 引擎只负责「数」（确定性），这里负责「话」（语义）。分工不混。
- 主对话模型已经能看到体征，但「要不要额外说一句、怎么说」是另一种判断，
  可以独立交给另一个（更便宜/更会写字的）模型，不影响主对话。
- 这个模块不 import engine、不碰存档、不知道 AstrBot 细节；
  真正的 LLM 调用由调用方以 `llm_call` 协程注入，方便单测、方便换 provider。

调用约定：
    text = await narrate(vitals, llm_call)
    # llm_call: async (prompt: str, system_prompt: str) -> str
任何异常都吞掉、返回空串——旁白是锦上添花，绝不能拖累主对话。
"""

from __future__ import annotations

import asyncio
import re
from typing import Awaitable, Callable, Optional

# 交给模型时用的系统提示：只要感受，不要数字、不要剧情。
NARRATE_SYSTEM = (
    "你在给一个虚拟角色写『身体此刻的感觉』，只写一句中文，不超过 28 字。"
    "硬规则：不出现任何数字、不写心率/次数/血压这类医学词；用第一人称的身体感受；"
    "只描述给定体征带来的感觉，不回应任何人、不编新剧情、不加引号。"
    "示例：心口咚咚地擂，喘得说半句得停一下。"
)

# 强信号才值得单独说一句，避免每轮都念。
_STRONG_HR = {"很快", "偏快"}
_STRONG_BREATH = {"又急又浅", "有点急促"}
_STRONG_THERMAL = {"冷得发抖", "闷得发烫"}


def worth_narrating(v: Optional[dict]) -> bool:
    """体征是不是到了值得单独说一句的程度。"""
    if not v:
        return False
    return (
        v.get("hrLevel") in _STRONG_HR
        or v.get("breathLevel") in _STRONG_BREATH
        or v.get("thermal") in _STRONG_THERMAL
    )


def build_prompt(v: dict, scene: str = "") -> str:
    """把体征编码成给模型的事实，不直接给数字，给『分级』。"""
    body = (
        "角色此刻的体征：\n"
        f"- 心跳：{v.get('hrLevel', '平稳')}\n"
        f"- 呼吸：{v.get('breathLevel', '匀匀的')}\n"
        f"- 体感：{v.get('thermal', '不冷不热')}\n"
    )
    if scene:
        body += f"- 眼下：{scene}\n"
    return body + "请只写一句她身体此刻的感觉。"


_STRIP = re.compile(r"[\"'“”‘’\n\r]+")
_DIGITS = re.compile(r"\d")


def clean(text: Optional[str], maxlen: int = 40) -> str:
    """清洗模型输出：去引号换行、去数字、截断。"""
    if not text or not isinstance(text, str):
        return ""
    t = _STRIP.sub("", text).strip()
    # 去掉含数字的片段（模型有时会忍不住写"心跳100"），保险起见整句丢弃数字部分
    t = _DIGITS.sub("", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" ，,。.")
    if len(t) > maxlen:
        t = t[:maxlen]
    return t


async def narrate(
    v: Optional[dict],
    llm_call: Callable[[str, str], Awaitable[str]],
    *,
    scene: str = "",
    timeout: float = 8.0,
) -> str:
    """体征 → 一句话旁白。不值得说、调用失败、超时，都返回空串。"""
    if not worth_narrating(v):
        return ""
    prompt = build_prompt(v or {}, scene)
    try:
        raw = await asyncio.wait_for(llm_call(prompt, NARRATE_SYSTEM), timeout=timeout)
    except Exception:  # noqa: BLE001
        return ""
    return clean(raw)
