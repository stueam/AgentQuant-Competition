import { expect, test } from '@playwright/test'

const identity = { id: 'user', username: 'lin', role: 'participant', team_id: 'team', captain: true, csrf_token: 'test-csrf' }
const versions = Array.from({ length: 8 }, (_, i) => ({
  id: 'sub-' + i, name: '因子排序', created_at: '2026-10-10T12:00:00Z', version: 8 - i,
  source: i === 1 ? { kind: 'archive', upload_id: 'zip-1' } : { kind: 'baseline', baseline_id: 'factor-rank' },
}))
const dataset = { name: '因子验证集', id: 'validation-v2' }
const run = { id: 'run-1', status: 'SUCCEEDED', submission_id: 'sub-1', dataset_id: dataset.id, rules_version: 'rules-v2', created_at: versions[0].created_at }
const metrics = { net_return: '0.125', max_drawdown: '0.041', initial_cash: '100000', final_equity: '112500', total_fees: '15' }
const replayDays = [
  { trading_date: '2026-10-09', quotes: [{ asset_id: 'A001', open: '10.20', close: '10.30' }] },
  { trading_date: '2026-10-10', quotes: [{ asset_id: 'A001', open: '10.30', close: '10.40' }] },
]

test('选版、验证、分区重试与返回工作台', async ({ page }, info) => {
  let failed = true
  let starts = 0
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url())
    const path = url.pathname.slice(7)
    let body: unknown
    switch (path) {
      case '/me': body = identity; break
      case '/catalog': body = { baselines: [{ id: 'factor-rank', name: '因子排序' }], datasets: [] }; break
      case '/competitions/track-2/datasets': body = [dataset]; break
      case '/competitions/track-2': body = { phase: 'unconfigured', settings: null, rules_version: 'rules-v2', server_time: versions[0].created_at }; break
      case '/submissions': body = versions.slice(Number(url.searchParams.get('offset')), Number(url.searchParams.get('offset')) + Number(url.searchParams.get('limit') ?? 100)); break
      case '/submissions/sub-1/smoke-tests/latest': body = { configured: true, passed: false, latest: null }; break
      case '/runs':
        expect(route.request().postDataJSON()).toEqual({ submission_id: 'sub-1', dataset_id: dataset.id, test_window: 'quick' })
        expect(route.request().headers()['idempotency-key']).toBeTruthy()
        expect(route.request().headers()['x-csrf-token']).toBe(identity.csrf_token)
        starts++
        body = run
        break
      case '/runs/run-1': body = run; break
      case '/runs/run-1/result': body = { metrics, adjustments: [], trades: [], equity: [{ trading_date: '2026-10-10', equity: '112500' }] }; break
      case '/runs/run-1/replay': body = { days: replayDays, full_quotes: true }; break
      case '/runs/run-1/trace': return route.fulfill({ contentType: 'application/x-ndjson', body: '{"type":"RUN"}\n' })
      case '/runs/run-1/metrics': body = metrics; break
      case '/runs/run-1/equity': body = Array.from({ length: 12 }, (_, i) => ({ trading_date: '2026-10-' + String(i + 1).padStart(2, '0'), equity: 100000 + i * 1100 })); break
      case '/runs/run-1/trades':
        if (failed) return route.fulfill({ status: 403, json: { message: '成交读取失败' } })
        body = { total: 0, items: [], offset: 0, limit: 25 }; break
      default: throw new Error('Unexpected API ' + path)
    }
    await route.fulfill({ json: body })
  })
  await page.goto('/')
  await page.getByRole('radio', { name: '选择 因子排序 v7' }).focus()
  await page.keyboard.press('Space')
  await expect(page.getByRole('radio', { name: '选择 因子排序 v7' })).toBeChecked()
  await page.getByRole('button', { name: '下一页' }).click()
  await expect(page.locator('.current-version')).toContainText('v7')
  await page.getByRole('button', { name: '上一页' }).click()
  await page.evaluate(() => window.scrollTo(0, 0))
  await expect(page.locator('#start-validation')).toBeInViewport()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy()
  await page.screenshot({ path: info.outputPath('workspace.png') })
  await page.locator('#start-validation').focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: '验证结果' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '交易回放' })).toBeVisible()
  const primaryMetric = page.getByRole('region', { name: '策略表现' }).locator('.primary-metric')
  await expect(primaryMetric).toContainText('净收益率')
  await expect(primaryMetric).toContainText('+12.5%')
  await expect(page.getByText('成交读取失败')).toBeVisible()
  failed = false
  await page.getByRole('button', { name: '重试', exact: true }).click()
  await expect(page.getByText('本次验证无成交。')).toBeVisible()
  await expect(page.locator('.equity-chart canvas')).toBeVisible()
  await page.getByRole('button', { name: '上一交易日' }).click()
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-09')
  await page.getByRole('button', { name: '切换语言' }).click()
  await page.getByRole('menuitemradio', { name: 'English' }).click()
  await expect(page.getByRole('heading', { name: 'Trade replay' })).toBeVisible()
  await page.getByRole('button', { name: 'Detailed replay', exact: true }).click()
  await expect(page.getByRole('figure', { name: 'A001 open, close and trade markers' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Next trading day' })).toBeEnabled()
  await expect(page.getByTestId('replay-date')).toHaveText('2026-10-09')
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Export Trace' }).click()
  expect((await download).suggestedFilename()).toBe('trace-run-1.jsonl')
  await page.getByRole('button', { name: 'Change language' }).click()
  await page.getByRole('menuitemradio', { name: '繁體中文' }).click()
  await expect(page.getByRole('button', { name: '匯出 Trace' })).toBeVisible()
  await page.getByRole('button', { name: '切換語言' }).click()
  await page.getByRole('menuitemradio', { name: '简体中文' }).click()
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path: info.outputPath('result.png') })
  await page.getByRole('link', { name: '返回策略验证' }).click()
  await expect(page.locator('#start-validation')).toBeFocused()
  await expect(page.getByRole('radio', { name: '选择 因子排序 v7' })).toBeChecked()
  expect(starts).toBe(1)
})

test('演示提交、键盘选择数据集与登录后上传', async ({ page }, info) => {
  let signedIn = false
  let retryCount = 0
  const saved = { ...versions[0], id: 'demo-version', name: '我的策略', version: null }
  let records: (typeof versions[number] | typeof saved)[] = [versions[0]]
  await page.addInitScript(() => localStorage.setItem('agentquant.last-run', 'missing'))
  await page.route('**/api/v1/**', async r => {
    const path = new URL(r.request().url()).pathname.slice(7)
    switch (path) {
      case '/me':
        return signedIn ? r.fulfill({ json: identity }) : r.fulfill({ status: 401, json: { code: 'LOGIN_REQUIRED' } })
      case '/auth/login':
        signedIn = true
        return r.fulfill({ json: identity })
      case '/catalog':
        return r.fulfill({ json: { baselines: [{ id: 'factor-rank', name: '因子排序' }], datasets: [dataset, { id: 'validation-b', name: '验证集 B' }] } })
      case '/submissions':
        if (r.request().method() === 'POST') {
          expect(r.request().postDataJSON()).toEqual({ name: saved.name, source: saved.source })
          records = [saved, ...records]
          return r.fulfill({ json: saved })
        }
        return r.fulfill({ json: records })
      case '/runs/missing':
        retryCount++
        return r.fulfill({ status: 404, json: { code: 'RUN_NOT_FOUND', message: '该验证任务不存在' } })
      case '/competitions/track-2':
        return r.fulfill({ json: { phase: 'unconfigured', settings: null, server_time: versions[0].created_at } })
      default: throw Error('Unexpected API ' + path)
    }
  })
  await page.goto('/')
  await page.getByRole('button', { name: '使用内置策略' }).click()
  await page.getByLabel('提交名称').fill(saved.name)
  await page.getByRole('button', { name: '保存提交' }).click()
  await expect(page.locator('.current-version')).toContainText(saved.name)
  await page.getByText('v8', { exact: true }).click()
  await expect(page.getByRole('radio', { name: '选择 因子排序 v8' })).toBeChecked()
  const selector = page.getByRole('combobox', { name: '验证数据' })
  for (const theme of ['dark', 'light']) {
    if (theme === 'light') {
      await page.getByRole('button', { name: '外观' }).click()
      await page.getByRole('menuitemradio', { name: '浅色' }).click()
    }
    await selector.press('Enter')
    await expect(page.getByRole('listbox')).toBeVisible()
    await page.screenshot({ path: info.outputPath(theme + '-dataset.png') })
    await page.keyboard.press('End')
    const lastOption = page.getByRole('option', { name: /验证集 B/ })
    await expect(lastOption).toBeFocused()
    await lastOption.press('Enter')
    await expect(selector).toContainText('validation-b')
  }
  const alert = page.locator('.recent-panel .feedback')
  const retry = alert.getByRole('button', { name: '重试' })
  const rightGap = await alert.evaluate(el => el.getBoundingClientRect().right - el.querySelector('button')!.getBoundingClientRect().right)
  expect(rightGap).toBeLessThan(20)
  await retry.click()
  await expect.poll(() => retryCount).toBeGreaterThan(1)
  await page.getByRole('link', { name: '登录上传 ZIP' }).click()
  await page.getByLabel('用户名').fill('demo-user')
  await page.getByLabel('密码').fill('fixture-password')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByRole('heading', { name: '上传策略 ZIP' })).toBeVisible()
})

test('匿名访问验证记录时区分演示权限不足与会话过期', async ({ page }) => {
  let expired = false
  let demoChecks = 0
  await page.route('**/api/v1/me', route => route.fulfill({
    status: 401, json: { code: expired ? 'SESSION_EXPIRED' : 'LOGIN_REQUIRED' },
  }))
  await page.route('**/api/v1/submissions?*', route => {
    demoChecks++
    return route.fulfill({ status: 401, json: { code: 'LOGIN_REQUIRED' } })
  })
  await page.goto('/runs/run-1')
  await expect(page.getByRole('heading', { name: '请先登录' })).toBeVisible()
  expect(demoChecks).toBe(1)
  expired = true
  await page.reload()
  await expect(page.getByRole('heading', { name: '会话已失效，请重新登录' })).toBeVisible()
  expect(demoChecks).toBe(1)
})
