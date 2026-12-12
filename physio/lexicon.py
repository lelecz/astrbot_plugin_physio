"""关键词表：聊天里出现这些话，插件自己给身体一个反应，不用模型动手。

顺序不是优先级——匹配时按「词更长优先」，同长度才看这里的顺序。
一条消息可能命中多条，调用方逐条尝试，第一条不适用（比如没痛经却吃止痛药）就落到下一条。
"""

DEFAULT_RULES = [
    {
        "id": "feed", "label": "投喂", "action": "eat", "cooldown": 120,
        "words": ["喂你", "投喂", "吃点东西", "吃点这个", "吃这个", "张嘴", "来一口", "给你吃", "喂点", "吃饭了"],
    },
    {
        "id": "drink", "label": "递水", "action": "drink", "cooldown": 120,
        "words": ["喝点水", "喝口水", "给你水", "递水", "喝水吧", "补水"],
    },
    {
        "id": "coffee", "label": "咖啡", "action": "coffee", "cooldown": 300,
        "words": ["咖啡", "提提神", "提神"],
    },
    {
        "id": "painkiller", "label": "止痛药", "action": "painkiller", "cooldown": 300,
        "words": ["止痛药", "吃片药", "吃点药", "止痛"],
    },
    {
        "id": "medicine", "label": "吃药", "action": "medicine", "cooldown": 300,
        "words": ["吃药", "吃片药", "感冒药", "退烧药", "吃点药"],
    },
    {
        "id": "pet", "label": "摸头", "action": "pet", "cooldown": 60,
        "words": ["摸头", "摸摸头", "抱抱", "贴贴", "揉揉", "顺毛", "拍头", "薅一把"],
    },
    {
        "id": "praise", "label": "被夸", "action": "praise", "cooldown": 120,
        "words": ["好看", "漂亮", "厉害", "可爱", "喜欢你", "真乖", "好乖", "说得对"],
    },
    {
        "id": "scold", "label": "被凶", "action": "scold", "cooldown": 120,
        "words": ["你笨", "好笨", "闭嘴", "别说了", "好烦", "烦死", "不想听"],
    },
    {
        "id": "sleep", "label": "哄睡", "action": "sleep", "cooldown": 600,
        "words": ["睡吧", "去睡", "哄你睡", "睡觉吧", "早点睡", "晚安"],
    },
    {
        "id": "wake", "label": "叫醒", "action": "wake", "cooldown": 120,
        "words": ["醒醒", "起床", "别睡了", "该起了"],
    },
    {
        "id": "heat", "label": "热水袋", "action": "heat", "cooldown": 300,
        "words": ["热水袋", "暖宝宝", "敷一下", "捂捂肚子"],
    },
    {
        "id": "period", "label": "记月经", "action": "period", "cooldown": 600,
        "words": ["来月经", "月经来了", "大姨妈", "记一下月经"],
    },
    {
        "id": "test", "label": "验孕", "action": "test", "cooldown": 600,
        "words": ["验孕", "测一下", "测测", "测个孕"],
    },
    {
        "id": "relax", "label": "摸鱼", "action": "relax", "cooldown": 120,
        "words": ["歇会", "休息一下", "摸鱼", "别干了"],
    },
    {
        "id": "toilet", "label": "厕所", "action": "toilet", "cooldown": 120,
        "words": ["上厕所", "去厕所", "尿尿", "憋不住"],
    },
    {
        "id": "shower", "label": "洗澡", "action": "shower", "cooldown": 600,
        "words": ["洗澡", "洗个澡", "去洗个澡", "冲个澡", "冲个凉", "泡个澡"],
    },
    {
        "id": "brush", "label": "刷牙", "action": "brush", "cooldown": 300,
        "words": ["刷牙", "刷个牙", "去刷牙", "漱漱口"],
    },
]


def normalize(text: str) -> str:
    return "".join(ch for ch in (text or "").lower() if not ch.isspace())


def match_rules(text: str, rules=None, now_ms: int = 0, last_hits: dict | None = None) -> list:
    """返回候选列表，长词优先、同长按规则顺序。每项带 cooled 标记。"""
    rules = rules if rules is not None else DEFAULT_RULES
    last_hits = last_hits or {}
    body = normalize(text)
    if not body:
        return []
    hits = []
    for rule in rules:
        best = None
        for w in rule.get("words") or []:
            nw = normalize(w)
            if not nw or nw not in body:
                continue
            if best is None or len(nw) > best[1]:
                best = (w, len(nw))
        if best:
            hits.append({"rule": rule, "word": best[0], "len": best[1]})
    hits.sort(key=lambda h: -h["len"])
    out = []
    for h in hits:
        last = last_hits.get(h["rule"]["id"], 0)
        cooled = (now_ms - last) < int(h["rule"].get("cooldown", 120)) * 1000
        out.append({"rule": h["rule"], "word": h["word"], "cooled": cooled})
    return out
