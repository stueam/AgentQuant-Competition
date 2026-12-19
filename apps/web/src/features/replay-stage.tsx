import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { TrendingDown, TrendingUp } from 'lucide-react'
import type { ReplayMarket, Result } from '../api'
import { formatDecimal, formatInteger, signPrefix } from '../format'
import { useLanguage } from '../i18n'
import { useReplayPalette } from './replay-chart'
import { riskLabels } from './financing'

type Palette = NonNullable<ReturnType<typeof useReplayPalette>>
type Frame = ReturnType<typeof chartFrame>
type Quote = ReplayMarket['days'][number]['quotes'][number]

function chartFrame(width: number, height: number, playing: boolean, position: number, last: number,
  priceExtent: { min: number; max: number }) {
  const current = Math.floor(position)
  const padding = 16
  const plotWidth = width - 2 * padding
  const end = playing ? Math.min(last, Math.ceil(position)) : current
  const gap = plotWidth / (playing ? 42 : Math.max(end, 1))
  const left = playing ? position - (width / 2 - padding) / gap : 0
  const first = Math.max(0, Math.floor(left) - 1)
  const x = (index: number) => !playing && end === 0 ? width / 2 : padding + (index - left) * gap
  const y = (value: number) => 14 + (priceExtent.max - value) / (priceExtent.max - priceExtent.min) * (height - 44)
  return { width, height, playing, position, current, padding, plotWidth, first, end, gap, x, y }
}

function drawGrid(ctx: CanvasRenderingContext2D, palette: Palette, frame: Frame) {
  const { width, height, padding, plotWidth, playing, current, gap, x } = frame
  const guideX = x(current)

  ctx.strokeStyle = palette.grid
  ctx.lineWidth = 1
  for (let i = 1; i <= 3; i++) {
    const level = 14 + (height - 44) * i / 4
    ctx.beginPath()
    ctx.moveTo(padding, level)
    ctx.lineTo(width - padding, level)
    ctx.stroke()
  }

  ctx.save()
  ctx.beginPath()
  ctx.rect(playing ? padding : 0, 0, playing ? plotWidth : width, height - 22)
  ctx.clip()
  ctx.fillStyle = palette.cursor
  ctx.globalAlpha = .1
  ctx.beginPath()
  const highlightWidth = Math.min(22, gap)
  ctx.rect(guideX - highlightWidth / 2, 6, highlightWidth, height - 30)
  ctx.fill()
  ctx.globalAlpha = 1
  ctx.setLineDash([4, 5])
  ctx.strokeStyle = palette.cursor
  ctx.beginPath()
  ctx.moveTo(guideX, 6)
  ctx.lineTo(guideX, height - 24)
  ctx.stroke()
  ctx.setLineDash([])
}

function drawPriceLine(ctx: CanvasRenderingContext2D, color: string, previous: { x: number; y: number } | undefined,
  px: number, closeY: number, growth: number, pointRadius: number) {
  ctx.strokeStyle = color
  ctx.lineWidth = 1.5
  const tipX = previous ? previous.x + (px - previous.x) * growth : px
  const tipY = previous ? previous.y + (closeY - previous.y) * growth : closeY
  if (previous) {
    ctx.beginPath()
    ctx.moveTo(previous.x, previous.y)
    ctx.lineTo(tipX, tipY)
    ctx.stroke()
  }
  const radius = (pointRadius || (previous ? 0 : 1)) * growth
  if (radius > 0) {
    ctx.fillStyle = color
    ctx.beginPath()
    ctx.arc(tipX, tipY, radius, 0, Math.PI * 2)
    ctx.fill()
  }
}

function drawPrices(ctx: CanvasRenderingContext2D, palette: Palette, frame: Frame,
  fullQuotes: boolean, quotes: (Quote | undefined)[]) {
  const { playing, position, first, end, gap, x, y } = frame
  // On dense overviews the closing-price line is readable at widths
  // where individual candle bodies would overlap.
  const showCandles = fullQuotes && gap >= 3
  const pointRadius = gap >= 6 ? 2.5 : 0
  const candleWidth = Math.min(20, gap * .8)
  let previous: { x: number; y: number } | undefined
  for (let index = first; index <= end; index++) {
    const quote = quotes[index]
    if (!quote || quote.suspended || quote.close == null) {
      previous = undefined
      continue
    }
    const px = x(index)
    const closeY = y(Number(quote.close))
    const growth = playing ? Math.min(1, position - index + 1) : 1
    if (showCandles && quote.open != null) {
      const openY = y(Number(quote.open))
      const tipY = openY + (closeY - openY) * growth
      ctx.fillStyle = Number(quote.close) >= Number(quote.open) ? palette.buy : palette.sell
      ctx.fillRect(px - candleWidth / 2, Math.min(openY, tipY), candleWidth, Math.max(1, Math.abs(tipY - openY)))
    } else {
      drawPriceLine(ctx, palette.price, previous, px, closeY, growth, pointRadius)
    }
    previous = { x: px, y: closeY }
  }
}

function drawMarkers(ctx: CanvasRenderingContext2D, palette: Palette, frame: Frame,
  market: ReplayMarket, tradesByDay: Map<string, Result['trades']>) {
  const { gap, first, current, x, y } = frame
  const markerRadius = Math.max(1.5, Math.min(4, gap * .34))
  for (let index = first; index <= current; index++) {
    for (const trade of tradesByDay.get(market.days[index].trading_date) ?? []) {
      ctx.strokeStyle = trade.side === 'BUY' ? palette.buy : palette.sell
      ctx.lineWidth = 1.5
      ctx.beginPath()
      ctx.arc(x(index), y(Number(trade.price)), markerRadius, 0, Math.PI * 2)
      ctx.stroke()
    }
  }
}

export function ReplayStage({ market, result, asset, cursor, frameStart, equityByDate, priceExtent, positionAt, reducedMotion }: Readonly<{
  market: ReplayMarket
  result: Result
  asset?: string
  cursor: number
  frameStart: number
  equityByDate: ReadonlyMap<string, number>
  priceExtent: { min: number; max: number }
  positionAt?: (now: number) => number
  reducedMotion: boolean
}>) {
  const { t } = useLanguage()
  const overviewCanvas = useRef<HTMLCanvasElement>(null)
  const playbackCanvas = useRef<HTMLCanvasElement>(null)
  const surface = useRef<HTMLDivElement>(null)
  const palette = useReplayPalette(surface)
  const playing = positionAt !== undefined
  const selectedDay = playing && !reducedMotion ? undefined : cursor
  const [visibleDay, setVisibleDay] = useState(cursor)
  const date = market.days[cursor].trading_date
  const displayedDate = market.days[selectedDay ?? visibleDay].trading_date
  const account = result.accounts?.find(point => point.trading_date === displayedDate)
  const initial = Number(result.metrics.initial_cash)
  const profit = (equityByDate.get(displayedDate) ?? initial) - initial
  const startDate = market.days[frameStart].trading_date
  const quotes = useMemo(() => market.days.map(day => day.quotes.find(quote => quote.asset_id === asset)), [market, asset])
  const tradesByDay = useMemo(() => {
    const grouped = new Map<string, Result['trades']>()
    for (const trade of result.trades) {
      if (trade.asset_id !== asset) continue
      const group = grouped.get(trade.trading_date)
      if (group) group.push(trade)
      else grouped.set(trade.trading_date, [trade])
    }
    return grouped
  }, [result.trades, asset])
  const { buys, sells } = useMemo(() => {
    const intervalTrades = result.trades.filter(trade => trade.trading_date >= startDate && trade.trading_date <= date)
    return {
      buys: intervalTrades.filter(trade => trade.side === 'BUY'),
      sells: intervalTrades.filter(trade => trade.side === 'SELL'),
    }
  }, [result.trades, startDate, date])
  const selectedQuote = quotes[cursor]

  useLayoutEffect(() => {
    const element = playing ? playbackCanvas.current : overviewCanvas.current
    const ctx = element?.getContext('2d')
    if (!element || !ctx || !palette) return
    const last = market.days.length - 1
    let animation = 0
    let width = element.clientWidth
    let height = element.clientHeight
    let drawnDay = -1

    function draw(now: number) {
      if (!element || !ctx || !palette || !width || !height) return
      const ratio = window.devicePixelRatio || 1
      const pixelWidth = Math.round(width * ratio), pixelHeight = Math.round(height * ratio)
      if (element.width !== pixelWidth || element.height !== pixelHeight) {
        element.width = pixelWidth
        element.height = pixelHeight
      }
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
      ctx.clearRect(0, 0, width, height)

      // Each day crosses the center at a constant speed, including the days
      // between account updates in compressed playback.
      const position = selectedDay ?? positionAt!(now)
      const current = Math.floor(position)
      if (selectedDay === undefined && current !== drawnDay) {
        drawnDay = current
        setVisibleDay(current)
      }
      const frame = chartFrame(width, height, playing, position, last, priceExtent)
      drawGrid(ctx, palette, frame)
      drawPrices(ctx, palette, frame, market.full_quotes, quotes)
      drawMarkers(ctx, palette, frame, market, tradesByDay)
      const { padding, end } = frame
      ctx.restore()
      ctx.fillStyle = palette.axis
      ctx.font = '13px ui-monospace, monospace'
      if (!playing) {
        ctx.textAlign = 'left'
        ctx.fillText(market.days[0].trading_date, padding, height - 5)
        if (end > 0) {
          ctx.textAlign = 'right'
          ctx.fillText(market.days[end].trading_date, width - padding, height - 5)
        }
      }
    }

    const tick = (now: number) => {
      draw(now)
      animation = requestAnimationFrame(tick)
    }
    draw(performance.now())
    if (playing && !reducedMotion) animation = requestAnimationFrame(tick)
    const resize = new ResizeObserver(() => {
      width = element.clientWidth
      height = element.clientHeight
      draw(performance.now())
    })
    resize.observe(element)
    return () => { cancelAnimationFrame(animation); resize.disconnect() }
  }, [playing, positionAt, selectedDay, market, quotes, tradesByDay, priceExtent, palette, reducedMotion])

  const chartLabel = t('{0} 演示行情与成交点', asset ?? '')
  return <div className="replay-stage" ref={surface} data-testid="replay-stage">
    <header className="stage-heading"><span>AGENT<span className="stage-brand-accent">QUANT</span></span>
      <span className="stage-state"><i className={playing ? 'is-playing' : ''} />{t(playing ? '正在回放' : '行情概览')}</span>
    </header>
    <div className="stage-instrument">
      <div className="stage-asset">
        <strong>{asset ?? t('账户概览')}</strong>
        <span>{t(market.full_quotes ? '开收盘价' : '持仓估值与成交价')}</span>
      </div>
      <time className="stage-date" dateTime={displayedDate} data-testid="stage-date">{displayedDate}</time>
      {!playing && selectedQuote?.close != null && !selectedQuote.suspended && (
        <span className="stage-close">{t(market.full_quotes ? '收 {0}' : '估值 {0}', formatDecimal(selectedQuote.close))}</span>
      )}
    </div>
    <div className="stage-charts">
      <canvas ref={overviewCanvas} className={`stage-chart stage-chart-overview${playing ? '' : ' is-visible'}`} role="img" aria-label={chartLabel} aria-hidden={playing} />
      <canvas ref={playbackCanvas} className={`stage-chart stage-chart-playback${playing ? ' is-visible' : ''}`} role="img" aria-label={chartLabel} aria-hidden={!playing} />
    </div>
    <div className="stage-events" data-testid="stage-events" aria-label={t('账户成交')}>
      {buys.length > 0 && <div className="stage-fill stage-buy"><TrendingUp size={32} aria-hidden="true" /><strong>{t('买入')}</strong><span>{t('{0} 笔成交', formatInteger(buys.length))}</span></div>}
      {sells.length > 0 && <div className="stage-fill stage-sell"><TrendingDown size={32} aria-hidden="true" /><strong>{t('卖出')}</strong><span>{t('{0} 笔成交', formatInteger(sells.length))}</span></div>}
      {!buys.length && !sells.length && <span className="stage-hold">{t('无成交')}</span>}
    </div>
    <div className="stage-profit"><span>{t('账户累计盈亏（元）')}</span>
      <strong data-testid="stage-profit" data-value={profit.toFixed(2)}>{signPrefix(profit)}{formatDecimal(Math.abs(profit))}</strong>
      <span>{t('收益率 {0}%', formatDecimal(profit / initial * 100))}</span>
    </div>
    {account?.financing_enabled && <dl className="account-summary stage-financing" data-testid="stage-financing">
      <div><dt>{t('融资模式')}</dt><dd>{t(account.financing_mode === 'manual' ? '自主' : '自动')}</dd></div>
      <div><dt>{t('可借额度')}</dt><dd>{formatDecimal(account.available_credit ?? 0)}</dd></div>
      <div><dt>{t('贷款本金')}</dt><dd>{formatDecimal(account.loan_principal ?? 0)}</dd></div>
      <div><dt>{t('应付利息')}</dt><dd>{formatDecimal(account.interest_due ?? 0)}</dd></div>
      <div><dt>{t('累计融资利息')}</dt><dd>{formatDecimal(account.total_interest ?? 0)}</dd></div>
      <div><dt>{t('自有资金占比')}</dt><dd>{account.equity_ratio == null ? '—' : `${formatDecimal(Number(account.equity_ratio) * 100)}%`}</dd></div>
      <div><dt>{t('风控状态')}</dt><dd>{t(riskLabels[account.risk_status ?? 'NORMAL'])}</dd></div>
    </dl>}
    <footer><span>{t('日频记录 · 动画仅用于展示')}</span><span>{frameStart < cursor ? `${startDate} — ${date}` : t('第 {0} 个交易日', formatInteger(cursor + 1))}</span></footer>
  </div>
}
