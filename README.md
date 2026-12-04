# 生理状态（AstrBot 插件 v0.2.2）

[![GitHub](https://img.shields.io/badge/GitHub-lelecz%2Fastrbot_plugin_physio-blue?logo=github)](https://github.com/lelecz/astrbot_plugin_physio)

> 仓库地址：https://github.com/lelecz/astrbot_plugin_physio

本插件为 AstrBot 提供一套可持续演进的生理状态模拟系统。它将饱食、水分、精力、情绪、体温、疼痛、生殖周期与妊娠等状态纳入统一的引擎管理，并按真实时间推进衰减、耦合与派生计算，最终以每个会话独立的 JSON 文档持久化。

核心原理是将身体状态建模为一组随时间变化的状态量：其中既包括饱食、水分、精力等基础指标，也包括心情、疼痛、体温等派生指标。引擎在每次推进时先按时间差计算自然衰减，再处理指标之间的耦合关系，例如缺水可能引发头痛、睡眠债会削弱免疫、生殖周期会影响基础体温；随后重新计算派生值，并对所有数值执行边界约束。所有时间记录均为绝对时间戳，因此部署时区变化不会改写历史数据，只会影响显示结果与生物钟判断。

模型与引擎的边界是这套实现的关键。药效判断、食物识别、损伤程度评估等依赖语义理解的决策交由宿主模型完成，模型通过 `physio` 工具提交数值增量；插件负责将增量落地，完成 clamp、派生值更新、耦合计算、时间推进与持久化。这样的划分避免了在插件内维护药名表、食物表等庞大知识库，使状态变化既能贴合对话语境，又保持底层计算的确定性。

集成方式分为三层：其一，插件向模型暴露 `physio` 工具，供其在对话中主动调用；其二，插件在每轮 LLM 请求前注入一条体感式 prompt，例如「身上有点发酸」或「有点犯困」，仅在指标异常时显式提示，避免让模型直接读取数值表；其三，聊天文本中的关键词会由插件直接识别并触发对应动作，无需模型介入。管理侧提供 WebUI 面板，并通过 AstrBot 的插件 Web API 注册机制暴露内部接口，用于查看、调试和操作会话状态。

插件不启动独立服务、不依赖 API Key、不主动联网；所有计算均在本地完成。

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

每 15 秒自动刷新，右上角可以切会话。

后端三个接口（都挂在 `/{PLUGIN_NAME}/` 下）：

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/state?session=` | 读某个会话的完整状态 |
| POST | `/act` | 执行动作，body 是 `{session, action, ...参数}` |
| GET | `/sessions` | 列出所有会话 |

页面文件在 `views/panel/index.html`，单文件、无外部依赖、深色主题。
想改样式直接改这个 HTML，刷新页面就行，不用重载插件。

## 已知限制

- **prompt 注入时机**：`on_llm_request` 在 AstrBot 注入人格**之前**执行，某些版本下身体文本可能被后写入的 persona 覆盖。如果发现模型不知道身体状态，可以在人格里手动加一句「你的身体状态在 system prompt 末尾」，或者把插件挪到更靠后的 `priority`。
- 关键词表写在 `physio/lexicon.py`，想加词直接改那个文件。

## 版本

- v0.1.0：首次移植，对齐 dsh 版 v0.22.2 的 v8 状态与体感 prompt
- v0.2.0：加 WebUI 面板（`views/panel`）+ 三个后端 API
- v0.2.1：修时区符号（之前整体慢 8 小时）、睡着时 event 绕过睡眠保护、验孕当天出阳性、
  生产没有孕周下限、正常动作不记事件和心绪账、Web API 丢参数、会话名路径穿越、
  流产/生产没有身体后果
- v0.2.2：时区回退跟随系统本地时区（不再硬回退东八区，UTC 环境下不再快 8 小时）；
  自动生产从 280 天改为 266 天（40 周），并给老存档加 40 周兜底
