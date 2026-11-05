# 002 自己写 agent loop，Pi 只作参考

- 日期：2026-11-05
- 状态：已采纳

## 背景
Pi（https://pi.dev ，earendil-works/pi）是一个极简、可深度扩展的开源 agent harness（TypeScript）。
它已经做好了 agent loop、消息队列（steering / follow-up）、中止、会话树、压缩和工具，
扩展几乎能挂到每个环节，也能用 RPC 或 SDK 嵌入。问题：PalBot 是否直接基于 Pi 开发，避免重复造轮子？

## 选项
1. 继续用 Python 自己写 loop，Pi 只当参考实现。
2. 把 Pi 当底座，PalBot 只做上层“秘书层”（定时任务、消息渠道、记忆、多任务）。
3. 折中：先自己写到能打断、能压缩，再评估是否迁移。

## 决定
选 1。

## 理由
- 自己掌控事件队列、可打断性和压缩，是做这个项目的主要目的，也是面试里最值得讲的部分。
- Pi 是 TypeScript，PalBot 是 Python 优先、uv 环境。
- loop 本身代码量不大，Pi 可以作为“参考答案”借鉴思路，不算白造。

## 后果
- 设计 loop 相关功能前，先查 `docs/research/pi-agent-loop.md` 里 Pi 的做法。
- 秘书层功能（cron、渠道、记忆）仍需自己做；Pi 不提供这些。
