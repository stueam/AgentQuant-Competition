import { expect, test } from '@playwright/test'

const date = '2026-10-10T00:00:00Z'
const report = { id: 'report', title: '因子研究', team_id: 'team', attachment_ids: [], version: 2, body: '分组回测与交易成本', created_at: date }
const assignment = { id: 'review', reviewer_id: 'user', report, rubric_version: 'v2', review: null }
const groups = {
  anonymous: { '/login': '账号登录', '/register': '邀请码注册', '/competition': '赛事总览', '/leaderboard': '正式榜单' },
  participant: { '/data': '数据与工具', '/team': '我的队伍', '/reports': '我的报告', '/submissions/upload': '上传策略 ZIP', '/final-submission': '最终提交与回执' },
  organizer: { '/admin/competition': '赛事配置与冻结', '/admin/official-runs': '正式批次', '/admin/official-runs/batch': '正式批次详情', '/admin/reports': '报告与评委分配', '/admin/leaderboards': '榜单预览与发布', '/admin/operations': '运行监控' },
  reviewer: { '/reviews': '我的评审', '/reviews/review': '报告评分' },
}
for (const [role, pages] of Object.entries(groups)) {
  test(role + ' 页面布局与读取', async ({ page }, info) => {
    const errors: string[] = []
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/api/v1/**', async r => {
      const path = new URL(r.request().url()).pathname.slice(7)
      if (role === 'anonymous' && path === '/me') return r.fulfill({ status: 401, json: { code: 'LOGIN_REQUIRED' } })
      const records: Record<string, unknown> = {
        '/me': { role, id: 'user', username: 'lin', team_id: 'team', captain: true, csrf_token: 'test' },
        '/teams/team': { id: 'team', name: '因子研究组', members: [{ id: 'user', username: 'lin', captain: true }] },
        '/competitions/track-2': { phase: 'unconfigured', server_time: date, settings: null, rules_version: 'rules-v2' },
        '/competitions/track-2/datasets': [{ id: 'validation-v2', name: '公开验证数据' }],
        '/catalog': { datasets: [], baselines: [{ id: 'cash', name: '维持空仓' }] },
        '/submissions': [], '/reports': [report], '/admin/reports': [report],
        '/reviews/assignments': [assignment],
        '/admin/audit-events': [],
        '/admin/operations': { workers: [], database_volume: { available_bytes: 1 }, queued: 0, running: 0, succeeded: 10, failed: 0, late_data_batches: 0 },
        '/admin/official-runs/batch': { id: 'batch', dataset_id: 'official', dataset_sha256: 'd'.repeat(64), runs: [] },
      }
      if (path.endsWith('/leaderboard')) return r.fulfill({ status: 404, json: { code: 'LEADERBOARD_UNPUBLISHED' } })
      if (path.endsWith('/final-selection')) return r.fulfill({ status: 404, json: { code: 'SELECTION_NOT_FOUND' } })
      if (!(path in records)) throw Error('Unexpected request ' + path)
      await r.fulfill({ json: records[path] })
    })
    for (const [path, heading] of Object.entries(pages)) {
      await page.goto(path)
      await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible()
      await expect(page.getByText(/正在读取|正在打开/)).toHaveCount(0)
      if (role !== 'anonymous') {
        await expect(page.locator('.topbar').getByText('lin', { exact: true })).toBeHidden()
        await expect(page.getByRole('button', { name: '账号', exact: true })).toBeVisible()
      }
      if (role === 'organizer' || role === 'reviewer') {
        await expect(page.locator('.rail a[href="/team"], .nav-drawer a[href="/team"]')).toHaveCount(0)
      }
      if (path === '/reports') await expect(page.getByLabel('正文')).toHaveCount(0)
      if (path === '/data') {
        await expect(page.getByRole('link', { name: '比赛规则（赛前稿）' })).toHaveAttribute('href', /\/entrants\/rules\.md$/)
        const strategy = page.getByRole('link', { name: /策略 ZIP 样例/ })
        const financing = page.getByRole('link', { name: /自主融资策略样例/ })
        await expect(financing).toHaveAttribute('download', 'agentquant-manual-financing-v1.zip')
        const template = await page.request.get((await financing.getAttribute('href'))!)
        expect(template.ok()).toBe(true)
        expect((await template.body()).subarray(0, 2).toString()).toBe('PK')
        const trace = page.getByRole('link', { name: /样例 Trace/ })
        await expect(strategy).toHaveAttribute('download', 'agentquant-strategy-v1.zip')
        await expect(trace).toHaveAttribute('download', 'sample-trace.jsonl')
        const zip = await page.request.get((await strategy.getAttribute('href'))!)
        const log = await page.request.get((await trace.getAttribute('href'))!)
        expect(zip.ok()).toBe(true)
        expect((await zip.body()).subarray(0, 2).toString()).toBe('PK')
        expect(log.ok()).toBe(true)
        expect(JSON.parse((await log.text()).split('\n')[0]).dataset_id).toBe('synthetic-v1')
      }
      if (path === '/admin/operations') await expect(page.getByText('注册邀请码')).toHaveCount(0)
      if (path === '/admin/competition') await expect(page.getByText('注册邀请码')).toBeVisible()
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), path).toBe(true)
      await page.screenshot({ path: info.outputPath(path.slice(1).replaceAll('/', '-') + '.png') })
    }
    expect(errors).toEqual([])
  })
}

test('评委从队伍旧链接返回本人评审，可用键盘打开账号并退出', async ({ page }) => {
  let authenticated = true
  await page.route('**/api/v1/submissions?*', r => r.fulfill({ status: 401, json: { code: 'LOGIN_REQUIRED' } }))
  await page.route('**/api/v1/me', r => authenticated
    ? r.fulfill({ json: { role: 'reviewer', id: 'reviewer-id', username: 'reviewer-account', csrf_token: 'test', team_id: null } })
    : r.fulfill({ status: 401, json: { code: 'LOGIN_REQUIRED' } }))
  await page.route('**/reviews/assignments', r => r.fulfill({ json: [] }))
  await page.route('**/auth/logout', r => {
    expect(r.request().headers()['x-csrf-token']).toBe('test')
    authenticated = false
    return r.fulfill({ status: 204 })
  })
  await page.goto('/team')
  await expect(page).toHaveURL(/\/reviews$/)
  await expect(page.getByText('暂无评审任务。')).toBeVisible()
  const account = page.getByRole('button', { name: '账号', exact: true })
  await account.press('Enter')
  await expect(page.getByText('reviewer-account', { exact: true })).toBeVisible()
  await expect(page.getByText('reviewer-id', { exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(account).toBeFocused()
  await account.press('Enter')
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: '退出登录' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: '账号登录', exact: true })).toBeVisible()
})

test('普通队员读取生效版本，页面不提供确认控件', async ({ page }) => {
  await page.route('**/api/v1/me', r => r.fulfill({ json: { role: 'participant', id: 'member', username: 'member', team_id: 'team', captain: false, csrf_token: 'test' } }))
  await page.route('**/competitions/track-2', r => r.fulfill({ json: { phase: 'unconfigured', server_time: date, settings: null } }))
  await page.route('**/final-selection', r => r.fulfill({ json: { submission_id: 'stored-version', revision: 1 } }))
  await page.route('**/api/v1/submissions', r => r.fulfill({ json: [] }))
  await page.goto('/final-submission')
  await expect(page.getByText('stored-version')).toBeVisible()
  await expect(page.getByText('由队长确认最终版本。')).toBeVisible()
  await expect(page.getByRole('button', { name: '确认最终版本' })).toHaveCount(0)
  await expect(page.getByLabel('提交版本')).toHaveCount(0)
})

test('键盘选择当前导航链接也会关闭移动菜单并归还焦点', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('**/api/v1/submissions?*', r => r.fulfill({ status: 401, json: { code: 'LOGIN_REQUIRED' } }))
  await page.route('**/api/v1/me', r => r.fulfill({ status: 401, json: { code: 'LOGIN_REQUIRED' } }))
  await page.route('**/competitions/track-2', r => r.fulfill({ json: { phase: 'unconfigured', server_time: date, settings: null } }))
  await page.goto('/competition')
  const more = page.getByRole('button', { name: '更多', exact: true })
  await more.press('Enter')
  const menu = page.getByRole('dialog', { name: '全部导航' })
  await menu.getByRole('link', { name: '赛事总览' }).press('Enter')
  await expect(menu).toBeHidden()
  await expect(more).toBeFocused()
  await expect(page).toHaveURL(/\/competition$/)
})
