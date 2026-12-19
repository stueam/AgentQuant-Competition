import { useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import { ChartCandlestick, Pause, Play, RotateCcw, SkipBack, SkipForward } from "lucide-react";
import type { ReplayMarket, Result } from "../api";
import { formatDecimal, formatInteger, profitTone, signPrefix } from "../format";
import { useLanguage } from "../i18n";
import { Chart, useReplayPalette } from "./replay-chart";
import "./trade-replay.css";
import { ReplayEvents } from "./replay-events";
import { ReplayStage } from "./replay-stage";
import { riskLabels, tradeLabel } from './financing';

// Asset IDs use the same code-unit order in every display language.
function compareAssetIds(left: string, right: string) {
  if (left === right) return 0;
  return left < right ? -1 : 1;
}

const signed = (value: number) =>
  `${signPrefix(value)}${formatDecimal(Math.abs(value))}`;
const quotePrice = (value: string | null | undefined) => value == null ? "—" : formatDecimal(value);


export default function TradeReplay({ market, result, actions, testWindow }: Readonly<{
  market: ReplayMarket;
  result: Result;
  actions?: ReactNode;
  testWindow?: 'quick' | 'full';
}>) {
  const { t } = useLanguage();
  return (
    <section className="replay" aria-label={t("交易回放")}>
      <header className="replay-heading">
        <div>
          <ChartCandlestick size={18} aria-hidden="true" />
          <h2>{t("交易回放")}</h2>
        </div>
        {actions}
      </header>
      {market.days.length ? <ReplayPlayer key={market.days[0].trading_date + market.days.length} market={market} result={result} testWindow={testWindow} />
        : <p className="replay-empty">{t("暂无回放记录。")}</p>}
    </section>
  );
}

function replayPriceRange(market: ReplayMarket, asset: string, trades: Result['trades'], priceEnd: number) {
  const endDate = market.days[priceEnd].trading_date;
  const prices = market.days.slice(0, priceEnd + 1).flatMap((day) =>
    day.quotes
      .filter((quote) => quote.asset_id === asset && !quote.suspended)
      .flatMap((quote) =>
        [quote.open, quote.close]
          .filter((value) => value != null)
          .map(Number),
      ),
  );
  prices.push(
    ...trades
      .filter((trade) => trade.asset_id === asset && trade.trading_date <= endDate)
      .map((trade) => Number(trade.price)),
  );
  if (!prices.length) return { min: 0, max: 1 };
  let low = Infinity, high = -Infinity;
  for (const price of prices) {
    low = Math.min(low, price);
    high = Math.max(high, price);
  }
  const padding = Math.max((high - low) * 0.12, high * 0.005, .001);
  return { min: Math.max(0, low - padding), max: high + padding };
}

function usePlayback(dayCount: number, testWindow?: 'quick' | 'full') {
  const [cursor, setCursor] = useState(dayCount - 1);
  const [playback, setPlayback] = useState<{ index: number; startedAt: number }>();
  const playing = playback !== undefined;
  const [speed, setSpeed] = useState(1);
  const [view, setView] = useState<'stage' | 'detail'>(testWindow === 'full' ? 'detail' : 'stage');
  const [playbackMode, setPlaybackMode] = useState<'overview' | 'daily'>('overview');
  const [frameStart, setFrameStart] = useState(cursor);
  const playbackCursor = useRef(cursor);
  const [reducedMotion, setReducedMotion] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  useEffect(() => {
    const media = window.matchMedia('(prefers-reduced-motion: reduce)');
    const update = () => setReducedMotion(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  const lastIndex = dayCount - 1;
  const totalSteps = Math.max(lastIndex, 1);
  // All days are evaluated. Overview limits display time and aggregates fills
  // across days skipped by a visual frame; daily mode still visits every day.
  const step = playbackMode === 'overview' ? Math.max(1, Math.ceil(totalSteps / 240)) : 1;
  const standardSpeed = testWindow ? { quick: 1.5, full: 0.5 }[testWindow] : 1;
  const overviewLimit = 120_000 / standardSpeed;
  const dailyDuration = totalSteps * (1600 / standardSpeed);
  const standardDuration = playbackMode === 'overview' ? Math.min(dailyDuration, overviewLimit) : dailyDuration;
  const dayDuration = standardDuration / totalSteps / speed;
  const positionAt = useMemo(() => playback && ((now: number) =>
    Math.min(lastIndex, playback.index + Math.max(0, now - playback.startedAt) / dayDuration)),
  [playback, lastIndex, dayDuration]);
  const durationSeconds = dayCount < 2 ? 0 : Math.ceil(standardDuration / 1000 / speed);
  useEffect(() => {
    if (!positionAt) return;
    const anchor = playbackCursor.current;
    let timer: number;
    // Share elapsed time with the canvas, but commit the account and Trace
    // only when a whole playback step has completed.
    function advance() {
      const position = positionAt!(performance.now());
      const finished = position >= lastIndex - 1e-6;
      const target = finished ? lastIndex : anchor + Math.floor((position - anchor) / step + 1e-6) * step;
      if (target > playbackCursor.current) {
        setFrameStart(playbackCursor.current + 1);
        playbackCursor.current = target;
        setCursor(target);
      }
      if (finished) {
        setPlayback(undefined);
        return;
      }
      const next = Math.min(lastIndex, target + step);
      timer = window.setTimeout(advance, Math.max(1, (next - position) * dayDuration));
    }
    advance();
    return () => clearTimeout(timer);
  }, [positionAt, lastIndex, step, dayDuration]);
  useEffect(() => {
    const pauseWhenHidden = () => { if (document.hidden) setPlayback(undefined); };
    document.addEventListener('visibilitychange', pauseWhenHidden);
    return () => document.removeEventListener('visibilitychange', pauseWhenHidden);
  }, []);

  function startPlayback(index: number) {
    if (index !== playbackCursor.current) {
      playbackCursor.current = index;
      setCursor(index);
      setFrameStart(index);
    }
    setPlayback({ index, startedAt: performance.now() });
  }

  function togglePlayback() {
    if (!positionAt) {
      startPlayback(cursor === lastIndex ? 0 : cursor);
    } else if (view === 'stage' && !reducedMotion) {
      const current = Math.floor(positionAt(performance.now()));
      if (current > cursor) seek(current);
      else setPlayback(undefined);
    } else {
      setPlayback(undefined);
    }
  }

  function seek(next: number) {
    setPlayback(undefined);
    const target = Math.max(0, Math.min(lastIndex, next));
    playbackCursor.current = target;
    setCursor(target);
    setFrameStart(target);
  }

  function changeSpeed(next: number) {
    const now = performance.now();
    if (positionAt) setPlayback({ index: positionAt(now), startedAt: now });
    setSpeed(next);
  }

  return {
    cursor, playing, speed, view, setView, playbackMode, setPlaybackMode, frameStart, reducedMotion,
    lastIndex, totalSteps, positionAt, durationSeconds, overviewLimit, startPlayback, togglePlayback, seek, changeSpeed,
  };
}

function accountSummary(historyTrades: Result['trades'], historyAdjustments: Result['adjustments'],
  account: Result['accounts'][number] | undefined) {
  const cumulativeFees = historyTrades.reduce(
    (total, trade) => total + Number(trade.fee),
    0,
  ) + historyAdjustments.reduce((total, item) => total + Number(item.tax), 0);
  const pnl = new Map<string, number>();
  function addPnl(id: string, change: number) {
    pnl.set(id, (pnl.get(id) ?? 0) + change);
  }
  for (const trade of historyTrades) {
    addPnl(trade.asset_id, (trade.side === "SELL" ? 1 : -1) * Number(trade.price) * trade.shares - Number(trade.fee));
  }
  for (const item of historyAdjustments) addPnl(item.asset_id, Number(item.cash_delta) + Number(item.receivable_delta));
  const positions = new Map(account?.positions.map(item => [item.asset_id, item]));
  for (const item of positions.values()) addPnl(item.asset_id, Number(item.market_value ?? 0));
  return { cumulativeFees, pnl, positions };
}

function ReplayControls({ playback, dates, tradeDays }: Readonly<{
  playback: ReturnType<typeof usePlayback>;
  dates: readonly string[];
  tradeDays: ReadonlySet<string>;
}>) {
  const { t } = useLanguage();
  const {
    cursor, playing, speed, playbackMode, setPlaybackMode, lastIndex, totalSteps,
    overviewLimit, startPlayback, togglePlayback, seek, changeSpeed,
  } = playback;
  const date = dates[cursor];
  const resumeLabel = cursor === lastIndex ? t("播放回放") : t("继续");
  return (
    <div className="replay-controls">
      <button
        className="button primary replay-play"
        aria-label={playing ? t("暂停回放") : t("播放回放")}
        disabled={dates.length < 2}
        onClick={togglePlayback}
      >
        {playing ? <Pause size={16} aria-hidden="true" /> : <Play size={16} fill="currentColor" aria-hidden="true" />}
        {playing ? t("暂停") : resumeLabel}
      </button>
      <button className="replay-icon" aria-label={t("重新开始")} disabled={dates.length < 2} onClick={() => startPlayback(0)}>
        <RotateCcw size={16} aria-hidden="true" />
      </button>
      <button className="replay-icon" aria-label={t("上一交易日")} disabled={cursor === 0} onClick={() => seek(cursor - 1)}>
        <SkipBack size={16} aria-hidden="true" />
      </button>
      <div className="replay-scrubber">
        <div className="replay-clock">
          <time dateTime={date} data-testid="replay-date">{date}</time>
          <span>{t("{0} / {1} 个交易日", formatInteger(cursor + 1), formatInteger(dates.length))}</span>
        </div>
        <input type="range" aria-label={t("回放进度")} aria-valuetext={date} min={0} max={dates.length - 1}
          value={cursor} onChange={(event) => seek(Number(event.target.value))}
          style={{ "--replay-progress": `${(cursor / totalSteps) * 100}%` } as CSSProperties}
        />
        <div className="replay-trade-days" aria-hidden="true">
          {dates.map((day, index) => tradeDays.has(day) && <i key={day} style={{ left: `${(index / totalSteps) * 100}%` }} />)}
        </div>
      </div>
      <button className="replay-icon" aria-label={t("下一交易日")} disabled={cursor === dates.length - 1} onClick={() => seek(cursor + 1)}>
        <SkipForward size={16} aria-hidden="true" />
      </button>
      <select aria-label={t("播放速度")} value={speed} onChange={(event) => changeSpeed(Number(event.target.value))}>
        <option value={0.25}>0.25×</option><option value={0.5}>0.5×</option><option value={1}>1×</option><option value={2}>2×</option><option value={4}>4×</option>
      </select>
      <select className="replay-timing" aria-label={t('播放方式')} value={playbackMode} onChange={event => { setPlaybackMode(event.target.value as 'overview' | 'daily'); seek(cursor); }}>
        <option value="overview">{t('概览 · 最长 {0} 秒', formatInteger(overviewLimit / 1000))}</option><option value="daily">{t('逐日播放')}</option>
      </select>
    </div>
  );
}

function ReplayQuote({ asset, fullQuotes, quote }: Readonly<{
  asset: string;
  fullQuotes: ReplayMarket['full_quotes'];
  quote?: ReplayMarket['days'][number]['quotes'][number];
}>) {
  const { t } = useLanguage();
  const openingLabel = fullQuotes ? t("开 {0}", quotePrice(quote?.open)) : undefined;
  return (
    <div className="replay-quote">
      <div>
        <strong>{asset}</strong>
        <span>
          {fullQuotes ? t("开收盘价") : t("持仓估值与成交价")}
        </span>
      </div>
      <div>
        <b>{quotePrice(quote?.close)}</b>
        <span>
          {quote?.suspended
            ? t("停牌")
            : openingLabel}
        </span>
      </div>
      <div className="trade-legend">
        <i className="buy-dot" />
        {t("买入")}
        <i className="sell-dot" />
        {t("卖出")}
      </div>
    </div>
  );
}

function chartStyle(palette: ReturnType<typeof useReplayPalette>, date: string) {
  const axis = palette && {
    axisLine: { lineStyle: { color: palette.grid } },
    axisTick: { show: false },
    axisLabel: { color: palette.axis, fontSize: 11, hideOverlap: true },
    splitLine: { show: false },
  };
  const tooltip = palette && {
    trigger: "axis",
    renderMode: "richText",
    confine: true,
    backgroundColor: palette.surface,
    borderColor: palette.grid,
    textStyle: { color: palette.text, fontSize: 12 },
  };
  const cursorLine = palette && {
    silent: true,
    symbol: "none",
    label: { show: false },
    lineStyle: { color: palette.cursor, type: "dashed", width: 1 },
    data: [{ xAxis: date }],
  };
  return { axis, tooltip, cursorLine };
}

function ReplayPlayer({
  market,
  result,
  testWindow,
}: Readonly<{
  market: ReplayMarket;
  result: Result;
  testWindow?: 'quick' | 'full';
}>) {
  const { t } = useLanguage();
  const dates = useMemo(() => market.days.map((day) => day.trading_date), [market]);
  const playback = usePlayback(dates.length, testWindow);
  const { cursor, playing, speed, view, setView, frameStart, reducedMotion, positionAt, durationSeconds, seek } = playback;
  const marketPanel = useRef<HTMLDivElement>(null);
  const palette = useReplayPalette(marketPanel);
  const assets = useMemo(
    () =>
      [
        ...new Set(
          market.days.flatMap((day) =>
            day.quotes.map((quote) => quote.asset_id),
          ).concat(
            result.trades.map(item => item.asset_id),
            (result.adjustments ?? []).map(item => item.asset_id),
            (result.order_shortfalls ?? []).map(item => item.asset_id),
            (result.decisions ?? []).flatMap(item => item.decision.action === 'TARGET' ? item.decision.weights.map(weight => weight.asset_id) : []),
          ),
        ),
      ].sort(compareAssetIds),
    [market, result],
  );
  const [asset, setAsset] = useState(result.trades[0]?.asset_id ?? assets[0]);
  // Use the recorded prefix for a paused overview, and a fixed scale for playback.
  const priceEnd = view === 'stage' && !playing ? cursor : market.days.length - 1;
  const priceExtent = useMemo(() => replayPriceRange(market, asset, result.trades, priceEnd),
    [market, asset, result.trades, priceEnd]);
  const tradeDays = useMemo(() => new Set(result.trades.map(trade => trade.trading_date)), [result.trades]);
  const eventDays = useMemo(() => new Set([
    ...result.trades, ...(result.order_shortfalls ?? []), ...(result.adjustments ?? []), ...(result.financing ?? []),
    ...(result.decisions ?? []).filter(item => item.decision.action === 'TARGET' || item.decision.financing || item.decision.financing_mode),
  ].map(item => item.trading_date)), [result]);
  const previousEvent = dates.reduce((found, day, index) => index < cursor && eventDays.has(day) ? index : found, -1);
  const nextEvent = dates.findIndex((day, index) => index > cursor && eventDays.has(day));
  const date = dates[cursor];
  const initial = Number(result.metrics.initial_cash);
  const equityByDate = useMemo(
    () => new Map(result.equity.map(point => [point.trading_date, Number(point.equity)])),
    [result.equity],
  );
  const profitExtent = useMemo(() => {
    let low = 0;
    let high = 0;
    for (const equity of equityByDate.values()) {
      low = Math.min(low, equity - initial);
      high = Math.max(high, equity - initial);
    }
    const padding = Math.max((high - low) * 0.12, 1);
    return { min: low - padding, max: high + padding };
  }, [equityByDate, initial]);
  const account = result.accounts?.find((point) => point.trading_date === date);
  const equity = equityByDate.get(date) ?? initial;
  const profit = equity - initial;
  const dayProfit = equity - (equityByDate.get(dates[cursor - 1]) ?? initial);
  const historyTrades = result.trades.filter(
    (trade) => trade.trading_date <= date,
  );
  const historyAdjustments = (result.adjustments ?? []).filter(
    (item) => item.trading_date <= date,
  );
  const dayTrades = historyTrades.filter(
    (trade) => trade.trading_date === date,
  );
  const selectedQuote = market.days[cursor].quotes.find(
    (quote) => quote.asset_id === asset,
  );
  const position = account?.positions.find((item) => item.asset_id === asset);
  const { cumulativeFees, pnl, positions } = accountSummary(historyTrades, historyAdjustments, account);

  const candleData = view === 'detail' ? market.days.map((day, index) => {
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
  }) : [];
  const markers = (side: "BUY" | "SELL") =>
    historyTrades
      .filter((trade) => trade.asset_id === asset && trade.side === side)
      .map((trade) => [trade.trading_date, Number(trade.price)]);
  const { axis, tooltip, cursorLine } = chartStyle(palette, date);
  return (
    <>
      <div className="replay-viewbar" ref={marketPanel}>
        <fieldset className="replay-view-switch" aria-label={t('回放视图')}>
          <button aria-pressed={view === 'stage'} onClick={() => setView('stage')}>{t('演示回放')}</button>
          <button aria-pressed={view === 'detail'} onClick={() => setView('detail')}>{t('详细回放')}</button>
        </fieldset>
        {!!assets.length && <label>{t('回放标的')}<select value={asset} onChange={event => setAsset(event.target.value)}>{assets.map(id => <option key={id} value={id}>{id}</option>)}</select></label>}
        <span>{t('整段约 {0} 秒', formatInteger(durationSeconds))}</span>
      </div>
      <ReplayControls playback={playback} dates={dates} tradeDays={tradeDays} />
      {view === 'stage' && <ReplayStage market={market} result={result} asset={asset} cursor={cursor} frameStart={frameStart} equityByDate={equityByDate} priceExtent={priceExtent} positionAt={positionAt} reducedMotion={reducedMotion} />}
      {view === 'detail' && <div>
      <div className="replay-layout">
        <div className="replay-market">
          {asset && <><ReplayQuote asset={asset} fullQuotes={market.full_quotes} quote={selectedQuote} />
          {palette && axis && <Chart
            label={market.full_quotes ? t("{0} 开收盘价与策略买卖点", asset) : t("{0} 持仓估值与策略买卖点", asset)}
            height={285}
            option={{
              animation: false,
              grid: { left: 48, right: 24, top: 18, bottom: 28 },
              tooltip: {
                ...tooltip,
                formatter: (params: unknown) => {
                  const index = (params as { dataIndex: number }[])[0]
                    ?.dataIndex;
                  if (index == null || index > cursor) return "";
                  const quote = market.days[index].quotes.find(
                    (item) => item.asset_id === asset,
                  );
                  const prices = market.full_quotes
                    ? t("开盘 {0} · 收盘 {1}", quotePrice(quote?.open), quotePrice(quote?.close))
                    : t("持仓估值 {0} · 订单参考价 {1}", quotePrice(quote?.close), quotePrice(quote?.open));
                  return `${dates[index]}  ${asset}\n${prices}`;
                },
              },
              xAxis: {
                ...axis,
                type: "category",
                data: dates,
                axisLabel: { ...axis.axisLabel, formatter: (day: string) => day.slice(5) },
                boundaryGap: true,
              },
              yAxis: {
                ...axis,
                ...priceExtent,
                axisLabel: {
                  ...axis.axisLabel,
                  formatter: formatDecimal,
                  showMinLabel: false,
                  showMaxLabel: false,
                },
                type: "value",
                scale: true,
                splitLine: { lineStyle: { color: palette.grid, type: "dashed" } },
              },
              series: [
                market.full_quotes ? {
                  id: "replay-candles",
                  type: "candlestick",
                  name: asset,
                  data: candleData,
                  barMaxWidth: 18,
                  itemStyle: {
                    color: palette.buy,
                    color0: palette.sell,
                    borderColor: palette.buy,
                    borderColor0: palette.sell,
                  },
                  markLine: cursorLine,
                } : {
                  id: "replay-mark",
                  type: "line",
                  name: t("持仓估值"),
                  data: market.days.map((day, index) => {
                    const quote = day.quotes.find(item => item.asset_id === asset);
                    return index <= cursor && quote?.close != null ? Number(quote.close) : null;
                  }),
                  symbol: "circle",
                  symbolSize: 5,
                  itemStyle: { color: palette.price },
                  lineStyle: { color: palette.price, width: 2 },
                  markLine: cursorLine,
                },
                {
                  id: "replay-buys",
                  type: "scatter",
                  name: t("买入"),
                  data: markers("BUY"),
                  symbol: "triangle",
                  symbolOffset: [0, 15],
                  symbolSize: 10,
                  itemStyle: { color: palette.buy },
                  label: {
                    show: true,
                    formatter: t("买"),
                    position: "bottom",
                    color: palette.buy,
                    fontSize: 10,
                  },
                  z: 10,
                },
                {
                  id: "replay-sells",
                  type: "scatter",
                  name: t("卖出"),
                  data: markers("SELL"),
                  symbol: "triangle",
                  symbolRotate: 180,
                  symbolOffset: [0, -15],
                  symbolSize: 10,
                  itemStyle: { color: palette.sell },
                  label: {
                    show: true,
                    formatter: t("卖"),
                    position: "top",
                    color: palette.sell,
                    fontSize: 10,
                  },
                  z: 10,
                },
              ],
            }}
          />}</>}
          {!asset && <p className="replay-no-market">{t("本次评测没有持仓估值或成交记录。")}</p>}
          <div className="equity-caption">
            <span>{t("策略累计盈亏")}</span>
            <strong className={profitTone(profit)}>
              {t("{0} 元", signed(profit))}
            </strong>
            {asset && <span>{t("持有 {0} 股 {1}", formatInteger(position?.shares ?? 0), asset)}</span>}
          </div>
          {palette && axis && <Chart
            label={t("策略累计盈亏回放")}
            height={135}
            option={{
              animation: playing && !reducedMotion,
              animationDuration: 0,
              animationDurationUpdate: Math.min(220, 550 / speed),
              animationEasingUpdate: 'linear',
              grid: { left: 48, right: 24, top: 12, bottom: 26 },
              tooltip: {
                ...tooltip,
                valueFormatter: (value: unknown) =>
                  t("{0} 元", signed(Number(value))),
              },
              xAxis: {
                ...axis,
                type: "category",
                boundaryGap: true,
                data: dates,
                axisLabel: { ...axis.axisLabel, formatter: (day: string) => day.slice(5) },
              },
              yAxis: {
                ...axis,
                ...profitExtent,
                type: "value",
                axisLabel: { ...axis.axisLabel, showMinLabel: false, showMaxLabel: false },
                splitLine: { lineStyle: { color: palette.grid, type: "dashed" } },
              },
              series: [
                {
                  id: "replay-equity",
                  type: "line",
                  name: t("策略累计盈亏"),
                  data: dates.map((day, index) => {
                    const value = equityByDate.get(day);
                    return index <= cursor && value !== undefined ? value - initial : null;
                  }),
                  symbol: "none",
                  lineStyle: { color: palette.profit, width: 2 },
                  areaStyle: {
                    opacity: 0.23,
                    color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1,
                      colorStops: [{ offset: 0, color: palette.profit }, { offset: 1, color: "transparent" }] },
                  },
                  markLine: cursorLine,
                  markPoint: {
                    symbol: "circle",
                    symbolSize: 7,
                    label: { show: false },
                    itemStyle: {
                      color: palette.profit,
                      borderWidth: 2,
                      borderColor: palette.surface,
                    },
                    data: [{ coord: [date, profit] }],
                  },
                },
              ],
            }}
          />}
        </div>
        <aside className="replay-account">
          <div className="account-profit">
            <span>{t("账户累计盈亏（元）")}</span>
            <strong
              className={profitTone(profit)}
              data-testid="replay-profit"
            >
              {signed(profit)}
            </strong>
            <div>
              <b className={profitTone(profit)}>
                {signed((profit / initial) * 100)}%
              </b>
              <span>{t("当日")} <b className={profitTone(dayProfit)}>{signed(dayProfit)}</b></span>
            </div>
          </div>
          <dl className="account-summary">
            <div>
              <dt>{t("净资产")}</dt>
              <dd>{formatDecimal(equity)}</dd>
            </div>
            <div>
              <dt>{t("可用现金")}</dt>
              <dd>{formatDecimal(account?.cash ?? initial)}</dd>
            </div>
            <div>
              <dt>{t("持仓市值")}</dt>
              <dd>{account ? formatDecimal(account.market_value ?? 0) : "—"}</dd>
            </div>
            <div>
              <dt>{t("累计费用")}</dt>
              <dd>{formatDecimal(cumulativeFees)}</dd>
            </div>
            {Number(account?.receivables ?? 0) !== 0 && (
              <div>
                <dt>{t("应收权益")}</dt>
                <dd>{formatDecimal(account?.receivables ?? 0)}</dd>
              </div>
            )}
            {account?.financing_enabled && <>
              <div><dt>{t('融资模式')}</dt><dd>{t(account.financing_mode === 'manual' ? '自主' : '自动')}</dd></div>
              <div><dt>{t('可借额度')}</dt><dd>{formatDecimal(account.available_credit ?? 0)}</dd></div>
              <div><dt>{t('贷款本金')}</dt><dd>{formatDecimal(account.loan_principal ?? 0)}</dd></div>
              <div><dt>{t('应付利息')}</dt><dd>{formatDecimal(account.interest_due ?? 0)}</dd></div>
              <div><dt>{t('累计融资利息')}</dt><dd>{formatDecimal(account.total_interest ?? 0)}</dd></div>
              <div><dt>{t('自有资金占比')}</dt><dd>{account.equity_ratio == null ? '—' : `${formatDecimal(Number(account.equity_ratio) * 100)}%`}</dd></div>
              <div><dt>{t('风控状态')}</dt><dd>{t(riskLabels[account.risk_status ?? 'NORMAL'])}</dd></div>
            </>}
          </dl>
          <div className="replay-watch-heading">
            <span>{t("标的 / 持仓")}</span>
            <span>{t("累计盈亏")}</span>
          </div>
          <div className="replay-watchlist">
            {assets.map((id) => {
              const held = positions.get(id);
              const shares = held?.shares ?? 0;
              const value = pnl.get(id) ?? 0;
              return (
                <button
                  key={id}
                  className={id === asset ? "active" : ""}
                  aria-pressed={id === asset}
                  onClick={() => setAsset(id)}
                >
                  <div>
                    <b>{id}</b>
                    <span>{shares ? t("{0} 股", formatInteger(shares)) : "—"}</span>
                  </div>
                  <span
                    data-testid="asset-profit"
                    data-value={value.toFixed(2)}
                    className={profitTone(value)}
                  >
                    {held && held.market_value == null ? "—" : signed(value)}
                  </span>
                </button>
              );
            })}
          </div>
        </aside>
      </div>
      </div>}
      <div className="replay-day-trades" key={date}>
        <span>{t("当日成交")}</span>
        {dayTrades.length ? (
          dayTrades.map(trade => (
            <button key={`${trade.trading_date}:${trade.asset_id}:${trade.side}`} onClick={() => setAsset(trade.asset_id)}>
              <b className={trade.side === "BUY" ? "replay-buy" : "replay-sell"}>
                {t(tradeLabel(trade))}
              </b>
              {trade.asset_id}
              <span>
                {t("{0} 股 × {1}", formatInteger(trade.shares), formatDecimal(trade.price))}
              </span>
            </button>
          ))
        ) : (
          <span className="no-trades">{t("无成交")}</span>
        )}
      </div>
      <ReplayEvents date={date} result={result} onAsset={setAsset}
        previous={previousEvent >= 0 ? () => seek(previousEvent) : undefined}
        next={nextEvent >= 0 ? () => seek(nextEvent) : undefined} />
    </>
  );
}
