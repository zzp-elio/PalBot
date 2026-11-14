---
id: task-054
title: 音频一律本地转写成文字再发给模型（sherpa-onnx Qwen3-ASR），修复音频让会话每轮 400
status: done
depends_on: [task-053]
created: 2026-11-13
---

开始前先读 AGENTS.md 和 STATE.md。

> 调研见 [stt-local](../research/stt-local.md)。行号以 PalBot `c5c76f0` 为准，实施时再核对。
> 未经用户审核同意，不要开始改代码。

## 为什么做

1. **会话卡死**：历史里只要有音频，之后每轮请求都报错，会话就用不下去了。原因在 `wire.py`：
   - `build_input` 把用户消息（`:309-336`）和 `function_call_output`（`:338-363`）里的音频拆出来，单独做成 `input` 列表里的一项 `{"type":"input_audio","input_audio":{...}}`（`:231-252`）。Responses API 的 `input` 里没有这种项，于是返回 400；
   - 带包络的用户附件分支（`:166-206`）生成一个同时有 `data`/`format` 和 `input_audio` 两套字段的块；
   - 不是 wav 的音频一律标成 `mp3`（`:181`、`:245`）；
   - 历史已经落盘，所以之后每轮都原样重发，每轮都 400。
2. **模型听不了**：当前模型 `gpt-6-luna`（经中转站）不收原生音频，实测带音频一律 503。中转站也没有转写通道（见调研 §1）。即使把格式改对，GPT 也收不到音频。
3. 以后接 Telegram、微信，语音条会是最常见的输入，必须能转成文字。用户要求中英混说可靠，`read_file`、`STATE.md` 这类术语要原样转出。

## 参考的 OSS 实现

证据和行号见 [stt-local](../research/stt-local.md) §3、§4。

- **Hermes**（`gateway/run_inbound_transcription.py:155-170`、`tools/transcription_local.py:174-200`）：音频在进模型前转写；失败时只放一句中性说明和文件路径，故意不提「没配转写」或安装步骤，免得模型反复劝用户去配置。本卡的占位说明照这个写。
- **nanobot**（`nanobot/audio/transcription.py:150-199`、`channels/weixin/runtime.py:1241-1251`）：转写结果拼成 `[voice] 文字`，失败时写 `[Audio: source: 路径]`。本卡取同样的「前缀 + 文字」形式。
- **OpenClaw**（`src/media/audio-transcode.ts`）：先用 ffmpeg 统一转码再转写。本卡也走 ffmpeg，但用 PyAV（wheel 自带 ffmpeg 库），不依赖系统里装没装 ffmpeg，换操作系统也能用。
- **Codex**（`codex-rs/core/src/context_manager/normalize.rs:394`）：模型不支持音频时在发请求前替换成 `[audio omitted]`，历史不改。本卡同样在发请求前替换，会话文件不动。
- **sherpa-onnx**（2.0.1，`offline_recognizer.py:478-565`；C++ `offline-recognizer-qwen3-asr-impl.cc`）：`from_qwen3_asr(..., hotwords="a,b,c")`。热词放进 system 提示，和音频 token、生成 token 共用 `max_total_len`（默认 512），超出时截断音频。所以要控制热词数量，并且长语音必须分段。

## 如何做（技术实现）

### A. 数据流

存储不变：音频仍由 `MediaStore` 存成 blob，会话里只存 `media_id`（`media.py:177-264`；用户附件见 `media.py:378-389`，`read_file` 见 `tools.py:280-298`）。只改发请求前的翻译：

```
to_wire 遇到音频块（input_audio / audio，带不带 envelope 都算）
  → 查缓存 ~/.palbot/media/transcripts/<sha256>.txt
      命中 → 用缓存文字
      未命中 → provider 是 none / 模型没装好 / 解码失败 / 识别报错 / 超时 → 占位说明
             → 本地转写成功 → 原子写缓存 → 用转写文字
  → 换成一个 input_text 块
```

- 成功：`[语音转写 a.wav]：帮我用 read_file 读一下 STATE.md`。识别结果为空时写 `[语音转写 a.wav]：（未识别到语音）`，也写缓存。
- 失败：`[音频 a.wav 未能自动转写，文件在 /绝对路径]`。路径优先用块里的 `file_path`，没有就用 `MediaStore.get_file(media_id)` 的 blob 路径。具体原因（`provider_none`、`model_missing`、`decode_failed`、`timeout`、`error`）只写日志（`event(logger, "stt.failed", reason=..., media_id=...)`），不写进给模型的文字（Hermes 的做法）。
- 位置：用户附件仍放在媒体区、用户文字之前；工具结果里原地替换。`file_name` 缺失时用「音频」。
- **任何音频问题都不能让 `to_wire` 抛异常**。
- 转写在发请求前同步做（用户已选定），5 秒语音约 0.5 秒。

### B. `wire.py` 删除音频报文

1. 删除旧的音频直传与 `build_input` 中的两段拆分。历史里若直接出现顶层 `input_audio`，在 `to_wire` 中把它转成一条用户消息，内容是转写文字或占位说明。
2. `_hydrate_content_blocks` 的包络分支（`:166-206`）改为调用转写，输出上面的文字块。无包络分支（`:47-97`）新增音频处理（目前会落到 `:96` 原样透传）。
3. `to_wire`、`build_input`、`_hydrate_content_blocks` 增加参数 `transcriber: Transcriber | None = None`。为 `None` 时一律输出占位说明，这样现有调用方和测试不用改也不会报错。
4. 发给 API 的报文里不再出现 `input_audio`。

### C. 新模块 `src/palbot/stt.py`

只负责「模型文件、解码、转写、缓存」，不碰报文格式。

```python
MODEL_NAME = "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25"
MODEL_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + MODEL_NAME + ".tar.bz2"
MODEL_SHA256 = "393f8a14e2f5fb96746aaab342997a40641001fbd5bf9592a080a8329178ee96"
MODEL_BYTES = 878_702_423
SEGMENT_SECONDS = 10      # 见 C.3
def default_models_dir() -> Path: ...          # Path.home()/".palbot"/"models"，函数形式便于测试改 HOME
def model_ready(models_dir: Path) -> bool: ...  # 3 个 onnx 和 tokenizer/ 都在
def ensure_model(models_dir: Path, on_progress: Callable[[int, int], None]) -> str | None: ...
class Transcriber:
    def __init__(self, provider: str, hotwords: tuple[str, ...], timeout_s: float,
                 models_dir: Path, transcripts_dir: Path) -> None: ...
    def transcribe(self, media_id: str, audio_path: Path) -> tuple[str | None, str]:
        """返回 (文字, 原因)；文字为 None 表示失败，原因只用于日志。"""
```

1. **下载 `ensure_model`**：模型已就绪时直接返回 `None`。否则：
   - 检查可用空间，少于 2.5GB 就放弃（下载包 0.88GB，解压 0.97GB，峰值约 1.85GB；用户磁盘只剩约 15GB）；
   - 用 `urllib.request` 流式下载到 `models/.<MODEL_NAME>.tar.bz2.part`，边下载边算 SHA-256 并回调进度；
   - 校验大小和哈希，用 `tarfile`（`filter="data"`）解压到 `models/.<MODEL_NAME>.tmp/`，确认文件齐全后 `rename` 成 `models/<MODEL_NAME>/`，最后删掉压缩包；
   - 任何失败（网络、哈希不符、空间不足、`KeyboardInterrupt`）都清理临时文件，返回一句原因，不抛异常。
   - 不用第三方下载库。
2. **解码**：一律用 PyAV（`av`），不分格式写分支。为什么要解码：音频文件（mp3、ogg/opus、m4a）是压缩过的，sherpa 只收「16kHz、单声道、float 样本」这种原始波形。
   - `av.open(path)` 后 `decode(audio=0)`，每帧交给 `av.AudioResampler(format="flt", layout="mono", rate=16000)`，最后再 `resample(None)` 冲出剩余样本。每个输出帧用 `array("f").frombytes(bytes(frame.planes[0])[: frame.samples * 4])` 取样本，要按 `samples * 4` 截断，因为平面缓冲可能有填充。
   - 能解的格式：wav、mp3、m4a/aac、ogg（opus、vorbis）、flac、caf，也就是 `SUPPORTED_AUDIO_EXTS`（`media.py:27-29`）全部覆盖。打不开或解码报错（`av.error.FFmpegError`、`OSError` 等）就返回 `decode_failed`，走占位说明。
   - 不引入 numpy：`to_ndarray()` 需要 numpy，所以只用上面的 `planes` 字节。把 `array("f")` 交给 `stream.accept_waveform(16000, samples)`；实施时确认 sherpa 能直接收 `array`，不行就转成 `list`。
   - 已在 Linux 用 av 18.1.0 实测：2 秒 48kHz 双声道 ogg/opus，按上面的写法解出 32000 个 16kHz 单声道样本，没装 numpy。
3. **分段**：按 `SEGMENT_SECONDS` 切开，逐段识别，用空格拼接（防止英文词粘连）。原因是 `max_total_len` 默认 512，热词约 200 token，再预留 128 个生成 token，剩下的位置只够 10 多秒音频。实施时先用 `debug=True` 实测热词 token 数和模型上限（`GetMaxTotalLen`）；如果实测能放更长，可以调大常量，写进备注。
4. **识别**：第一次需要时才创建 `OfflineRecognizer.from_qwen3_asr(...)`（约 1.4 秒，常驻约 1.4GB），之后复用。`hotwords` 传 `",".join(hotwords)`，`num_threads=2`。`import sherpa_onnx` 放在函数里，不拖慢启动。
5. **超时**：`Transcriber` 内部持有一个单线程 `ThreadPoolExecutor`，所有识别都排在这个线程里（识别器不保证线程安全）。`transcribe` 最多等 `timeout_s`，超时就返回 `timeout`。后台任务仍会跑完，跑完后照样写缓存，下一轮就能命中。
6. **缓存**：路径为 `transcripts_dir/<digest>.txt`，其中 `digest` 是 `media_id` 去掉 `sha256:` 前缀，`transcripts_dir` 默认是 `MediaStore.base_dir / "transcripts"`。先写临时文件再 `os.replace`。读写失败都当作缓存未命中。键不包含热词和模型版本：改了热词以后旧缓存不会重转，这一版接受。
7. **stderr**：热词超过 48 个 token 时，sherpa 的 C++ 层每次识别都会往 stderr 写告警（调研 §3），可能弄花 TUI。实施时先在 TUI 里实测；如果确实会花屏，就在创建识别器和识别期间把 fd 2 临时重定向到日志或 `/dev/null`。这段代码要小，只包住 sherpa 调用。

### D. 配置（`config.py`、`config.example.toml`）

平铺键，和现有 `config.toml` 风格一致：

```toml
stt_provider = "local"                     # local | none
stt_hotwords = ["read_file", "STATE.md"]   # 写了就整体替换默认词表
stt_timeout_s = 30
```

1. `_SETTING_TYPES`（`:16-20`）加 `("stt_provider", str)`、`("stt_hotwords", list)`、`("stt_timeout_s", (int, float))`。
2. `_read_settings`（`:49-89`）里补校验：
   - `stt_provider` 只能是 `local` 或 `none`；
   - `stt_hotwords` 照 `sandbox_read_paths` 的做法（`:83-85`）逐个检查必须是字符串，另外不能为空、不能含逗号（sherpa 用逗号分隔）；
   - `stt_timeout_s` 必须大于 0，并且排除 `true`/`false`（`bool` 是 `int` 的子类）。
   - 类型提示表（`:70`）现在按类型取文字，要能处理 `(int, float)`，提示「数字」。
3. `Config`（`:35-46`）加 `stt_provider: str = "local"`、`stt_hotwords: tuple[str, ...] = DEFAULT_STT_HOTWORDS`、`stt_timeout_s: float = 30.0`。不加环境变量。
4. `DEFAULT_STT_HOTWORDS` 写成 `config.py` 里的模块常量元组（内容见 E）。

### E. 默认热词

按用户情况定：北邮计算机硕士，找 AI 算法工作，用 Python + uv 开发 PalBot，日常用 Codex、Claude、Cursor，研究方向是 RL/LLM 和 agent 自我改进。

- PalBot 工具（以 `tools.py:597-641` 实际注册的为准）：`read_file, write_file, edit_file, run_shell, job_list, job_output, job_kill`
- 常用文件：`STATE.md, AGENTS.md, README.md, SKILL.md, config.toml, pyproject.toml, uv.lock, .env, .gitignore`
- 开发：`PalBot, Python, uv, pytest, ruff, git, commit, diff, PR, push, merge, branch, grep, JSON, TOML, YAML, API, SDK, MCP, CLI, TUI, Textual, Seatbelt, sandbox, base_url, PALBOT_API_KEY, Responses API, Chat Completions, OpenAI, Codex, Claude, Cursor, GitHub, Telegram, skill, subagent`
- AI：`LLM, GPT, Qwen, DeepSeek, Gemini, Transformer, token, embedding, RAG, agent, prompt, reasoning, KV cache, MoE, PyTorch, CUDA, PPO, DPO, GRPO, RLHF, LoRA, SFT, benchmark, LoCoMo`

约 80 个词。实施时用 `debug=True` 看实际占多少 token；如果 10 秒一段都放不下，按「不常说的先删」裁掉，并在备注里记录最终数量。

### F. 启动（`cli.py:72-78`、`tui.py:1392-1399`）

1. `prepare_skills` 之后：`stt_provider == "local"` 且模型没就绪时调用 `ensure_model`，在终端打印进度，例如 `下载语音模型 123/838MB`，每 1% 刷新一次（TUI 的 `main()` 在界面启动前执行，同样直接打印）。按 Ctrl+C 跳过本次下载，继续启动。失败时打印一行原因，写日志 `stt.download_failed`，照常启动，之后的音频走占位说明。
2. 创建一个 `Transcriber`（这一步不加载模型），经 `agent_loop(..., transcriber=...)` 传给两处 `build_input`（`agent.py:336`、`:373`）。CLI 和 TUI 各自在调用 `agent_loop`（`cli.py:305`、`tui.py:1153`）时传入。不用模块级全局变量。

### G. 依赖

两个都作为主依赖、固定版本，升级前重新实测：

- `uv add "sherpa-onnx==2.0.1"`：只带 `sherpa-onnx-core`，两个 wheel 合计约 11.6MB，不依赖 numpy。固定版本是因为 `from_qwen3_asr` 是新接口。
- `uv add "av==18.1.0"`：BSD-3-Clause，不声明任何依赖；wheel 自带 ffmpeg 库（含 libopus），macOS arm64 约 18MB，Linux x86_64 约 36MB，Windows amd64 约 28MB，`cp311-abi3` 一个包覆盖 3.11 及以上。不选更新的 19.x，因为它要求 Python ≥ 3.12，而 PalBot 是 `>=3.11`，本机 venv 是 3.11.16。

### H. 删掉入库时的 m4a→wav 转换（`media.py`）

`_convert_m4a_to_wav_if_possible`（`media.py:137-174`）只在 `save_file`（`:211`）里调用一次，当初是为了让 Responses API 收到 wav。现在音频不再发给 API，PyAV 也能直接解 m4a/aac/caf，这段就没用了：删掉函数和调用。之后新入库的 m4a 按原格式存（`.m4a`，`audio/mp4`）；以前已经转成 wav 的 blob 照常能解。HEIC 图片转换（`:106-134`、`:209`）不动。

## 要创建或修改的文件

- 创建：`src/palbot/stt.py`、`tests/test_stt.py`。
- 修改：`src/palbot/wire.py`（删拆分、音频转文字）、`src/palbot/media.py`（删 m4a→wav 转换）、`src/palbot/agent.py`（`agent_loop` 透传 `transcriber`）、`src/palbot/config.py`（`stt_*` 配置与默认热词）、`src/palbot/cli.py`、`src/palbot/tui.py`（启动下载、创建并传入 `Transcriber`）、`pyproject.toml`、`uv.lock`、`config.example.toml`。
- 测试：`tests/test_wire_multimodal.py`（`:69` 改写）、`tests/test_multimodal_dual_basket.py`（`:137` 改写）、`tests/test_config.py`、`tests/test_agent.py`（必要时）、`tests/test_tools_multimodal.py`（只更新音频的报文断言）、`tests/conftest.py`（默认 mock 模型下载）。
- 文档：`README.md`（一小节：语音转写、首次启动下载、怎么关）、STATE.md。新增决定 `docs/decisions/022-音频本地转写.md`，更新决定 004 的开头标注和 `docs/decisions/README.md` 索引。

## 验收标准

1. **不再 400**：历史里有用户音频附件和 `read_file` 读到的音频时，`build_input` 的输出里没有任何 `type == "input_audio"`（逐项递归检查），也没有顶层音频项；`function_call_output.output` 仍是列表，图片照旧注水，音频原地变成一个 `input_text`。用户附件里转写文字排在用户提问之前。
2. **转写与缓存**：假识别器返回「帮我用 read_file 读一下」时，输出含 `[语音转写 a.wav]：帮我用 read_file 读一下`，缓存文件 `transcripts/<digest>.txt` 已写入；同一段历史再 `build_input` 一次，假识别器调用次数不增加。识别结果为空时输出「（未识别到语音）」。
3. **兜底**：`provider = "none"`、模型没装、解码失败、识别器抛异常、超时（假识别器 sleep 超过 `timeout_s`，用小超时测试）这五种情况，都输出 `[音频 a.wav 未能自动转写，文件在 …]`，`build_input` 不抛异常，日志有 `stt.failed` 和对应原因。超时后的任务跑完时写入缓存，下次命中。`transcriber=None` 时同样输出占位说明。
4. **端到端假客户端**：用假客户端跑 `agent_loop` 两轮，历史里有音频，两轮请求的 `input` 都不含 `input_audio`，第二轮只转写一次（命中缓存）。
5. **分段**：25 秒假样本按 10 秒切成 3 段送给假识别器，结果按顺序用空格拼接。
6. **解码**：测试里用 PyAV 现场生成小文件（不提交二进制）：1 秒 44.1kHz 双声道 wav、1 秒 48kHz ogg/opus、1 秒 m4a/aac。都解出约 16000 个单声道 float 样本（允许编码器带来的少量偏差），整个过程不导入 numpy；随机字节伪装成 `.mp3` 时返回 `decode_failed`。另外：m4a 入库后 blob 仍是 `.m4a`、`mime_type` 为 `audio/mp4`，HEIC 相关测试不变。
7. **下载**：mock `urlopen` 提供一个小 tar.bz2（测试里临时改 SHA-256 和大小常量）：成功时得到 `models/<MODEL_NAME>/` 且没有残留的 `.part`/`.tmp`，进度回调被调用；哈希不符、空间不足、中途抛 `KeyboardInterrupt` 时返回原因，目录里不留半成品，再次调用会重新下载；模型已就绪时不发网络请求。单元测试不访问网络。
8. **启动**：`provider = "local"` 且模型缺失时，CLI 和 TUI 启动都会调用 `ensure_model`；下载失败时照常启动并打印一行原因；`provider = "none"` 时不下载。
9. **配置**：三个键都不写时为 `local`、默认热词、30 秒；`stt_provider = "cloud"`、`stt_hotwords = ["a,b"]`、`stt_hotwords = [1]`、`stt_timeout_s = 0`、`stt_timeout_s = true` 各自报中文错误；`stt_timeout_s = 12.5` 可以。
10. **真实模型（手动，写进备注）**：在用户 Mac 上真实下载一次模型（记录耗时和哈希校验结果），用 `say` 合成「帮我用 read_file 读一下 STATE.md」并发给 PalBot，模型回复里能复述这句话；再用一个约 40 秒的录音确认分段后内容完整。另外记录：热词实际占多少 token、TUI 是否被 stderr 弄花及处理方式、首次识别耗时、常驻内存。再用一个真实的 ogg/opus 语音文件实测一次。
11. **旧会话恢复（手动）**：之前因为音频卡死的会话文件（如果还在）重新打开后能正常对话。
12. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过，`git diff --check` 无问题。

## 不要做的事

- 不接云端转写（Groq、OpenAI、SiliconFlow 等），只留 `provider` 配置位；不做「云端失败再本地」的回退链。
- 不做原生音频直传，不做模型能力表；`to_wire` 里不保留任何 `input_audio` 报文形状。
- 不在音频进入时（附件、`read_file`）提前转写；不改 `MediaStore` 的存储格式和会话文件结构；不改写历史。
- 不做 SenseVoice、mlx-whisper 等其它模型的选择项；不做模型自动升级、空闲卸载、GPU/CoreML 加速。
- 不加 numpy、不用第三方下载库；不调用系统的 ffmpeg/afconvert 命令；不新增环境变量；分段长度、空间下限都用命名常量，不做配置项。
- 不做 Telegram/微信接入，不扩展 `SUPPORTED_AUDIO_EXTS`（`.opus`、`.oga` 等留到接渠道时）。
- 占位说明里不写安装或配置建议。
- 不要改 `~/.palbot/permissions/*.json`、`.env`、`assert/`；不要提交 `.palbot/` 输出和模型文件；不要 push。

## 备注

- 用户已拍板：先不接云端；默认开启本地转写；用 Qwen3-ASR；启动时下载模型；发请求前同步转写；解码用 PyAV（跨平台，不依赖系统 ffmpeg）；配置用平铺键。
- 用户已接受的取舍：
  - 默认约 80 个热词，分段长度先定 10 秒，实施时实测后再调；
  - sherpa 的 stderr 告警只有在实测确实弄花 TUI 时才处理；
  - 占位说明不写原因，原因进日志；
  - 缓存只按音频哈希存，改了热词后想重转就删 `~/.palbot/media/transcripts/` 里对应的文件；
  - 转写期间按 Ctrl+C 最多要等到超时才生效。
- 已知限制：Qwen3-ASR 偶尔改写或翻译（「读一下」→「阅读一下」，整句英文被译成中文）；目前只用合成语音测过，接入真实语音条后要重测；用户磁盘只剩约 15GB，模型占约 1GB。
- 首次启动要下载约 838MB，国内直连 GitHub 可能很慢。`urllib` 会读 `HTTPS_PROXY`；如果实测太慢，再讨论是否加镜像地址。
- 以后要接云端转写或原生音频时，在 `Transcriber` 前面加分支即可（见路线图「多模型与多存储的适配器解耦」）。

### 开工前兼容性验证（macOS arm64，Python 3.11.16）

- 在临时 uv 环境用 `av==18.1.0` 现场生成约 1 秒的 Ogg/Opus、M4A/AAC 和 MP3，按 C.2 解码并冲出重采样器尾帧。确认每个输出帧都是 `flt`、单声道、16 kHz。三种文件分别解出 16,000、16,719、16,000 个 `array('f')` 样本，未导入 NumPy。
- 从卡片指定的 GitHub 发布地址下载真实模型到临时目录，实测包大小为 878,702,423 字节，SHA-256 为 `393f8a14e2f5fb96746aaab342997a40641001fbd5bf9592a080a8329178ee96`，与卡片一致。`sherpa-onnx==2.0.1` 用该模型初始化 Qwen3-ASR 后，`accept_waveform(16000, samples)` 直接接受 PyAV 解出的 `array('f')`，也接受 `list`。两者都将 `say` 合成的样本转成「帮我用read_file读一下STATE.md。」。

### 开工前范围确认

- 用户确认以 [决定 022](../decisions/022-音频本地转写.md) 局部取代 004 的音频部分，保留 004 正文。
- 旧顶层音频项转成用户文字消息。补列 `tests/test_tools_multimodal.py`，只更新请求报文断言；保留存储断言。
- 删除卡中误列的 WebM，附件扩展名保持现状。
- 用户确认在 `tests/conftest.py` 加公共夹具，避免既有启动测试触发真实模型下载。

### 实现与验收（2026-11-14）

- 新增 `stt.py` 和 `test_stt.py`。更新 `wire.py`、`media.py`、`agent.py`、`cli.py`、`tui.py` 和配置，固定 `av==18.1.0`、`sherpa-onnx==2.0.1`。更新 README、决定与索引，并同步状态。单元测试中的识别器和下载均为替身。
- **1. 报文**：用户音频、工具音频和旧顶层音频递归检查均只发文字。工具结果仍是列表，音频原地替换，图片注水断言继续通过。用户转写排在提问之前。
- **2. 缓存**：假识别器输出按哈希原子落盘。重复构造请求时识别只调用一次，空结果同样缓存并显示「（未识别到语音）」。
- **3. 兜底**：关闭转写、模型缺失、坏音频、识别异常、超时分别断言占位与日志原因。超时后后台任务完成并写缓存；不传转写器也能生成占位。
- **4. Agent**：假客户端跑两个回合，两次请求均带转写文字，底层识别仅运行一次。
- **5. 分段**：25 秒的假波形切成 160,000、160,000、80,000 个样本，识别结果按段序用空格拼接。
- **6. 解码**：现场生成的 WAV、Ogg/Opus 和 M4A/AAC 都解成约 16,000 个 float 样本。测试禁用 NumPy 导入；坏 MP3 返回 `decode_failed`。M4A 原字节入库且 MIME 固定为 `audio/mp4`，现有 HEIC 测试通过。
- **7. 下载**：mock 小归档验证进度、大小与哈希、目录就绪和已安装跳过网络。坏哈希、空间不足、网络异常和 Ctrl+C 都验证了清理和重试。
- **8. 启动**：CLI 与 TUI 均实测缺模型时调用下载，失败时打印一次提示并继续，`none` 不触发下载。
- **9. 配置**：默认 `local`、76 个热词和 30 秒；覆盖了热词校验、非法 provider、零值和布尔超时的中文报错，以及 12.5 秒和整体替换热词。
- **10. 真实模型**：用隔离 HOME 调用产品下载逻辑，下载 878,702,423 字节约 79 秒，含 SHA-256 校验和解压约 132 秒。开启 sherpa `debug=True` 实测 76 个热词占 132 token，模型上限 512，10 秒段为 130 个音频 token，未触发截断。短句首次识别在调试探针中初始化约 4.0 秒、解码约 1.8 秒，短句测试驻留约 0.9–1.2 GiB，长音频测试结束驻留约 1.57 GiB。
- **10. 真实 TUI**：用 `say` 合成指定短句，通过 TUI 发给实际对话模型，回复「帮我用 read_file 读一下 state.md。」。40 秒带四段标记的合成语音四段和结尾均收到，实际 TUI 回复列齐四段及「全部记录结束」；另测 40.61 秒的公开真实录音拼接样本，跨段有误词。用发布包内 `codeswitch.wav` 的真实人声编码成 Ogg/Opus 发给 TUI，识别并收到模型回复，法语和意大利语片段有误识。启用屏蔽前伪终端捕获到 sherpa 告警打入界面，按 C.7 仅在创建和解码期间把 fd 2 指到 `/dev/null`，复测终端无该告警。
- **11. 旧会话**：本机现存的两个顶层会话文件未找到音频记录。用隔离环境创建含旧顶层 `input_audio` 的 JSONL，重新打开真实 TUI 后成功收到 `LEGACY_OK`，没有 400。实际旧故障文件未能复测。
- **12. 门禁**：`uv run pytest` 489 通过，`uv run ruff check .`、`uv run python scripts/check_tasks.py`、`git diff --check` 均通过。
