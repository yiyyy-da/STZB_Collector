import { readFile } from 'node:fs/promises'
import { expect, test } from '@playwright/test'

test('隔离 MySQL 实际联通：战报、资料、导出、清理 @mysql', async ({ page }) => {
  test.skip(!process.env.STZB_E2E_BASE_URL, '由隔离 MySQL pytest 启动，禁止对默认业务库运行')
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  await page.goto('/#/battles')
  await page.getByText('筛选队伍记录', { exact: true }).click()
  await page.getByLabel('游戏战报编号').fill('003104194')
  await page.getByRole('button', { name: '查询', exact: true }).click()
  await page.getByRole('link', { name: '003104194', exact: true }).click()
  await expect(page).toHaveURL(/9007199254740993/)
  await expect(page.getByText('ID 100794', { exact: true })).toBeVisible()
  await page.getByText('查看已解析战斗统计', { exact: true }).click()
  await expect(page.getByRole('cell', { name: '9490', exact: true })).toBeVisible()
  await page.getByRole('link', { name: '资料映射', exact: true }).click()
  const form = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: '新增资料' }) })
  await form.getByLabel('原始 ID').fill('100794')
  await form.getByLabel('名称', { exact: true }).fill('合成浏览器测试武将')
  await form.getByLabel('来源', { exact: true }).fill('隔离合成夹具')
  await form.getByLabel('状态').selectOption('active')
  await page.getByRole('button', { name: '保存资料' }).click()
  await expect(page.getByRole('cell', { name: '合成浏览器测试武将', exact: true })).toBeVisible()
  await page.getByRole('link', { name: '队伍组成', exact: true }).click()
  await page.getByRole('link', { name: '003104194', exact: true }).click()
  await expect(page.getByText('合成浏览器测试武将', { exact: true })).toBeVisible()
  await page.screenshot({ path: '../.local/frontend-detail.png', fullPage: true })
  await page.getByRole('link', { name: '队伍组成列表', exact: false }).click()
  const downloaded = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出当前查询 Excel' }).click()
  const path = await (await downloaded).path()
  expect(path).toBeTruthy()
  expect((await readFile(path!)).subarray(0, 2).toString()).toBe('PK')
  if (process.platform === 'win32') {
    await page.getByRole('link', { name: '队伍截图', exact: true }).click()
    await expect(page.getByRole('heading', { name: '截图识别队伍' })).toBeVisible()
    const base64 = await page.evaluate(() => {
      const canvas = document.createElement('canvas')
      canvas.width = 800
      canvas.height = 220
      const ctx = canvas.getContext('2d')!
      ctx.fillStyle = 'white'
      ctx.fillRect(0, 0, canvas.width, canvas.height)
      ctx.fillStyle = 'black'
      ctx.font = '46px "Microsoft YaHei"'
      ctx.fillText('青山行', 20, 65)
      ctx.fillText('测试武将', 20, 155)
      return canvas.toDataURL('image/png').split(',')[1]
    })
    await page.locator('input[type=file]').setInputFiles({
      name: 'synthetic-team.png',
      mimeType: 'image/png',
      buffer: Buffer.from(base64!, 'base64'),
    })
    await page.getByRole('button', { name: /青\s*山\s*行/ }).click()
    await page.getByLabel('玩家昵称', { exact: true }).fill('青山行')
    await page.getByLabel('将识别文字填入').selectOption('0')
    await page.getByRole('button', { name: /测\s*试\s*武\s*将/ }).click()
    const firstHero = page.getByRole('group', { name: '大营' })
    await firstHero.getByLabel('武将名称').fill('测试武将')
    await firstHero.getByLabel('武将等级').fill('0')
    await expect(page.getByRole('button', { name: '保存队伍' })).toBeDisabled()
    await page.getByLabel('已核对截图与队伍配置').check()
    await page.getByRole('button', { name: '保存队伍' }).click()
    await expect(page.getByText('大营 · 测试武将 · 等级 0', { exact: false })).toBeVisible()
    await page.reload()
    await expect(page.getByRole('heading', { name: '青山行 · 队伍名称未知' })).toBeVisible()
  }
  await page.getByRole('link', { name: '赛季管理' }).click()
  await page.getByRole('button', { name: '预览删除范围 / 重试准备' }).click()
  if (process.platform === 'win32') {
    await expect(page.getByRole('row', { name: '队伍截图记录 1' })).toBeVisible()
  }
  const confirmInput = page.getByLabel(/输入赛季内部 ID/)
  const label = await confirmInput.locator('..').innerText()
  const identifier = label.match(/「([0-9]+)」/)?.[1]
  expect(identifier).toBeTruthy()
  await confirmInput.fill(identifier!)
  await page.getByRole('button', { name: '确认结束并删除' }).click()
  await expect(page.getByText('尚无当前赛季，请创建后再采集。', { exact: true })).toBeVisible({
    timeout: 20000,
  })
  await page.getByLabel('显示名称', { exact: true }).fill('下一合成赛季')
  await page.getByRole('button', { name: '创建赛季', exact: true }).click()
  await expect(page.locator('.summary')).toContainText('下一合成赛季')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.screenshot({ path: '../.local/frontend-mobile.png', fullPage: true })
  expect(pageErrors).toEqual([])
})
