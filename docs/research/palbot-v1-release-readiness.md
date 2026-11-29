# PalBot V1 候选发布验收

验证基线为 `cdcde25` 与本批文档、工作流改动。当前仓库保持私有，候选构建与隔离验收已完成。**公开发布有阻断项**。项目授权、第三方通知和公开历史范围需要用户确认。版本字段 `0.1.0` 仅用于构建候选。

## 证据与验证结果

| 项目 | 结果 |
| --- | --- |
| 原工作区 | 仅做只读核查。fetch 后领先 0、落后 18，本地 20 项文档变更，暂存区空。状态文件与决定索引两处有上游交叠。保留原目录，工作从新 worktree 继续。详见 [task-133](../tasks/task-133.md)。 |
| 定向验收 | 配置、入口及后台流程 66 项，CI 等价定向 54 项，展示端到端复跑 1 项，均通过。 |
| 统一全量 | 新建锁定环境运行 `sh scripts/test_background_workflow.sh tests`，1110 通过，147.69 秒，6 条既有 PTB 弃用提示。见证 570 个 PID、198 个独立进程组，退出后零残留。 |
| 静态与文档 | Ruff、136 张任务卡、diff、actionlint、plist 与现行 Markdown 仓内链接检查通过。 |
| 构建与安装 | sdist、wheel 离线构建。包中未带仓库研究档案、历史会话、设备模型或运行数据。wheel 中提示词及内置技能与源码逐字节一致。 |
| 脱离源码运行 | 临时 HOME、仓外目录、无源码 `PYTHONPATH`；两个帮助入口、三份提示词、内置技能、旧 JSONL 只读及 51 个模块唯一来源通过。真正启动默认 Worker 和 Shell guard，执行合成 Shell 标记，校验 SQLite/JSONL、秘书收到结果和进程组回收。 |
| GitHub Actions | 仓库已启用 Actions。工作流用 `macos-15`、Python 3.11.16、uv 0.12.10。空缓存锁定安装、定向测试及离线构建在本机通过。此记录形成时首次托管运行尚待统一推送触发。状态以 [CI 运行页](https://github.com/zzp-elio/PalBot/actions/workflows/ci.yml) 为准。 |

候选和演示只用合成输入与替身。真实模型网关、Telegram、MIRIX、麦克风和本地 ASR 模型下载不在本次验收范围。Seatbelt 按机器实测，Linux、Windows 和 Intel macOS 未作为本次候选验收平台。

## 隐私与凭据

- 本机用 Gitleaks 8.30.1 对跟踪树快照和可访问历史做全脱敏扫描。主审版本扫描 116 个提交，另筛查 1,592 个可访问 blob 的凭据形状和路径标记。Gitleaks 零告警。额外匹配的 token/DSN 均可回溯到 `tests/test_logs.py`、`tests/test_config.py`、`tests/test_memory.py` 的合成夹具。本次未识别出真实凭据。扫描不能证明不存在未知格式的敏感信息。
- **公开阻断**。当前 `AGENTS.md` 和不少历史文档含本机绝对路径。当前树中有 95 个文件命中非通用用户名形状，需在拟公开的文档集合逐条复核。现有主线 Git 元数据含两个非匿名邮箱，公开原分支会连同已删除文本和提交元数据一起公开。是否保留完整历史或从经脱敏并保留必要归属的快照新建公开历史，交用户决定。涉及重写须单独批准并按影响范围操作。[GitHub 历史敏感数据说明](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)
- 本地工具的 checkpoint refs 单独保有一张旧图片，图片含嵌入元数据。在当前树、候选分支与远端主线的可达对象中均未发现它。只推送明确的主线 ref，公开候选不应导出 checkpoint refs。
- `.env`、`.palbot/` 已忽略，`.env.example` 和 `config.example.toml` 为占位样例。当前无跟踪的真实会话、数据库、日志、模型权重或图片。`.env.local`、`deploy.env` 等另命名文件不受同一规则保护，应留在私有部署目录。展示仅包含从临时合成用例抽取的消息与状态。[合成演示](../guide/synthetic-background-demo.md)

## 第三方来源与授权

### 源码、提示词和技能

- **公开阻断**。`src/palbot/tooling/sandbox.py:13–37` 的 Seatbelt 系统路径和可遍历目录列表，与 nanobot `955b1edd99` 的 `nanobot/agent/tools/sandbox.py:101–130` 有实质重合。PalBot 引入提交 `1090277`、决定 007 和 task-034 也记录该参考。nanobot 固定版本的根 LICENSE 为 MIT。目前 PalBot 源码或随包内容中没有该段对应的许可通知。公开源码或分发包前，至少保留适用的上游版权及 MIT 通知，并确认归属范围。该审查不要求更改沙箱行为。[nanobot 固定版本许可](https://github.com/HKUDS/nanobot/blob/955b1edd99/LICENSE) · [MIT 许可文本](https://opensource.org/license/mit)
- 本机对 14 个参考仓执行八行高内容的精确比对。Python 源码命中的五个窗口均在上述同一 nanobot 路径列表；内置 `skill-creator` 未命中参考仓同名技能的同段文字。结合 task-052 和引入提交 `c5c76f0`，当前技能为针对 PalBot 的工作流程。比对只能检出满足条件的相同文本。源项目引用及历史调研中的长摘录应对照拟公开集合补查版权与署名。
- MIRIX 固定代码由用户独立部署，PalBot 使用 HTTP 和 Core 只读连接。其上游许可不随 PalBot 自动授予容器、附带数据库或第三方模型的再分发权限。[MIRIX 固定上游许可](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/LICENSE)

### 锁定依赖与外部资产

核对当前 macOS ARM64 锁定环境的安装元数据与可用 license 文件。PalBot sdist/wheel 只打包自身源码和随包文本，依赖由安装工具单独获取。

| 范围 | 核对结论 |
| --- | --- |
| 14 项直接 Python 依赖 | MIT 系列为 PyYAML、Pyromark、SoundDevice、Tavily Python、telegramify-markdown、Textual 和 Pillow（MIT-CMU）。BSD-3-Clause 为 PyAV、HTTPX、python-dotenv。OpenAI SDK 与 sherpa-onnx 为 Apache-2.0。psycopg、python-telegram-bot 的元数据为 LGPL-3.0-only。Pyromark 另带 Rust 依赖的第三方通知。 |
| 转接与原生库 | 本机 psycopg-binary 为 LGPL-3.0-only，certifi 为 MPL-2.0。PyAV wheel 含 FFmpeg 等共享库；sounddevice 带 PortAudio；sherpa-onnx-core 含 ONNX Runtime 和 C API 库。若未来打成单体安装包或转发这些二进制，需要逐件核对编译组件版本、第三方许可、通知和适用源码义务。[FFmpeg 授权与再分发说明](https://ffmpeg.org/legal.html) |
| 下载的 ASR 资产 | `media/stt.py` 运行时从 sherpa-onnx 下载指定 Qwen3-ASR 量化包，PalBot 候选包内无权重。原始 Qwen3-ASR-0.6B 模型卡标注 Apache-2.0。若计划镜像、内置或复制转换包，另核对具体归档及其模型、词表和通知。[原始模型卡](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) |
| 独立服务 | Telegram、模型中转及 MIRIX 的服务条款与 PalBot 项目许可分别管理。单独使用 Docker 镜像和将其重打包分发是两个验收边界。 |

### 项目许可候选

| 选项 | 适用取舍 |
| --- | --- |
| MIT | 短小的宽松授权，要求保留版权和许可通知。适合希望简化阅读与重用的项目。[MIT 原文](https://opensource.org/license/mit) |
| Apache-2.0 | 宽松授权，含明确专利授权与终止条件、修改标记和适用 NOTICE 义务。适合需要明确专利条款的情形。[Apache-2.0 原文](https://www.apache.org/licenses/LICENSE-2.0) |
| 暂保持私有，延后决定 | 待确认代码、文档、贡献和第三方资产的可授权范围。仓库可见性本身不提供通用的开源授权。[GitHub 许可说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository) |

## 待决事项

1. **公开范围与隐私**。选择是否公开、是否公开完整历史、提交身份如何处理、哪些历史文档可以展示。确认后逐项脱敏复扫，再决定公开方式。
2. **版权与发布格式**。确认 PalBot 权利归属及项目许可，处理 nanobot 署名与随源码/包的第三方通知。若发布形式包含依赖原生库或权重，再完成相应的再分发审查。
3. **正式发布**。复核 GitHub Actions 实际运行及候选安装体验，再决定版本号、Tag、Release 或发布包。可先审阅以下贡献说明草案。
4. **正式服务升级**。另选维护窗口和回退点，按[任务库与停写指南](../guide/06-background-workflow.md#从旧库切换)确认运行版本、实例锁、旧班次停写和 SQLite 一致备份。

### 贡献说明草案

修复请先描述现象与预期，用合成输入和最小复现，附相关测试命令及结果。文档、测试与业务行为变更尽量分开。使用[隔离回归](../testing.md)，提交前核对来源和必要许可通知。错误报告只放必要的脱敏字段，账号、真实对话、配置文件和凭据保留在本地。重大方案按 [AGENTS.md](../../AGENTS.md) 先讨论。贡献授权条款等项目许可确定后再登记。
