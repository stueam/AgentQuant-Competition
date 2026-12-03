import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const now = '2026-09-01T00:00:00Z'
async function session(page: Page, role: string, phase: string) {
  await page.route('**/api/v1/me', r => r.fulfill({ json: { id: 'user', role, username: 'lin', team_id: 'team', captain: true, csrf_token: 'csrf' } }))
  await page.route('**/api/v1/competitions/track-2', r => r.fulfill({ json: { phase, server_time: now, settings: null } }))
}

test('最终选择冲突后重新核对，再按最新修订提交', async ({ page }) => {
  await session(page, 'participant', 'unconfigured')
  const versions = [1, 2, 3].map(version => ({ id: 's' + version, name: '策略', version, created_at: now,
    source: version === 3 ? { kind: 'archive', upload_id: 'archive-3' } : { kind: 'baseline', baseline_id: 'cash' } }))
  await page.route('**/api/v1/submissions', r => r.fulfill({ json: versions }))
  let revision = 1
  await page.route('**/final-selection', async r => {
    if (r.request().method() === 'PUT') {
      expect(r.request().postDataJSON()).toEqual({ submission_id: 's3', revision })
      revision++
      if (revision === 2) return r.fulfill({ status: 409, json: { code: 'SELECTION_CONFLICT', message: '另一位队长已更新选择' } })
    }
    await r.fulfill({ json: { team_id: 'team', revision, submission_id: 's' + revision } })
  })
  await page.goto('/final-submission')
  await page.getByLabel('提交版本').selectOption('s3')
  const confirm = page.getByRole('button', { name: '确认最终版本' })
  await confirm.click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('button', { name: '确认写入' }).click()
  await expect(dialog).toContainText('v2')
  await expect(dialog).toContainText('v3')
  await dialog.getByRole('button', { name: '核对最新版本' }).click()
  await dialog.getByRole('button', { name: '确认写入' }).click()
  await expect(confirm).toBeFocused()
  await expect(page.getByText('最终版本已更新。')).toBeVisible()
  expect(revision).toBe(3)
})

test('预览后报告变更阻塞发布，并可重新生成', async ({ page }) => {
  await session(page, 'organizer', 'evaluating')
  const board = { id: 'board', batch_id: 'batch', created_at: now, entries: [], unranked: [], published_at: null }
  let previews = 0
  await page.route('**/api/v1/admin/leaderboards', async r => {
    previews++
    await r.fulfill({ json: { ...board, id: 'board-' + previews } })
  })
  await page.route('**/evidence', r => r.fulfill({ json: { fingerprint: 'sha', scoring_rules: { version: 'v1' }, source_refs: ['report:v2'] } }))
  await page.route('**/publish', async r => {
    if (previews === 1) return r.fulfill({ status: 409, json: { code: 'REVIEWS_INCOMPLETE', message: '补交的报告仍待评审' } })
    await r.fulfill({ json: { ...board, published_at: now } })
  })
  await page.goto('/admin/leaderboards')
  await page.getByRole('button', { name: '生成预览' }).click()
  await page.getByRole('button', { name: '确认发布' }).click()
  await page.getByRole('button', { name: '发布榜单', exact: true }).click()
  await expect(page.getByRole('link', { name: '去分配评委' })).toBeVisible()
  await expect(page.getByRole('button', { name: '确认发布' })).toBeDisabled()
  await page.getByRole('button', { name: '重新生成预览' }).click()
  await page.getByRole('button', { name: '确认发布' }).click()
  await page.getByRole('button', { name: '发布榜单', exact: true }).click()
  await expect(page.getByRole('link', { name: '查看已发布榜单' })).toBeVisible()
})

test('附件登记后随新报告提交，并可从历史版本下载', async ({ page }) => {
  await session(page, 'participant', 'frozen')
  await page.route('**/freeze-receipt', r => r.fulfill({ json: { team_id: 'team' } }))
  const report = { id: 'r', title: '因子回测', body: '实验结果', created_at: now, version: 2, attachment_ids: ['att-1'] }
  let saved = false
  await page.route('**/api/v1/reports', r => {
    if (r.request().method() === 'POST') {
      expect(r.request().postDataJSON()).toEqual({ title: report.title, body: report.body, attachment_ids: report.attachment_ids })
      saved = true
      return r.fulfill({ json: report })
    }
    return r.fulfill({ json: saved ? [report] : [] })
  })
  await page.route('**/report-attachments?*', r => {
    expect(r.request().headers()['content-type']).toBe('application/octet-stream')
    expect(r.request().postData()).toBe('evidence')
    return r.fulfill({ json: { id: 'att-1', name: 'results.txt', size_bytes: 8, sha256: 'sha' } })
  })
  await page.goto('/reports')
  await page.getByLabel('标题').fill(report.title)
  await page.getByLabel('正文').fill(report.body)
  await page.locator('input[type=file]').setInputFiles({ name: 'results.txt', mimeType: 'text/plain', buffer: Buffer.from('evidence') })
  await expect(page.getByText('results.txt')).toBeVisible()
  await page.getByRole('button', { name: '提交报告' }).click()
  await expect(page.getByText('报告 v2 已保存。')).toBeVisible()
  await page.getByText(/因子回测 · v2/).click()
  await expect(page.getByRole('button', { name: '获取下载链接' })).toBeVisible()
})

test('ZIP 确认超时后刷新复用原键，保留服务端登记', async ({ page }) => {
  await session(page, 'participant', 'unconfigured')
  let status = 'PENDING'
  let created = 0
  const keys: string[] = []
  const record = () => ({ id: 'archive', sha256: 'abcd', size_bytes: 8, status, created_at: now })
  await page.route('**/api/v1/uploads', r => { created++; return r.fulfill({ json: record() }) })
  await page.route('**/uploads/archive', r => r.fulfill({ json: record() }))
  await page.route('**/uploads/archive/content', r => { status = 'UPLOADED'; return r.fulfill({ status: 204 }) })
  await page.route('**/uploads/archive/complete', r => {
    keys.push(r.request().headers()['idempotency-key'])
    if (keys.length === 1) return r.abort('failed')
    status = 'READY'
    return r.fulfill({ json: record() })
  })
  await page.goto('/submissions/upload')
  await page.locator('input[type=file]').setInputFiles({ name: 'model.zip', mimeType: 'application/zip', buffer: Buffer.from('fixture') })
  await page.getByRole('button', { name: '上传并校验' }).click()
  await expect(page.getByRole('alert')).toBeVisible()
  await page.getByRole('button', { name: '清除本地文件' }).click()
  await expect(page.getByText('服务端登记')).toBeVisible()
  await page.reload()
  await page.getByRole('button', { name: '核实或继续上传' }).click()
  await expect(page.getByRole('button', { name: '保存 ZIP 版本' })).toBeVisible()
  expect(created).toBe(1)
  expect(keys).toHaveLength(2)
  expect(keys[0]).toBeTruthy()
  expect(keys[1]).toBe(keys[0])
})

test('确认期间跨截止时保留候选与焦点', async ({ page }) => {
  await page.clock.install()
  await session(page, 'participant', 'validation')
  const deadline = new Date(Date.parse(now) + 3000).toISOString()
  let expired = false
  await page.route('**/api/v1/competitions/track-2', r => r.fulfill({ json: { phase: expired ? 'awaiting_freeze' : 'validation',
    server_time: expired ? deadline : now, settings: { validation_deadline: deadline, daily_validation_limit: 20 } } }))
  await page.route('**/submissions', r => r.fulfill({ json: [{ id: 's', name: '跨截止策略', version: 7, source: { kind: 'baseline', baseline_id: 'cash' } }] }))
  await page.route('**/final-selection', r => r.fulfill({ status: 404, json: { code: 'SELECTION_NOT_FOUND', message: '尚未选择' } }))
  await page.route('**/freeze-receipt', r => r.fulfill({ status: 404, json: { code: 'FREEZE_RECEIPT_NOT_FOUND', message: '等待冻结' } }))
  await page.goto('/final-submission')
  await page.getByLabel('提交版本').selectOption('s')
  await page.getByRole('button', { name: '确认最终版本' }).click()
  const write = page.getByRole('button', { name: '确认写入' })
  await write.focus()
  expired = true
  await page.clock.fastForward(3100)
  await expect(page.getByRole('dialog')).toContainText('当前阶段无法更改最终版本')
  await expect(page.getByRole('dialog')).toContainText('v7')
  await expect(write).toBeDisabled()
  await expect(write).toBeFocused()
})

test('受限路由与移动导航可通过键盘访问', async ({ page }, info) => {
  await session(page, 'reviewer', 'frozen')
  await page.goto('/admin/competition')
  await expect(page.getByText('当前账号无权访问此页面。')).toBeVisible()
  if (info.project.name === 'mobile') {
    await page.getByRole('button', { name: '更多' }).focus()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('dialog').getByRole('link', { name: '我的评审' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('button', { name: '更多' })).toBeFocused()
  }
})
