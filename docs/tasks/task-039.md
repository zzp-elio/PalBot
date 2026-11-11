---
id: task-039
title: 沙箱里第三方库自带的 CA 证书不再被误挡（.venv、site-packages、.cache 下的 .pem）
status: done
depends_on: [task-043]
created: 2026-11-11
---

开始前先读 AGENTS.md 和 STATE.md。

> 优先级：**P1**。来源：Mika 对 task-034 的复审（2026-11-11，问题 M1）。用户于 2026-11-11 拍板修法：`.venv`、`site-packages`、`.cache` 下的 `.pem` 不拒绝。
> 只改 Seatbelt 规则里 `.pem` 这一条，不要扩大范围：不动 `.key`、`id_*`、`.env*`、`.ssh` 等其他敏感规则，不动文件工具（`is_sensitive_path`），不动 038 改过的审批逻辑。

## 为什么做

`sandbox.py:149-156` 对工作区和真实家目录内所有 `*.pem` / `*.key` 拒绝读写（决定 008）。但沙箱里 HOME 被重定向到工作区（决定 007、task-034 备注），于是：

- uv 的缓存落在 `<工作区>/.cache/uv`，安装 `certifi` 时要写 `…/certifi/cacert.pem`；
- 项目 `.venv/lib/python3.x/site-packages/certifi/cacert.pem` 也在工作区里。

`certifi` 是 requests、httpx、pip 等的依赖，结果是**开了沙箱，带 `.pem` 的 Python 包装不上，装上了也连不了 HTTPS**。

复现（2026-11-11，用户 Mac，临时工作区，PALBOT_SANDBOX_READ_PATHS 用 `.env.example` 推荐值）：

```text
# 沙箱内
uv init proj && cd proj && uv add requests
→ failed to create file <ws>/.cache/uv/.tmp…/certifi/cacert.pem: Operation not permitted

# 沙箱外先装好 requests，再在沙箱内运行
.venv/bin/python -c "import requests; requests.get('https://pypi.org')"
→ OSError: Could not find a suitable TLS CA certificate bundle, invalid path: …/site-packages/certifi/cacert.pem
```

对照：沙箱外同样的命令 `uv add` 成功，`requests.get` 返回 200。决定 008 写了「工作区或家目录中的第三方 CA 证书也仍受限制」，但没写出这个代价，和 task-034「开了沙箱常用工具要能用」冲突。

## 参考的 OSS 实现

先查了三家有没有「按扩展名拒 `.pem`，再给依赖目录开例外」的做法：

| 项目 | 位置 | 结论 |
|---|---|---|
| nanobot（955b1ed） | `nanobot/agent/tools/sandbox.py:98-100`（系统证书只读路径的注释），全文件没有 `.pem` / `.key` 规则 | **不按扩展名拒绝**，只放开系统证书目录 |
| Codex（529d965） | `codex-rs/sandboxing/src/seatbelt.rs:605-660` `build_seatbelt_unreadable_glob_policy` | 只有用户配置的「不可读 glob」，**默认没有 `.pem` 规则** |
| sandbox-runtime（f7a0f19） | `src/sandbox/sandbox-utils.ts:21-37` `DANGEROUS_FILES` / `DANGEROUS_DIRECTORIES`；`src/sandbox/macos-sandbox-utils.ts:104-135` | 只**禁止写**一组配置文件（`.bashrc`、`.gitconfig`、`.git/hooks` 等），**没有 `.pem`** |

结论：三家都没有按扩展名拒 `.pem`，所以也没有现成的「例外」可抄。PalBot 保留比它们更严的规则（决定 008），只按用户拍板加一个最窄的例外。规则写法沿用 `sandbox.py` 已有的 `require-all` / `require-not` 组合（同文件 `.env.example` 例外就是这么写的）。

## 如何做（技术实现）

1. `src/palbot/sandbox.py`（`:150-156` 那个循环）把一条规则拆成两条：
   - `.key`：规则不变，工作区和家目录内一律拒绝。
   - `.pem`：工作区和家目录内拒绝，**但路径里含 `/.venv/`、`/site-packages/`、`/.cache/` 任一段时不拒**。写法示意：
     ```text
     (deny file-read* file-write*
       (require-all (subpath "<ws>") (regex #"[.]pem$")
                    (require-not (regex #"/([.]venv|site-packages|[.]cache)/"))))
     ```
   - 注释写清楚为什么有这个例外（certifi / uv 缓存），并链接决定 013。
2. `tests/test_sandbox_live.py`（真沙箱、离线，用现有 `sandbox_case` fixture）新增：
   - 在沙箱内能读、能写：`<ws>/.venv/lib/python3.11/site-packages/certifi/cacert.pem`、`<ws>/.cache/uv/archive-v0/x/certifi/cacert.pem`；
   - 仍然拒绝：`<ws>/x.pem`、`<ws>/certs/server.pem`、`<ws>/.venv/x.key`、`<ws>/.cache/id_rsa`、`<ws>/.venv/.env`；
   - 如果 fixture 支持真实家目录用例（参考 `test_home_pem_and_key_stay_private_even_when_home_is_readable`），再加一条家目录下 `.cache/…/cacert.pem` 可读；不支持就在备注写明没测。
   - 现有的系统证书、工作区 / 家目录 `.pem` / `.key` 测试必须继续通过。
3. 文档：
   - 新写 `docs/decisions/013-依赖目录中的证书包.md`：背景（M1 复现）、OSS 结论（上表）、决定（第 1 条）、代价（工作区里叫 `.cache`、`.venv` 的目录下的私钥 `.pem` 不再被 shell 沙箱挡住；`.key` 仍拒；文件工具不受影响）。
   - `docs/decisions/008-系统证书与敏感路径.md` **只在开头加一行**「`.venv`、`site-packages`、`.cache` 下的 `.pem` 已由 [013] 局部替代」，正文不动。
   - `docs/research/task-034-seatbelt.md` 末尾追加一节「M1：依赖目录证书包被误挡（2026-11-11）」：复现命令和输出、修复后的实测结果。
   - `docs/tasks/task-034.md` **只在备注末尾追加**一行：审查发现 M1，在 task-039 / 决定 013 修复。
   - STATE.md：本卡状态；焦点行里 034 那一行如实写（M1 已由 039 修复）。

## 要创建或修改的文件

- `src/palbot/sandbox.py`、`tests/test_sandbox_live.py`、`STATE.md`。
- 决定 013、决定 008 的顶部说明、task-034 的调研记录与任务卡备注。

## 验收标准

1. 离线 live 测试（上面第 2 条）全部通过；`.key`、`id_rsa`、`.env` 在 `.venv`、`.cache` 下仍被拒。
2. **在真实沙箱里联网实测**（这一条必须真跑，不能只靠单元测试）：开 `PALBOT_SANDBOX_TERMINAL=true`，`PALBOT_SANDBOX_READ_PATHS` 用 `.env.example` 推荐值，在临时工作区里通过 `wrap_seatbelt`（或 PalBot TUI / `--cli`）依次执行：
   - `uv init proj && cd proj && uv add requests` → 成功；
   - `uv run python -c "import requests; print(requests.get('https://pypi.org').status_code)"` → `200`；
   - `cat x.pem`（工作区根目录下的假 `.pem`）→ `Operation not permitted`。
   把命令和输出原样记进调研记录。临时工作区用完删掉。
3. task-034 原有的系统证书用例不回退：`/private/etc/ssl/cert.pem` 可读，Python 离线加载系统根证书数不为 0。
4. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过。

## 不要做的事

- 不修改其他敏感路径规则、文件工具或审批逻辑，不额外扩展证书目录例外。

## 备注

- 决定编号：011 已由 task-038 占用、012 已由 task-037（TUI 外部文本）占用，本卡用 013。动手前 `ls docs/decisions` 再确认一次，若已被占用就顺延并同步修改本卡和 task-041。

- 依赖 task-043（2026-11-11 由 038 改为 043：043 是 P0 小修，插在本卡之前；043 依赖 038）。按顺序做避免测试和 STATE 冲突；本卡不碰 038、043 改的审批和 TUI 代码。
- 为什么只放过 `.pem` 不放过 `.key`：certifi 等证书包都是 `.pem`，没有发现依赖目录里需要读 `.key` 的常见场景。以后真遇到再开卡。
- 没有加 `venv`（不带点）、`node_modules` 等目录：用户只拍板了这三个。遇到实际需求再按同样写法加。

### 验收结果

1. 真沙箱离线测试 29 项通过。三个依赖目录段的证书可读写，普通 PEM 和 `.venv/x.key`、`.cache/id_rsa`、`.venv/.env` 仍拒绝读写。模拟家目录的缓存证书在显式只读放行后可读，写入仍被拒绝。
2. 使用 `.env.example` 推荐配置在真实 Seatbelt 中运行。修改前 uv 写入 certifi 缓存失败，修改后 `uv add requests` 成功，访问 PyPI 返回 `200`，工作区根目录的假 `x.pem` 返回 `Operation not permitted`。临时工作区已清理。[原始命令和输出](../research/task-034-seatbelt.md#m1依赖目录证书包被误挡2026-11-11)
3. `/private/etc/ssl/cert.pem` 可读，Python 离线加载到 190 个根证书。
4. `uv run pytest` 全量 287 项通过，`uv run ruff check .` 和 `uv run python scripts/check_tasks.py` 通过。

### 复审收窄

首次实现让三个目录中的任意 PEM 都跳过后缀拒绝。按用户批准的复审范围，将例外收窄为这些目录的下级路径中名为 `cacert.pem` 的文件。此规则只检查路径，无法验证包来源或证书内容。普通 PEM 移入缓存目录后仍应被拒绝，自建的虚拟环境目录也一样。对应修订见 [决定 013](../decisions/013-依赖目录中的证书包.md)。

- 离线真沙箱 33 项通过。测试先移动含假 PEM 的目录，再验证沙箱读取被拒。自建嵌套虚拟环境目录里的假 PEM 也被拒。系统证书用例继续通过。
- 真实 Seatbelt 中重新安装 requests 并访问 PyPI，返回 `200`。假 `x.pem` 仍被拒，临时工作区已清理。[复审实测](../research/task-034-seatbelt.md#复审后仅豁免-cacertpem)
- 全量 pytest 291 项通过，Ruff 和 `check_tasks` 均通过。
