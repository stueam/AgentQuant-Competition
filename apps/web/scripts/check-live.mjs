import { chromium } from '@playwright/test'
import assert from 'node:assert/strict'

// Run against a local demo-enabled API and worker backed by a test database.
const target = new URL(process.argv[2])
if (!['localhost', '127.0.0.1'].includes(target.hostname)) throw new Error('Use a local test instance')
const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN })
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 } })
  await page.goto(target.href)
  await page.getByRole('button', { name: '使用内置策略' }).click()
  await page.getByLabel('提交名称').fill('因子排序 · 联排')
  await page.getByRole('button', { name: '保存提交' }).click()
  await page.locator('#start-validation:not([aria-disabled=true])').click()
  await page.getByRole('heading', { name: '策略表现' }).waitFor({ timeout: 30000 })
  await page.locator('.equity-chart canvas').waitFor()
  await page.getByRole('heading', { name: '交易回放' }).waitFor()
  await page.getByRole('button', { name: '详细回放', exact: true }).click()
  await page.locator('.replay .chart canvas').first().waitFor()
  assert.ok(await page.locator('.metrics dd').count() === 4)
  await page.getByRole('link', { name: '返回策略验证' }).click()
  assert.match(await page.locator('.current-version').innerText(), /因子排序/)
  console.log('PASS: baseline saved, worker result rendered, selection restored')
} finally {
  await browser.close()
}
