---
id: task-025
title: 多模态基础：MediaStore 资产管理与 Responses API 图片音频交互
status: done
depends_on: [task-024]
created: 2026-11-09
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

当前 PalBot 假定消息内容完全是纯文本字符串。当用户需要向作为秘书的 PalBot 发送报错截图、架构草图或语音备忘时，现有系统无法输入与感知多模态信息。
若粗暴地将多模态数据转为 Base64 塞进 `session.jsonl`，会导致：
1. 每次打开 PalBot 或刷新 TUI 时，`json.loads()` 解析数十兆纯文本 Base64 严重卡顿并耗尽内存；
2. 无法在发送前对超大单反/4K 截屏做自适应等比压缩，导致公网上传耗时数秒甚至触发网关超时（`Connection error`）；
3. 历史会话无法做资产去重。

因此需要建立独立的外部媒体资产库（`MediaStore`），会话仅持久化轻量元数据引用，在向 OpenAI Responses API 发送请求前完成按需注水与安全压缩。

## 参考的 OSS 实现

1. **OpenCode (`packages/core/src/session/blob.ts`, `packages/schema/src/prompt.ts`)**：
   - 采用内容寻址（`media:<sha256>`），磁盘存储原始 Blob，持久化会话记录中仅保存 `MediaRef`（哈希、MIME、尺寸、文件名）；
   - 在构建发往模型的报文前（`to-llm-message.ts`）才惰性读取 Blob 注入 Base64。
2. **Nanobot (`nanobot/providers/images.py`, `nanobot/providers/openai_responses/converters.py`)**：
   - 设置 `INLINE_IMAGE_BYTE_BUDGET = 1_000_000`（1MB 软上限），超出部分用 Pillow 等比缩放到 1500px 内并压缩为 JPEG（85% 质量），将传输耗时压缩到 0.15 秒；
   - 将用户多模态输入转换为 Responses API 原生的 `input_image`（`{"type": "input_image", "image_url": "data:image/jpeg;base64,...", "detail": "auto"}`）与 `input_text`。
3. **Open-Duet (`backend/app/services/attachments.py`)**：
   - 设定严格的媒体文件大小与类型配额，采用 `<sha256>.<ext>` 避免原始文件名冲突与注入攻击。

## 如何做（技术实现）

1. **媒体资产库（`src/palbot/media.py`）**：
   - 建立 `MediaStore` 类，资产统一保存在 `~/.palbot/media/blobs/<sha256>.<ext>`；
   - 采用“**宽松摄入，规范注水（Lenient Ingestion, Strict Wire Normalization）**”设计：
     - **支持扩展名**：
       - 图片：`.jpg`, `.jpeg`, `.png`, `.webp`, `.gif`, `.bmp`, `.tiff`, `.tif`，以及 Apple 原生专属的 `.heic`, `.heif`；
       - 音频：`.mp3`, `.wav`，以及 Apple 录音机默认的 `.m4a`, `.aac`, `.caf`，以及 `.ogg`, `.flac`；
     - **Apple 原生生态转码兼容**：
       - 遇到 `.heic` / `.heif` / `.tiff`：自动通过 macOS 原生 `/usr/bin/sips` 或 Pillow 转为高质量 JPEG，使上游 API 能够无缝读取；
       - 遇到 `.m4a` / `.aac` / `.caf`：自动通过 macOS 原生 `/usr/bin/afconvert` 转为符合 Responses API 规范的 WAV；
   - `save_file(path_or_bytes, filename=None) -> dict`：
     - 计算 SHA-256 哈希值；
     - 探测或转码为标准格式，提取轻量元数据（宽高、时长、字节数）；
     - 写入 blobs 目录（若已存在同哈希文件则跳过，实现天然去重）；
     - 返回结构化 `MediaRef` 字典：
       ```python
       {
           "media_id": f"sha256:{digest}",
           "file_path": str(blob_path),
           "file_name": filename,
           "mime_type": mime_type,
           "size_bytes": size,
           "width": width,    # 图片具备，音频为 None
           "height": height,  # 图片具备，音频为 None
           "kind": "image" | "audio",
       }
       ```
   - `compress_image_if_needed(data: bytes, max_dim: int = 1500) -> tuple[bytes, str]`：
     - 若图片大小超过 1MB 或分辨率超过 1500px，使用 Pillow 等比缩放并以 JPEG（质量 85%）重新编码；
     - 返回压缩后的二进制与对应 MIME 类型（`image/jpeg`）。

2. **协议适配层（`src/palbot/wire.py`）**：
   - 严格对照 OpenAI Responses API SDK (`ResponseInputImageParam` 与 `ResponseInputAudioParam`) 规范：
     - 用户消息 `content` 兼容 `str` 与 `list[dict]`；
     - `{"type": "input_image", ...}` 必须产出标准字典：
       ```python
       {
           "type": "input_image",
           "image_url": f"data:{mime};base64,{b64_str}",
           "detail": "auto",  # 必须为 "auto" | "low" | "high" | "original"
       }
       ```
     - `{"type": "input_audio", ...}` 必须产出标准字典：
       ```python
       {
           "type": "input_audio",
           "input_audio": {
               "data": b64_str,
               "format": "wav" if mime.endswith("wav") else "mp3",  # SDK 严格仅接受 "wav" | "mp3"
           },
       }
       ```
     - 保持未被修改的历史项原样输出，确保 Prompt Cache 前缀 100% 命中。

3. **会话持久化层（`src/palbot/session.py`）**：
   - `load_history` 与 `repair_unpaired_calls` 支持多模态 `content: list[dict]` 格式，不丢弃 `MediaRef` 元数据；
   - `session.jsonl` 中只保存 `MediaRef`，绝不序列化大 Base64 字符串。

4. **交互与展现层（`src/palbot/cli.py` & `src/palbot/tui.py`）**：
   - CLI/TUI 输入解析：
     - 支持 `/image <filepath> [prompt]` 指令；
     - 支持 `/audio <filepath> [prompt]` 指令；
     - 支持用户在输入框中直接输入或拖入媒体文件绝对路径；
   - 界面呈现：
     - CLI 打印：`[图片: filename | 1280x720 | 142KB]`；
     - TUI 聊天视口渲染优雅的媒体徽章卡片。

## 要创建或修改的文件

- 创建 `src/palbot/media.py`：`MediaStore` 资产存储与图片动态压缩；
- 修改 `src/palbot/wire.py`：支持 `input_image` 和 `input_audio` 的惰性注水与 Responses API 报文转换；
- 修改 `src/palbot/session.py`：兼容结构化 content 恢复与持久化；
- 修改 `src/palbot/cli.py`：新增 `/image`、`/audio` 指令解析与本地文件读取；
- 修改 `src/palbot/tui.py`：TUI 聊天记录中的多模态卡片渲染与输入捕获；
- 修改 `pyproject.toml`：添加 `pillow` 依赖；
- 创建 `tests/test_media.py`：测试 `MediaStore` 哈希去重、元数据提取与 Pillow 压缩；
- 创建 `tests/test_wire_multimodal.py`：测试离线环境下多模态历史项的注水转换与 Responses API 格式合规性；
- 修改 `tests/test_session.py`：验证包含多模态引用的 `session.jsonl` 追加写与完整加载。

## 验收标准

1. **单元测试与离线注水测试全部通过**：
   - `test_media.py`：测试保存不同格式的图片（PNG/JPG/WEBP/GIF/BMP/TIFF）与音频（WAV/MP3），验证 SHA-256 去重与元数据正确性；测试对 Apple HEIC（若系统支持 sips）及 M4A 的转码兼容；测试超大尺寸图片通过 Pillow 成功等比降采样至 1500px 以内且体积减小；
   - `test_wire_multimodal.py`：验证 `build_input` 能将含有 `MediaRef` 的历史项正确注水展开为严格符合 OpenAI Responses API SDK (`ResponseInputImageParam` / `ResponseInputAudioParam`) 规范的字典（图片带 `detail`，音频严格 `format: "wav"|"mp3"`）；
   - `test_session.py`：写入多模态消息到 JSONL 后重新读取，验证结构化 block 完整恢复，`session.jsonl` 文件大小保持在几 KB 内（无长 Base64 泄漏）；
2. **所有存量测试无回归**：
   - `uv run pytest` 全量通过（包含原有的 97 个测试）；
   - `uv run python scripts/check_tasks.py` 检查通过；
3. **真实场景验证**：
   - 通过 CLI / TUI 输入一张本地测试图片路径，PalBot 能够成功调用带有视觉能力的模型并准确描述图片内容。

## 不要做的事

1. 不在本卡中引入复杂的视频抽帧与视频分析算法（视频留待后续单独立项）；
2. 不在正常多轮对话中对旧图片进行激进的替换/淘汰，全额保障 Prompt Cache 前缀命中；
3. 不引入重型外部数据库或复杂的后台微服务，仅使用本地 `~/.palbot/media/` 文件系统与标准库/Pillow；
4. 不在 `session.jsonl` 中写入任何 Base64 字符串。

## 备注

- 依赖库：Pillow 为成熟轻量的 Python 图像处理基石库，仅用于在发送前对超标图片做快速降采样，不常驻占用内存；
- 若用户输入的图片文件不存在或已被删除，`wire.py` 注水时应优雅降级为 `[媒体文件不存在: filename]`，绝不抛出未捕获异常崩溃。
