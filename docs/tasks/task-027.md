---
id: task-027
title: 支持 Agent 自主读取本地多模态文件与 Tool Result 视觉回传
status: done
depends_on: [task-025, task-026]
created: 2026-11-09
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **Agent 无法自主“看”本地文件（痛感现场）**：
   当前用户如果直接在聊天中说：“我工作区里有一个 `screenshot.png`，帮我看看里面画了什么”，PalBot 的 Agent 无法读取：
   - 现有的 `read_file` 工具硬编码了 `safe_path(path).read_text(encoding="utf-8")`，一旦尝试读取 `.png`、`.jpg` 等二进制文件，会立即抛出 `UnicodeDecodeError` 崩溃。
2. **工具调用链缺少多模态视觉回传通道**：
   在现有的 `agent_loop` 和 `wire.py` 中，工具执行结果均被视作纯文本字符串并包装在 `function_call_output` 的 `output: str` 中。缺少类似 `pi` 的多模态 Tool Result 机制（将读取的图片以 `input_image` 块回传给模型），导致模型在工具调用后无法真正获得视觉输入。
3. **防止会话历史膨胀与悬空失效**：
   若 Agent 读到的图片直接将巨大 Base64 塞入 `session.jsonl`，会导致会话文件几轮就膨胀几十兆；若仅存原始文件路径而不保存不可变副本，一旦用户后续删改原文件，历史回放即刻崩盘。

## 参考的 OSS 实现

1. **`opencode` (`packages/tui/src/util/media.ts` & `local-attachment.ts`)**：
   - **CAS 副本与哈希引用**：所有进入系统的媒体（无论是用户上传还是工具产出）一律存入 Blob Store 并抽象为 `media:<hash>` 引用标记；
   - **持久化防膨胀**：会话历史中严禁存储巨型 Base64，只持久化哈希标记；只有在最终向模型发送网络请求时，才由 Wire 传输层通过 Hash 惰性注水为 Base64 Data URL。
2. **`pi` (`packages/coding-agent/src/core/tools/read.ts` & `tool-result-images.ts`)**：
   - `read` 工具统一自适应处理文本与图像：探测扩展名与文件头；若为图像，读取二进制流并进行尺寸压缩归一化；
   - 在向 OpenAI Responses API 回传时，生成支持内容块列表的 `function_call_output`（`ResponseFunctionCallOutputItemList`），包含文本说明与 `input_image` 块，模型在下一轮思考时能立刻“看见”图像。

## 如何做（技术实现）

### 1. 升级 `read_file` 工具使其具备多模态自适应读取与 CAS 副本拷贝
- 在 `src/palbot/tools.py` 的 `read_file(path: str)` 中（**严格遵循既有 `safe_path` 权限校验，不修改 `security.py`**）：
  - 自动探测文件扩展名（图片格式如 `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.bmp` 等）；
  - 若为普通文本文件，保持原有逻辑按 `utf-8` 读取并返回截断文本；
  - 若为图片文件：
    1. 读取图片二进制数据；
    2. 调用 `MediaStore.save_file` 将其作为不可变副本安全拷贝入 `~/.palbot/media/blobs/<sha256>.<ext>`（CAS 去重持久化，免除原文件被删改带来的悬空失效风险）；
    3. 返回轻量结构化字典（**不含 Base64**）：
       ```python
       {
           "status": "success",
           "type": "image",
           "file_name": p.name,
           "media_id": ref["media_id"],
           "mime_type": ref["mime_type"],
           "size_bytes": ref["size_bytes"],
           "width": ref.get("width"),
           "height": ref.get("height"),
           "text": f"已成功读取图片文件 {p.name}（尺寸: {ref.get('width')}x{ref.get('height')}）",
       }
       ```

### 2. 会话持久化保持轻量标记（零 Base64 落盘）
- 在 `save_callback` 将 `function_call_output` 写盘到 `session.jsonl` 时：
  - `output` 字段仅保存上述轻量结构化字典（含 `media_id` 和摘要文本）；
  - `session.jsonl` 体积保持在几百字节级别，启动与恢复性能保持在 1ms 以内。

### 3. Wire 适配层实现 Tool Result 惰性注水（Lazy Hydration）
- 在 `src/palbot/wire.py` 中，当准备发送给 OpenAI Responses API 时：
  - 拦截 `type == "function_call_output"` 且 `output` 包含 `media_id` 的项目；
  - 动态从 `MediaStore` 读出二进制字节，转换为 `data:<mime>;base64,...`，将其组装为 OpenAI Responses 规范的数组格式：
    ```json
    {
      "type": "function_call_output",
      "call_id": "call_xxx",
      "output": [
        {"type": "input_text", "text": "已成功读取图片文件..."},
        {"type": "input_image", "image_url": "data:image/png;base64,..."}
      ]
    }
    ```
  - 模型接收到该报文后，视觉编码器被激活，进入看图分析流程；网络请求完毕后 Base64 内存随之释放。

## 要创建或修改的文件

- **修改**：`src/palbot/tools.py`（改造 `read_file` 描述与多模态返回结构，调用 MediaStore 保存副本）
- **修改**：`src/palbot/wire.py`（支持 `function_call_output` 包含 `media_id` 时的多模态数组惰性注水）
- **修改**：`src/palbot/agent.py`（确保 agent loop 处理工具输出时支持结构化字典结果并正确交由回调写盘）
- **新增测试**：`tests/test_tools_multimodal.py`（测试图片读取、CAS 副本保存、session.jsonl 无 Base64 验证与 Wire 回传格式）

## 验收标准

1. **自主读图**：用户输入“请读取工作区中的 demo.png 并描述”，模型主动发起 `read_file` 调用，成功读取图片并回传视觉块，模型能准确讲出图片内容。
2. **CAS 副本与抗删除**：工具读取图片后，原文件被用户删除或修改，后续多轮对话或重启后重新向模型发起请求，历史上下文依然能够通过 `~/.palbot/media/blobs/` 正常恢复并发送给模型。
3. **存储防膨胀**：`session.jsonl` 中记录的 `function_call_output` 只有轻量 `media_id` 和元数据，不包含任何长 Base64 字符串。
4. **文本兼容**：读取普通文本代码文件依然保持原来的纯文本返回与截断逻辑，无回退。
5. **测试与规范验证**：全量测试全绿，`python3 scripts/check_tasks.py` 检查通过。

## 不要做的事

- **绝对不触碰 `security.py`**：严格遵从既有的 `safe_path`、权限模式（`manual` / `default` / `turbo`）与审批流机制，不干涉或私自放宽沙箱路径权限。
- **不要把 Base64 写入 `session.jsonl`**：严格执行“标记在 JSONL，实体在 blobs，注水在内存，发送在 Wire”的分层防膨胀铁律。

## 备注

- 本任务将打通 Agent 端到端的双向多模态闭环：既支持用户主动上传图片，又支持 Agent 自主在磁盘上检索和读取图片。
