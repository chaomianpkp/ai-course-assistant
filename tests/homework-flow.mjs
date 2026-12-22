import assert from 'node:assert/strict'
import { loginStudent } from './e2e-support.mjs'

export async function checkHomework(browser, base, check) {
  const page = await browser.newPage({ viewport: { width: 1360, height: 880 }, locale: 'zh-CN', timezoneId: 'UTC' })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  page.setDefaultTimeout(6000)
  await loginStudent(page, base, 'homework@example.edu')
  await page.clock.setFixedTime(new Date('2026-12-22T08:00:00+08:00'))
  await page.goto(base)
  const catalog = async () => (await page.request.get(base + '/api/catalog')).json()
  const click = name => page.getByRole('button', { name, exact: true }).click()
  const list = page.getByRole('region', { name: '截止清单' })
  const dialog = page.getByRole('dialog')
  const notice = page.getByLabel('通知原文（选填）')
  const done = page.getByLabel('标记完成：迭代验收报告')
  const status = page.getByLabel('按完成状态筛选')
  const screenshot = name => page.screenshot({ path: 'test-results/homework-' + name + '.png' })
  const fill = async () => {
    await click('添加作业')
    await page.getByLabel('新课程名称').fill('软件工程')
    await page.getByLabel('新课程编号').fill('se')
    await notice.fill('作业名称：迭代验收报告\n开放时间：2026-12-16 08:00\n截止时间：2026-12-22 23:59\n提交方式：上传 PDF\n具体要求：列出验收条件和一条失败用例。')
    await click('按通知重新填写')
    assert.equal(await page.getByLabel('截止时间（北京时间）').inputValue(), '2026-12-22T23:59')
    await click('预览并核对')
  }
  await check('空库粘贴通知，核对时取消不建课、不保存', async () => {
    await fill()
    await dialog.getByText('2026-12-22 23:59', { exact: true }).waitFor()
    await click('取消')
    assert.equal((await catalog()).courses.length, 0)
    assert.equal((await catalog()).deadlines.length, 0)
  })
  await check('确认入库，刷新可见，失败的勾选会还原，完成可撤销', async () => {
    await fill()
    await click('确认保存')
    await done.waitFor()
    await page.reload()
    await list.getByText('24 小时内截止').waitFor()
    await page.route('**/api/deadlines/*', route => route.fulfill({ status: 500, json: { error: '保存失败' } }))
    await done.click()
    await list.getByRole('alert').waitFor()
    assert.equal(await done.isChecked(), false)
    await page.unroute('**/api/deadlines/*')
    await done.click()
    await done.waitFor({ state: 'hidden' })
    await page.reload()
    await status.selectOption('done')
    await done.waitFor()
    assert.ok(await done.isChecked())
    await done.click()
    await done.waitFor({ state: 'hidden' })
    await status.selectOption('pending')
  })
  await check('变更先比对再保存，取消不改旧版，保留要求和历史', async () => {
    const revise = async () => {
      await click('更新作业')
      await notice.fill('截止时间：2026-12-24 18:00')
      await click('按通知重新填写')
      await click('预览并核对')
      await dialog.locator('del').filter({ hasText: /^2026-12-22 23:59$/ }).waitFor()
    }
    await revise()
    await screenshot('compare')
    await click('取消')
    assert.equal((await catalog()).deadlines[0].version, 1)
    await revise()
    await click('确认更新')
    await list.getByText('3 天内截止').waitFor()
    await list.getByText('查看变更历史').click()
    await list.getByText('v1 · 迭代验收报告').waitFor()
    assert.equal((await catalog()).deadlines[0].requirements, '列出验收条件和一条失败用例。')
    await list.getByText('查看变更历史').click()
  })
  await check('版本冲突保留草稿，重新核对后才更新', async () => {
    const [record] = (await catalog()).deadlines
    await click('更新作业')
    await page.getByLabel('具体要求', { exact: true }).fill('附测试数据')
    await click('预览并核对')
    const latest = { ...record, baseVersion: record.version, confirmed: true, submission: '现场提交' }
    assert.equal((await page.request.patch(base + '/api/homework/' + record.id, { data: latest })).status(), 200)
    await click('确认更新')
    await dialog.getByText(/其他窗口已更新/).waitFor()
    await dialog.locator('del').filter({ hasText: '现场提交' }).waitFor()
    await dialog.getByText('附测试数据').waitFor()
    assert.equal((await catalog()).deadlines[0].submission, '现场提交')
    await click('取消')
  })
  await check('采集截止与个人作业同屏，按课程筛选，窄屏无横向溢出', async () => {
    const source = { title: '实验课作业页', url: 'https://example.edu/report' }
    const imported = { course: { id: 'physics', name: '物理实验' }, deadlines: [{ title: '光学实验记录', due: '2026-12-22T09:00:00Z', source }] }
    assert.ok((await page.request.post(base + '/api/imports', { data: imported })).ok())
    const related = { course: { id: 'se', name: '软件工程' }, materials: [
      { title: '验收测试讲义', content: '测试从需求实例开始。', category: '讲义', source: { title: '讲义', url: 'https://example.edu/se' } },
    ] }
    assert.ok((await page.request.post(base + '/api/imports', { data: related })).ok())
    await page.reload()
    await done.waitFor()
    assert.deepEqual(await list.locator('h3').allTextContents(), ['光学实验记录', '迭代验收报告'])
    assert.equal(await list.getByRole('button', { name: '更新作业' }).count(), 1)
    await screenshot('dashboard')
    await list.getByText('查看要求、原文与同课资料').click()
    await list.getByRole('link', { name: /验收测试讲义/ }).waitFor()
    await page.getByLabel('按课程筛选').selectOption('se')
    assert.deepEqual(await list.locator('h3').allTextContents(), ['迭代验收报告'])
    await page.setViewportSize({ width: 390, height: 844 })
    await click('更新作业')
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1))
    await screenshot('mobile')
    await click('取消')
  })
  await check('已提交的导入项不算待办，个人作业仍可编辑，历史待办默认折叠', async () => {
    const data = { course: { id: 'se', name: '软件工程' }, deadlines: [
      { title: '已交报告', due: '2026-12-20T12:00:00+08:00', submissionStatus: 'submitted',
        source: { title: '报告', url: 'https://example.edu/submitted' } },
      { title: '历史任务', due: '2026-12-19T12:00:00+08:00', submissionStatus: 'pending',
        source: { title: '任务', url: 'https://example.edu/pending' } },
    ] }
    assert.ok((await page.request.post(base + '/api/imports', { data })).ok())
    await page.reload()
    await page.getByLabel('按课程筛选').selectOption('se')
    const past = list.locator('.deadline-group').filter({ hasText: '历史截止' })
    await past.getByText('历史截止 · 1 项').waitFor()
    assert.equal(await past.getAttribute('open'), null)
    assert.equal(await list.getByText('已交报告').count(), 0)
    assert.equal(await list.getByRole('button', { name: '更新作业' }).count(), 1)
    await status.selectOption('done')
    const locked = list.getByLabel('标记完成：已交报告')
    assert.ok(await locked.isChecked())
    assert.ok(await locked.isDisabled())
    await list.getByText('已提交', { exact: true }).waitFor()
  })
  assert.deepEqual(errors, [])
  await page.close()
}
