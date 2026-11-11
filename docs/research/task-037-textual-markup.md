# task-037 Textual 的纯文本渲染

本机依赖为 Textual 8.2.8 和 Rich 15.0.0，版本可在 `uv.lock` 核对。Textual 的 `textual/visual.py` 中 `visualize()` 对字符串执行 `Content.from_markup(obj) if markup else Content(obj)`，对 Rich 的 `Text` 则执行 `Content.from_rich_text(obj, console=widget.app.console)`。因此可以将内容和样式分别传入，外部文本直接走后一条路径。

用输入 `['https://example.invalid?rows=10&v=2','https://example.invalid?per-page=10']` 分别调用 `rich.markup.escape` 和 `textual.markup.escape`。本机验证两者的返回值都与输入相等，接着交给 `Content.from_markup` 都抛出 `MarkupError`。这只验证渲染过程，没有发送网络请求。

PalBot 的 `UserMessageCard` 已经采用 `Text.assemble` 将固定样式与用户正文分开，`ApprovalModal` 用 `Text(self.command)` 显示命令。本卡复用这两个做法。

后续验证在 Textual 的实际应用测试中，由假模型请求执行 `printf "%s" "['a=1&b=2']"`，工具卡挂载成功并返回字面输出。Textual 8.2.8 的 `widgets/_button.py` 中 `Button.__init__()` 将标签交给 `Content.from_text()`，字符串同样默认解析 markup，因此审批按钮的快捷键也改用 `Text`。
