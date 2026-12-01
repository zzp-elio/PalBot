# 测试与验收

## 完整回归

在仓库根目录使用已验证的 macOS 和 Python 3.11 环境运行：

```sh
uv sync --locked
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
sh scripts/test_background_workflow.sh tests
```

`uv sync` 首次可联网安装锁定依赖。测试脚本使用仓库的 `.venv`，复制测试所需的源码、测试、脚本和配置模板到临时环境，另建 HOME、任务库和会话。假模型和假 Telegram 驱动真实 Runtime、Worker 与受管 Shell。Python 审计钩子拦截 IP 网络、DNS、原 checkout 与原 HOME 的 PalBot 私有目录访问；原生程序不受通用 OS 沙箱约束。夹具保留临时目录及子进程见证。成功判据以 pytest 输出为准。

GitHub Actions 在一个 macOS ARM64 runner 上运行同样的锁定安装、检查、隔离测试及离线构建。工作流使用只读 checkout，不读取模型、Telegram 或 MIRIX 凭据。[工作流](../.github/workflows/ci.yml)

### 定向回归

| 验收范围 | 推荐命令 |
| --- | --- |
| 秘书派工、继续对话、Worker/Shell 回报 | `sh scripts/test_background_workflow.sh` |
| 工具输出边界、文件分页、Shell 续读与完成通知 | `sh scripts/test_background_workflow.sh tests/test_output.py tests/test_jobs.py tests/test_web_search.py tests/test_web_fetch.py` |
| 入口、退出和历史只读 | `sh scripts/test_background_workflow.sh tests/test_entrypoint_signals.py tests/test_v1_entrypoints.py tests/test_history_viewer.py` |
| 会话恢复、压缩、Dream 和跨班 | `sh scripts/test_background_workflow.sh tests/test_session_compaction.py tests/test_compaction.py tests/test_compaction_runtime.py tests/test_compaction_worker.py` |
| MIRIX 薄适配、主动和被动召回、同步和 remember | `sh scripts/test_background_workflow.sh tests/test_memory.py tests/test_memory_sync.py tests/test_memory_passive.py` |

其他测试传入同样的文件参数即可。修改测试前先核对[核心功能保护矩阵](research/palbot-v1-legacy-cleanup-plan.md#必须保护的功能矩阵)。部分组件单测使用旧 Runtime/TUI 便利构造验证独立合同。正式入口和后台流程以真实持久账本的验收为准。真实 Shell 通知的验收分别检查 SQLite、JSONL、模型输入和界面。前五条连续通知可自主唤醒，第六条等待下一次用户发言。

macOS Seatbelt 及原生证书相关用例按实际能力运行，缺少能力时 pytest 会给出对应跳过理由。语音测试有设备和模型替身，无需麦克风或下载本地 ASR 模型；真实音频设备、驱动和识别质量须单独验收。

### 安装包验证

用 `uv build --offline --no-sources` 构建 sdist 和 wheel。将 wheel 安装到临时环境，从源码树之外运行 `palbot --help` 和 `python -m palbot --help`，并验证包内资源和 Worker/Shell 的真实 Python 子进程。复现流程见[安装包验收记录](research/palbot-v1-package-layout-plan.md#安装包验证)。

## 联机诊断

需要真实模型、Telegram、MIRIX 或设备时，另用临时 HOME、合成输入、独立服务配置和相应凭据。目录隔离测试不需要这些服务，CI 也不执行联机诊断。对照[后台任务验收](guide/06-background-workflow.md#验收)、[真实压缩验收](tasks/task-104.md)、[MIRIX 隔离验收](research/palbot-mirix-memory-v1-validation.md)。`scripts/verify_live_flow.py` 和 `scripts/probe_responses_stream.py` 是使用实际 Responses API 的诊断脚本，不在离线测试清单内。

### 浏览器联机验收

联机浏览器验收用 Chrome for Testing、官方商店扩展和回环合成站点。脚本自行创建临时 HOME 和 Chrome Profile，假模型走实际秘书、Worker 和 Responses 工具链，Chrome 使用测试专用的模拟钥匙串。先按[浏览器安装](deployment/browser-setup.md)在隔离目录生成正式安装产物。

```sh
uv run --no-env-file --with playwright==1.65.0 python scripts/verify_browser_mcp.py \
  --chrome '/path/to/Google Chrome for Testing' \
  --extension '/path/to/unpacked-official-playwright-extension' \
  --install-dir '/path/to/palbot-browser-mcp' --verify-focus
```

`--chrome` 传应用包内的可执行文件。可使用安装目录下 `node_modules/playwright-core/cli.js install --no-shell chromium` 安装该 MCP 锁定的 Chrome for Testing，并用 `PLAYWRIGHT_BROWSERS_PATH` 指定临时浏览器目录。 `--verify-focus` 会临时打开一个 macOS 测试窗口，记录前台应用和 Chrome 标签焦点，结束后恢复原应用。脚本输出每轮的页面计数、权限与生命周期见证。最小化和 popup 范围见[决定 055](decisions/055-浏览器V1接入.md)。
