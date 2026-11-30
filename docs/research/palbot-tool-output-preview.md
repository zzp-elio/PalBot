# 工具结果预览与全文取回证据

2026-11-30。复用 [task-051 的 OSS 对照](../tasks/task-051.md#参考的-oss-实现)及[决定 020](../decisions/020-长工具输出落盘与分段读取.md)，以下是本轮重新核对的源码事实。

| 本地检出 | 源码证据 | 适用范围 |
| --- | --- | --- |
| Codex `529d965d80a36f7b5d9d9ab218d88daf41106748` | `codex-rs/utils/string/src/truncate.rs:42–74`，`truncate_middle_with_marker` 用 `checked_sub(marker.len())` 先扣标记再分配头尾 | 硬上限计入说明。该函数按 UTF-8 字节预算，没有 PalBot 的落盘协议 |
| Hermes Agent `1fcc57e6d23052e46265efc30b57c7e9a971e08b` | `tools/tool_output_truncate.py:12–32`，`head_tail_split` 把余量给尾部，`truncate_head_tail` 短文本原样返回 | 统一头尾预览。该实现的标记额外占空间，不能直接用于整体硬上限 |
| Nanobot `955b1edd9938fea1480e331178bbdce7301b75e2` | `nanobot/utils/helpers.py:504–523,548–591`，先算保存路径、原始长度和提示的开销，再从 `available` 分配展示文本 | 预览与存档阈值、元数据和内容预算应分别核算。头尾比例以 PalBot 的需求为准 |
| OpenCode `893e8dc43f05e872d4cac603486ce8a7181170fa` | `packages/core/src/tool-output.ts:69–119`，`metadata.truncated` 阻止再次截断，超限写全文，返回文件路径 | 避免重复裁剪。该实现默认保留前段，另有结构化附件 |
| Pi `d57c2d21916eaad1158031526ac6ec860eae5f14` | `packages/coding-agent/src/core/tools/read.ts:313–337`，首行超限给 Shell 退路，普通页面返回实际结束行与 `offset` | 区分行内续读与下一页，继续沿用 PalBot 已有的字符区间语义 |

PalBot 基线 `249a25906858c5d61e070c3113cfcd5fea5026f4` 的 `tooling/output.py::deliver_tool_output` 已统一秘书和兼容后台通知的预览。受管 Worker 的 `tasks/worker_runtime.py::_remote_tool` 也调用同一函数，但另在结果后拼任务目录。受管 Shell 的完成回执经 `tasks/jobs.py::SharedShellJobs._settle_guard` 写入 Inbox，其中的尾部来自 `tasks/worker_progress.py::job_tail`，受 4 KiB 字节上限限制，属于独立的状态通知。长原始输出可走现有 `job_output`，相关文件生命周期按 [决定 033](../decisions/033-受控Worker执行与停止.md)。
