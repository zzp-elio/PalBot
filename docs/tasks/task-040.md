---
id: task-040
title: git branch 改为只读参数白名单（修复长参数缩写绕过危险参数例外）
status: done
depends_on: [task-039]
created: 2026-11-11
---

开始前先读 AGENTS.md 和 STATE.md。

> 优先级：**P1**。来源：Mika 对 task-035 的审查（2026-11-11，问题 M2）。用户于 2026-11-11 同意照 letta-code 改成白名单。
> 只改 default 模式下 `git branch` 的判断，不改 Safety Floor、拆段逻辑、其他命令的规则，也不改 038 的「本会话记住完整命令」。

## 为什么做

task-035 的做法是 `("git branch *", ALLOW)`（b20cbed 的 `security.py:228`）加一组危险参数例外（`:254-262`：`-d`、`-D`、`--delete`、`-m`、`-M`、`--move`、`-c`、`-C`、`--copy`）。但 git 的 parse-options 接受**唯一前缀缩写**，例外规则挡不住。

复现（2026-11-11，临时仓库，git 2.49；PalBot default 模式全部判成 ALLOW）：

| 命令 | 实际效果 |
|---|---|
| `git branch --d x` | 删除分支 |
| `git branch --d --forc t1` | 强制删除未合并分支 |
| `git branch --mov a b` | 重命名分支 |
| `git branch --cop a b` | 复制分支 |
| `git branch -f feat HEAD~3` | 强行移动分支指针 |
| `git branch --unset-upstream`、`-u x`、`--edit-description` | 写配置 |
| `git branch -vD x` | 合并短参数，删除分支（task-035 备注里的已知漏网） |
| `git branch newname` | 新建分支（task-035 备注里的已知漏网） |

复现方法：`uv run python -c "from palbot.security import ToolPolicyEvaluator as E; print(E().evaluate('run_shell','git branch --d --forc t1'))"` → `allow`。

黑名单要追着 git 的参数和缩写跑，永远补不完；白名单只放已知只读的参数，其他一律审批。

## 参考的 OSS 实现

| 项目 | 位置 | 做法 |
|---|---|---|
| letta-code（233c003） | `src/permissions/read-only-shell.ts:395-473` `isReadOnlyGitBranchArgs`；调用处 `:1147` | 无参数 → 只读；只读参数：`--list`/`-l`、`--show-current`、`-a`/`--all`、`-r`/`--remotes`、`-v`/`-vv`/`--verbose`、`--format X`/`--format=X`；过滤参数 `--contains`、`--no-contains`、`--merged`、`--no-merged`、`--points-at`，后面可跟一个不以 `-` 开头的提交参数；**只有出现过 `--list`/`-l` 时**，后面的非 `-` 参数才算模式（如 `git branch --list 'feat*'`）；其他任何参数 → 不是只读 |

本卡**原样移植**这个函数的判断逻辑，不自行增删参数。

## 如何做（技术实现）

1. `src/palbot/security.py`：
   - 新增 `is_read_only_git_branch_args(args: list[str]) -> bool`，逐行对照 letta 的实现移植（注释写上出处和 commit）。
   - `DEFAULT_SHELL_RULES` 删除 `("git branch *", ALLOW)` 和 9 条 `git branch*` 例外（3743f07 里在 `:109`、`:135-143`；动手前再 `rg` 确认）。
   - 在 `ToolPolicyEvaluator.evaluate` 的 default 模式逐段判断处：某段 `shlex.split` 后以 `["git", "branch"]` 开头时，用白名单判断剩余参数：是只读 → 这一段 ALLOW；否则 → 这一段 ASK。用**去引号后的词**判断，所以 `git branch '-D' main` 仍是 ASK（保持 035 的额外规则）。
   - 其他 git 通用 ASK 规则（`--output`、`--exec`、`-c`、`--config-env` 等）保留不动。
   - manual 和 Turbo 的行为不变；Safety Floor 仍在最前面。
2. 测试（`tests/test_security.py`）：把下面验收里的命令写成参数化测试；删除或改写只针对旧例外规则的用例。
3. 文档：
   - 新写 `docs/decisions/014-git-branch只读参数白名单.md`：背景（M2 复现表）、参考（letta）、决定、代价（`git branch newname` 新建分支现在要审批，这是有意的）。
   - `docs/decisions/009-Shell复合命令审批.md` **只在开头加一行**「`git branch` 的判断已由 [014] 局部替代」，正文不动。
   - `docs/research/task-035-shell-permissions.md` 末尾追加一节「M2：git 长参数缩写」：复现表、git 版本、letta 位置。
   - `docs/tasks/task-035.md` **只在备注末尾追加**一行：审查发现 M2，在 task-040 / 决定 014 修复；备注里「将来再照 letta 改」那条已落实。
   - STATE.md：本卡状态；焦点行里 035 那一行如实写（M2 已由 040 修复）。

## 要创建或修改的文件

- `src/palbot/security.py`、`tests/test_security.py`、`STATE.md`。
- 决定 014、决定 009 顶部说明、task-035 调研和任务卡备注。

## 验收标准

default 模式，`ToolPolicyEvaluator(mode="default").evaluate("run_shell", …)`：

1. **ASK**：`git branch --d x`、`git branch --d --forc t1`、`git branch --mov a b`、`git branch --cop a b`、`git branch -D main`、`git branch '-D' main`、`git branch --delete x`、`git branch -d x`、`git branch -m a b`、`git branch -vD x`、`git branch newname`、`git branch -f feat HEAD~3`、`git branch -u origin/x`、`git branch --unset-upstream`、`git branch --edit-description`、`git branch --set-upstream-to=origin/x`。
2. **ALLOW**：`git branch`、`git branch -a`、`git branch --all`、`git branch -r`、`git branch -v`、`git branch -vv`、`git branch --list`、`git branch -l`、`git branch --list 'feat*'`、`git branch --show-current`、`git branch --contains HEAD`、`git branch --merged main`、`git branch --no-merged`、`git branch --format='%(refname)'`。
3. 复合命令：`git status && git branch -a` ALLOW；`git branch -a && git branch --d x` ASK。
4. 其他 git 规则不回退：`git status`、`git log`、`git diff` 仍 ALLOW；`git diff --output=/tmp/x`、`git -c x=y status` 仍 ASK。
5. manual 下 `git branch` ASK；Turbo 下 `git branch --d x` ALLOW（Turbo 本来就全放行），`git branch x; rm -rf /` DENY。
6. 用临时 git 仓库（不碰本仓库）实测：判成 ALLOW 的命令执行前后 `git branch --list` 和 `.git/config` 都不变。
7. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过。

## 不要做的事

- 不改其他命令的审批、拆段、Safety Floor 和会话授权规则。

## 备注

- 决定编号：本卡用 014（011 = task-038，012 = task-037，013 = task-039）。动手前 `ls docs/decisions` 再确认一次，若已被占用就顺延并同步修改本卡和 task-041。

- **顺带记录 M3（不修）**：default 模式下 `cat .e*`、`cat .en[v]`、`head .env*`、`grep -r KEY .` 都是 ALLOW。沙箱**关着**时 shell 通配符展开后会读到 `.env`，033 的输出隐藏只能遮住已知值；沙箱**开着**时内核会挡住。M3 在 task-035 之前就存在。用户决定：**不修，Shell 读 `.env` 的防护靠沙箱，沙箱关时只是尽力而为**，写进 guide/05（task-041 负责）。
- `git branch newname` 现在要审批，属于有意收紧，和 letta 一致。
- 白名单只看 `git branch` 本身；`git -C dir branch`、`git --no-pager branch` 这类带全局参数的写法本来就会 ASK，不在本卡处理。

### 验收结果

1. 所列写操作、选项缩写、合并短选项和新建分支均判为 ASK。用策略函数验证。
2. 所列只读命令均判为 ALLOW，并验证了 `--format` 的两种传参形式。
3. 两组复合命令分别判为 ALLOW 和 ASK。
4. 其他 Git 查询与通用审批规则按预期通过。规则表移除冗余的全匹配 ASK，由判定函数提供相同的默认值。只读分支命令可把该段的默认值设为 ALLOW，显式规则仍优先。
5. manual 和 Turbo 的验收均通过，Safety Floor 仍优先。
6. 用 Apple Git 2.54.0 在临时仓库逐条执行 20 个已判为 ALLOW 的命令。每次执行前后，分支列表、引用指向和 `.git/config` 都一致。[实测与源码证据](../research/task-035-shell-permissions.md#m2git-长参数缩写2026-11-11)
7. 全量 pytest 333 项通过，Ruff 和 `check_tasks` 均通过。
