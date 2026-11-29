# 合成演示 · 派工后继续对话

这段记录来自隔离集成测试。脚本启动生产 Runtime、真实 Worker 进程和受管 Shell，用临时 SQLite/JSONL、假 Responses 客户端和假 Telegram 应用。本地入口以 `TurnView` 代表，演示摘自实际会话写盘。

| 顺序 | 入口与动作 | 实际记录的秘书回复 |
| --- | --- | --- |
| 1 | 本地输入「请派工」 | 已登记调研 |
| 2 | Worker 班次仍为 `running`，从 Telegram 输入「闲聊」 | 秘书仍在线 |
| 3 | Worker 生成 `draft.txt`，第一班完成 | 初稿完成，请确认调研范围。 |
| 4 | 在 Telegram 引用上一句并回复「用户回答范围」 | 已交给原 Worker |
| 5 | 请求停止第二班，核实受管 Shell 退出 | 已核实停写 |

核对产物时，`draft.txt` 的内容为「初稿」。任务库中同一 Worker 的两个班次分别为 `completed`、`stopped`，受管 Shell 同样留下正常完成和停写两条记录。Telegram 替身还核对了回复送达事件。对话按原文选摘，地址、标识符和临时路径均省略。

## 复现

```sh
uv sync --locked
sh scripts/test_background_workflow.sh \
    tests/test_v1_workflow.py::test_tui_and_telegram_share_production_runtime_and_real_worker
```

脚本打印隔离夹具目录。断言核对本地交办、后台执行、Telegram 闲聊、结果消费、原 Worker 续做、停写和进程回收。模型和渠道内容来自固定测试输入。展示范围是程序接线和持久流程，真实网络、模型理解和界面视觉效果需要独立体验。[测试源码](../../tests/test_v1_workflow.py)
