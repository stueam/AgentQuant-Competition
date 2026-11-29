# 首轮联调接口

## 多队比赛 Demo

| 操作 | 路径 | 行为 |
| --- | --- | --- |
| 赛事快照 | `GET /api/v1/competition` | 阶段、队伍、提交、验证任务、所有测试批次及排名曲线 |
| 赛方模式选择 | `PUT /api/v1/competition/mode` | `mode=debug|final`，立即切换并保存手动控制模式 |
| 生成选手入口 | `POST /api/v1/demo/player-access` | 赛方指定 `team_id`，获得绑定该队伍的访问凭证 |
| 统一评测入口 | `POST /api/v1/competition/evaluate` | 调试期指定 `submission_id`，使用训练数据；最终期由赛方以空对象发起封存批次，均带幂等键 |
| 时间段配置 | `PUT /api/v1/competition/schedule` | 赛方配置 `debug_start`、`debug_end`、`final_end`，带时区且依次递增 |
| 提前截止调试 | `POST /api/v1/competition/finalize` | 赛方将调试截止设置为服务器当前时间，原子封存策略 |
| 导出 trace | `GET /api/v1/runs/{id}/trace` | 完成或失败后下载 JSONL，校验队伍及最终成绩发布状态 |
| 交易回放行情 | `GET /api/v1/runs/{id}/replay` | 成功任务对应的逐日开盘、收盘与停牌状态，复用结果权限，校验数据快照哈希，不返回因子 |
| 载入演示 | `POST /api/v1/competition/demo` | 空赛事时创建五队及已选定策略，重复调用返回已有数据 |
| 建队 | `POST /api/v1/teams` | 赛事开放时创建名称唯一的队伍 |
| 提交版本 | `POST /api/v1/submissions` | 可带 `team_id`，保存模板和 `source.parameters` |
| 最终选择 | `PUT /api/v1/teams/{id}/final-selection` | 仅选择该队的提交，封存后拒绝变更 |
| 批次兼容接口 | `POST /api/v1/competition/batches` | 赛方仅能在最终评测期调用，使用已封存清单入队，同一轮只创建一个批次 |
| 发布榜单 | `POST /api/v1/competition/batches/{id}/publish` | 全部任务结束后发布，失败队伍保留状态 |
| 开启下一轮 | `POST /api/v1/competition/reopen` | 测试全部结束后恢复提交，旧批次和结果继续保留 |

`source.parameters` 支持 `factor`（f001/f002/f003）、`top_k`（1–8）、`exposure_bps`（100–10000）、`rebalance_days`（1–20）与 `ascending`。运行清单完整复制参数，每次实例化新的策略。示例与参数生成的 SDK 输出依然经过目标仓位校验和统一撮合。

调试使用训练样例 `competition-training-v1`，最终评测使用 `competition-test-v1`，均采用 `daily-demo-v1`。旧验证样例保留供历史任务与 CLI 读取。统一入口由服务端阶段选择数据；普通 `POST /runs` 同样检查调试期和队伍归属，队伍调试固定使用训练数据，直接请求测试集返回 `TEST_BATCH_REQUIRED`。`Run.kind=validation` 保留为调试任务的存储标记，最终任务为 `test`。批次只汇总正式任务，失败任务没有排名。

本地赛方控制台使用 `X-Demo-Role: organizer`，可通过 `X-Demo-Team` 选择查看队伍。选手使用赛方生成的 `X-Demo-Access` 凭证，服务器从凭证确定角色与队伍；携带凭证时伪造 `X-Demo-Role: organizer` 仍按选手处理，传入不同 `X-Demo-Team` 返回 `TEAM_LOCKED`。仅靠 `X-Demo-Team` 声明选手身份返回 `PLAYER_ACCESS_REQUIRED`。凭证哈希保存在 SQLite，重启后仍有效。正式认证接入后，赛方身份应由可信会话提供。

快照包含 `stage`、`mode_control`、`server_time`、`schedule`、`round_number`、`viewer`、`team_count` 与 `allowed_actions`。`mode_control=manual` 时使用赛方选择的 DEBUG 或 FINAL，时间段作为参考。赛方从最终切回调试时开启新一轮，已有批次继续保存，运行中的最终批次会阻止切回。保存新的赛程后恢复 `mode_control=schedule`。自动阶段为 `SCHEDULED → DEBUG → FINAL → CLOSED`，调试时间段是 `[debug_start, debug_end)`，最终评测时间段是 `[debug_end, final_end)`。提交、最终选择和调试入队在事务内检查当前模式与截止时间。

网页仅设“评测”和“排行榜”两个入口。`allowed_actions.leaderboard` 在 `FINAL` 和已结束的 `CLOSED` 阶段为 true，其余阶段为 false。排行榜关闭时，所有身份的批次 `entries` 均为空，历史结果保留在数据库，重入最终期后恢复可见。

选手快照仅包含绑定队伍的队伍信息、提交与调试记录，`team_count` 提供公开的参赛总队数。最终批次发布前对选手隐藏全部分数和曲线，赛方可预览。发布后显示公开指标，各队策略参数仅对所属队伍与赛方可见。其他队伍的 `submission` 返回 null，`strategy_name` 为“已封存策略”。本队最终结果和 trace 在发榜后开放。SQLite 表以增量迁移扩展。

## HTTP

[OpenAPI 快照](openapi.json)是当前实现的 HTTP 契约。开发时也可以打开 API 的 `/docs`。前端仅通过相对路径调用 API，Vite 将 `/api` 请求转发给后端。

| 操作 | 请求 | 成功响应 |
| --- | --- | --- |
| 查内置策略及数据 | `GET /api/v1/catalog` | `200` 目录 |
| 创建提交 | `POST /api/v1/submissions` | `201` 提交 |
| 查提交历史 | `GET /api/v1/submissions` | `200` 提交列表 |
| 发起验证 | `POST /api/v1/runs`，带 `Idempotency-Key` | `202` 任务 |
| 查任务状态 | `GET /api/v1/runs/{run_id}` | `200` 任务 |
| 查净值和成交 | `GET /api/v1/runs/{run_id}/result` | `200` 结果。结果未就绪返回 `409`。 |

业务错误返回 `code` 与 `message`。请求字段校验采用 OpenAPI 中定义的 FastAPI `422` 结构。验证的幂等键在本地数据库内唯一，同键同参数返回相同任务，同键异参返回冲突。接入认证后应把幂等键范围收敛到队伍。

内置策略提交请求示例。

```json
{"name":"因子排序基线","source":{"kind":"baseline","baseline_id":"factor-rank"}}
```

拿到提交 ID 后创建任务。状态为 `QUEUED`、`RUNNING`、`SUCCEEDED` 或 `FAILED`。成功后请求结果。

```json
{"submission_id":"2556983a-4687-41ef-be99-455e8f80a071","dataset_id":"synthetic-v1"}
```

调整路由和模型后，从仓库根目录更新契约，并在前端目录重新生成类型。

```powershell
uv run --locked python -m agentquant.api contracts/openapi.json
npm --prefix apps/web run generate:api
```

## 进程和 Python 交接

| 生产方 → 消费方 | 契约 |
| --- | --- |
| API → Worker | `RunSpec`，固定运行 ID、提交、数据、规则版本与种子。首轮策略引用是 `baseline_id`。 |
| Worker → API | `EvaluationResult`，含摘要、逐日净值、成交、未成交原因、账户、决策和运行元数据。货币和比率为十进制字符串。完成时校验任务租约。 |
| 数据 → 评测 | `Dataset`，使用 [四日样例](../src/agentquant/synthetic-v1.json)或[七日成交边界样例](../src/agentquant/synthetic-execution-v1.json)，含日期、决策时间、可见因子及成交参考数据。 |
| 评测 → 策略 | `Snapshot` 和 `StrategyContext`。快照含当时可见的匿名因子、可选标的、现金和持仓。 |
| 策略 → 评测 | `KEEP` 或 `TARGET`。目标权重用整数基点，每个标的只出现一次，合计最多 10,000。 |

```json
{"action":"TARGET","weights":[{"asset_id":"A001","weight_bps":5000}]}
```

类型定义见 [contracts.py](../src/agentquant/contracts.py)、[sdk.py](../src/agentquant/sdk.py) 和 [evaluator.py](../src/agentquant/evaluator.py)。接口有变化时，提交模型、OpenAPI 快照、生成类型和受影响的测试。

首轮演示只运行服务端内置策略，使用本地 SQLite 和人工数据。真实账号、策略 ZIP、沙箱、正式行情以及封榜评审排在后续迭代。

### 日频评测结果与版本

`GET /catalog` 返回三个基线 `cash`、`buy-hold`、`factor-rank`，两个数据集 `synthetic-v1` 和 `synthetic-execution-v1`。创建任务时由 API 将数据集映射到 `demo-v1` 或 `daily-demo-v1` 规则，选手只提交策略与数据集 ID。

结果新增字段均有默认值，已有 SQLite 结果仍可读取。`rejections` 包含交易日、标的、方向、请求股数、成交股数和 `reason`。请求股数减成交股数就是到期的剩余数量。一条订单遇到多个限制时，记录停止执行或最终缩量的原因。`accounts` 记录现金、持仓市值、净值和各标的总股数、可卖股数、标记价。`decisions` 记录当日 SDK 输出及生成的订单，末日直接结算。

`metadata` 保存引擎版本、数据 ID、数据与规则内容的规范化 JSON SHA-256、规则版本、种子、参数及假设。数值记账采用 Decimal，金额按分四舍五入。CLI 的 `--output` 和网页下载提供相同结果结构。

未成交原因包括 `SUSPENDED`、`LIMIT_UP`、`LIMIT_DOWN`、`BUY_BLOCKED`、`SELL_BLOCKED`、`OUTSIDE_UNIVERSE`、`INVALID_OPEN`、`VOLUME_LIMIT`、`LOT_SIZE`、`INSUFFICIENT_CASH`、`INSUFFICIENT_SELLABLE` 和 `SLIPPAGE_OUTSIDE_LIMIT`。任务失败区分 `DATA_INVALID`、`RULES_INVALID`、`INVALID_DECISION`、`STRATEGY_ERROR` 及兜底的 `EVALUATION_FAILED`。失败任务保留错误信息，通过新任务可重新验证。

新样例使用模式版本 `2`。行情支持 `suspended`、`in_universe`、`limit_up`、`limit_down` 和 `opening_volume`。开盘价缺失生成未成交记录。正常交易日缺少收盘价、持仓/订单标的整行缺失、启用容量上限却缺少对应成交量，均为数据故障。明确停牌时允许缺价并沿用最近有效标记价。股票池调出使用 `in_universe=false`，存量持仓继续保留行情供减仓和估值。

## 数据接入交接

数据工作包交付标准化数据包和版本清单。清单至少记录数据集 ID、模式版本、数据分区、覆盖交易日、可用时间口径、文件校验值和发布范围。训练和验证下载包与主办方评测快照按发布范围交付。供应方凭据保留在采集侧。

赛务后端按数据集 ID 登记版本及授权信息。评测 Worker 按运行清单固定的数据集 ID 读取快照，校验版本和模式后交给评测器。前端通过业务 API 展示已授权的目录和下载入口。当前 [synthetic-v1.json](../src/agentquant/synthetic-v1.json) 可用于提前联调，真实数据包以评测输入模式和赛前数据规则验收。
