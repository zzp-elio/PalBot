---
id: task-099
title: 秘书文字转语音（Telegram 语音气泡）
status: done
depends_on: [task-098]
created: 2026-11-26
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户 t1235 / t1236 要求增加文字转语音：调用已有 OpenLux 中转站的 TTS 模型，做成秘书工具，用来在合适时机加强情感陪伴。PalBot 现在只有入站听写（sherpa-onnx、TUI 听写按钮、Telegram 语音转写），没有出站语音。`send_user_file` 在 Telegram 只走 `send_photo` / `send_document`，TUI/CLI 还没有文件投递。

已拍板取舍：

- 做成秘书 tool（生成并可以发给用户）。Worker 没有向用户发消息的工具，不要把 TTS 加进 Worker 或子助手白名单。
- 仍然以文字回复为主，绝不是每句都转语音。这与不做 Auto-TTS 一致。
- 必须同时改秘书 system prompt 和这个 tool 的 description，而且描述要写得好：这是很好听的女声（默认 Stacy / `eleven_v4` 台湾腔），只在合适时机用来加强陪伴感。
- 合适的时机只有两类：1. 用户明确要求语音回复（例如「语音回复我」）；2. 识别到用户需要情感陪伴时，例如鼓舞用户、恭喜用户。不要把「任何稍有情绪的对话都出语音」写进提示，也不要做成可配置的一堆模式开关。这是给秘书的使用判断，写进 prompt 和 tool description 即可。
- 默认模型 `eleven_v4`，默认声线 Stacy，`voice_id=hkfHEbBvdQFNX4uWHqRF`（2026-11-26 已用用户密钥实调成功，约 8 秒试听）。不要把密钥写进卡、代码默认值以外的文档示例或测试夹具。
- 硬上限 30 秒：生成后测量实际音频时长，超过则失败并让秘书改短再试。接口本身没有 30 秒参数。可另做保守的字数预检以节省费用，但以实测时长为准。
- Telegram 要做成语音气泡：Bot API `sendVoice`，音频转为 ogg/opus。这是明确放开原「第一版不出站语音」范围，只针对这个工具的语音气泡，不做相册或出站视频。
- TUI/CLI 当前没有文件投递：本卡只生成文件并在工具结果里告知本机路径，不假装能在 TUI 里播放或投递。
- 不接 MiniMax / Vidu / Kling 原生接口；超长文本由 30 秒限制先触发，不必再另做静默切分；文档示例的 `tts-1` / `alloy` 不用作默认。

本卡与 097/098 同一批，但是细竖线，不要把 TTS 耦进子助手或定时调度。`depends_on` 绑定 098 只为同一会话按 097→098→099 串行改 `tools.py` / `agent.py` / Telegram 适配层；功能上只依赖现有 OpenLux 配置与 Telegram 出站。不要三卡并行改设计。

当前核对基线 `0e8513641903eb0198f44606ab137559a5cb71cd`：

- 配置：`base_url` 已指向 `https://api.openlux.ai/v1`，密钥复用 `PALBOT_API_KEY`。仓库尚无 tts 配置键。
- 公开兼容接口：`POST /v1/audio/speech`（OpenAI SDK 则为 `client.audio.speech.create`）。请求字段含 `input`、`model`、`voice`；`response_format` 默认 `mp3`。
- Telegram 出站文件：`telegram.py` 的 `_upload_user_file` 只有 `send_photo` / `send_document`。入站音频已用 PyAV（`av==18.1.0`，见 `pyproject.toml`、`telegram_media.py`、`stt.py`）。不要无故要求系统 `ffmpeg` 作为新依赖。
- 秘书 system 在 `agent.py` 的 `SYSTEM_PROMPT` / `build_system_prompt`。TUI `TurnView` 通常只注入 `deliver_message`，没有 `deliver_file`。

## 参考的 OSS 实现

复用 2026-11-26 调研报告（`/workspace/palbot-subagent-cron-tts-research-20261126/report.md` 节 C）及当日实调结论，不重新扫全仓。只读参考根 `/Users/zzp/zzp/oss-ref/`：

- Hermes `text_to_speech` tool：文本进、音频文件出，可按平台做 Opus 以便 Telegram 语音气泡；OpenAI 兼容后端走 `audio.speech.create`。依据：`tools/tts_tool.py`、`tools/tts_tool_delivery.py`、`tools/tts_tool_openai.py`。本卡形状与之同类，但默认模型/声线、30 秒上限和「何时调用」按已拍板，不抄它的多供应商与自动切分。
- OpenClaw TTS：可把出站回复做成 Telegram 原生语音消息；同时有 Auto-TTS（默认关闭）和显式 tool。依据：`docs/tools/tts.md`、`docs/tools/tts/quickstart.md`。本卡只做显式工具，**不做 Auto-TTS**。

## 如何做（技术实现）

### 1. 秘书工具 `text_to_speech`

只给秘书注册。必填非空 `text`。首版默认固定为 `eleven_v4` + Stacy（`voice=` 使用 `hkfHEbBvdQFNX4uWHqRF`），不必先做声线选择器或配置项，也不要把 `tts-1` / `alloy` 当默认。

调用现有 OpenLux：复用当前 `base_url` 与 `PALBOT_API_KEY`，`POST /v1/audio/speech`（或官方兼容 SDK 的同等调用）。把返回音频写到工作区临时/媒体目录（沿用现有临时文件策略）。不要新增第二套密钥，不要在日志或工具回执里打印密钥。

30 秒硬上限：合成后用已有 `av` 测量**实际时长**；转成 ogg/opus 后若再编码，以将要发送或交付的那份时长为准。超过 30 秒则此次调用失败，不向用户发送，工具结果明确要求秘书改短再试。可在调用接口前做保守字数预检以节省费用，预检不得替代实测；预检通过但实测超时，仍算失败。不必再对超长文本做静默切分。

### 2. 系统提示和工具说明必须按下面的产品用法写，不是可选项

必须同时改 `SYSTEM_PROMPT`（或 `build_system_prompt` 中秘书都会读到的固定段落）和该 tool 的 description。两者都要写清：很好听的女声、文字为主、只有两类时机。不要扩成情感分类体系，不要加模式开关，不要写成每句都能出声。

秘书 system 应含与下面同等意思的条文（可略调文句，不得改两类时机，也不得弱化「文字为主」）：

> 你可以把一小段回复交给文字转语音工具，合成很好听的女声发给用户（默认是 Stacy，eleven_v4 台湾腔）。日常仍然以文字回复为主，不要把每一句都转成语音，也不要因为对话里稍有情绪就出声。只在这两种时机调用：1. 用户明确要求语音回复（例如「语音回复我」）；2. 识别到用户需要情感陪伴时，例如鼓舞用户、或恭喜用户。语音有约 30 秒的时长上限，正文应短而自然。

工具 description 草案（可略调文句，须保留女声特点、两类时机、文字为主、30 秒上限，以及 Telegram 气泡 / TUI 只给路径）：

> 把一段短文本合成很好听的女声（默认 Stacy，eleven_v4 台湾腔），用来在合适的时机加强陪伴感。日常仍以文字回复为主，不要把每句答复都转成语音，也不要在任何稍有情绪的对话里调用。只在这两种时机使用：用户明确要求语音回复；或识别到用户需要情感陪伴，例如鼓舞用户、恭喜用户。生成后会检查实际时长，超过 30 秒会失败，请改短再试。在 Telegram 会作为语音气泡发送；在 TUI 或终端只会生成文件并返回本机路径，不要假装已经播放或投递给用户。

测试应断言：秘书 system 与该工具 description 都包含上述两类时机，以及「文字为主 / 不要每句转语音」的约束，且没有 Auto-TTS 或「稍有情绪就出声」的鼓励性表述。

### 3. Telegram 语音气泡；TUI/CLI 只返回路径

本卡明确放开「Telegram 第一版不出站语音」，范围仅限这个工具发出的语音气泡，不做相册、出站视频，也不改变普通 `send_user_file` 的图片/文档行为。

在 Telegram 当前入口：把音频转为 ogg/opus，调用 Bot API `sendVoice`，使其显示为语音气泡。优先用已有依赖 `av`（PyAV）编码，不要把系统 `ffmpeg` 列为新依赖。若实施时发现当前 PyAV 构建无法编码 opus，视为本卡未完成并在实施记录写明，不要悄悄改回 `send_document` 冒充语音气泡已完成。

在 TUI/CLI：只生成文件，工具结果告知本机路径。不要调用会返回「当前入口不支持文件投递」的 `send_user_file` 却把它说成已发送，也不要假装能在 TUI 里播放。

合成成功但 Telegram 转换或 `sendVoice` 失败时，如实返回失败；文件可以留在本机，回执给出路径和失败原因，不得声称已送达。

## 要创建或修改的文件

- `src/palbot/tools.py`：注册仅供秘书使用的 `text_to_speech`，写好 description；处理器负责合成、测时长、按入口发送或返回路径。
- `src/palbot/agent.py`：秘书 system 按第 2 节补入产品用法。
- `src/palbot/telegram.py` 及必要时很小的媒体辅助：`sendVoice` 与 ogg/opus 转换（复用 `av`）。不要改入站听写，不要扩大 `send_user_file` 的默认语义。
- 配置加载沿用现有 `base_url` / `PALBOT_API_KEY`；若必须加 tts 默认项，也不得写入密钥。
- 定向测试（mock HTTP，不打真实 OpenLux，不用真实密钥，不启产品实例）：默认模型/voice_id；超时时长失败且不发送；Telegram 路径调用 `sendVoice` 且为 opus；TUI 路径只回本地路径；工人/子助手名单无此工具；system 与 description 含两类时机及文字为主。可用固定夹具音频测时长与转码，不要把真实 TTS 计费调用当作必过验收。
- 本卡实施记录与 STATE。保护先有脏项。不把密钥写进测试或文档。

## 验收标准

| 场景 | 必须观察到 |
|---|---|
| 秘书工具存在 | `text_to_speech` 仅在秘书工具名单；Worker / 子助手调用被拒绝 |
| 默认合成请求（网络用替身） | 模型为 `eleven_v4`，voice 为 `hkfHEbBvdQFNX4uWHqRF`，走现有 base_url 与 API key 配置，回执与日志无密钥 |
| 实际时长 ≤ 30 秒 | 成功；Telegram 入口发出 voice（非普通 document）；TUI/CLI 回执含本机路径且不声称已投递 |
| 实际时长 > 30 秒 | 工具失败，不发送，提示改短再试 |
| 秘书 system 与 tool description | 都写明很好听的女声/Stacy 台湾腔、文字为主、只有「明确要求语音」和「鼓舞/恭喜这类情感陪伴」两类时机；没有 Auto-TTS，也没有鼓励稍有情绪就出声 |
| `send_user_file` | 仍是图片预览或普通文档，不因本卡变成默认语音气泡 |
| 工人名单与 Auto-TTS | 无 TTS 工具；秘书普通文字回复不会自动合成语音 |

## 不要做的事

不做 Auto-TTS（不要自动朗读秘书每一句回复）。不要把「任何稍有情绪的对话都出语音」写进提示，不要做一堆可配置模式开关或细情感分类。不把 TTS 加给 Worker 或子助手。不接 MiniMax / Vidu / Kling 原生接口。不把 `tts-1` / `alloy` 设为默认。不做静默切分来绕过 30 秒上限。不把系统 `ffmpeg` 列为新依赖。不做相册、出站视频，不把普通文件工具改成语音气泡。不在卡、测试或日志里写入真实密钥。

保护全部既有 dirty、未跟踪文件和 083 规划。不 commit、不 push，不改 `.env`，不操作真实运行实例与用户账本。

## 备注

- 默认声线由用户在试听后选定 Stacy，不是实施时再挑。中转站实调只作为写卡依据，本卡验收仍用网络替身。
- 本卡只放开「这个工具在 Telegram 发语音气泡」，路线图里其他出站媒体以后再做。
- 若与 097/098 同一会话实施，必须先完成前两卡接口，再改本卡涉及的 tools / agent / Telegram 文件，避免三卡并行改设计。
- 本轮写卡未实施代码。实施完成后保留工作区待 Mika 审查，不自行 commit/push。

### 2026-11-26 实施记录

- 实际 HEAD `0e8513641903eb0198f44606ab137559a5cb71cd`，工作区承接已通过专项验证的 098（v13）。
- 补充改动范围：`runtime.py` 的 TurnView 注入仅供本工具使用的语音投递回调；`tts.py` 封装合成与 PyAV 测时长/转码。

- `tools.py` 注册秘书专用 `text_to_speech(text)`，`agent.py` 同步两类调用时机和文字优先。沿用 Runtime 的 OpenAI 客户端及配置，模型 `eleven_v4`，声线 Stacy。生成 MP3 后用 PyAV 按解码样本测时长；Telegram 再编码 ogg/opus 并实测待发文件，经 `sendVoice` 发送。TUI/CLI 回执给出本机生成路径。普通文件投递路径与 schema v13 沿用既有合同。
- `sh scripts/test_background_workflow.sh tests/test_tts.py tests/test_user_file.py tests/test_user_message.py tests/test_v1_entrypoints.py`：55 通过、0 失败、0 跳过，3 条 PTB 既有弃用提示。首轮 47 通过、8 项夹具初始化报错，修正夹具通过现有配置显式注入生成的测试凭证后复跑成功。OpenAI SDK 配 HTTP MockTransport，Telegram Bot 用替身；真实临时音频检验 30 秒成功、31 秒拒绝，覆盖无自动转语音、拒绝越权、转码和发送失败、普通文件仍为文件。未验真实 OpenLux 音质、真实 Telegram 展示与真实模型使用判断。

#### 整批复核

```sh
sh scripts/test_background_workflow.sh tests/test_agent.py tests/test_crons.py \
  tests/test_jobs.py tests/test_output.py tests/test_security.py tests/test_subagents.py \
  tests/test_task_scheduler.py tests/test_task_tool_guidance.py tests/test_telegram.py \
  tests/test_tools.py tests/test_tts.py tests/test_tui.py tests/test_user_file.py \
  tests/test_user_message.py tests/test_v1_entrypoints.py tests/test_v1_inbox.py \
  tests/test_v1_jobs.py tests/test_v1_runtime.py tests/test_v1_store.py tests/test_v1_worker.py \
  tests/test_v1_workflow.py tests/test_web_fetch.py tests/test_web_search.py \
  tests/test_worker_progress.py tests/test_worker_tools.py
uv run --offline --no-sync --no-env-file ruff check src tests
python3 scripts/check_tasks.py
git diff --check
git diff --cached --check
```

- 最终定向合并回归 589 通过、0 失败、0 跳过（71.39 秒，3 条 PTB 既有弃用提示）；前一轮相同范围也为 589 通过。22 个实现和测试文件与最终隔离副本逐字节一致。ruff、99 张卡一致性、工作区/索引 diff 与本批未跟踪文件空白检查均通过。
- 全部隔离试验共 1,697 个候选 PID、529 个进程组，结束后均无存活。隔离假模型、网络替身、临时 HOME/SQLite 与真实临时 Worker/Shell；未测真实模型、OpenLux、Telegram、长期常驻、实际部署或用户账本。
- HEAD 与写卡基线相同，索引未改变。14 个范围外既有脏文件逐字节一致；STATE 仅同步当前焦点与本批状态，三卡仅更新状态并追加实施记录。保留工作区待 Mika 独立审查。
