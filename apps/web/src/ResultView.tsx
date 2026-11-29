import type { Result } from "./api";

const money = new Intl.NumberFormat("zh-CN", {
  style: "currency",
  currency: "CNY",
});
const percent = new Intl.NumberFormat("zh-CN", {
  style: "percent",
  maximumFractionDigits: 2,
});
const rejectionReasons: Record<string, string> = {
  SUSPENDED: "停牌",
  INVALID_OPEN: "开盘参考价不可用",
  OUTSIDE_UNIVERSE: "已调出股票池",
  LIMIT_UP: "涨停限制买入",
  LIMIT_DOWN: "跌停限制卖出",
  BUY_BLOCKED: "禁止买入",
  SELL_BLOCKED: "禁止卖出",
  SLIPPAGE_OUTSIDE_LIMIT: "滑点后价格越界",
  VOLUME_LIMIT: "开盘成交量上限",
  LOT_SIZE: "交易单位限制",
  INSUFFICIENT_CASH: "开盘前现金不足",
  INSUFFICIENT_SELLABLE: "可卖持仓不足",
};

export function ResultView({ result }: { result: Result }) {
  const metrics = result.metrics;
  const accounts = result.accounts ?? [];
  const rejections = result.rejections ?? [];

  function downloadResult() {
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = `evaluation-${result.metadata?.dataset_id ?? "result"}.json`;
    link.click();
    URL.revokeObjectURL(url);
  }

  return (
    <>
      <button className="download-result" onClick={downloadResult}>
        下载结果 JSON
      </button>
      <dl className="metrics">
        <div>
          <dt>期末净值</dt>
          <dd>{money.format(Number(metrics.final_equity))}</dd>
        </div>
        <div>
          <dt>净收益率</dt>
          <dd>{percent.format(Number(metrics.net_return))}</dd>
        </div>
        <div>
          <dt>最大回撤</dt>
          <dd>{percent.format(Number(metrics.max_drawdown))}</dd>
        </div>
        <div>
          <dt>交易费用</dt>
          <dd>{money.format(Number(metrics.total_fees))}</dd>
        </div>
      </dl>
      <div className="tables">
        <div className="table-scroll">
          <table>
            <caption>逐日净值</caption>
            <thead>
              <tr>
                <th>交易日</th>
                <th>净值</th>
              </tr>
            </thead>
            <tbody>
              {result.equity.map((point) => (
                <tr key={point.trading_date}>
                  <td>{point.trading_date}</td>
                  <td>{money.format(Number(point.equity))}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="table-scroll">
          <table>
            <caption>成交明细</caption>
            <thead>
              <tr>
                <th>交易日</th>
                <th>标的</th>
                <th>方向</th>
                <th>数量</th>
                <th>价格</th>
                <th>费用</th>
              </tr>
            </thead>
            <tbody>
              {result.trades.length === 0 && (
                <tr>
                  <td colSpan={6}>本次验证无成交</td>
                </tr>
              )}
              {result.trades.map((trade) => (
                <tr
                  key={`${trade.trading_date}-${trade.asset_id}-${trade.side}`}
                >
                  <td>{trade.trading_date}</td>
                  <td>{trade.asset_id}</td>
                  <td>{trade.side === "BUY" ? "买入" : "卖出"}</td>
                  <td>{trade.shares.toLocaleString("zh-CN")}</td>
                  <td>{money.format(Number(trade.price))}</td>
                  <td>{money.format(Number(trade.fee))}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <div className="table-scroll result-detail">
        <table>
          <caption>未成交明细</caption>
          <thead>
            <tr>
              <th>交易日</th>
              <th>标的</th>
              <th>方向</th>
              <th>请求数量</th>
              <th>成交数量</th>
              <th>原因</th>
            </tr>
          </thead>
          <tbody>
            {rejections.length === 0 && (
              <tr>
                <td colSpan={6}>本次验证无未成交记录</td>
              </tr>
            )}
            {rejections.map((item) => (
              <tr key={`${item.trading_date}-${item.asset_id}-${item.side}`}>
                <td>{item.trading_date}</td>
                <td>{item.asset_id}</td>
                <td>{item.side === "BUY" ? "买入" : "卖出"}</td>
                <td>{item.requested_shares.toLocaleString("zh-CN")}</td>
                <td>{item.filled_shares.toLocaleString("zh-CN")}</td>
                <td>{rejectionReasons[item.reason] ?? item.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {accounts.length > 0 && (
        <div className="table-scroll result-detail">
          <table>
            <caption>逐日账户</caption>
            <thead>
              <tr>
                <th>交易日</th>
                <th>现金</th>
                <th>持仓市值</th>
                <th>持仓股数 / 可卖股数</th>
              </tr>
            </thead>
            <tbody>
              {accounts.map((point) => (
                <tr key={point.trading_date}>
                  <td>{point.trading_date}</td>
                  <td>{money.format(Number(point.cash))}</td>
                  <td>{money.format(Number(point.market_value))}</td>
                  <td>
                    {point.positions
                      .map(
                        (position) =>
                          `${position.asset_id} ${position.shares} / ${position.sellable_shares}`,
                      )
                      .join("，") || "空仓"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {result.metadata && (
        <details className="result-detail">
          <summary>数据与仿真规则</summary>
          <ul>
            {result.metadata.assumptions.map((assumption) => (
              <li key={assumption}>{assumption}</li>
            ))}
          </ul>
          <p className="muted">
            数据 {result.metadata.dataset_id} · 规则{" "}
            {result.metadata.rules_version} · 引擎{" "}
            {result.metadata.engine_version}
          </p>
        </details>
      )}
    </>
  );
}
