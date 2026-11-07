---
id: task-019
title: 多条排队插话原子合并与对话轮次规范化
status: done
depends_on: [task-018]
created: 2026-11-06
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **连续多条 User 消息的气泡碎片化与协议隐患（痛感先行）**：
   在真实交互中，用户极常使用“回车分段流”（敲一句发一句，连续发 2~3 条短指令，如“不对”、“改用 utils.py”、“端口设为 8080”）。
   在此前 task-011 的实现中，`drain_steer()` 抽出的每个字符串都被单独封装成一个独立的 `{"role": "user", "content": text}`。
   这导致历史记录中连续出现多个独立的 `user` 气泡：
   - 破坏了业界标准的 `user -> assistant -> user` 规范交替轮次；
   - 部分严格遵循 ChatML 协议的模型和中转网关在遇到连续相同的 `role` 时，可能产生上下文注意力离散、甚至触发网关格式警告；
   - 产生大量重复的 JSON 字典封装冗余，降低了 Prompt 的凝聚力。
2. **聚焦模型注意力与上下文最简化**：
   将同一时间段内排队的所有插话原子熔接为一条复合的 user 消息（以 `\n` 分隔），模型能一眼统览用户的完整意图，上下文语义聚焦且完全契合 API 最佳实践。

## 开源产品给予的经验与设计启示

1. **`pi` (`/Users/zzp/zzp/oss-ref/pi`)**：
   - 源码位置：`packages/agent/src/agent-loop.ts` (L180-L215 & L304)
   - 核心启示：
     - Pi 在处理 steering 队列与 continuation 时，将排队捕获的消息作为一个整体批次（Batch）注入上下文，绝不在一个工具结果后连续追加多个分散的 user block。
2. **`nanobot` (`/Users/zzp/zzp/oss-ref/nanobot`)**：
   - 源码位置：`nanobot/session/history.py` (L43) & `nanobot/session/manager.py` (L68)
   - 核心启示：
     - Nanobot 在处理同一逻辑交互周期内产生的多行文本时，统一使用 `"\n".join(parts).strip()` 融合成一个单一的 `SessionMessage`，保证对话会话历史的清晰规范。
3. **`hermes-agent` (`/Users/zzp/zzp/oss-ref/hermes-agent`)**：
   - 源码位置：`hermes_cli/gateway_chat_view.py`
   - 核心启示：
     - 面对用户快速连续敲打的输入，在发送给模型时将其组织成结构化的单段文本，确保底层 OpenAI / Claude API 始终接收到语义收敛的整块 Prompt。

## 如何做（技术实现）

```mermaid
flowchart LR
    Queue["input_queue 队列: ['不对', '改用 utils.py', '端口设为 8080']"] --> Drain["drain_steer() / drain_queued_inputs() 一次性排空"]
    Drain --> Filter["过滤空行: ['不对', '改用 utils.py', '端口设为 8080']"]
    Filter --> Merge["原子换行拼接: '\n'.join(lines)"]
    Merge --> Single["生成单条规范 user 消息: {'role': 'user', 'content': '不对\n改用 utils.py\n端口设为 8080'}"]
    Single --> History["追加进 history 并落盘"]
```

### 1. 内层循环插话合并（`src/palbot/agent.py`）
- 在工具执行完成后的切口处，重构插话注入逻辑：
  ```python
  steer_texts = [t for t in drain_steer() if t]
  if steer_texts:
      user_msg = {"role": "user", "content": "\n".join(steer_texts)}
      history.append(user_msg)
      on_item(user_msg)
  ```
- 保证只要有插话，只产生且仅产生一条标准的 `user` 消息。

### 2. 外层循环排队输入合并（`src/palbot/cli.py`）
- 在主循环提取 `lines` 时，将多行排队输入同样合并为单条复合消息落盘：
  ```python
  if lines:
      user_item = {"role": "user", "content": "\n".join(lines)}
      history.append(user_item)
      save(user_item)
  ```

## 要创建或修改的文件

- **修改**：`src/palbot/agent.py`（内层循环中的多条插话自动换行合并）
- **修改**：`src/palbot/cli.py`（外层主循环中的多条排队输入合并）
- **修改测试**：`tests/test_agent.py`（更新多条插话注入测试，验证合并为单条规范 user 消息）

## 验收标准

1. **多条插话原子合并**：
   - 当 `drain_steer()` 返回多条插话（如 `["A", "B", "C"]`）时，`history` 中仅增加 1 条 `role: user` 消息；
   - 该消息的 `content` 严格为 `"A\nB\nC"`；
2. **单条插话平滑兼容**：
   - 当只有 1 条插话时，内容无多余换行，保持原始文本；
3. **空插话安全忽略**：
   - 若列表全为空字符串或 `drain_steer` 为空，不产生任何多余消息；
4. **外层输入规范化**：
   - CLI 启动时若排队多行输入，同样合并为单条 user 消息落盘；
5. **测试与质量**：
   - `uv run pytest` 全绿；
   - `uv run ruff check .` 零告警；
   - `python3 scripts/check_tasks.py` 严格通过。

## 不要做的事

- 不要改变 `drain_queue_steer` 的返回值类型（保持 `list[str]`，由业务层决定合并方式）。
- 不破坏原有 tool call 与 tool output 的配对关系。
- 不修改 `.env`。

## 备注

- 吸收了 Pi 与 Nanobot 对同一交互批次消息融合成单一 SessionMessage 的设计哲学，彻底根治了连续多条 user 气泡的碎片化隐患。
