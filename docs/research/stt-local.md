# 本地语音转写（STT）：候选模型实测与 sherpa-onnx Qwen3-ASR 证据

> 用于 [task-054](../tasks/task-054.md)。日期 2026-11-13。区分「实测」「源码事实」「推断」。

## 1. 背景与约束

- 当前模型 `gpt-6-luna`（经 `api.openlux.ai` 中转）不收原生音频：带 `input_audio` 的请求一律 503。
- 中转站放开模型限制后 token 可见 323 个模型，但 whisper、gpt-transcribe、SenseVoice 等转写模型全部返回「当前 token 没有该模型的可用通道」，编造的模型名也是同一错误，说明没有转写通道（实测）。
- 用户要求：中英混说可靠，`read_file`、`STATE.md` 这类术语要原样转出；先不接云端。

## 2. 候选模型实测（用户 Mac，M1 Pro 16GB）

**方法**：用 macOS `say` 合成 6 段中英混说语音（每段 3–5 秒），例如「帮我用 read_file 读一下 STATE.md」「用 grep 在 src 目录里搜一下 PALBOT_API_KEY」。在临时 uv 环境中运行，测完删除模型和环境。测试脚本未保留，下面是当时的输出摘录。

| 模型 | 第 4 句输出 | 结论 |
|---|---|---|
| Qwen3-ASR-0.6B int8（sherpa-onnx 2.0.1）+ 热词 | 用 grep 在 SRC 目录里搜一下 PALBOT_API_KEY | 最好。`read_file`、`config.toml`、`base_url`、`diff` 基本原样；不加热词时 `diff` 被听成「定义」 |
| SenseVoice-Small | 用 grab 在 SRC 目录里搜一下 Pbata key | 技术词常丢或被改，不支持热词 |
| mlx-whisper large-v3-turbo（加提示词） | — | 能修好一部分，但会把提示词里的逗号带进结果，下划线保不住，中文常出繁体 |

Qwen3-ASR 资源（实测）：模型文件解压后约 973MB，运行内存约 1.4GB，5 秒语音约 0.5 秒转完（RTF 约 0.1–0.15）。许可证 Apache-2.0。

已知问题（实测）：偶尔改写或翻译，如把「读一下」写成「阅读一下」，有一次把整句英文译成了中文。

**适用范围与限制**：只测了合成语音，比真实语音条干净；样本只有 6 段。接入 Telegram 或微信后要用真实语音重测。

## 3. sherpa-onnx 源码与发布事实

来源：k2-fsa/sherpa-onnx，`master` 提交 `bbf0aa78a9`（2026-11-13）的 C++ 源码，以及 PyPI `sherpa_onnx-2.0.1-cp311-cp311-macosx_11_0_arm64.whl`。master 与 2.0.1 可能有差异，实施时以安装的 2.0.1 行为为准。

- **模型包**（源码事实）：发布页 `asr-models` 的 `sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25.tar.bz2`，878,702,423 字节，GitHub 记录的 `sha256:393f8a14e2f5fb96746aaab342997a40641001fbd5bf9592a080a8329178ee96`。地址 `https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25.tar.bz2`。解压后有 `conv_frontend.onnx`（42M）、`encoder.int8.onnx`（174M）、`decoder.int8.onnx`（722M）、`tokenizer/`、`test_wavs/`（PR #3409；文档 `k2-fsa.github.io/sherpa/onnx/qwen3-asr/pretrained.html`）。
- **Python 接口**（源码事实，2.0.1 `sherpa_onnx/offline_recognizer.py:478-565`）：`OfflineRecognizer.from_qwen3_asr(conv_frontend, encoder, decoder, tokenizer, num_threads=1, sample_rate=16000, feature_dim=128, ..., max_total_len=512, max_new_tokens=128, ..., hotwords="")`。`hotwords` 说明为「UTF-8，用 ASCII 逗号分隔」。
- **依赖体积**（源码事实）：`sherpa-onnx==2.0.1` 只依赖 `sherpa-onnx-core==2.0.1`，两个 macOS arm64 wheel 合计约 11.6MB，不依赖 numpy。
- **热词怎么用**（源码事实，`offline-recognizer-qwen3-asr-impl.cc:49-59,460-464`）：按逗号切开，再用空格拼起来，放进对话模板的 system 段。所以热词就是提示词，占 token，单个热词里不能有逗号。
- **长度上限**（源码事实，`:842-935`）：提示词、热词、音频 token 和生成 token 合起来不能超过 `max_total_len`（默认 512，同时受模型导出上限约束）；超出时截断音频特征（`TruncateAudioFeatures`，`:935`）。每 100 帧（约 1 秒）梅尔特征对应一段音频 token（`kQwen3ChunkSize = 100`，`:43`）。**推断**：热词越多，单次能转的音频越短，长语音必须分段。
- **告警输出**（源码事实，`:859-871`）：热词超过 48 个 token 或剩余空间偏紧时，每次识别都会用 `SHERPA_ONNX_LOGE` 写告警。**推断**：这是 C++ 层写到 stderr（fd 2），Textual 拦不住，可能弄花 TUI，实施时需实测。

## 4. 开源项目的转写入口与兜底

本机 `/Users/zzp/zzp/oss-ref/`。

- **Hermes**（`1fcc57e6`）：`gateway/run_inbound_transcription.py:155-161` `_untranscribed_audio_note` 对所有失败只写一句中性说明 `[voice message could not be transcribed automatically; the audio is available at: {path}]`。注释写明不要提「没配 STT」或安装步骤，因为这些话留在历史里，模型会反复劝用户去配置。`:162-170` 先用配置的服务，失败再用本地。本地用 faster-whisper（`tools/transcription_local.py:174-200`），首次缺模型时从 HF 下载。
- **nanobot**（`955b1ed`）：`nanobot/audio/transcription.py:150-199` 转写入口；渠道把结果拼成 `[voice] {text}`，失败时写 `[voice]\n[Audio: source: {file_path}]`（`nanobot/channels/weixin/runtime.py:1241-1251`）。
- **OpenClaw**（`f77032845`）：`src/media/audio-transcode.ts` 用 ffmpeg 统一转码后再交给转写。
- **Codex**（`529d965`）：不转写。`codex-rs/core/src/context_manager/normalize.rs:394` `strip_audio_when_unsupported` 在模型不支持音频时把音频换成 `[audio omitted]`（`codex-rs/memories/write/src/rollout_input.rs:138`）。

共同做法：音频在进模型前变成文字；失败时放一句说明，不让请求报错。

## 5. 音频解码：PyAV

为什么要解码：mp3、ogg/opus、m4a 都是压缩格式，sherpa 的 `accept_waveform` 只收原始 float 波形。

- **版本与平台**（PyPI 元数据，2026-11-13 查询）：最新版 `av` 19.0.2 要求 Python ≥ 3.12；支持 3.11 的最新版是 **18.1.0**（`cp311-abi3`，BSD-3-Clause，`requires_dist` 为空，也就是不依赖 numpy）。wheel 大小：macOS arm64 18.2MB、macOS x86_64 22.5MB、Linux x86_64 35.8MB、Linux aarch64 33.6MB、Windows amd64 27.6MB、Windows arm64 20.3MB。
- **自带解码器**（实测，Linux x86_64，av 18.1.0）：wheel 内 `av.libs/` 带 libavcodec、libswresample、libopus 等。`opus`、`vorbis`、`mp3`、`aac`、`flac`、`pcm_s16le`、`alac` 解码器都在，`caf`、`ogg`、`matroska/webm` 容器都可用。
- **不用 numpy 取样本**（实测）：`AudioResampler(format="flt", layout="mono", rate=16000)` 输出的帧，用 `array("f").frombytes(bytes(frame.planes[0])[: frame.samples * 4])` 取样本（平面缓冲可能有填充，要截断）。2 秒 48kHz 双声道 ogg/opus 解出 32000 个样本。`AudioFrame.to_ndarray` 需要 numpy（`av/audio/frame.pyi:3,49`），所以不用它。
- **未验证**：macOS arm64 wheel 上的同样流程，以及 sherpa `accept_waveform` 能否直接收 `array("f")`，留到实施时确认。
