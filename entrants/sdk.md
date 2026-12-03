# Python SDK v1 快速开始

## 运行第一个策略

可以先下载 [可直接上传的样例策略 ZIP](agentquant-strategy-v1.zip)。要修改样例，可下载 [manifest.json](starter/manifest.json) 和 [strategy.py](starter/strategy.py)，在两个文件所在目录执行以下命令，把它们放在 ZIP 根目录。

```sh
python -m zipfile -c strategy.zip manifest.json strategy.py
```

登录并加入队伍后，打开「上传策略 ZIP」，上传、校验并保存版本。在「策略验证」选中版本和本队获准的验证集，直接发起验证。练习样例可选择「人工样例 · 4 个交易日」。结果页可播放回放和导出 Trace。正式提交前，队长还需在「最终提交」确认版本。

如果携带离线模型，将模型文件一同打包，在 `manifest.json` 的 `model_files` 中列出 ZIP 内的相对路径。入口脚本放在根目录，并在 `entrypoint` 中填写文件名。当前演示限制为 ZIP 最大 2 MiB、展开后最大 16 MiB、最多 128 个条目。正式镜像的依赖、资源和包体限制随赛务公告发布。

## 策略接口

平台先调用一次 `initialize(context)`，再按交易日调用 `on_day(snapshot)`。每次任务启动新策略进程，任务内可保留模型和历史状态。最后一个交易日只完成执行和估值。

| 对象或字段 | 含义 |
| --- | --- |
| `context.seed` | 平台提供的随机种子。为策略中使用的随机数库设置同一可复现种子。 |
| `snapshot.trading_date`、`decision_at` | 当前交易日和带时区的决策时间。 |
| `snapshot.factors` | 已到可用时点的因子行。每行含 `asset_id` 和 `values`，值为数字或 `None`。策略需要考虑缺列和缺标的。 |
| `snapshot.eligible_assets` | 决策时允许新增或增加仓位的标的。执行日仍按实际可交易状态判断。 |
| `snapshot.cash`、`positions` | 可用现金与当前持仓。持仓含总股数和可卖股数。 |
| `Keep()` | 本次不发出调仓指令。 |
| `Target(weights=...)` | 设置整个组合的目标仓位。每个标的只出现一次，权重用整数基点，合计最多 10,000 基点，并受单标的限制。未列出的持仓目标为零，空列表表示尝试清仓。 |

策略可以返回 SDK 对象或等价的字典。例如，`{"action":"TARGET","weights":[{"asset_id":"A001","weight_bps":5000}]}` 表示目标为 A001 占组合净值的 50%。成交股数和价格由评估器决定。

[SDK 类型定义](../src/agentquant/sdk.py) 对应当前沙箱接口。样例使用标准 Python 和沙箱预装的 SDK。平台验证在隔离沙箱中执行提交的 ZIP。人工样例试运行保留为可选诊断，其成功或失败均不影响授权验证和最终选择。每次试运行或验证成功入队占一个本队名额，共享每日额度，按北京时间每天 00:00 重置。
