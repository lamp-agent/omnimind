# 售后演示 · Support demo

**Model-X v2 显示 E17，应该打开帮助页吗？** 安装 [OmniMind](../README.zh-CN.md) 后，运行一次命令就能看到手册修订前后的两次核对结果。

~~~sh
omnimind demo
~~~

演示在临时目录里创建五份虚构资料，用本地 CPU 完成检索和核对。无需联网、下载模型或启动服务。它不读取现有资料库，退出时会清理示例数据。输出中的证据编号只在本次演示中有效。

## 怎么看结果

| JSON 字段 | 运行结果 |
| --- | --- |
| `before` | 用户手册写“打开帮助页”，客服速查表写“打开设置页”。两条引文同时列出，状态为 `conflict`，此时应先确认资料。 |
| `after` | 演示发布了修订后的速查表。两份资料都写“打开帮助页”，与预期一致，状态为 `matched`。 |
| `history` | 用旧速查表的 `evidence_id` 仍能查到“打开设置页”。旧版不能参与当前核对。 |
| `controls` | 单独查 `v2 / E170` 和 `v3 / E17` 都有结果。这两份资料都没有混入上面的核对。 |
| `access` | 同样查 `v2 / E17`，只读客服能看到两份手册，管理员还能看到一条内部记录。客服即使拿到内部记录的编号也无权读取。 |

对照两次 `citations`，可以看到速查表的 `version` 从 1 变成 2，证据编号也随之改变。这里的 `version` 表示文件修订次数。产品版本由 `required_tags` 里的 `v2` 指定，前后保持不变。

演示把问题拆成明确的查询条件。先按完整故障码和两个标签查找，再逐条核对选中片段里单独成行的 `处理办法: 值`。在自己的资料库里使用时，先确认适用的型号、版本和资料范围。`matched` 只代表所选片段的字段值都符合预期。

## English

Run `omnimind demo` after [installation](../README.md#try-it-locally). It creates a temporary library of five fictional Chinese records, runs on CPU offline and removes the library on exit. The evidence IDs are local to this run.

Should support staff open the help page for E17 on Model-X v2? Compare `before.citations` with `after.citations`. The quick reference initially says to open Settings, conflicting with the manual. After the reference is corrected, both say to open Help. The document revision changes while the product tag stays at `v2`.

`history` shows the retired passage. `controls` isolates E170 and v3. `access` compares the two documents available to staff with the three available to the editor. A `matched` result checks the exact action in the selected current passages. See the [support benchmark](support-benchmark.md) for more cases.
