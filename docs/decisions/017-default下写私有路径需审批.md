# 017 default 下写启动脚本和会话目录需审批

- 状态：已采纳
- 日期：2026-11-12

## 背景

沙箱关闭时，default 模式下 `write_file` / `edit_file` 对非敏感路径直接放行，包括工作区外（决定 009、003）。敏感路径主要是 `.env` 和密钥，不包括 `~/.zshrc` 这类启动脚本，也不包括 `~/.palbot` 里的会话文件。模型若改这些文件，不会先问用户。对应 [task-042](../tasks/task-042.md) 第 8 条，讨论结论见 [task-047](../tasks/task-047.md)。

## 调研了哪些项目

sandbox-runtime（oss-ref）的 `src/sandbox/sandbox-utils.ts` 用 `DANGEROUS_FILES` 保护 `.zshrc`、`.bashrc`、`.profile` 等启动脚本。PalBot 只借用「启动脚本要额外保护」这一层，不整表搬入（例如不纳入 `.gitconfig`、`.mcp.json`）。

## 选项

1. 维持「沙箱关 = 信任」，只在文档里写清。
2. default 下对启动脚本和 `~/.palbot` 的写/改先问，读不收紧，Turbo 不变。
3. 所有模式（含 Turbo）都拒绝或询问这些路径。

## 决定

选 2。Turbo 表示用户完全放手，只留现有兜底，不再加这一层。default 只收紧写和改，不收紧读。终端命令在 default 里做修改本来就会问，缺口主要在文件工具。

## 理由

面对的是 LLM 手抖，不是黑客。被悄悄改掉启动脚本或会话记录，事后很难挽回；只读这些文件风险小得多。沙箱打开时，文件工具本来就不能写出工作区，这条主要管沙箱关闭的 default。
