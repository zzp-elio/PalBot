# 004 多模态存储与 Responses API 图片音频设计

> 音频部分已被 [022（局部）](022-音频本地转写.md) 取代。

- 状态：已采纳
- 日期：2026-11-09

## 背景

PalBot 产品定位是用户的全能个人秘书，需要支持图片、音频等多模态交互（用户发报错截图、架构图、语音备忘）。
目前 PalBot 假设消息内容全为纯文本字符串，直接序列化到 `session.jsonl`，且直接作为 Wire 报文发送给 OpenAI Responses API。

## 调研了哪些项目

根据 `docs/research/multimodal-agent-design.md` 对本地 12 个开源项目的全面审查：
1. **OpenCode (`packages/core/src/session/blob.ts`)**：采用内容寻址存储（`media:<sha256>`），会话记录仅存元数据引用（`MediaRef`），发送前才从 BlobTable 读取注水。
2. **Nanobot (`nanobot/providers/images.py`)**：设置 `INLINE_IMAGE_BYTE_BUDGET = 1MB`，图片超限通过 Pillow 自动等比缩放并压缩为 JPEG，用户消息和工具输出转换为 Responses API 的 `input_image`。
3. **OpenClaw (`src/media/store.ts`)**：磁盘媒体文件与会话 SQLite 记录解耦，会话历史仅保存路径引用，严禁把原始二进制塞进会话。
4. **Hermes-Agent (`tools/vision_tools_history_budget.py`)**：严格限制会话中图片的体积预算与重复嵌入次数，防止网络和 Token 爆炸。
5. **Letta-Code (`src/backend/dev/pi-image-elision.ts`)**：设立 8MB 传输保护门限，防止网络请求体过大导致网关连接超时崩断。

## 选项

1. **直接把 Base64 写进 `session.jsonl`**：
   - 弊端：单行达到 10MB~20MB，几轮对话文件膨胀至上百兆；每次启动 PalBot 调用 `json.loads` 时 CPU 占满 1~2 秒，内存剧增且无法按需动态压缩。
2. **外置资产库（MediaStore）+ 会话记录轻量引用 + 发送时按需注水与安全压缩**：
   - 会话 `session.jsonl` 仅保存几十字节的 `MediaRef`（哈希、文件名、MIME、尺寸）；
   - 真实文件以 SHA-256 去重保存在 `~/.palbot/media/blobs/`；
   - 发送给 API 时才读取二进制，超大图片由 Pillow 库自动等比缩放到 1500px 内并压缩为 JPEG（300KB 左右），转成 Base64 打包为 Responses API 的 `input_image` / `input_audio`；
   - 发送完成后内存中的 Base64 自动被 GC 释放。

## 决定

选 2。
- **存储与传输解耦**：磁盘只存原始文件和轻量引用，不存大 Base64；
- **宽松摄入，规范注水（Lenient Ingestion, Strict Wire Normalization）**：
  - **图片全面兼容**：支持 `.jpg`、`.jpeg`、`.png`、`.webp`、`.gif`、`.bmp`、`.tiff`，并深度支持 Apple 原生生态的 `.heic` / `.heif`（利用 macOS 原生 `/usr/bin/sips` 或 Pillow 无损转码为 JPEG）；
  - **音频全面兼容**：支持 `.mp3`、`.wav`，以及 Apple 录音机默认的 `.m4a`、`.aac`、`.caf`（利用 macOS 原生 `/usr/bin/afconvert` 转码为 Responses API 严格要求的 `wav`）；
- **严格对齐 OpenAI Responses API SDK 规范**：
  - 图片注入：`{"type": "input_image", "image_url": "data:<mime>;base64,...", "detail": "auto"}`（detail 仅限 auto/low/high/original）；
  - 音频注入：`{"type": "input_audio", "input_audio": {"data": "...", "format": "wav" | "mp3"}}`（format 严格仅支持 mp3 或 wav）；
- **动态防爆压缩**：在 `wire.py` 中引入安全阈值（1MB/1500px），将上行网络传输从数秒压缩至 0.15 秒；
- **常规对话保留图片**：在未触发上下文压缩的常规对话轮次中，原样回传图片，严格维护 Prompt Cache 前缀 100% 命中；
- **范围聚焦**：第一阶段仅覆盖图片和音频，视频与上下文 Compaction 延后立项。

## 后果

- `session.jsonl` 始终保持几 KB~几十 KB 的极简轻量，启动秒开；
- 兼容旧有纯文本会话与多模态结构化 `content`；
- 需要引入轻量图片处理依赖 `Pillow` 进行安全缩放。
