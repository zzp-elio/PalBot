# PalBot V1 正式公开发布方案

基线 [1fd510c](https://github.com/zzp-elio/PalBot/commit/1fd510c13d62499f9a2014876d48629a144cdc76)。ChatGPT 已核对本批五个提交与实际 [CI 日志](https://github.com/zzp-elio/PalBot/actions/runs/46249939725)：1110 passed、6 warnings、149.87s，Ruff、136 张卡检查、sdist/wheel 成功。候选本机与第三方调查见[验收报告](palbot-v1-release-readiness.md)。已独立核对 nanobot 固定版 MIT 与 sandbox.py 列表重合；不需改逻辑。未独立运行本机测试/扫描。

用户选择直接公开当前仓库，保留开发历史，不建立镜像。MIT 为建议方案，具体授权及版权主体仍需核实。普通本地路径不做过度脱敏，真实敏感数据与非匿名身份公开需明确确认。正式发布前不得绕过阻断项。

用户明确指定 ChatGPT 负责 README，本提交重写首页：产品定位、场景示意（清楚标明非真实对话）、真实合成演示链接、能力、架构、快速启动、安全边界、源码与测试导航。未使用虚构截图，不预先挂 MIT 徽章，不声称已发布。README 内仓内链接已按远端树核查；实际渲染及最终 CI 待验收。Codex 仅按事实、许可、发布状态做最小调整。

138–142 为最后一批发布工作；原 checkout 仍有未提交文档，安全同步需要实际核查与用户授权。不重启正式服务。

