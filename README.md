# 生理状态（AstrBot 插件 v0.4.3）

[![GitHub](https://img.shields.io/badge/GitHub-lelecz%2Fastrbot_plugin_physio-blue?logo=github)](https://github.com/lelecz/astrbot_plugin_physio)

> 仓库地址：https://github.com/lelecz/astrbot_plugin_physio

本插件为 AstrBot 提供一套可持续演进的生理状态模拟系统。它将饱食、水分、精力、情绪、体温、疼痛、生殖周期与妊娠等二十余项状态纳入统一引擎，所有指标依据真实时间推进，并按会话独立持久化；模型看到的是体感描述，而不是数值表。

### 原理：分层与分治

系统把「语义判断」和「数值演化」彻底分开。药效、食物、损伤部位与程度这类依赖对话语境的判断交给宿主模型——模型调用 `physio` 工具时只提交增量，例如 `changes={"temp": -0.6, "cramps": -30}`。插件内部不维护药名表、食物表，只负责把增量落到状态上，并执行后续所有确定性运算：边界约束（clamp）、派生指标、耦合关系与时间推进。语义层的自由度留给模型，机械层的正确性由引擎保证，这是整套设计的主轴。

状态量与状态量之间不是孤立的，而是构成一张耦合网：缺水提升头痛强度，累积睡眠债拉低免疫与注意力，月经周期改写基础体温与多项代谢速率，妊娠、哺乳期各自修正能量与消化速率。因此引擎每次推进都会重算全部派生值，而不是把指标当作独立计数器。

### 实现：时间推进与派生

引擎以毫秒时间戳为基准，`tick()` 按固定粒度向前切片（默认按小时 HOUR 步进），把一次可能长达数天的离线间隔拆成连续短步，避免一步跳变造成状态失真；同时保留睡眠分段，使睡眠时段的速率与清醒时段分别计算。

每项指标采用指数趋近式更新：

```
x ← x + (target − x) · (1 − e^(−k·Δt))
```

`target` 不是常数，而是由一组派生函数按当前状态实时求值：困意受昼夜节律 `circadian()`、环境光线与睡眠债影响；体温由周期基础值、发热、活动与环境四层叠加；疼痛取多个来源的加权合成并扣除止痛药余量；心情由喜怒哀惧四组情绪派生。这种写法让指标「趋向」某个由其他指标决定的目标，天然实现了耦合与平滑演化，而不是线性加减。

睡眠按质量分级并计入中途觉醒次数，生殖链路覆盖周期滚动、排卵按黄体期倒推、避孕失败率、早期流产与足月生产，验孕需受精满 10 天才有效。落盘前做一次 `migrate()` 兼容旧存档格式，每个会话一个 JSON，主文件损坏时读 `.bak`，两者皆不可用才重新初始化。

### 接入方式

三条路径与对话打通：每轮请求前由 `on_llm_request` 将体感文本追加到 system prompt，仅在发热、明显疼痛、睡眠债或药效残留等异常时额外点出，不向模型抛出数字；聊天文本经关键词表匹配后可直接触发动作，带冷却时间，无需模型介入；模型也可随时调用 `physio` 工具做精细控制。WebUI 面板基于 AstrBot 插件 Pages，后端注册 `state` / `act` / `sessions` / `reset` / `export` / `session` 等接口，前端为单文件页面，可直接查看或调试任一会话。

整套系统纯本地运行，不启动独立服务、不依赖 API Key、不主动联网；时区跟随部署环境，状态存的是绝对时间戳，改动时区不会改写历史数据。

## 装

把整个 `astrbot_plugin_physio` 目录放进 AstrBot 的插件目录：

```sh
# 源码部署
cp -r astrbot_plugin_physio /path/to/AstrBot/data/plugins/

# Docker 部署：把目录挂进容器的 data/plugins
```

然后重启 AstrBot，或在 WebUI → 插件 → 重载插件。

**不需要任何 API Key，不启动服务，不连外网。** 纯本地计算。

装好之后，在「人格设定」里把 `physio` 工具勾上（插件提供的工具默认要在人格里允许才会用）。

## 配置

插件带 `_conf_schema.json`，装好后在 AstrBot 的「插件 → 配置」里直接改，不用动源码。

| 配置项 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `enable_keyword` | 开关 | 开 | 聊天关键词自动触发动作 |
| `enable_prompt_injection` | 开关 | 开 | 每轮把体感注入 system prompt |
| `enable_r18` | 开关 | 开 | 允许 `intimacy` / `fill`，关掉只影响这两类 |
| `auto_sleep` | 开关 | 开 | 按生物钟在困意足够时自动入睡 |
| `auto_sick` | 开关 | 关 | 关：插件只算生病风险、由模型决定发不发病；开：回到随机抽签生病 |
| `vitals_narrator` | 文本 | 空 | 体征旁白模型：留空关闭；填 provider id 或 `default` |
| `vitals_narrator_interval` | 整数 | 45 | 旁白最短间隔秒数，5–600 |
| `event_history_limit` | 整数 | 40 | 每会话保留事件条数，10–200 |
| `panel_refresh_seconds` | 整数 | 15 | 面板自动刷新周期，5–300 |
| `timezone` | 文本 | 空 | IANA 时区名，如 `Asia/Shanghai`；空则跟随环境 |
| `keyword_rules` | 文本 | 空 | 自定义关键词表 JSON，空则用内置表 |

`keyword_rules` 的格式：

```json
[
  {"id": "feed", "label": "投喂", "action": "eat", "cooldown": 120,
   "words": ["喂你", "吃点东西", "来一口"]}
]
```

解析失败会回退内置表，不会让插件起不来。

## 它做什么

三层，都指向同一份状态：

| 层 | 触发 | 做什么 |
|---|---|---|
| **工具** | 模型自己判断 | `physio(action="event", kind="injury", what="扭到脚踝", changes={...})` |
| **prompt** | 每轮自动 | 把「身体：有点闷闷的疼；身上有点发酸」这类一句体感拼进 system prompt |
| **关键词** | 聊天里出现 | 「喂你吃点东西」「摸摸头」「好乖」「睡吧」→ 插件自己给反应，不用模型动手 |

### 分工：难的给模型，通用的给引擎

| 谁 | 管什么 |
|---|---|
| 模型 | 这是什么药、吃了多少、辣不辣、烫不烫、扭到哪儿、有多疼 |
| 引擎 | 时间衰减、耦合（缺水→头痛、睡眠债→免疫）、派生值、边界 clamp、落盘 |

所以插件里**没有药名表、没有食物表**。模型说「吃了布洛芬」就自己判断该退烧该止痛，
然后 `changes={"temp": -0.6, "cramps": -30}`。插件只负责把数落下去。

## 状态

22 个指标：

```
饱食 水分 精力 心情 困意 痛经 胀痛 性欲 孕吐 唤起
体温 压力 喜悦 愤怒 悲伤 恐惧 免疫力
胃内容物 膀胱 注意力 疼痛 酸痛
```

- **心情**是派生的：`joy - anger×0.8 - sadness×0.6 - fear×0.5`
- **疼痛**是派生的：取最重来源 + 其余×40%，再减掉止痛药余量
- **体温**分层：基础（周期）+ 发热（疾病）+ 活动 + 环境
- 睡眠有质量（沉/还行/做梦/浅/噩梦）、中途醒、48 小时睡眠债
- 月经周期每轮浮动，排卵按黄体期 14 天倒推，有避孕失败率、早期流产；验孕要等受精满 10 天，太早测不出来

## 工具参数

| 参数 | 说明 |
|---|---|
| `action` | 见下 |
| `kind` | `event` 用：eat / drink / medicine / injury / sense / activity / other |
| `what` | `event` 用：发生了什么 |
| `changes` | `event` 用：加减多少，只写增量 |
| `note` | 一句话细节 |
| `minutes` / `level` / `field` / `value` / `stage` / `arousal` / `protected` / `amount` / `light` / `noise` / `ambient_temp` | 各自动作用 |

`action` 全表：

```
status eat drink coffee medicine activity toilet env sleep wake relax pet
praise scold painkiller heat period conceive birth protect test clock
intimacy sense taste smell set event keep_sleeping fill clean
```

## 落盘

```
data/plugin_data/astrbot_plugin_physio/<会话>.json
```

每个会话一份，主文件坏了读 `.bak`，两个都坏才重新出生。

## 时区

插件显示的时间跟随部署环境的时区：

- 设了 `TZ=Asia/Shanghai` → 东八区，跟北京时间一致
- `TZ=UTC` 或没设 `TZ` → 跟随系统本地时区

**想固定东八区，就在部署时设 `TZ=Asia/Shanghai`。**

插件存的是绝对时间戳，改时区不会改历史数据，只会改显示和生物钟的判时。

## WebUI 面板

装好之后，AstrBot 的「插件」页里点这个插件的入口，能看到一个面板：

- **现在**：一句话现状 + 时间 + 环境
- **身体**：22 个指标的进度条（颜色按严重度变），下面带一句形容
- **状态**：疾病、疼痛位置、周期、睡眠、心绪账，用小标签列出来
- **动作**：吃饭 / 喝水 / 咖啡 / 睡觉 / 醒来 / 摸鱼 / 摸头 / 活动 / 厕所 / 止痛药 / 热水袋 / 清理，点一下直接改数值

每 15 秒自动刷新，页面切到后台时暂停，右上角可以切会话。

后端接口（都挂在 `/{PLUGIN_NAME}/` 下）：

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/state?session=` | 读某个会话的完整状态 |
| POST | `/act` | 执行动作，body 是 `{session, action, ...参数}` |
| GET | `/sessions` | 列出所有会话 |
| POST | `/reset` | 把某个会话重置成初始状态 |
| GET | `/export?session=` | 导出会话存档；R18 关闭时返回脱敏副本 |
| DELETE | `/session?session=` | 删除某个会话的存档 |

页面文件在 `views/panel/index.html`，单文件、无外部依赖、深色主题。
想改样式直接改这个 HTML，刷新页面就行，不用重载插件。

## 已知限制

- **prompt 注入时机**：`on_llm_request` 在 AstrBot 注入人格**之前**执行，某些版本下 system prompt 里的身体文本可能被后写入的 persona 覆盖。v0.3.0 起额外把身体文本作为临时 `TextPart` 塞进 `extra_user_content_parts` 兜底；如果仍然被覆盖，可以在人格里补一句「身体状态见本轮附加内容」。
- **注入位置**：`injection_target` 可选 `system` / `part` / `both`，默认两边都写；嫌重复可以改成 `part`。
- 关键词表写在 `physio/lexicon.py`，想加词直接改那个文件。

## 版本

- v0.1.0：首次移植，对齐 dsh 版 v0.22.2 的 v8 状态与体感 prompt
- v0.2.0：加 WebUI 面板（`views/panel`）+ 三个后端 API
- v0.2.1：修时区符号（之前整体慢 8 小时）、睡着时 event 绕过睡眠保护、验孕当天出阳性、
  生产没有孕周下限、正常动作不记事件和心绪账、Web API 丢参数、会话名路径穿越、
  流产/生产没有身体后果
- v0.2.2：时区回退跟随系统本地时区（不再硬回退东八区，UTC 环境下不再快 8 小时）；
  自动生产从 280 天改为 266 天（40 周），并给老存档加 40 周兜底
- v0.3.0：加 `_conf_schema.json` 配置系统（关键词、注入、R18、自动睡眠、事件条数、
  面板刷新、时区、自定义词表）；面板加删除 / 重置 / 导出和事件时间线；
  补上 `extra_user_content_parts` 兜底注入；加 unittest 与 GitHub Actions
- v0.3.1：病程从「只有感冒」泛化成模板系统，新增肠胃炎、偏头痛、宿醉（各有阶段表、
  病程天数、是否发烧、结肠影响）；动作层新增哭 / 笑 / 呕吐 / 主动生病；
  耦合规则新增「压力→没胃口」「脱水→发昏」「疼痛→心情」「疾病→饱食/脱水/精力/免疫」；
  41 项单测
- v0.3.2：生病从「插件随机抽签」改为「交给模型决策」——新增 `auto_sick` 配置（默认关），
  关掉后插件只算 `sickRisk`（0-1 风险 + 原因）写进状态与 prompt，由模型自己判断要不要病、
  生哪种、多严重、几天（`sick` 动作新增 `severity` / `days` 参数）；打开则回到旧随机行为。
  45 项单测
- v0.4.0：加「生命体征」三件套——心跳、呼吸、体感冷热（`physio/vitals.py`），全部纯派生，
  不新增存档字段，自动进 describe / prompt；新增独立「体征旁白」模块 `physio/narrate.py`，
  可配置 `vitals_narrator` 指向另一个 provider 把体征写成一句话，失败静默降级、带节流。
  55 项单测
- v0.4.1：面板加「体征」卡——心跳（频率随心率联动的脉冲动画）、呼吸、体感冷热；
  生病风险显示为状态标签；snapshot 补 vitals / envTemp 字段。55 项单测
- v0.4.2：面板整体重构成「终端监控台」风格——黑底荧光绿、等宽字体、网格+扫描线、
  发光数据条、心跳频率联动脉冲点、终端式事件流与动作命令；功能不变。55 项单测
- v0.4.3：健壮性修复——vitals 不传 now 时正确用当前时间、旁白缓存真正复用（省模型调用）、
  `_trim_cache` 覆盖旁白缓存、`terminate` 先落盘未写缓冲。57 项单测
