import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { Pause, Play, RotateCcw, SkipBack, SkipForward } from "lucide-react";
import { api } from "./api";
import type { ReplayMarket, Result } from "./api";
import { Chart } from "./Charts";

const cash = new Intl.NumberFormat("zh-CN", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const integer = new Intl.NumberFormat("zh-CN");
const up = "#f09070";
const down = "#55c5b2";
const chartText = "#89949f";
const signed = (value: number) =>
  `${value > 0 ? "+" : value < 0 ? "−" : ""}${cash.format(Math.abs(value))}`;

function useAnimatedNumber(target: number) {
  const [value, setValue] = useState(target);
  const previous = useRef(target);
  useEffect(() => {
    const from = previous.current;
    let frame = 0;
    const start = performance.now();
    const reduced = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    function update(now: number) {
      const progress = reduced ? 1 : Math.min((now - start) / 220, 1);
      const next = from + (target - from) * (1 - (1 - progress) ** 3);
      previous.current = next;
      setValue(next);
      if (progress < 1) frame = requestAnimationFrame(update);
    }
    frame = requestAnimationFrame(update);
    return () => cancelAnimationFrame(frame);
  }, [target]);
  return value;
}

function AnimatedProfit({ value }: { value: number }) {
  const animated = useAnimatedNumber(value);
  return <>{signed(animated)}</>;
}

export function TradeReplay({
  runId,
  result: supplied,
  title,
  actions,
}: {
  runId: string;
  result?: Result;
  title?: string;
  actions?: ReactNode;
}) {
  const [loaded, setLoaded] = useState<{
    market: ReplayMarket;
    result: Result;
  }>();
  const [error, setError] = useState("");
  useEffect(() => {
    let cancelled = false;
    setLoaded(undefined);
    setError("");
    void Promise.all([
      api.replay(runId),
      supplied ? Promise.resolve(supplied) : api.result(runId),
    ])
      .then(([market, result]) => {
        if (!cancelled) setLoaded({ market, result });
      })
      .catch((reason: Error) => {
        if (!cancelled) setError(reason.message);
      });
    return () => {
      cancelled = true;
    };
  }, [runId, supplied]);
  return (
    <section className="replay" aria-label="交易回放">
      <header className="replay-heading">
        <div>
          <span className="replay-status" />
          <h2>交易回放</h2>
          {title && <span className="replay-strategy">{title}</span>}
        </div>
        {actions}
      </header>
      {error ? (
        <p className="replay-empty" role="alert">
          {error}
        </p>
      ) : loaded ? (
        <ReplayPlayer key={runId} {...loaded} />
      ) : (
        <div className="replay-empty">正在载入行情与成交记录…</div>
      )}
    </section>
  );
}

function ReplayPlayer({
  market,
  result,
}: {
  market: ReplayMarket;
  result: Result;
}) {
  const [cursor, setCursor] = useState(market.days.length - 1);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const assets = useMemo(
    () =>
      [
        ...new Set(
          market.days.flatMap((day) =>
            day.quotes.map((quote) => quote.asset_id),
          ),
        ),
      ].sort(),
    [market],
  );
  const [asset, setAsset] = useState(result.trades[0]?.asset_id ?? assets[0]);
  // Keep the replay scale fixed so advancing one day cannot resize old candles.
  const priceExtent = useMemo(() => {
    const prices = market.days.flatMap((day) =>
      day.quotes
        .filter((quote) => quote.asset_id === asset && !quote.suspended)
        .flatMap((quote) =>
          [quote.open, quote.close]
            .filter((value) => value != null)
            .map(Number),
        ),
    );
    prices.push(
      ...result.trades
        .filter((trade) => trade.asset_id === asset)
        .map((trade) => Number(trade.price)),
    );
    if (!prices.length) return { min: 0, max: 1 };
    const low = Math.min(...prices),
      high = Math.max(...prices);
    const padding = Math.max((high - low) * 0.12, high * 0.005);
    return { min: Math.max(0, low - padding), max: high + padding };
  }, [market, asset, result.trades]);
  const dates = market.days.map((day) => day.trading_date);
  const date = dates[cursor];
  const initial = Number(result.metrics.initial_cash);
  const equityPoint = result.equity.find(
    (point) => point.trading_date === date,
  );
  const account = result.accounts?.find((point) => point.trading_date === date);
  const equity = Number(equityPoint?.equity ?? initial);
  const profit = equity - initial;
  const dayIndex = result.equity.findIndex(
    (point) => point.trading_date === date,
  );
  const dayProfit =
    equity - Number(result.equity[dayIndex - 1]?.equity ?? initial);
  const historyTrades = result.trades.filter(
    (trade) => trade.trading_date <= date,
  );
  const dayTrades = historyTrades.filter(
    (trade) => trade.trading_date === date,
  );
  const selectedQuote = market.days[cursor].quotes.find(
    (quote) => quote.asset_id === asset,
  );
  const visibleEquity = result.equity.filter(
    (point) => point.trading_date <= date,
  );
  const cumulativeFees = historyTrades.reduce(
    (total, trade) => total + Number(trade.fee),
    0,
  );
  const position = account?.positions.find((item) => item.asset_id === asset);
  const contribution = (id: string) => {
    const marketValue = Number(
      account?.positions.find((item) => item.asset_id === id)?.market_value ??
        0,
    );
    return historyTrades
      .filter((trade) => trade.asset_id === id)
      .reduce(
        (value, trade) =>
          value +
          (trade.side === "SELL" ? 1 : -1) *
            Number(trade.price) *
            trade.shares -
          Number(trade.fee),
        marketValue,
      );
  };

  useEffect(() => {
    if (!playing) return;
    const timer = window.setInterval(() => {
      setCursor((current) => {
        if (current >= dates.length - 1) return current;
        return current + 1;
      });
    }, 1100 / speed);
    return () => clearInterval(timer);
  }, [playing, speed, dates.length]);
  useEffect(() => {
    if (cursor === dates.length - 1) setPlaying(false);
  }, [cursor, dates.length]);

  function togglePlayback() {
    if (!playing && cursor === dates.length - 1) setCursor(0);
    setPlaying(!playing);
  }
  function seek(next: number) {
    setPlaying(false);
    setCursor(Math.max(0, Math.min(dates.length - 1, next)));
  }

  const candleData = market.days.map((day, index) => {
    const quote = day.quotes.find((item) => item.asset_id === asset);
    if (
      index > cursor ||
      !quote ||
      quote.suspended ||
      quote.open == null ||
      quote.close == null
    )
      return ["-", "-", "-", "-"];
    const open = Number(quote.open),
      close = Number(quote.close);
    return [open, close, Math.min(open, close), Math.max(open, close)];
  });
  const markers = (side: "BUY" | "SELL") =>
    historyTrades
      .filter((trade) => trade.asset_id === asset && trade.side === side)
      .map((trade) => [trade.trading_date.slice(5), Number(trade.price)]);
  const axis = {
    axisLine: { lineStyle: { color: "#303942" } },
    axisTick: { show: false },
    axisLabel: { color: chartText, fontSize: 11, hideOverlap: true },
    splitLine: { show: false },
  };
  return (
    <>
      <div className="replay-layout">
        <div className="replay-market">
          <div className="replay-quote">
            <div>
              <strong>{asset}</strong>
              <span title="样例仅含开盘、收盘，不绘制日内最高价和最低价。">
                开收盘 K 线
              </span>
            </div>
            <div>
              <b>
                {selectedQuote?.close == null
                  ? "—"
                  : cash.format(Number(selectedQuote.close))}
              </b>
              <span>
                {selectedQuote?.suspended
                  ? "停牌"
                  : `开 ${selectedQuote?.open ?? "—"}`}
              </span>
            </div>
            <div className="trade-legend">
              <i className="buy-dot" />
              买入
              <i className="sell-dot" />
              卖出
            </div>
          </div>
          <Chart
            label={`${asset} 开收盘K线与策略买卖点`}
            height={285}
            option={{
              animation: false,
              grid: { left: 48, right: 24, top: 18, bottom: 28 },
              tooltip: {
                trigger: "axis",
                renderMode: "richText",
                backgroundColor: "#222a32",
                borderColor: "#39434c",
                textStyle: { color: "#e8edef", fontSize: 12 },
                formatter: (params: unknown) => {
                  const index = (params as { dataIndex: number }[])[0]
                    ?.dataIndex;
                  if (index == null || index > cursor) return "";
                  const quote = market.days[index].quotes.find(
                    (item) => item.asset_id === asset,
                  );
                  return `${dates[index]}  ${asset}\n开盘  ${quote?.open ?? "—"}    收盘  ${quote?.close ?? "—"}`;
                },
              },
              xAxis: {
                ...axis,
                type: "category",
                data: dates.map((day) => day.slice(5)),
                boundaryGap: true,
              },
              yAxis: {
                ...axis,
                ...priceExtent,
                axisLabel: {
                  ...axis.axisLabel,
                  formatter: (value: number) => value.toFixed(2),
                  showMinLabel: false,
                  showMaxLabel: false,
                },
                type: "value",
                scale: true,
                splitLine: { lineStyle: { color: "#26303a", type: "dashed" } },
              },
              series: [
                {
                  id: "replay-candles",
                  type: "candlestick",
                  name: asset,
                  data: candleData,
                  barMaxWidth: 18,
                  itemStyle: {
                    color: up,
                    color0: down,
                    borderColor: up,
                    borderColor0: down,
                  },
                  markLine: {
                    silent: true,
                    symbol: "none",
                    label: { show: false },
                    lineStyle: { color: "#65717a", type: "dashed", width: 1 },
                    data: [{ xAxis: date.slice(5) }],
                  },
                },
                {
                  id: "replay-buys",
                  type: "scatter",
                  name: "买入",
                  data: markers("BUY"),
                  symbol: "triangle",
                  symbolOffset: [0, 15],
                  symbolSize: 10,
                  itemStyle: { color: up },
                  label: {
                    show: true,
                    formatter: "买",
                    position: "bottom",
                    color: up,
                    fontSize: 10,
                  },
                  z: 10,
                },
                {
                  id: "replay-sells",
                  type: "scatter",
                  name: "卖出",
                  data: markers("SELL"),
                  symbol: "triangle",
                  symbolRotate: 180,
                  symbolOffset: [0, -15],
                  symbolSize: 10,
                  itemStyle: { color: down },
                  label: {
                    show: true,
                    formatter: "卖",
                    position: "top",
                    color: down,
                    fontSize: 10,
                  },
                  z: 10,
                },
              ],
            }}
          />
          <div className="equity-caption">
            <span>策略累计盈亏</span>
            <strong className={profit >= 0 ? "replay-up" : "replay-down"}>
              {signed(profit)} 元
            </strong>
            <span>
              持有 {position?.shares ?? 0} 股 {asset}
            </span>
          </div>
          <Chart
            label="策略累计盈亏回放"
            height={135}
            option={{
              animation: true,
              animationDuration: 0,
              animationDurationUpdate: 240,
              animationEasingUpdate: "linear",
              grid: { left: 48, right: 24, top: 12, bottom: 26 },
              tooltip: {
                trigger: "axis",
                renderMode: "richText",
                valueFormatter: (value: unknown) =>
                  `${signed(Number(value))} 元`,
              },
              xAxis: {
                ...axis,
                type: "category",
                boundaryGap: false,
                data: dates.map((day) => day.slice(5)),
              },
              yAxis: {
                ...axis,
                type: "value",
                scale: true,
                splitLine: { lineStyle: { color: "#26303a", type: "dashed" } },
              },
              series: [
                {
                  id: "replay-equity",
                  type: "line",
                  data: dates.map((day) => {
                    const point = visibleEquity.find(
                      (item) => item.trading_date === day,
                    );
                    return point ? Number(point.equity) - initial : null;
                  }),
                  symbol: "none",
                  lineStyle: { color: "#79bbdd", width: 2 },
                  areaStyle: { color: "rgba(90,157,194,0.1)" },
                  markPoint: {
                    symbol: "circle",
                    symbolSize: 7,
                    label: { show: false },
                    itemStyle: {
                      color: "#bce5ff",
                      borderWidth: 4,
                      borderColor: "rgba(121,187,221,0.18)",
                    },
                    data: [{ coord: [date.slice(5), profit] }],
                  },
                },
              ],
            }}
          />
        </div>
        <aside className="replay-account">
          <div className="account-profit">
            <span>账户累计盈亏</span>
            <strong
              className={profit >= 0 ? "replay-up" : "replay-down"}
              data-testid="replay-profit"
            >
              <AnimatedProfit value={profit} />
            </strong>
            <div>
              <b className={profit >= 0 ? "replay-up" : "replay-down"}>
                {signed((profit / initial) * 100)}%
              </b>
              <span>当日 {signed(dayProfit)}</span>
            </div>
          </div>
          <dl className="account-summary">
            <div>
              <dt>总资产</dt>
              <dd>{cash.format(equity)}</dd>
            </div>
            <div>
              <dt>可用现金</dt>
              <dd>{cash.format(Number(account?.cash ?? initial))}</dd>
            </div>
            <div>
              <dt>持仓市值</dt>
              <dd>{cash.format(Number(account?.market_value ?? 0))}</dd>
            </div>
            <div>
              <dt>累计费用</dt>
              <dd>{cash.format(cumulativeFees)}</dd>
            </div>
          </dl>
          <div className="replay-watch-heading">
            <span>标的 / 持仓</span>
            <span>累计盈亏</span>
          </div>
          <div className="replay-watchlist">
            {assets.map((id) => {
              const shares =
                account?.positions.find((item) => item.asset_id === id)
                  ?.shares ?? 0;
              const pnl = contribution(id);
              return (
                <button
                  key={id}
                  className={id === asset ? "active" : ""}
                  aria-pressed={id === asset}
                  onClick={() => setAsset(id)}
                >
                  <div>
                    <b>{id}</b>
                    <span>{shares ? `${integer.format(shares)} 股` : "—"}</span>
                  </div>
                  <span
                    data-testid="asset-profit"
                    data-value={pnl.toFixed(2)}
                    className={
                      pnl > 0 ? "replay-up" : pnl < 0 ? "replay-down" : ""
                    }
                  >
                    {signed(pnl)}
                  </span>
                </button>
              );
            })}
          </div>
        </aside>
      </div>
      <div className="replay-day-trades" key={date}>
        <span>当日成交</span>
        {dayTrades.length ? (
          dayTrades.map((trade, index) => (
            <button key={index} onClick={() => setAsset(trade.asset_id)}>
              <b className={trade.side === "BUY" ? "replay-up" : "replay-down"}>
                {trade.side === "BUY" ? "买入" : "卖出"}
              </b>
              {trade.asset_id}
              <span>
                {integer.format(trade.shares)} 股 ×{" "}
                {cash.format(Number(trade.price))}
              </span>
            </button>
          ))
        ) : (
          <span className="no-trades">无成交</span>
        )}
      </div>
      <footer className="replay-controls">
        <button
          className="replay-play"
          aria-label={playing ? "暂停回放" : "播放回放"}
          onClick={togglePlayback}
        >
          {playing ? (
            <Pause size={17} />
          ) : (
            <Play size={17} fill="currentColor" />
          )}
          <span>
            {playing
              ? "暂停"
              : cursor === dates.length - 1
                ? "播放回放"
                : "继续"}
          </span>
        </button>
        <button
          className="replay-icon"
          aria-label="重新开始"
          onClick={() => {
            setCursor(0);
            setPlaying(true);
          }}
        >
          <RotateCcw size={16} />
        </button>
        <button
          className="replay-icon"
          aria-label="上一交易日"
          disabled={cursor === 0}
          onClick={() => seek(cursor - 1)}
        >
          <SkipBack size={15} />
        </button>
        <div className="replay-scrubber">
          <div>
            <time data-testid="replay-date">{date}</time>
            <span>
              {cursor + 1} / {dates.length} 个交易日
            </span>
          </div>
          <input
            type="range"
            aria-label="回放进度"
            min={0}
            max={dates.length - 1}
            value={cursor}
            onChange={(event) => seek(Number(event.target.value))}
          />
        </div>
        <button
          className="replay-icon"
          aria-label="下一交易日"
          disabled={cursor === dates.length - 1}
          onClick={() => seek(cursor + 1)}
        >
          <SkipForward size={15} />
        </button>
        <select
          aria-label="播放速度"
          value={speed}
          onChange={(event) => setSpeed(Number(event.target.value))}
        >
          <option value={1}>1×</option>
          <option value={2}>2×</option>
          <option value={4}>4×</option>
        </select>
      </footer>
    </>
  );
}
