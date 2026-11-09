# 专题五：工作区沙箱限制、人机审批与安全防线（Security Guardrails & Human-in-the-Loop）

> **文档定位**：PalBot 权限控制与安全体系核心技术专论。  
> 深入剖析 Personal Agent 从“提示词注入”到“操作系统底层越狱”的威胁模型，拆解纯应用层规则的局限性，并详述 PalBot 基于“白名单分流 + TUI 人在回路 + macOS 原生轻量沙箱”的落地架构。  
> **涉及核心源码**：[`src/palbot/tools.py`](../../src/palbot/tools.py)、[`src/palbot/agent.py`](../../src/palbot/agent.py)、[`src/palbot/tui/app.py`](../../src/palbot/tui/app.py)。

---

## 1. 痛感先行：没有防线时，系统如何被瞬间打穿？

在 Agent 研发初期，很多开发者直觉认为只要在 System Prompt 里写上“请不要删除系统文件、不要访问密钥”，或者在代码里简单判断一下 `path.startswith("workspace")` 即可。

但在真实的生产环境与安全推演中，这种脆弱的防线会遭遇 **四大致命翻车现场**：

```
                              大模型 Agent 发起攻击/误操作
                                           │
         ┌──────────────────┬──────────────┴──────────────┬──────────────────┐
         ▼                  ▼                             ▼                  ▼
  【翻车 1: 借壳越狱】   【翻车 2: 绕过正则】          【翻车 3: 借刀杀人】 【翻车 4: 凭据窃取】
在工作区内写 hack.py,   不用 rm -rf /,               通过 osascript 让   子进程执行环境继承
用该脚本操作外部敏感文件  用 python -c "shutil..." 删盘   Finder 帮它删除文件   父进程明文 API Key
```

1. **借壳写脚本穿透（Script Proxy Escape）**：  
   文件工具强制检查 `path in workspace`。但是，Agent 可以先在工作区内合规地生成一个 `hack.py`，然后在终端执行 `python hack.py`；这个 Python 脚本内部直接调用 `open('/Users/zzp/.ssh/id_rsa')`，直接绕过工具层的路径检查。
2. **命令等价变形（Equivalence Bypass）**：  
   安全规则用正则拦截 `rm -rf /`。攻击者改用 `python -c "import shutil; shutil.rmtree('/')"`、`find / -delete`，或者通过 Base64 编码执行：`echo cm0gLXJmIC8= | base64 -d | sh`，黑名单正则瞬间被致盲。
3. **跨进程“借刀杀人”（Confused Deputy Problem）**：  
   Agent 自身受限不碰外部文件，但它通过 macOS 的 AppleScript 执行：  
   `osascript -e 'tell application "Finder" to delete folder "Documents" of home'`。  
   Agent 没有碰任何文件，它只是向系统的“访达（Finder）”发了 IPC 消息，借系统的特权进程完成了对外部文件的破坏。
4. **子进程环境变量继承泄漏（Environment Leakage）**：  
   操作系统启动子进程时，默认全盘拷贝父进程的内存环境。任何合法的构建脚本（如 `npm install`）只要在内部读取 `os.environ`，即可毫秒级偷走 `OPENAI_API_KEY`、`PALBOT_API_KEY`。

---

## 2. 威胁建模（Threat Modeling）：定义你的假想敌

要破除安全设计的过度复杂化，第一步必须建立清晰的**威胁模型**：

```
                                  谁是我们的假想敌？
                                           │
                  ┌────────────────────────┴────────────────────────┐
                  ▼                                                 ▼
      【假想敌 A: 顶级黑客特工】                           【假想敌 B: 大语言模型本身】
- 目标: 蓄意渗透、编写 0-day 汇编、逃逸内核           - 目标: 帮用户干活，但偶发幻觉、手滑、被带偏
- 行为: 精通系统调用、进程注入、动态混淆               - 行为: 99% 正常敲命令，偶尔多打空格成 rm -rf /
- 防御要求: 必须靠 硬件虚拟机 / 操作系统内核隔离       - 防御要求: 靠 白名单分流 + 人在回路 (HITL) 即可完美化解
```

> **同特权级无防御公理**：  
> 在单机环境下，只要赋予了进程与用户相同的操作系统权限并允许任意执行代码，纯应用层的黑名单在逻辑上不可能抵御恶意黑客的等价穿透。  
> **因此，面向 Personal Agent，我们的工程重心是防范“假想敌 B（模型幻觉误操作与审批疲劳）”，而不是为了防范假想敌 A 而把整个开发工具链锁死。**

---

## 3. 开源界 12 款标杆产品的技术路线对齐

我们在 `/Users/zzp/zzp/oss-ref/` 目录下对 12 款开源产品进行了全量源码审计：

1. **Codex (OpenAI)**：物理沙箱模式（`read-only / workspace-write / danger-full-access`）与审批策略（`on-request / never`）严格解耦，Linux 调 `bwrap`，macOS 调 `Seatbelt`；
2. **opencode (SST)**：开发者体验典范。采用 `allow / ask / deny` 三态规则，通配符匹配（后匹配优先），`.env` 默认硬编码阻断，3 次重复调用触发 `doom_loop` 死循环熔断；
3. **nanobot (HKUDS)**：最值得借鉴的轻量 Python 实现。在 `nanobot/agent/tools/sandbox.py` 中用纯 Python 拼装 macOS Scheme 规则，利用系统自带 `/usr/bin/sandbox-exec` 封死 Mach 进程查找；
4. **open-duet**：确立 **Safety Floor（安全底线）**，对毁灭性命令（`rm -r /`, `git push -f`）与未闭合的不可读命令实施永久禁止自动放行；
5. **hermes-agent**：模块加载时冻结 `_YOLO_MODE_FROZEN` 常量，防止 Agent 内部动态改 `os.environ` 提权；设立连续 3 次被拒触发的熔断器（`denial_breaker`）；
6. **deepseek-harness**：插件化架构（Cordis）。提供单次授权（`allowed-once`），越权必须带一句话理由（`justification`），实行默认拒绝（Fail-Closed）；
7. **pi**：首创 Project Trust（项目信任机制），防范恶意代码仓库投毒；
8. **OpenMausBot**：提出“Bot 读自己记忆/灵魂资产永不弹窗”原则，消除低级打扰。

---

## 4. PalBot 三层渐进式防护架构（1:1 机械锚定）

结合 PalBot 跑在本地 macOS、作为常驻极客助手的定位，我们构建了“三道同心圆防线”：

```
                Agent 产生工具调用 (Tool Call)
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│ 【防线一：应用层路径与敏感文件守门】                         │
│  - 模块: src/palbot/tools.py -> safe_path()                 │
│  - 机制: Path(p).resolve().is_relative_to(workspace_dir)   │
│  - 规则: *.env*, id_rsa, *.jsonl 直接抛出 PermissionError   │
└──────────────────────────┬──────────────────────────────────┘
                           │ 路径合法
                           ▼
┌─────────────────────────────────────────────────────────────┐
│ 【防线二：命令分类与 Textual TUI 人在回路审批】              │
│  - 模块: src/palbot/security.py (策略引擎)                  │
│  - 模块: src/palbot/tui/app.py (ApprovalCard 组件)          │
│                                                             │
│  [命中白名单: git status, ls, grep] ──> 静默直接跑 (无打扰)   │
│  [命中底线黑名单: rm -rf /, osascript] ─> 强制阻断抛错       │
│  [其余写操作/未知命令] ───────────────> TUI 弹卡片交由用户: │
│                                         [y] 本次允许         │
│                                         [a] 本会话记住       │
│                                         [n] 拒绝             │
└──────────────────────────┬──────────────────────────────────┘
                           │ 用户按 [y] 或 [a] 同意
                           ▼
┌─────────────────────────────────────────────────────────────┐
│ 【防线三：执行期环境变量脱敏与原生 Seatbelt 外壳 (可选)】    │
│  - 模块: src/palbot/tools.py -> run_shell()                 │
│  - 机制 1: 从 child env 剔除 OPENAI_API_KEY / PALBOT_API_KEY│
│  - 机制 2: (可选沙箱) 包装 /usr/bin/sandbox-exec             │
│    注入 (deny mach-lookup) 彻底掐死跨进程借刀杀人通信通道   │
└─────────────────────────────────────────────────────────────┘
```

### 1:1 核心代码机械锚定

#### 1. 路径与敏感文件检查 (`src/palbot/tools.py`)
```python
def safe_path(path_str: str, workspace_dir: Path) -> Path:
    target = (workspace_dir / path_str).resolve()
    # 1. 物理越界防御（防 ../ 和 符号链接穿透）
    if not target.is_relative_to(workspace_dir):
        raise PermissionError(f"权限拒绝：路径越界访问工作区外部: {path_str}")
    
    # 2. 敏感凭据硬编码拦截
    filename = target.name.lower()
    if filename.startswith(".env") or filename in {"id_rsa", "id_ed25519"} or filename.endswith(".pem"):
        raise PermissionError(f"权限拒绝：禁止访问敏感配置文件或凭证: {path_str}")
    return target
```

#### 2. 环境变量清洗与 Seatbelt 包装 (`src/palbot/tools.py`)
```python
def run_shell(command: str, workspace_dir: Path, sandboxed: bool = False) -> str:
    # 1. 清洗敏感环境变量，防止子进程窃取
    clean_env = os.environ.copy()
    clean_env.pop("OPENAI_API_KEY", None)
    clean_env.pop("PALBOT_API_KEY", None)

    # 2. 可选的 macOS 内核外壳 (参考 nanobot)
    if sandboxed and sys.platform == "darwin":
        seatbelt_profile = f"""
        (version 1)
        (deny default)
        (allow process-exec (subpath "/usr/bin") (subpath "/bin"))
        (allow file-read* (subpath "/"))
        (allow file-write* (subpath "{workspace_dir}"))
        (deny mach-lookup)
        """
        full_cmd = ["/usr/bin/sandbox-exec", "-p", seatbelt_profile, "sh", "-c", command]
    else:
        full_cmd = ["sh", "-c", command]

    return subprocess.run(full_cmd, cwd=workspace_dir, env=clean_env, capture_output=True, text=True).stdout
```

---

## 5. 面试对答与技术陈述指南

> **面试官**：“很多 Agent 宣称自己有安全机制，但在实操中要么把用户烦死，要么形同虚设。你在 PalBot 里是怎么平衡这一点的？”

**满分回答逻辑**：
1. **点出业界痛点**：“Anthropic 遥测发现 93% 的审批弹窗会被用户无脑闭眼按 Yes，这叫审批疲劳。如果事事确认，安全就成了形式主义；如果全盘放行，间接提示注入和手滑删库风险不可控。”
2. **摆出威胁模型**：“在单机环境，根据‘同特权级无防御’公理，纯应用层规则理论上无法防范恶意特工的汇编级逃逸。但个人助手的真实威胁是**大模型的幻觉误删与初级提示注入**。”
3. **给出架构三板斧**：
   - **白名单放行**：常见只读操作（`git status`, `ls`）静默执行，解决 93% 的疲劳；
   - **底线拦截与脱敏**：硬编码阻断 `rm -rf /`，清洗子进程环境变量，绝不在内存和上下文暴露明文 Key；
   - **人在回路审批**：在 Textual TUI 中以会话记忆卡片（`Allow Once` / `Always for Session`）将写操作决策权交给用户；
   - **原生轻量沙箱**：利用 macOS 自带的 `sandbox-exec` 封死跨进程通信，零依赖达成内核级绝缘。
