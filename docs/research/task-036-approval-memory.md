# task-036 调研：按项目记住审批

> 本文记录 task-036 当时的调研。现行行为见 [决定 011](../decisions/011-审批记忆只记完整命令且仅本会话.md)。

记录日期：2026-11-11。本文保存 [task-036](../tasks/task-036.md) 审查中查阅的固定版本源码和本机不执行危险命令的核对。现行设计见 [决定 010](../decisions/010-审批记忆按项目持久化.md)。

## 开源证据

- **OpenCode**，commit `893e8dc43f05e872d4cac603486ce8a7181170fa`：`packages/core/src/tool/plugin/shell.ts:118-133` 把每个 Shell 片段的 `resource` 和 `save` 交给权限系统；`packages/core/src/shell/parse.ts:21-160,225-226,603-609` 根据 arity 提取前缀。`packages/core/src/permission.ts:159-189,340-345` 先检查 deny，将持久 allow 追加，再以项目 ID 存储；`permission/saved.ts:59-84` 与 `permission/sql.ts:7-20` 使用项目、动作、资源唯一索引。`packages/tui/src/util/permission.ts:154-160` 和 `routes/session/permission.tsx:224-245` 展示将保存的模式。
- 同一版本的 `packages/web/src/content/docs/permissions.mdx:196-203` 把 always 描述成当前会话；源码却在上述位置按项目写数据库。这里以固定版本代码事实为准，不推测其他版本的行为。
- **文件授权的差异**：OpenCode `packages/core/src/file-access.ts:120-153` 和 `file-write.ts:65-80` 在 `read` / `edit` 的 `save: ["*"]` 之外还调用 `authorizeExternal`；PalBot 当前没有这道额外目录审批，故 UI 必须说明沙箱关闭时文件授权也可能覆盖工作区外。
- **Codex**，commit `529d965d80a36f7b5d9d9ab218d88daf41106748`：`codex-rs/core/src/exec_policy.rs:59-148,1040-1047` 对建议前缀做完整元组相等比较，禁止直接记住 `python`、`python -c`、`bash` 等宽泛前缀。PalBot 使用这份清单，并补充解释器选项与绝对路径处理；这不表示 Codex 的完整权限系统与 PalBot 相同。
- **Letta Code**，commit `233c0034492b9782c9bec01002226b891e514745`：`src/permissions/analyzer.ts:620-650` 对检测到的危险命令或参数禁止持久授权；本卡按用户决定不照搬该危险参数策略。
- **OpenClaw**，commit `f77032845236b5f6093c81b12be9bc4bbf69c3da`：`src/infra/exec-approvals-allow-always.ts:86-102,140-160,227-230` 区分精确命令与分段 allowlist，并考虑已有规则变化。不能将其完整行为等同 PalBot 的 JSON 文件方案。
- **Open Duet**，commit `601282f77d9d`：`backend/app/services/approval_allowlist.py:1-24,56-85` 将命令规则与工作区关联，前缀规则不匹配不安全的 Shell 复合语法；`backend/app/services/thread_runtime.py:1647-1661` 从用户回答保存时采用完整命令的精确匹配。它的交互比本卡选择的前缀记忆更窄，不能把这两种范围说成一样。
- **OpenMausBot**，commit `7117517bcfb6`：`server/command-allowlist.ts:21-31,59-60,100-137` 检查命令、工作目录及 provider，并对这三者做精确匹配；`src/components/CommandAllowlistDialog.tsx` 提供规则管理界面。本卡未采用精确命令或管理界面，而是保留用户已选的 OpenCode 风格前缀，并在弹窗展示实际范围。
- **Hermes Agent**，commit `1fcc57e6d230`：`tools/approval.py:347-368,412-425,481-495` 将长期授权与 profile 关联，区分一次、本会话与长期，并同步人工撤销；`tools/approval_prompt.py:20-29` 在不能持久化时隐藏 always。PalBot 按工作区而非 profile 区分，当前也不做运行时同步，因此撤销前应退出相关进程。
- **pi**，commit `d57c2d21916e`：`packages/coding-agent/examples/extensions/permission-gate.ts:10-32` 是拦截工具调用并询问的扩展示例，仅给出是或否；不能据此推断它实现了本卡的项目级长期记忆。
- **nanobot**，commit `955b1edd9938`：`nanobot/agent/tools/shell.py:826-852` 的配置规则按顶层命令段判断 allow / deny；这段代码可作为逐段检查的对照，但不是用户交互式记住授权的证据。
- **Comma**，commit `66ab3dc92475`：`systems/apps/salix_agent/lib/salix_agent/tools/async_ops.ex:16-32,163-197` 记录异步能力授权请求并等待后续通知，`migration/platforms.ex:243-250` 将 Codex 命令规则作为无对应项的归档。它对将来跨渠道审批有参考价值，但上述代码不能证明存在与本卡相同的项目级命令记忆。

## 任务卡审查与实验

只调用现有通配符匹配器，没有执行下列命令：

```text
home_workspace_contains_store= True
'python -m *' matches_other= True
'git -c *' matches_other= True
'uvx --from *' matches_other= True
edit_pattern_covers_outside= True
unquoted_token_join_collides=True
example_saved_rule_matches_other_program= True
canonical_join_distinguishes= True
```

这些结果分别说明：用户家目录作为工作区时，固定存储目录落在工作区内部；若照搬前缀表而不额外过滤，几种普通选项会产生可覆盖其他程序或子命令的宽授权；`edit *` 并不天然限制文件路径；直接用空格拼接拆词结果会让 `python 'a b.py'` 与 `python a b.py` 变成同一字符串。实现因此对存储冲突禁用持久授权，对宽泛前缀不提供「总是」，并使用 `shlex.join` 保留参数边界。

文件写入采用加锁的读、合并、原子替换：如果两个进程都先读取旧文件，再各自替换，只有重新读取并不能保证后写者包含前者规则。锁只协调遵循同一约定的 PalBot 进程；其他程序直接改文件不受此锁保证。保存失败仍在内存保留已选择的授权，但需要及时显示未持久化的提示。

## 实现后验证

`tests/test_security.py` 使用临时目录验证项目隔离、重启恢复、规则去重、参数边界、损坏备份和四个进程同时写入；`tests/test_tools.py` 验证授权选择和敏感路径、沙箱的优先级；`tests/test_tui_approval.py` 使用假模型及临时存储走通「总是允许 → 重启后不再询问」，并覆盖持久化失败提示和 Ctrl+C。测试不会使用真实的审批记忆文件。

完成前的全量验证结果：`uv run pytest` 为 `320 passed`；`uv run ruff check .` 与 `uv run python scripts/check_tasks.py` 均通过。后者同时核对任务卡与 `STATE.md` 的状态。
