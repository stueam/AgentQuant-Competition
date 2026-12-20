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

正式评测支持12个月输入、末月计分。策略通过同一个 `on_day` 逐日接收历史因子，保持计算指标、模型与其他内部状态。前11个月 `snapshot.phase == "warmup"`，此时账户从固定初始资金开始且保持空仓、零贷款。`snapshot.orders_enabled == False` 时，返回的股票及融资指令不执行。最后一个预热日允许生成下一交易日开盘订单，此后 `phase == "test"`，正式计分期只有最后一个月。旧验证任务的 `phase` 默认为 `test`，`orders_enabled` 默认为 `True`。

```python
def on_day(snapshot):
    update_history(snapshot.trading_date, snapshot.factors)
    if not snapshot.orders_enabled:
        return Keep()
    return make_decision(snapshot)
```

提前输入的历史数据与正式因子均遵循决策时点和因子白名单，策略只能看到当时已经可用的值。最终提交前，请让策略能够处理预热阶段并保存自身所需的历史状态。官方运行环境须使用包含 `phase` 和 `orders_enabled` 字段的 SDK 镜像。

| 对象或字段 | 含义 |
| --- | --- |
| `context.seed` | 平台提供的随机种子。为策略中使用的随机数库设置同一可复现种子。 |
| `snapshot.trading_date`、`decision_at` | 当前交易日和带时区的决策时间。 |
| `snapshot.factors` | 已到可用时点的因子行。每行含 `asset_id` 和 `values`，值为数字或 `None`。策略需要考虑缺列和缺标的。 |
| `snapshot.eligible_assets` | 决策时允许新增或增加仓位的标的。执行日仍按实际可交易状态判断。 |
| `snapshot.cash`、`positions` | 可用现金与当前持仓。持仓含总股数和可卖股数。 |
| `Keep()` | 本次不发出调仓指令。 |
| `Target(weights=...)` | 设置整个组合的目标仓位。现金模式合计最高10,000基点，融资模式最高15,000基点，并受赛方单股上限约束。未列出的持仓目标为零，空列表表示尝试清仓。 |

## 自主借款与还款

下载[可上传的自主融资策略 ZIP](agentquant-manual-financing-v1.zip)，修改其中的 `PLAN` 可指定第几次每日决策借款、还款及目标仓位。比赛由策略每日决策，不在回放界面修改已完成的交易。仅在赛方启用融资账户时有效。

```python
from agentquant.sdk import Borrow, Keep, Repay, RepayAll, Target, Weight

# 下一交易日开盘借入20,000元，并尝试买到净资产的120%。
return Target(weights=(Weight(asset_id="A001", weight_bps=12000),),
              financing_mode="manual", financing=Borrow(amount="20000.00"))

# 不调仓，下一交易日开盘仅还5,000元；先还利息，再还本金。
return Keep(financing=Repay(amount="5000.00"))

# 尝试用现有现金还清全部本金和利息。此指令本身不卖股票。
return Keep(financing=RepayAll())

# 如需先卖出股票筹款，可在同一决策清仓并申请全部还款。
return Target(weights=(), financing=RepayAll())

# 切回自动按需融资与现金自动还债。
return Keep(financing_mode="auto")
```

以上片段是互相独立的决策示例，应放入 `on_day` 对应条件分支。等价 JSON 为 `{"action":"KEEP","financing_mode":"manual","financing":{"action":"BORROW","amount":"20000.00"}}`。

- 默认 `auto` 兼容旧策略；指定融资指令且未指定模式时，切换到 `manual`。模式跨日保留，不必每天重发。指令只执行一次，未执行金额到期，不自动重试。
- 自主模式允许保留借款现金，买入只使用可用现金，不自动补借，也不自动扫走正常账户的剩余现金还债。卖款、分红可先保留，再由策略决定还多少。单利计息和系统风控始终生效。
- 可追加借款额度为 `max(0, (最高仓位倍数−1)×净资产−本金−应付利息)`，向下取到记账精度。借入现金不增加净资产，无法循环借款扩大额度；快照提供 `available_credit`，实际执行按次日账户重算。
- 开盘先检查风险、执行正常卖单，再执行融资指令，最后处理买单。金额不足时部分执行或拒绝，不制造负现金、不将未还利息资本化。
- 强平或破产优先：取消原股票调仓、禁止新借款、强制用现金还债，并按原成交限制清算；自主模式不能取消这些措施。
- 金额必须为有限正数，最多两位小数，且符合赛方记账精度。`RepayAll()` 无需金额。现金账户返回融资指令属于无效决策。

快照还提供 `financing_mode`、`loan_principal`、`interest_due`、`equity` 与 `risk_status`。Trace 记录主动/自动/风控来源、申请金额、实际金额、部分执行或拒绝及原因。

策略可以返回 SDK 对象或等价的字典。例如，`{"action":"TARGET","weights":[{"asset_id":"A001","weight_bps":5000}]}` 表示目标为 A001 占组合净值的 50%。成交股数和价格由评估器决定。

[SDK 类型定义](../src/agentquant/sdk.py) 对应当前沙箱接口。样例使用标准 Python 和沙箱预装的 SDK。平台验证在隔离沙箱中执行提交的 ZIP。人工样例试运行保留为可选诊断，其成功或失败均不影响授权验证和最终选择。每次试运行或验证成功入队占一个本队名额，共享每日额度，按北京时间每天 00:00 重置。
