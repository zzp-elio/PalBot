---
name: skill-creator
description: >
  把可复用的工作流程写成 PalBot skill，或改进已有 skill。用户说「新建 skill」、
  「修改 skill」、「把刚才这套流程存成 skill」，或 create a skill、
  update a skill、save this as a skill 时使用。
---

# 编写 PalBot skill

1. 先和用户确认 skill 名字、适用场景、要沉淀的步骤和完成判据。整理可复用的做法，去掉临时数据和密钥。
2. 文件放在 `~/.palbot/skills/<name>/SKILL.md`。工具调用时使用绝对路径。清单中本 skill 的
   `location` 往上两级就是技能根目录。写文件时用实际的绝对路径，避免使用 `~` 或
   `$HOME`，因为沙箱中的 Shell 会把它们解析成工作区。
3. 新建时用 `write_file` 写入。修改已有 skill 时，先用 `read_file` 读全文，
   再用 `edit_file` 修改。default 模式写入 PalBot 私有目录会弹出审批。
4. 如果沙箱开启，告诉用户要先用 `/sandbox` 关闭沙箱才能写入，等待用户操作。
5. 写完用 `read_file` 读回，检查 frontmatter、目录名、步骤和完成判据。告诉用户新内容下一轮起生效。

## 文件格式

先写 YAML frontmatter，再写 Markdown 正文。例如：

```markdown
---
name: git-recent
description: 总结 Git 最近的提交。用户问最近改了什么或要求总结近期提交时使用。
---

# 总结近期提交

1. 读取当前仓库最近 5 条提交。
2. 概括主要改动，并引用相关的简短提交号。
3. 若不足 5 条，说明实际读取了多少条。
```

- `name` 与目录名一致，长度 1–64，仅用小写英文字母、数字和单个连字符，
  首尾不能有连字符。
- `description` 长度 1–1024，写清做什么、何时用，以及用户可能说的触发词。
- 正文写可操作的步骤和完成判据，`SKILL.md` 控制在 500 行以内。
- 反复执行的固定代码放 `scripts/`，仅部分分支需要的长资料放 `references/`，
  模板和素材放 `assets/`。用相对技能根目录的路径引用附带文件，避免层层跳转，只引用一层深。
