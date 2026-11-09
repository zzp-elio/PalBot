# 多模态能力（图片、音频、视频）调研与系统架构设计

> 本文针对 PalBot 引入多模态（图片、音频、视频）交互能力进行深度技术调研。
> 结合本地 `/Users/zzp/zzp/oss-ref/` 下全部 12 个开源项目的源码实现，深入剖析存储持久化、Agent Loop 改造、协议适配与交互设计的核心挑战与工程落地方案。

---

## 1. 痛感先行：为什么纯文本架构升级多模态会"翻车"？

在现有的 PalBot 架构中，整个系统基于"**纯文本是轻量的**"这一隐式假设：
1. **会话落盘直接写 JSONL**（`src/palbot/session.py`）：每条消息 `item` 产生的字典直接 `json.dumps()` 写入 `session.jsonl`。
2. **Wire 协议几乎 1:1 对等**（`src/palbot/wire.py`）：本地 `history` 里的数据直接清洗掉控制字段后发给上游 API。
3. **终端纯文本渲染**（`src/palbot/tui.py` / `cli.py`）：假定内容都是 `str`，按字流式输出。

如果缺乏针对性设计，粗暴地把图片或音视频转为 Base64 塞进消息字典中，会导致灾难性的工程痛点：
- **存储灾难（Storage Bloat）**：一张 4K 截图或 10 秒语音的 Base64 编码体积在 5MB~15MB 之间。3~5 轮对话后，单个 `session.jsonl` 文件将瞬间膨胀至上百 MB！
- **启动与恢复卡死**：每次重启或新回合加载 `load_history` 时，解析数百兆的 Base64 JSON 字符串会导致巨大的 CPU 与内存毛刺，甚至让 UI 直接冻结。
- **上游传输超时与连接中断（Bricking Sessions）**：正如 Letta 和 Pi 社区踩坑暴露的血泪教训（Pi Issue #2810, #4642, #5369），当多轮历史携带累计超过 8MB~15MB 的图片请求上游网关时，往往不会报优雅的 400/413，而是触发代理层、中转站或 CDN 的原生连接中断（`Connection error` / SSE header timeout），导致整个会话永久损坏（Bricked）。
- **Token 爆炸与缓存失效**：模型处理高分辨率图像需要消耗成百上千的视觉 Token；多轮持续回传未缩放的旧图像不仅费用极速飙升，而且容易因超过上下文窗口而挤占推理空间。

因此，**多模态绝不是简单地把字符串变成 Base64 传给 API**，必须在持久化层、Agent Loop 与协议传输层建立明确的解耦和防御机制。

---

## 2. OSS 参考实现全景审查（12 个项目逐一剖析）

针对 `/Users/zzp/zzp/oss-ref/` 下的 12 个开源项目，我们全面检索并逐一分析了它们的实现情况：

| 开源项目 | 多模态支持状态 | 核心涉及模块与文件路径 | 关键设计机制与为什么这么做 |
|---|---|---|---|
| **nanobot** | 深度支持（图像+语音转录+多模态工具） | `nanobot/providers/images.py`<br>`nanobot/providers/openai_responses/converters.py`<br>`nanobot/audio/transcription.py`<br>`nanobot/channels/websocket/attachment_store.py` | 1. **图像自适应预算压缩**：设定 `INLINE_IMAGE_BYTE_BUDGET = 1MB`，超过则用 Pillow 自动按 Lanczos 算法等比缩放并压缩为 JPEG，防止超大图像压垮 API。<br>2. **Responses API 原生转换**：用户消息和工具输出自动转换为 `input_image`（带 `detail: auto`）与 `input_text`。<br>3. **独立媒体存储**：媒体文件隔离在 `media/` 目录，会话中按路径引用。<br>4. **双轨音频转录**：支持 Groq/OpenAI Whisper 云端转录，同时支持本地 ASR。 |
| **pi** | 核心架构支持（图像+语音双工） | `packages/coding-agent/docs/message-types.md`<br>`packages/coding-agent/docs/session-format.md`<br>`packages/coding-agent/src/utils/tool-result-images.ts`<br>`apps/p2/plugins/voice/protocol.ts` | 1. **结构化消息块**：消息由 `TextContent`、`ImageContent`、`ThinkingContent`、`ToolCall` 组成，`ImageContent` 标明 `mimeType` 与 Base64。<br>2. **工具输出图像正规化**：截获工具返回的图像（如 BMP），自动探测尺寸、强制转换为标准 PNG 并限幅。<br>3. **Voice 实时音频流**：采用 WebRTC/WebSocket 传输 16kHz PCM16 二进制流，内置 VAD（静音检测）与打断（Barge-in）机制。 |
| **openclaw** | 深度工业级支持（媒体生命周期+语音+视频） | `src/media/store.ts`<br>`src/media/prompt-image-input.ts`<br>`src/media/audio-transcode.ts`<br>`src/talk/client-voice-session.ts` | 1. **磁盘媒体资产池与 SQLite 引用解耦**：持久化会话记录中仅保存 `media_id` 与引用路径，严禁把原始二进制塞进会话历史；由专门的 Reaper 进程管理物理生命周期。<br>2. **FFmpeg 转码流水线**：接入音频/视频时自动调用本地 FFmpeg/ffprobe 转码并提取元数据。<br>3. **媒体水化与抑制（Hydration Suppression）**：历史轮次中的旧图片在多轮之后自动抑制注水，转为文字事实描述，节省带宽与 Token。 |
| **hermes-agent** | 深度工程级支持（历史预算+辅助模型路由+视频抽帧） | `tools/vision_tools.py`<br>`tools/vision_tools_history_budget.py`<br>`tools/vision_tools_image_prep.py`<br>`tools/transcription_streaming.py`<br>`tools/tts_streaming.py` | 1. **会话历史复用预算（History Reuse Budget）**：严格限制单个图像嵌入上限（默认 256KB），并限制同一张图片在多轮中的重复发送次数（`max_calls_per_image`），防止子 agent 反复重传截图烧钱。<br>2. **双模路由**：主模型若支持视觉则直接注入多模态信封；若主模型是纯文本模型，则由轻量辅助视觉模型先将图片总结为文本后喂入。<br>3. **视频关键帧采样**：视频工具通过时间抽取关键帧序列（限帧上限），转为带时间戳的多图信封。 |
| **opencode** | 现代化规范设计（内容寻址 Blob 存储+优雅降级） | `packages/core/src/session/blob.ts`<br>`packages/schema/src/prompt.ts`<br>`packages/schema/src/session-message.ts`<br>`packages/ai/src/protocols/open-responses.ts` | 1. **Content-Addressable Blob 存储**：以 `media:<sha256>` 内容哈希作为引用，会话数据只记录引用（`FileRef` / `MediaRef`），物理数据存在 BlobTable/磁盘。<br>2. **发送时注水（Hydration）与丢失保底**：发送给模型前才读取 Blob 注入 Base64；若文件被删除，安全降级为 `[media unavailable: name (mime)]`，绝不导致会话崩溃。<br>3. **严苛的 Base64 格式校验**：内置线性过滤器防范大文本正则回溯攻击。 |
| **codex** | 协议底层支持（Responses API 视觉与图像精细度） | `codex-rs/tools/src/image_detail.rs`<br>`codex-rs/tools/src/tool_output.rs` | 1. **Responses API 规范实现**：工具输出支持 `FunctionCallOutputContentItem::InputImage`。<br>2. **图像精细度（ImageDetail）治理**：支持校验模型是否具备 `supports_image_detail_original`，不满足时强制降级为 `auto` 或 `low`。<br>3. **日志与数据分离**：`ToolOutput::log_output()` 在打终端日志时主动剥离或精简媒体与加密内容，保证终端日志轻盈。 |
| **open-duet** | 实用型配额与多模态管理（音频+附件） | `backend/app/services/attachments.py`<br>`backend/app/services/audio_ingestion.py`<br>`backend/app/services/local_whisper.py` | 1. **严格的物理配额**：图片上限 10MB、文档 25MB、视频 50MB、单轮上限 8 个附件、单会话上限 200MB。<br>2. **目录隔离**：附件保存在隔离文件夹 `<root>/<thread_id>/<uuid><ext>`，旁边存放 `<uuid>.json` 记录原始文件名、sha256 与类型。<br>3. **本地与云端 Whisper 降级**：优先云端 Whisper，断网或无 key 时自动回退到本地 Whisper（Metal/CUDA 加速）。 |
| **OpenMausBot** | 沙箱隔离型附件处理 | `server/box-attachments.ts` | 1. **沙箱只读硬链接（Hard-link）**：用户输入的 `<attached-image path="...">` 标签被拦截，在执行环境里硬链接到对话专用的只读 `boxUploadsDir`，防止代码执行误改原始附件。<br>2. 偏向于将图片作为本地文件路径供工具读取。 |
| **letta-code** | 鲁棒性与异常规避典范（图片修剪+传输熔断） | `src/utils/message-image-normalization.ts`<br>`src/utils/image-resize.ts`<br>`src/backend/dev/pi-image-elision.ts`<br>`src/websocket/listener/image-policy.ts` | 1. **超大载荷传输熔断与图像淘汰（Image Elision）**：探测到请求体可能超过传输限制（如 8MB）且遇到网络断开时，立即判定为上下文溢出，触发上下文压缩并**优先修剪/淘汰历史轮次中的老旧图像**。<br>2. **图片规范化与重采样**：自动校验 Base64 完整性，调用 Sharp/Magick 重置图像尺寸。 |
| **comma** | 渠道型多模态接入（iMessage+语音） | `docs/messaging-voice.md` | 1. **突发消抖聚合（Burst Debouncing）**：对于外部通道（如 iMessage）在 2 秒内连续发来的文字和图片，自动合并为同一个回合的输入事件，避免拆成多次触发。<br>2. 严格限定事件大小（1MiB/事件，单条消息最多 10 张图/20MiB）。 |
| **deepseek-harness** | 消息协议与持久化严格解耦 | `python/sdk/tests/test_command_attachments_runtime.py`<br>`snapshots/session/read-image-attachment-path/` | 1. **持久化事件与网络报文物理分离**：持久化到会话日志的事件只存 `{"attachment": {"attachmentId": "sha256:...", "bytes": ...}}`；发给模型的 Request 报文才扩展成 Base64 `{"source": {"type": "base64", ...}}`。 |
| **dsh-superagent-prototype** | 外部源资源受限摄取 | `src/sources/feishu-image.ts`<br>`src/app/sessions.ts` | 1. **下载鉴权与隔离落盘**：从外部聊天工具（如飞书）下载图片到专用隔离临时目录，校验真实文件格式与大小，存入 Attachment 服务后再挂载给 Agent。 |

---

## 3. PalBot 多模态核心架构设计

结合这 12 个 OSS 的最佳实践与 PalBot 现有的架构（OpenAI Responses API + 追加写 JSONL + Textual TUI），我们设计出专属于 PalBot 的多模态架构方案：

### 3.1 存储持久化设计：外置媒体资产库（MediaStore）+ 轻量引用

**铁律：`session.jsonl` 中绝对不允许直接内联长篇大论的 Base64 字符串！**

#### (1) 资产目录结构
所有进入 PalBot 的外部媒体（用户发给 Agent 的截图/录音/视频，或 Agent 工具截取的屏幕），统一由 `MediaStore` 接管，存储在用户的 PalBot 运行时数据目录：
```text
~/.palbot/media/
├── blobs/
│   ├── a1b2c3d4...e8f9.png      # 以 SHA-256 哈希命名的真实二进制文件
│   └── f4e3d2c1...b8a7.wav
└── meta/
    └── a1b2c3d4...e8f9.json     # 元数据：mime_type, file_size, width, height, original_name, created_at
```

#### (2) 会话日志存储格式（Durable History）
在 `session.jsonl` 中，消息项保持轻量级（单条几十个字节）：
```json
{
  "type": "item",
  "ts": "2026-11-09T18:00:00+08:00",
  "item": {
    "type": "message",
    "role": "user",
    "content": [
      {
        "type": "input_text",
        "text": "帮我看看这个报错截图是什么原因？"
      },
      {
        "type": "input_image",
        "media_id": "sha256:a1b2c3d4...e8f9",
        "mime_type": "image/png",
        "file_name": "screenshot.png",
        "size_bytes": 142850,
        "width": 1280,
        "height": 720
      }
    ]
  }
}
```
**收益**：
- `session.jsonl` 文件永远是轻量纯文本，打开、加载、搜索、恢复毫秒级完成。
- 内容寻址（Content-Addressable）：同一张图片重复上传或工具重复生成时自动去重。
- TUI 启动时无需反序列化图像大内存，仅按需加载元数据。

---

### 3.2 报文转换层设计（`wire.py`）：发送时注水（Lazy Hydration）与历史淘汰（Elision）

网络报文转换是在发送给 OpenAI Responses API 的那一刹那发生的（`to_wire` / `build_input`）。

```mermaid
flowchart TD
    Disk[session.jsonl<br/>轻量引用 media_id] --> BuildInput[wire.py: build_input]
    MediaStore[~/.palbot/media/<br/>真实二进制文件] --> Hydrate[惰性注水 Hydration]
    BuildInput --> CheckAge{是否属于最新轮次?}
    CheckAge -- 是 --> Hydrate
    CheckAge -- 超过 N 轮 --> Elide[图像淘汰/占位符替换<br/>保留文本摘要，避免传输超时]
    Hydrate --> Compress{超过预算 1MB?}
    Compress -- 是 --> Resize[Pillow 压缩/等比缩放]
    Compress -- 否 --> Encode[Base64 编码]
    Resize --> Encode
    Encode --> APIPayload[Responses API Input<br/>input_image / input_audio]
    Elide --> APIPayload
    APIPayload --> RemoteAPI[OpenAI / 中转站 Responses API]
```

#### (1) Responses API 报文格式注入（OpenAI 规范）
- **图片**：
  ```python
  {
      "type": "input_image",
      "image_url": f"data:{mime_type};base64,{b64_string}",
      "detail": "auto",  # 可选 "low", "high", "auto"
  }
  ```
- **音频**：
  ```python
  {
      "type": "input_audio",
      "input_audio": {
          "data": b64_audio_string,
          "format": "wav",  # 支持 "wav", "mp3"
      },
  }
  ```
- **工具返回多模态（`function_call_output`）**：
  在 Responses API 中，工具不仅可以返回文本字符串，还可以返回内容块列表：
  ```python
  {
      "type": "function_call_output",
      "call_id": "call_abc123",
      "output": [
          {"type": "input_text", "text": "这是当前桌面的截图："},
          {"type": "input_image", "image_url": "data:image/png;base64,..."},
      ],
  }
  ```

#### (2) 图像自适应压缩（参考 nanobot）
在把文件转 Base64 之前，检查图像像素与体积：
- 若图像超过设定上限（如 1500px 宽/高 或 1MB 阈值），通过 Python `Pillow` 库按比例缩放，并压缩为 JPEG（85% 质量）。
- 绝不把动辄 10MB 的原始 PNG 塞进 HTTP Payload，确保请求稳定避开网关连接超时。

#### (3) 历史图像淘汰机制（Image Elision，参考 Hermes 与 Letta）
- 在多轮工具调用或长对话中，只对**当前活跃轮次及最近 1~2 轮**的图像注入完整 Base64。
- 对于更早轮次中的老旧图像，在 `build_input` 时自动替换为轻量文本占位符：
  `{"type": "input_text", "text": "[历史图像上下文: screenshot.png 已归档 (image/png)]"}`
- **效果**：既保留了模型对"曾经看过一张图"的记忆，又彻底杜绝了多轮对话请求体积无限膨胀导致的网关超时与 Token 烧穿。

---

### 3.3 视频与音频的处理策略

#### (1) 视频处理（Video）：关键帧采样 + 音频转录（开源工业级标准）
当前大部分大模型并不支持直接上传原生庞大的 `.mp4` 文件（或仅在特定专属云端 File API 支持）。
参考 `hermes-agent` 与多模态标准实践：
1. **抽帧（Temporal Subsampling）**：使用 `ffmpeg` 或轻量脚本，以 1 秒 1 帧（或总共提取最多 8~16 张关键帧）提取代表性截图。
2. **伴随音轨转录**：提取视频里的音频音轨，通过 Whisper 离线或在线转录为带时间戳的字幕文本。
3. **合成多模态信封**：
   ```text
   [00:01] <input_image 帧1> 字幕: 大家好，今天我们来演示...
   [00:05] <input_image 帧2> 字幕: 这里点击设置按钮...
   ```
这种方案完全不依赖专属供应商的专有视频接口，通用于所有多模态视觉模型。

#### (2) 音频处理（Audio）：双通道策略
- **输入（User -> Agent）**：
  - **通道 A（端到端原生音频）**：若模型是 `gpt-audio` 等支持音频输入的模型，通过 `input_audio` 原生喂入；
  - **通道 B（通用 ASR 转录先行，推荐作为基础底座）**：对于普通多模态模型（如 `gpt-4o`, `gpt-6-luna`, `claude` 等），在 PalBot 本地先调用 Whisper（本地 `whisper-cpp` / macOS Metal，或云端 Whisper API）将语音秒转为文字，并在消息中保留语音资产引用与转录结果。这保证了模型兼容性最大化。
- **输出（Agent -> User 语音播报）**：
  - Agent 回复完成后，或通过流式 TTS 服务将文本实时合成为语音播放，提供真正像秘书一样的有声交互。

---

### 3.4 终端交互与 TUI 体验（CLI & Textual）

在纯命令行或 Textual TUI 中，用户如何发送和感知多模态？
1. **用户输入多模态**：
   - **路径拖拽/直接输入**：在终端输入框里直接粘贴/拖入文件路径（如 `/Users/zzp/Desktop/photo.png`）或带有文本的描述。
   - **快捷命令**：`/image <path>`、`/audio <path>`、`/video <path>`。
   - **剪贴板一键粘贴**：按下快捷键（如 `Ctrl+V`），利用 macOS 原生 `pbpaste` 或 `pngpaste` 自动抓取系统剪贴板中的图片并存入 `MediaStore`。
2. **终端回显展示**：
   - 终端无法直接无缝渲染高质量位图，Textual 中展示精致的媒体卡片：
     `🖼️ [图片] screenshot.png (1920x1080, 142KB) · [回车/点击预览]`
   - 用户点击或通过快捷键，自动调用 macOS 原生 `open <path>`（使用 Preview/预览应用或 QuickLook）弹窗查看高清大图。

---

## 4. 演进路线图建议（渐进式构建）

为贯彻代码偏好中"**先写能跑的最直白版本，复杂度一层一层盖，不提前搭过度架构**"的原则，建议将多模态能力分为以下清晰递进的阶段：

### 阶段一：媒体存储底座与图片多模态基础（最小闭环）
1. **`MediaStore` 模块**：建立 `~/.palbot/media/` 资产目录，负责计算 sha256、落盘存储、返回 `MediaRef`。
2. **`session.py` 改造**：支持消息 `content` 为结构化 blocks（兼容旧纯文本字符串与多模态 blocks），落盘时仅持久化 `MediaRef`。
3. **`wire.py` 改造**：在 `to_wire` / `build_input` 中实现惰性注水（Lazy Hydration），将本地图片转为 Responses API 规范的 `input_image`（带尺寸安全缩放）。
4. **CLI/TUI 支持发图**：用户输入图片路径或执行 `/image <path> <说明>`，PalBot 能看图并解答。

### 阶段二：工具返回多模态（Tool Multimodal Results）
1. 允许工具（如未来的网页浏览工具、截图工具、绘图工具）直接返回图片二进制或文件路径。
2. `agent.py` 与 `session.py` 将工具输出包装为带有 `input_image` 的 `function_call_output`。

### 阶段三：长上下文防爆与历史图像淘汰（Image Elision）
1. 在 `wire.py` 中引入滑动窗口淘汰：对话超过 $N$ 轮后，自动将老旧历史图片替换为简短文本占位符，彻底保障网络传输鲁棒性与低成本。

### 阶段四：音频与视频支持（Audio & Video）
1. 接入音频录入与 Whisper 转录；
2. 接入视频切帧分析工具。

---

## 5. 总结

通过对本地 12 个 OSS 仓库的全面审视，我们看到了工业级个人 Agent 在处理多模态时的共性智慧：
- **存盘与传输必须解耦**：磁盘只认内容寻址的轻量引用，网络只在发送时即时注水（参考 OpenCode, OpenClaw, DeepSeek-Harness）。
- **必须敬畏传输层与上下文预算**：自适应压缩与历史淘汰是避免会话被超大载荷搞崩的关键法宝（参考 Letta-Code, Hermes, Nanobot）。
- **小步快跑，层层盖楼**：先以图片输入为突破口打通 Responses API 视觉通路，再平滑扩展工具截图与音视频。
