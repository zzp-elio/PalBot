# 开源 personal agent 调研（2026-11-05，数据来自 GitHub API，北京时间约 12:45 查询）

## 一、ChatGPT 提到的三个名字：都真实存在
| 名字 | 仓库 | Stars | 最近推送 (UTC+8) | 语言 | 许可 | 是什么 |
|---|---|---|---|---|---|---|
| OpenMausBot | milind-soni/OpenMausBot | 12.2k | 2026-11-05 | TypeScript | Apache-2.0 | 自称"开源版 Grok Bot"，bot 拥有自己的虚拟机 |
| Open Duet | Anil-matcha/open-duet | 6.8k | 2026-11-05 | Python | Apache-2.0 | 自托管的 Grok Bot / Claude Duet / OpenAI Dots / Meta Muse 替代品：命名 agent、指令、记忆、routines、独立电脑、执行前审批 |
| Open Duet（同名另一个） | CopilotKit/OpenDuet | 1.9k | 2026-11-05 | TypeScript | MIT | 主动式 agent 模板 |
| Comma | AFK-surf/Comma | 468 | 2026-10-27 | Elixir | AGPL-3.0 | 常驻、主动、"sessionless" 的个人助理，自称 Muse/Dots 替代品 |

注：Open Duet 的描述写的是 "Meta Muse"，所以 Muse 可能是 Meta 的产品而不是 OpenAI 的；Dots 是否 OpenAI 产品【未确认】，只见于这些仓库描述。

## 二、候选总表
| 项目 | Stars | 最近推送 | 语言 | 许可 | 一句话 | 值得看的部分 |
|---|---|---|---|---|---|---|
| openclaw/openclaw（已克隆） | 394k | 2026-11-05 | TS | MIT | 全平台个人 agent | 会话持久化、聊天渠道、cron/心跳 |
| NousResearch/hermes-agent（已克隆） | 261k | 2026-11-05 | Python | MIT | 会成长的 agent | 崩溃安全写盘、记忆、技能、Python 同语言 |
| HKUDS/nanobot | 49.8k | 2026-11-05 | Python | MIT | 轻量个人 agent | 代码小、Python，最接近 PalBot 体量：会话、记忆、cron、Telegram 等渠道 |
| khoj-ai/khoj | 38k | 2026-08-02 | Python | AGPL-3.0 | AI 第二大脑 | 定时自动化、文档检索 |
| letta-ai/letta | 25.4k | 2026-10-19 | —【语言未返回】 | Apache-2.0 | 有状态 agent（原 MemGPT） | 长期记忆分层、上下文压缩 |
| agent0ai/agent-zero | 19.7k | 2026-11-02 | Python | 非标准 | 通用 agent 框架 | 自建工具、记忆 |
| leon-ai/leon | 17.6k | 2026-11-05 | TS | MIT | 老牌开源个人助理 | 技能体系 |
| milind-soni/OpenMausBot | 12.2k | 2026-11-05 | TS | Apache-2.0 | 开源 Grok Bot | 虚拟机、routines、整体产品形态 |
| Anil-matcha/open-duet | 6.8k | 2026-11-05 | Python | Apache-2.0 | 开源 Duet/Dots | 记忆、routines、审批，Python |
| openinterpreter/01 | 5.2k | 2024-11-02 | Python | AGPL-3.0 | 语音界面 | 已一年未更新，不推荐 |
| AFK-surf/Comma | 468 | 2026-10-27 | Elixir | AGPL-3.0 | 常驻 sessionless 助理 | "单一连续对话"设计思路（语言不是障碍，看逻辑） |

OpenDAN（fiatrete/OpenDAN-Personal-AI-OS）：该地址查询无结果【未确认，可能改名或删除】。pi（badlogic/pi-mono）API 未返回，但已在 Mac 上克隆。

## 三、推荐克隆（放 /Users/zzp/zzp/oss-ref/）
1. HKUDS/nanobot —— Python、小、个人 agent 全套功能，PalBot 最好的对照
2. Anil-matcha/open-duet —— Python，Grok Bot 类产品形态（记忆、routines、审批）
3. milind-soni/OpenMausBot —— 最贴近 Grok Bot 的开源实现
4. letta-ai/letta —— 记忆/压缩专题参考
5. AFK-surf/Comma —— 看"单一连续对话、sessionless"思路
