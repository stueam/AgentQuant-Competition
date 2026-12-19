import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

async function mockReplay(page: Page, count = 4, testWindow?: 'quick' | 'full', financed = false) {
  const days = Array.from({ length: count }, (_, index) => ({
    trading_date: new Date(Date.UTC(2026, 9, 9 + index)).toISOString().slice(0, 10),
    quotes: [{ asset_id: 'A001', open: String(10 + Math.sin((index - 1) * .4) * .6), close: String(10 + Math.sin(index * .4) * .6) }],
  }))
  const metrics = { initial_cash: '100000', final_equity: '103000', net_return: '0.03', max_drawdown: '0', total_fees: '10' }
  const result = {
    metrics, equity: days.map((day, index) => ({ trading_date: day.trading_date, equity: String(100000 + index * 1000) })),
    accounts: days.map((day, index) => ({ trading_date: day.trading_date, cash: '90000', market_value: String(10000 + index * 1000), positions: [{ asset_id: 'A001', shares: 1000, market_value: String(10000 + index * 1000) }],
      financing_enabled: financed, financing_mode: 'manual', available_credit: '10000', loan_principal: index < 2 ? '50000' : '30000', interest_due: String(index * 10), total_interest: String(index * 10),
      risk_status: index < 2 ? 'NORMAL' : 'FORCED_LIQUIDATION', equity_ratio: index < 2 ? '.66' : '.54',
    })),
    trades: [{ trading_date: '2026-10-10', asset_id: 'A001', side: 'BUY', shares: 1000, price: '10', fee: '10' },
      ...(count > 240 ? [{ trading_date: '2026-10-11', asset_id: 'A001', side: 'SELL', shares: 100, price: '11', fee: '1' }] : [])],
    decisions: [{ trading_date: '2026-10-09', decision: { action: 'TARGET', weights: [{ asset_id: 'A001', weight_bps: 5000 }],
      ...(financed ? { financing_mode: 'manual', financing: { action: 'BORROW', amount: '20000' } } : {}),
    } }],
    order_shortfalls: [{ trading_date: '2026-10-10', asset_id: 'A001', side: 'BUY', shares: 100, reason: 'VOLUME_LIMIT' }],
    adjustments: [{ trading_date: '2026-10-11', asset_id: 'A001', kind: 'DIVIDEND', cash_delta: '0', receivable_delta: '100', shares_delta: 0, tax: '0' }],
    financing: financed ? [
      ...Array.from({ length: 2 }, () => ({ trading_date: '2026-10-11', phase: 'OPEN', kind: 'REPAY', source: 'RISK_CONTROL',
        risk_status: 'FORCED_LIQUIDATION', principal_delta: '-1000', interest_delta: '0', cash_delta: '-1000' })),
      { trading_date: '2026-10-11', phase: 'CLOSE', kind: 'RISK_STATUS', risk_status: 'FORCED_LIQUIDATION', principal_delta: '0', interest_delta: '10', cash_delta: '0', note: '测试强平触发' },
      { trading_date: '2026-10-11', phase: 'OPEN', kind: 'REPAY', risk_status: 'NORMAL', requested_amount: '5000', executed_amount: '3000', status: 'PARTIAL', source: 'STRATEGY', reason: 'INSUFFICIENT_CASH', principal_delta: '-3000', interest_delta: '0', cash_delta: '-3000' }] : [],
  }
  const run = { id: 'run-1', status: 'SUCCEEDED', submission_id: 'sub-1', dataset_id: 'validation', test_window: testWindow, rules_version: 'v2', created_at: '2026-10-12T12:00:00Z' }
  await page.route('**/api/v1/**', route => {
    const path = new URL(route.request().url()).pathname.slice(7)
    const bodies: Record<string, unknown> = {
      '/me': { id: 'user', username: 'lin', role: 'participant', team_id: 'team', captain: true },
      '/catalog': { baselines: [], datasets: [] },
      '/competitions/track-2/datasets': [],
      '/competitions/track-2': { phase: 'unconfigured', settings: null },
      '/submissions/sub-1': { id: 'sub-1', name: '测试策略', source: { kind: 'baseline', baseline_id: 'factor-rank' } },
      '/runs/run-1': run, '/runs/run-1/result': result,
      '/runs/run-1/replay': { days, full_quotes: true },
      '/runs/run-1/metrics': metrics, '/runs/run-1/equity': result.equity,
      '/runs/run-1/trades': { total: 1, items: result.trades, offset: 0, limit: 25 },
    }
    if (!(path in bodies)) throw Error('Unexpected API ' + path)
    return route.fulfill({ json: bodies[path] })
  })
  await page.goto('/runs/run-1')
  await expect(page.getByRole('heading', { name: '交易回放', exact: true })).toBeVisible()
  return days
}

test('融资舞台随日期切换本金与风控状态，并能查看触发 Trace', async ({ page }) => {
  const keyErrors: string[] = []
  page.on('console', message => {
    if (message.text().includes('same key')) keyErrors.push(message.text())
  })
  await mockReplay(page, 4, undefined, true)
  const stage = page.getByTestId('stage-financing')
  await expect(stage).toContainText('30,000.00')
  await expect(stage).toContainText('强制平仓中')
  await page.getByRole('button', { name: '上一事件日' }).click()
  await expect(page.getByTestId('stage-date')).toHaveText('2026-10-11')
  const events = page.getByRole('region', { name: '当日 Trace', exact: true })
  await expect(events).toContainText('风控状态变更')
  await expect(events).toContainText('测试强平触发')
  await expect(events).toContainText('申请金额 5,000.00')
  await expect(events).toContainText('部分执行')
  await expect(events).toContainText('玩家主动')
  await expect(events).toContainText('现金不足')
  await expect(events.getByText('系统风控', { exact: true })).toHaveCount(2)
  expect(keyErrors).toEqual([])
  await page.getByRole('button', { name: '上一事件日' }).click()
  await expect(stage).toContainText('50,000.00')
  await expect(stage).toContainText('正常')
  await expect(events).not.toContainText('测试强平触发')
  await page.getByRole('button', { name: '上一事件日' }).click()
  await expect(events).toContainText('玩家融资指令')
  await expect(events).toContainText('申请借款 · 20,000.00')
})

for (const count of [250, 2500]) test(`${count} 日概览限制在 120 秒，合并成交并允许逐日核账`, async ({ page }, info) => {
  const days = await mockReplay(page, count)
  await page.getByLabel('播放速度').selectOption('1')
  await page.clock.install()
  await expect(page.getByText('整段约 120 秒')).toBeVisible()
  await page.getByRole('button', { name: '播放回放' }).click()
  const step = Math.ceil((count - 1) / 240)
  await page.clock.runFor(Math.ceil(step * 120_000 / (count - 1)))
  await expect(page.getByTestId('replay-date')).toHaveText(days[step].trading_date)
  await expect(page.getByTestId('stage-events')).toContainText('买入')
  await expect(page.getByTestId('stage-events')).toContainText('卖出')
  await expect(page.getByTestId('stage-profit')).toHaveAttribute('data-value', String(step * 1000) + '.00')
  await page.getByTestId('replay-stage').screenshot({ path: info.outputPath('showcase.png') })
  await page.clock.runFor(120_000)
  await expect(page.getByTestId('replay-date')).toHaveText(days[count - 1].trading_date)
  await expect(page.getByRole('button', { name: '播放回放' })).toBeVisible()
  await page.getByLabel('播放方式').selectOption('daily')
  await expect(page.getByText(`整段约 ${new Intl.NumberFormat('zh-CN').format(Math.ceil((count - 1) * 1.6))} 秒`)).toBeVisible()
  await page.getByRole('button', { name: '播放回放' }).click()
  await page.clock.runFor(1600)
  await expect(page.getByTestId('replay-date')).toHaveText(days[1].trading_date)
  await page.getByRole('button', { name: '详细回放', exact: true }).click()
  const prices = page.getByRole('figure', { name: 'A001 开收盘价与策略买卖点' })
  await expect(prices.locator('canvas').first()).toBeVisible()
  await expect(page.getByRole('figure', { name: '策略累计盈亏回放' })).toBeVisible()
  await page.getByRole('button', { name: '演示回放', exact: true }).click()
  await expect(page.getByTestId('stage-profit')).toHaveAttribute('data-value', '1000.00')
  await page.getByRole('button', { name: '暂停回放' }).click()
  await expect(page.getByTestId('stage-profit')).toHaveAttribute('data-value', '1000.00')
})

test('Trace 事件与日期同步，跳转暂停并保持语言和主题切换的进度', async ({ page }, info) => {
  await mockReplay(page)
  const events = page.getByRole('region', { name: '当日 Trace', exact: true })
  await expect(events.getByText('无决策记录')).toBeVisible()
  await page.getByRole('button', { name: '上一事件日' }).click()
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-11')
  await expect(events.getByText('确认分红')).toBeVisible()
  await expect(events.getByText('现金 0.00 · 应收 100.00 · 股数 0')).toBeVisible()
  await page.getByRole('button', { name: '上一事件日' }).click()
  await expect(events.getByText('成交量限制')).toBeVisible()
  await expect(events.getByText('确认分红')).toHaveCount(0)
  await page.getByRole('button', { name: '上一事件日' }).click()
  await expect(events.getByText('目标权重 50.00%')).toBeVisible()
  await expect(page.getByRole('button', { name: '上一事件日' })).toBeDisabled()
  await page.getByRole('button', { name: '下一事件日' }).click()
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-10')
  await page.getByRole('button', { name: '切换语言' }).click()
  await page.getByRole('menuitemradio', { name: 'English' }).click()
  await expect(page.getByText('Volume limit', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Appearance' }).click()
  await page.getByRole('menuitemradio', { name: 'Light', exact: true }).click()
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-10')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.getByRole('region', { name: 'Trade replay', exact: true }).screenshot({ path: info.outputPath('replay-trace.png') })
})

test('播放、暂停、倍速、拖动和末日重播', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await mockReplay(page)
  const stage = page.getByRole('figure', { name: 'A001 演示行情与成交点' })
  await expect(stage).toBeVisible()
  await expect(stage.locator('.stage-chart-overview')).toHaveClass(/is-visible/)
  await page.getByLabel('播放速度').selectOption('1')
  await page.clock.install()
  await page.getByRole('button', { name: '播放回放' }).click()
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-09')
  await expect(stage.locator('.stage-chart-playback')).toHaveClass(/is-visible/)
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await expect(page.getByRole('button', { name: '播放回放' })).toBeVisible()
  await page.clock.runFor(1600)
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-09')
  await page.evaluate(() => {
    delete (document as unknown as Record<string, unknown>).hidden
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await page.getByRole('button', { name: '播放回放' }).click()
  await page.clock.runFor(1600)
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-10')
  await page.getByRole('button', { name: '暂停回放' }).click()
  await page.clock.runFor(3000)
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-10')
  await page.getByLabel('播放速度').selectOption('4')
  await page.getByRole('button', { name: '播放回放' }).click()
  await page.clock.runFor(400)
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-11')
  await page.getByLabel('回放进度').fill('0')
  await expect(page.getByRole('button', { name: '播放回放' })).toBeVisible()
  await page.clock.runFor(1000)
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-09')
  await page.getByRole('button', { name: '播放回放' }).click()
  await page.clock.runFor(1200)
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-12')
  await expect(page.getByRole('button', { name: '播放回放' })).toBeVisible()
  await page.getByRole('button', { name: '播放回放' }).click()
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-09')
  await page.getByRole('button', { name: '重新开始' }).click()
  await page.clock.runFor(400)
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-10')
})

test('当前柱在中央连续左移，行情概览截止暂停日', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.addInitScript(() => {
    type Frame = { width: number; bars: { x: number; width: number; height: number }[]; labels: string[] }
    const frames = {} as Record<string, Frame>
    Object.assign(window, { stageFrames: frames })
    const clear = CanvasRenderingContext2D.prototype.clearRect
    const fill = CanvasRenderingContext2D.prototype.fillRect
    const label = CanvasRenderingContext2D.prototype.fillText
    CanvasRenderingContext2D.prototype.clearRect = function (...args) {
      if (this.canvas.classList.contains('stage-chart')) {
        frames[this.canvas.classList[1]] = { width: args[2], bars: [], labels: [] }
      }
      return clear.apply(this, args)
    }
    CanvasRenderingContext2D.prototype.fillRect = function (...args) {
      frames[this.canvas.classList[1]]?.bars.push({ x: args[0] + args[2] / 2, width: args[2], height: args[3] })
      return fill.apply(this, args)
    }
    CanvasRenderingContext2D.prototype.fillText = function (...args) {
      frames[this.canvas.classList[1]]?.labels.push(args[0])
      return label.apply(this, args)
    }
  })
  const days = await mockReplay(page)
  const stage = page.getByTestId('replay-stage')
  const date = page.getByTestId('replay-date')
  const profit = page.getByTestId('stage-profit')
  const stageDate = page.getByTestId('stage-date')
  const painted = (view: 'overview' | 'playback') => page.evaluate(view => {
    const { stageFrames } = window as unknown as {
      stageFrames: Record<string, { width: number; bars: { x: number; width: number; height: number }[]; labels: string[] }>
    }
    return stageFrames['stage-chart-' + view]
  }, view)

  await expect(stage.getByText('行情概览')).toBeVisible()
  expect((await painted('overview')).bars).toHaveLength(days.length)
  await page.clock.install()
  await page.getByRole('button', { name: '播放回放' }).click()
  await expect(stage.getByText('账户累计盈亏（元）')).toBeVisible()
  await expect(profit).toHaveText('0.00')
  await page.clock.runFor(400)
  const early = await painted('playback')
  await page.clock.runFor(650)
  const middle = await painted('playback')
  expect(middle.bars[0].x).toBeLessThan(early.bars[0].x)
  expect(middle.bars[1].x).toBeLessThan(early.bars[1].x)
  expect(middle.bars[1].height).toBeGreaterThan(early.bars[1].height)
  const daySpacing = middle.bars[1].x - middle.bars[0].x
  expect(middle.bars[0].x / middle.width).toBeCloseTo(.5, 1)
  expect(middle.bars[1].x / middle.width).toBeCloseTo(.5, 1)
  expect(middle.bars[1].width / daySpacing).toBeGreaterThanOrEqual(.75)
  expect(await stageDate.evaluate(element => parseFloat(getComputedStyle(element).fontSize))).toBeGreaterThanOrEqual(19)
  await expect(stageDate).toHaveText(days[0].trading_date)
  await expect(date).toHaveText(days[0].trading_date)
  await expect(profit).toHaveText('0.00')

  await page.clock.runFor(500)
  const before = await painted('playback')
  await page.clock.runFor(100)
  const after = await painted('playback')
  expect(after.bars[1].x).toBeLessThan(before.bars[1].x)
  expect(before.bars[1].x - after.bars[1].x).toBeLessThan(after.width / 160)
  await expect(date).toHaveText(days[1].trading_date)
  await expect(stageDate).toHaveText(days[1].trading_date)
  await expect(profit).toHaveText('+1,000.00')
  await expect(stage.getByText('收益率 1.00%')).toBeVisible()

  await page.getByRole('button', { name: '暂停回放' }).click()
  await expect(stage.getByText('行情概览')).toBeVisible()
  await expect(profit).toHaveText('+1,000.00')
  const overview = await painted('overview')
  expect(overview.bars).toHaveLength(2)
  expect(overview.labels).toEqual([days[0].trading_date, days[1].trading_date])
  expect(overview.bars.at(-1)!.x - overview.bars[0].x).toBeGreaterThan(overview.width * .8)
  await page.getByRole('button', { name: '播放回放' }).click()
  await page.clock.runFor(3200)
  await expect(date).toHaveText(days.at(-1)!.trading_date)
  await expect(stage.getByText('行情概览')).toBeVisible()
  const finished = await painted('overview')
  expect(finished.bars).toHaveLength(days.length)
  expect(finished.labels.at(-1)).toBe(days.at(-1)!.trading_date)
  await expect(profit).toHaveText('+3,000.00')
})

test('压缩播放暂停在图表当前日，即使 Trace 尚未推进到下一批', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  const days = await mockReplay(page, 250)
  await page.clock.install()
  await page.getByRole('button', { name: '播放回放' }).click()
  await page.clock.runFor(620)
  await expect(page.getByTestId('replay-date')).toHaveText(days[0].trading_date)
  await expect(page.getByTestId('stage-date')).toHaveText(days[1].trading_date)
  await expect(page.getByTestId('stage-profit')).toHaveText('+1,000.00')
  await page.getByRole('button', { name: '暂停回放' }).click()
  await expect(page.getByTestId('replay-date')).toHaveText(days[1].trading_date)
  await expect(page.getByTestId('stage-date')).toHaveText(days[1].trading_date)
  await expect(page.getByTestId('stage-profit')).toHaveText('+1,000.00')
})

test('默认每 1.6 秒推进一天，换倍速时保留已播进度', async ({ page }) => {
  const days = await mockReplay(page)
  await page.clock.install()
  await expect(page.getByLabel('播放速度')).toHaveValue('1')
  await page.getByRole('button', { name: '播放回放' }).click()
  await page.clock.runFor(1600)
  await expect(page.getByTestId('replay-date')).toHaveText(days[1].trading_date)
  await page.clock.runFor(820)
  await page.getByLabel('播放速度').selectOption('2')
  await page.clock.runFor(450)
  await expect(page.getByTestId('replay-date')).toHaveText(days[2].trading_date)
})

for (const { window, limit, before, after } of [
  { window: 'quick', limit: 80, before: 850, after: 350 },
  { window: 'full', limit: 240, before: 2900, after: 500 },
] as const) test(`${window} 验证按本类型的 1× 标准速度播放`, async ({ page }) => {
  const days = await mockReplay(page, 4, window)
  await expect(page.getByLabel('播放速度')).toHaveValue('1')
  await expect(page.getByLabel('播放方式').locator('option[value="overview"]')).toHaveText(`概览 · 最长 ${limit} 秒`)
  await expect(page.getByRole('button', { name: window === 'quick' ? '演示回放' : '详细回放', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.clock.install()
  await page.getByRole('button', { name: '播放回放' }).click()
  await page.clock.runFor(before)
  await expect(page.getByTestId('replay-date')).toHaveText(days[0].trading_date)
  await page.clock.runFor(after)
  await expect(page.getByTestId('replay-date')).toHaveText(days[1].trading_date)
})

for (const count of [0, 1]) test(`${count} 个交易日不会进入无法结束的播放`, async ({ page }) => {
  await mockReplay(page, count)
  if (count === 0) await expect(page.getByText('暂无回放记录。')).toBeVisible()
  else {
    await expect(page.getByRole('button', { name: '播放回放' })).toBeDisabled()
    await expect(page.getByRole('button', { name: '重新开始' })).toBeDisabled()
    await expect(page.getByTestId('replay-date')).toHaveText('2026-10-09')
  }
})

test('成交明细仅在溢出时增加键盘停靠点，方向键可查看后续列', async ({ page }) => {
  await mockReplay(page)
  const scroll = page.locator('.trade-panel .table-scroll')
  await page.setViewportSize({ width: 320, height: 720 })
  await expect(scroll).toHaveAttribute('tabindex', '0')
  await expect(scroll).toHaveAccessibleName('成交明细')
  await scroll.focus()
  await page.keyboard.press('Shift+Tab')
  await expect(scroll).not.toBeFocused()
  await page.keyboard.press('Tab')
  await expect(scroll).toBeFocused()
  await page.keyboard.press('ArrowRight')
  await expect.poll(() => scroll.evaluate(element => element.scrollLeft)).toBeGreaterThan(0)
  await page.setViewportSize({ width: 1440, height: 960 })
  await expect(scroll).not.toHaveAttribute('tabindex', '0')
})
