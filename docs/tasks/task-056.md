---
id: task-056
title: TUI 按钮语音听写：录音转写插入输入框，不自动发送
status: done
depends_on: [task-054, task-055]
created: 2026-11-14
---

开始前先读 AGENTS.md 和 STATE.md。

> 用户 2026-11-14 已确认方案（按钮而非快捷键；上限 180 秒；录音和转写期间锁定输入框；完成后在开始时保存的光标处插入纯文字）。认领时把本卡和 STATE 改为 `doing`，再改代码。
> 相关决定：[023 TUI 按钮语音听写](../decisions/023-TUI按钮语音听写.md)。转写模型沿用 [决定 022](../decisions/022-音频本地转写.md) 与 [task-054](task-054.md)，不要重做一套 STT。
> 行号以实施时工作区为准；当前 TUI 含尚未提交的 [task-055](task-055.md) 改动，不要回退那些改动。

## 为什么做

用户希望对着 TUI **说话，得到可修改的文字**，再自己按 Enter 发送。现有转写只服务音频附件：发送后由 `wire.py` 调用 `Transcriber.transcribe`，结果带 `[语音转写 …]：` 前缀后发给模型。TUI 还没有麦克风采集，也没有把转写写回输入框的路径。

本卡只补「录音按钮 → 本地转写 → 插入草稿」。这不是语音附件，也不改变 Responses 组装。

## 参考的 OSS 实现

- **Hermes**（`/Users/zzp/zzp/oss-ref/hermes-agent/tools/voice_mode.py`）：`SounddeviceRecorder`（约 665–950 行）用 `sounddevice` 开输入流，停止后用标准库 `wave` 写临时文件再转写；`cancel()` 丢弃录音；`shutdown()` 释放流。约 787–799、856–875 行写明 macOS 上关闭/重开 `InputStream` 可能在 CoreAudio 挂起，关闭要放到带超时的线程。本卡采用同一采集库和临时 wav，但用官方的 `RawInputStream`（不必 NumPy），并且**不要**搬静音自动停止、常开麦克风或播放相关逻辑。
- **nanobot**（`/Users/zzp/zzp/oss-ref/nanobot/webui/src/hooks/useVoiceRecorder.ts`）：状态为 `idle` / `recording` / `transcribing`（约 28 行），结束后把文字交回输入框，不自动当消息发出。这是浏览器 `MediaRecorder`，不能用于终端；只借鉴「按钮三态、听写回输入框」的交互。
- **不采用**：Codex `codex-rs/voice-host`、Pi `apps/p2/plugins/voice` 的实时全双工方案，范围远大于本卡。

官方依赖说明（实施时按此写入安装/备注，不要凭记忆发挥）：

- 安装与 NumPy 可选：https://python-sounddevice.readthedocs.io/en/0.5.6/installation.html （`RawInputStream` 不需要 NumPy；macOS/Windows 的 pip wheel 自带 PortAudio，其他平台需系统包，常见名为 `libportaudio2`）
- `RawInputStream`：https://python-sounddevice.readthedocs.io/en/0.5.6/api/streaming.html
- 包版本：https://pypi.org/project/sounddevice/0.5.6/ （平台 wheel 含 PortAudio；`py3-none-any` 不含，Linux 会用到它）

## 如何做（技术实现）

目标交互（已拍板）：输入框旁按钮文案为「录音」；点击开始，再点「停止」结束；最长 **180 秒**到时自动停止并统一转写（非流式）。开始时保存当时草稿和光标。录音与转写期间输入框 `disabled`，用户不能改草稿、也不能发送。成功后把**纯听写文字**（不要 `[语音转写]` 这类附件前缀）插到保存的光标处，保留前后已有文字，恢复输入和焦点，供用户继续修改后自行发送。**绝不自动发送**，不进入附件区，不写入会话。失败或取消：恢复原草稿和光标，状态栏给出原因。录音中可用 **Esc 取消**（这不是启动快捷键；不要再增加启动快捷键）。

下面规定验收边界和必须守住的安全点。线程划分、类名和具体函数签名由实现选择，不要为此先做大接口或全局忙闲基础设施。

### A. 采集与临时文件

- 依赖：`sounddevice==0.5.6`，使用 `RawInputStream`。int16 PCM、单声道。优先用设备支持的采样率开流，写成 wav 后交给现有 PyAV 解码/重采样（`stt._decode_audio`）。不引入 NumPy，不调用系统 ffmpeg，不做云端转写。
- 录音的启动、停止和随后的转写都要异步，不能卡住 TUI 主线程。开流可能在 macOS 上短暂阻塞，不要放在 UI 线程里同步死等。
- 关闭输入流时考虑 Hermes 记录的 CoreAudio 挂起问题，关闭要有超时，避免退出时把界面卡住。
- 临时 wav 只用于这一次转写，不入库 `MediaStore`，不写 `~/.palbot/media/transcripts`。转写结束后、失败后、取消后、退出时都要清理；**必须等真正使用该文件的后台任务结束再删**。尤其是现有 `Transcriber.transcribe` 在超时后仍可能让 Future 在后台读文件：界面可以按失败恢复草稿，但**不能抢着删还在用的 wav**。
- 无麦克风权限、无输入设备、Linux 缺少 PortAudio 系统库：只禁用本功能并给出清楚、可执行的提示（例如 macOS 去系统设置允许当前终端使用麦克风；Linux 安装 `libportaudio2`），不要让 TUI 崩溃或退出。

### B. 复用现有转写器

- 复用 TUI 启动时 `prepare_transcriber` 得到的同一个 `Transcriber` 和它的**单线程 executor**，不要新建识别器或第二套线程池。
- 允许为听写做**很小的 API 扩展**（例如可等待结束、或让调用方在文件用完后再清理），以便安全处理超时和删文件。不要重构整个 `stt.py`，也不要改 `to_wire` 的附件转写格式。
- 听写走无缓存路径。
- `stt_provider=none` 或模型未就绪：录音按钮禁用，并明确提示原因。
- 单 executor 正被附件转写占用时，策略保持简单：例如按钮提示繁忙、或排队等到这次听写结束。不要为此先做一套复杂的全局 busy 系统。
- 现有流式输出和 Ctrl+C 中断不能被破坏。Agent 正在回答时仍允许开始听写，但听写结果只进输入框，仍然不自动发送。

### C. 按钮与界面状态

- 把按钮放在 `#composer-input-row` 里、输入框旁边。已有 `Button` 先例（审批、附件胶囊），直接复用，不要新造组件库。
- 只保留最小必要状态，例如：`idle`、`starting`/`recording`、`stopping`/`transcribing`。不要再拆更多展示态，也不要做音量动画。
- 点击按钮可能抢走焦点：锁定期间以及恢复之后，都要把焦点和光标处理正确；成功恢复后焦点回到输入框。
- 输入框被锁定时，若仍能切会话、退出或清空草稿，必须保证**迟到的转写结果不会插到错误会话或已丢弃的草稿里**。退出时丢弃录音/转写，禁止发送。

### D. 测试

- 用假的录音流和假的转写，**不要**在自动化测试里打开真实麦克风，也不要下载模型。沿用现有禁止下载模型的夹具；临时文件只用测试目录。
- 用 Textual Pilot **真实点击**按钮，不要只调用内部方法冒充点击。
- 覆盖：草稿中部的光标插入（前后文字都保留）；重复快速点击不会重复开流；180 秒上限用模拟计时器触发，不要真等 180 秒；Esc 取消、开流失败、转写失败、超时、超时后迟到的结果、退出时的清理。
- 既有测试必须继续通过。
- macOS 上真实麦克风权限，以及中英听写是否可用，列为**手工验收**。自动化测试通过不能写成「真实设备已验收」。

## 要创建或修改的文件

- `pyproject.toml`、`uv.lock`：增加 `sounddevice==0.5.6`（会带上 `cffi`）。不要添加 NumPy。
- `src/palbot/stt.py`：仅在需要时做最小 API 扩展，便于听写等待结束并安全删除临时文件。
- `src/palbot/tui.py`：录音按钮、状态、锁定输入框、插入文字、取消与退出清理。不要回退 task-055 的附件改动。
- 测试：在现有 TUI / STT 测试模块中新增，或按现有风格新开测试文件。
- `STATE.md`（本卡状态）。不改 guide（产品未稳定）。不改 `wire.py` 附件转写格式，不改会话存储。

## 验收标准

1. 输入框旁有「录音」按钮；点击后开始录音，按钮变为「停止」；再点一次则停止并进入转写，转写期间按钮不可重复开流。
2. 开始录音时保存草稿和光标；录音和转写期间输入框禁用，无法编辑或发送。
3. 转写成功：纯文字插入到开始时保存的光标位置，原前后文字保留；输入框恢复可编辑并重新获得焦点；**不自动发送**；`pending_attachments` 和会话历史都没有这段录音。
4. 录音满 180 秒：自动停止并转写（测试用模拟计时器证明，不真等）。
5. 录音中按 Esc：取消录音，不转写，恢复原草稿和光标，状态栏有提示。失败（无权限、无设备、开流失败、转写失败、超时）同样恢复原草稿和光标，并给出清楚提示。
6. 超时后若后台转写仍在使用临时文件，文件不得被提前删除；迟到结果不得在用户已取消、已退出或已切换上下文后误插入。
7. `stt_provider=none` 或模型未就绪时，按钮禁用且提示明确；缺 PortAudio / 无设备 / 无权限时只禁用听写功能，TUI 其余部分仍可用。
8. Agent 正在流式回答时仍可听写，结果只进输入框；现有中断与流式显示行为不被破坏。
9. `uv run pytest`（至少包含本卡新增测试，以及既有 `tests/test_tui.py`、STT 相关测试）、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过；`git diff --check` 无问题。自动化测试不得打开真实麦克风、不得下载模型。
10. 备注中列出 macOS 真实麦克风与中英听写的手工验收项；测试通过不能代替这项手工确认。

## 不要做的事

- 不要用快捷键启动录音；不要做边说边出字、静音自动停止、音量动画、选择麦克风设备、或 sounddevice 与 miniaudio 双后端。
- 不要引入 NumPy，不要依赖系统 ffmpeg / macOS 专有录音命令，不要做云端转写。
- 不要把录音保存为音频附件或写入会话；不要给听写文字加上 `[语音转写 …]` 前缀。
- 不要新建第二套识别器或线程池；不要重构整个 `stt.py`；不要改 `to_wire` 的附件转写格式。
- 不要在自动化测试里打开真实麦克风或下载模型，也不要把测试通过写成真实设备已验收。
- 不要改写已提交的决定正文；不要扩展 task-055；不要做记忆系统、上下文压缩或语音回复。

## 备注

- 决定见 [023](../decisions/023-TUI按钮语音听写.md)。task-055 的已知限制（iTerm 拖入可自动暂存，VS Code 集成终端拖入仍需 Enter）已由用户接受，本卡不要去适配。
- macOS / Windows 使用官方平台 wheel 中的 PortAudio；Linux 需自行安装系统库（常见包名 `libportaudio2`）。`sounddevice` 声明依赖 `cffi`，NumPy 只是可选 extra，本卡不安装 NumPy。
- macOS 麦克风权限记在宿主终端（iTerm / VS Code / 终端）上，第一次开流才会向系统申请。手工验收：允许权限后，中英混说能转进输入框，且不会自动发送。
- 关闭输入流时注意 CoreAudio 可能挂起，见 Hermes `voice_mode.py` 的超时关闭做法。

### 实现与自测（2026-11-14）

- `tui.py` 增加录音按钮与听写状态。开关流在守护线程内执行，停止后最多等待 3 秒释放麦克风，超时恢复输入并禁用录音按钮。按 Esc 取消，退出时放弃当前录音或听写结果。开始时保存的草稿、光标和会话用于校验结果是否仍可插入。
- `stt.py` 复用附件转写的执行器和识别器。听写 WAV 在执行器内写入临时文件并由该任务关闭。界面超时后，已开始的任务继续持有文件，完成后自动清理。听写不写缓存、附件或会话。
- 依赖锁定为 `sounddevice==0.5.6`，本机环境确认无 NumPy。官方 v0.5.6 文档的 `RawInputStream` 使用普通缓冲区，macOS 和 Windows 平台包自带 PortAudio，Linux 缺库时可安装 `libportaudio2`。参见 [Raw Streams](https://python-sounddevice.readthedocs.io/en/0.5.6/api/raw-streams.html) 和 [Installation](https://python-sounddevice.readthedocs.io/en/0.5.6/installation.html)。
- 参考复核：Hermes `1fcc57e6` 的 `tools/voice_mode.py:856` 在 `_close_stream_with_timeout` 中用守护线程和有界等待处理 CoreAudio 卡住。nanobot `955b1ed` 的 `webui/src/hooks/useVoiceRecorder.ts:28` 定义空闲、录音、转写三种状态，本卡借鉴按钮交互。
- 验收 1–4：Pilot 点击录音与停止，验证开流过程中的重复点击、录音和转写期间的输入锁定、草稿中部插入、焦点和光标恢复，以及模拟定时器触发 180 秒自动停止。历史、待发附件和会话文件中没有这段录音。
- 验收 5–8：覆盖 Esc、无权限、无设备、PortAudio 缺失、关流或转写超时、转写失败、迟到结果、上下文变化与退出，以及模型缺失和本地转写停用。假模型持续流式回答时可同时听写。单独用 PyAV 解码真实临时 WAV 和假识别器验证超时后文件可读、任务完成后文件关闭，并复用附件的识别器且不增加缓存文件。
- 验收 9：全量 pytest 520 项通过，Ruff、任务卡检查和 `git diff --check` 通过。自动化使用假麦克风和假识别器。
- 验收 10（待手工确认）：在 macOS 的实际终端首次点录音，确认允许麦克风后能录制中英混说，停止后文字插入草稿原光标位置，由用户按 Enter 发送。拒绝权限时确认提示指向当前终端的麦克风权限设置，且仍可打字。真实麦克风及识别效果本次未实测。
