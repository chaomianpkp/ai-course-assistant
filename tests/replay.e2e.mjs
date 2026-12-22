import { checkRecordings } from './recording-flow.mjs'
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { createRequire } from 'node:module'
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { loginStudent } from './e2e-support.mjs'

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright')
const root = path.resolve(import.meta.dirname, '..')
await mkdir(path.join(root, 'test-results'), { recursive: true })
await mkdir(path.join(root, '.runtime'), { recursive: true })
const work = await mkdtemp(path.join(root, '.runtime', 'e2e-'))
const port = Number(process.env.KEJI_E2E_PORT || 8766)
const base = `http://127.0.0.1:${port}`
const python = process.env.KEJI_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
const model = createServer(async (req, res) => {
  const chunks = []
  for await (const part of req) chunks.push(part)
  const body = JSON.parse(Buffer.concat(chunks).toString())
  const content = body.messages?.[1]?.content
  const text = Array.isArray(content) ? content[0]?.text : content
  let cueId = 'c00001'
  try {
    const entries = JSON.parse(text)
    if (Array.isArray(entries) && entries[0]?.id) cueId = entries[0].id
  } catch { /* keep the default cue id */ }
  const payload = JSON.stringify({ choices: [{ message: { content: JSON.stringify({ chapters: [{ title: '可追溯关系', summary: '正常路径包括上传、预览、确认保存。', cueIds: [cueId] }] }) } }] })
  res.writeHead(200, { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload) })
  res.end(payload)
})
model.listen(0, '127.0.0.1')
await once(model, 'listening')
const server = spawn(python, ['server/app.py', '--port', String(port), '--db', path.join(work, 'test.sqlite3')], {
  cwd: root, windowsHide: true, stdio: 'pipe', env: { ...process.env, KEJI_AI_API_KEY: 'test-only', KEJI_AI_MODEL: 'replay-fixture', KEJI_AI_BASE_URL: `http://127.0.0.1:${model.address().port}/v1` },
})
let serverLog = ''
server.stdout.on('data', data => { serverLog += data })
server.stderr.on('data', data => { serverLog += data })
server.on('error', error => { serverLog += error.message })
let browser
const checks = [], errors = []
const check = async (name, fn) => { await fn(); checks.push(name); console.log(`PASS ${name}`) }
try {
  for (let i = 0; i < 60; i++) {
    if (server.exitCode !== null) throw new Error(serverLog)
    try { if ((await fetch(`${base}/api/health`)).ok) break } catch { }
    if (i === 59) throw new Error('Test server did not start: ' + serverLog)
    await delay(100)
  }
  browser = await chromium.launch({ headless: true, ...(process.env.KEJI_BROWSER_CHANNEL ? { channel: process.env.KEJI_BROWSER_CHANNEL } : {}) })
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN' })
  const page = await context.newPage()
  page.on('pageerror', error => errors.push(error.message))
  await loginStudent(page, base)
  const srt = await readFile(path.join(root, 'examples/replay-demo.srt'), 'utf8')
  await check('new import accepts a video only, and a saved transcript can be summarized', async () => {
    await page.goto(`${base}/replay`)
    assert.equal(await page.getByLabel('字幕内容（也可粘贴）').count(), 0)
    assert.equal(await page.getByRole('checkbox', { name: '视频画面' }).count(), 0)
    await page.getByLabel('选择视频文件').waitFor()
    const course = await page.request.post(`${base}/api/courses`, { data: { id: 'stage3-demo', name: '软件工程 · 合成演示课程' } })
    assert.equal(course.status(), 201)
    for (const id of ['empty', 'other']) {
      const created = await page.request.post(`${base}/api/courses`, { data: { id, name: id } })
      assert.equal(created.status(), 201)
    }
    const imported = await page.request.post(`${base}/api/replays`, { data: { courseId: 'stage3-demo', title: '需求、设计与测试的可追溯关系（合成示例）', filename: 'replay-demo.srt', content: srt } })
    assert.equal(imported.status(), 201)
    const other = await page.request.post(`${base}/api/replays`, { data: { courseId: 'other', title: '另一门课', filename: 'other.srt', content: srt } })
    assert.equal(other.status(), 201)
    await page.goto(`${base}/replay`)
    await page.getByLabel('按课程筛选').selectOption('stage3-demo')
    await page.getByRole('button', { name: '生成摘要', exact: true }).waitFor()
  })
  await check('student replay hides filenames and supports keyboard disclosure', async () => {
    assert.ok(!(await page.locator('main').innerText()).includes('replay-demo.srt'))
    const toggle = page.locator('.replay-import > summary')
    const initial = await toggle.evaluate(el => el.parentElement.open)
    await toggle.focus()
    await page.keyboard.press('Enter')
    assert.equal(await toggle.evaluate(el => el.parentElement.open), !initial)
    await page.keyboard.press('Space')
    assert.equal(await toggle.evaluate(el => el.parentElement.open), initial)
    assert.equal(await toggle.evaluate(el => getComputedStyle(el).listStyleType), 'none')
  })
  await check('asynchronous summary and real timestamp citation', async () => {
    await page.getByRole('button', { name: '生成摘要', exact: true }).click()
    await page.getByRole('heading', { name: '章节与知识点' }).waitFor()
    await page.locator('.citation-buttons button').first().click()
    await page.locator('.line.active').waitFor()
    const active = await page.locator('.line.active').textContent()
    assert.ok(active.length > 20)
    assert.equal((await (await page.request.get(`${base}/api/catalog`)).json()).tasks.length, 0)
  })
  const filter = page.getByLabel('按课程筛选')
  const edit = page.getByRole('button', { name: '编辑摘要', exact: true })
  const draft = page.locator('.edit-chapter textarea').first()
  await check('editing locks course switches until cancel; empty and populated courses remain accessible', async () => {
    await edit.click()
    await draft.fill('未保存的修改')
    await page.getByText('请先保存或取消编辑，再切换课程或导入回放。').waitFor()
    assert.ok(await filter.isDisabled())
    await page.getByRole('button', { name: '取消编辑' }).click()
    await filter.selectOption('empty')
    await page.locator('.replay-detail').waitFor({ state: 'detached' })
    await filter.selectOption('other')
    await page.locator('.replay-detail').getByRole('heading', { name: '另一门课', exact: true }).waitFor()
    await filter.selectOption('stage3-demo')
    await edit.waitFor()
    assert.ok(!(await page.locator('.summary-chapter').first().textContent()).includes('未保存的修改'))
  })
  await check('failed save retains the draft and course lock; retry creates a new version', async () => {
    await page.getByRole('button', { name: '编辑摘要', exact: true }).click()
    await page.locator('.edit-chapter textarea').first().fill('人工核对：正常路径包括上传、预览、确认保存。')
    await page.route('**/api/replays/*/summary', route => route.abort(), { times: 1 })
    await page.getByRole('button', { name: '保存为新版本' }).click()
    await page.getByRole('alert').filter({ hasText: '无法连接' }).waitFor()
    assert.equal(await draft.inputValue(), '人工核对：正常路径包括上传、预览、确认保存。')
    assert.ok(await filter.isDisabled())
    assert.ok(await page.getByRole('button', { name: '取消编辑' }).isEnabled())
    await page.getByRole('button', { name: '保存为新版本' }).click()
    await page.getByText('编辑已保存为新版本', { exact: false }).waitFor()
    assert.ok(await filter.isEnabled())
    const version = page.locator('.summary-version')
    assert.match(await version.locator('.badge').innerText(), /v2 · 人工编辑/)
    assert.match(await version.locator('.version-source').innerText(), /字幕/)
    assert.match(await version.locator('time').innerText(), /\d{2}:\d{2}/)
    assert.doesNotMatch(await page.locator('.replay-layout').innerText(), /个(来源)?片段|字幕覆盖到/)
    await page.route('**/api/replays/*/versions/1', route => route.abort())
    await page.getByLabel('摘要版本').selectOption('1')
    await page.getByRole('alert').filter({ hasText: '无法连接' }).waitFor()
    assert.equal(await page.getByLabel('摘要版本').inputValue(), '2')
    await page.unroute('**/api/replays/*/versions/1')
    await page.getByLabel('摘要版本').selectOption('1')
    await page.waitForFunction(() => document.querySelector('.summary-version .badge')?.textContent.trim().startsWith('v1 ·'))
    await page.waitForFunction(() => [...document.querySelectorAll('button')].find(b => b.textContent === '编辑摘要')?.disabled)
    assert.ok(!(await page.locator('.summary-chapter').first().textContent()).includes('人工核对：'))
    await page.getByLabel('摘要版本').selectOption('latest')
    await page.getByText('人工核对：正常路径包括上传、预览、确认保存。', { exact: true }).waitFor()
  })
  await check('download includes actual source excerpts', async () => {
    const downloadPromise = page.waitForEvent('download')
    await page.getByRole('button', { name: '导出摘要与引用' }).click()
    const download = await downloadPromise
    const target = path.join(work, download.suggestedFilename())
    await download.saveAs(target)
    const data = JSON.parse(await readFile(target, 'utf8'))
    assert.equal(data.version, 2)
    assert.ok(data.chapters[0].citations[0].text)
  })
  await check('confirmation creates one task and survives reload', async () => {
    await page.getByRole('button', { name: /^确认成学习任务/ }).click()
    await page.getByRole('button', { name: '已加入学习任务', exact: true }).waitFor()
    await page.reload()
    await page.getByRole('button', { name: '已加入学习任务', exact: true }).waitFor()
    assert.equal((await (await page.request.get(`${base}/api/catalog`)).json()).tasks.length, 1)
  })
  await page.screenshot({ path: path.join(root, 'test-results/replay-desktop.png'), fullPage: true })
  await check('dashboard completion and version backlink', async () => {
    await page.getByRole('button', { name: '回到看板', exact: true }).click()
    await page.getByRole('checkbox', { name: /^完成学习任务：/ }).check()
    await page.getByLabel('筛选学习任务').selectOption('done')
    await page.getByRole('checkbox', { name: /^完成学习任务：/ }).waitFor()
    await page.reload()
    await page.getByLabel('筛选学习任务').selectOption('done')
    assert.ok(await page.getByRole('checkbox', { name: /^完成学习任务：/ }).isChecked())
    await page.getByRole('button', { name: '返回确认时的回放摘要 →' }).click()
    await page.getByRole('heading', { name: '章节与知识点' }).waitFor()
    assert.equal(await page.getByLabel('摘要版本').inputValue(), '2')
  })
  await check('saving after task completion preserves its confirmed version and completion', async () => {
    const tasks = async () => (await (await page.request.get(`${base}/api/catalog`)).json()).tasks
    const before = await tasks()
    await page.getByLabel('摘要版本').selectOption('latest')
    await edit.click()
    await draft.fill('完成学习任务后继续修订摘要。')
    await page.getByRole('button', { name: '保存为新版本' }).click()
    await page.getByText('编辑已保存为新版本', { exact: false }).waitFor()
    await filter.selectOption('empty')
    await page.locator('.replay-detail').waitFor({ state: 'detached' })
    await filter.selectOption('stage3-demo')
    await page.getByText('完成学习任务后继续修订摘要。', { exact: true }).waitFor()
    assert.deepEqual(await tasks(), before)
  })
  await check('materials import, deduplication and course filtering', async () => {
    const source = { title: '合成演示资料', url: 'https://example.org/course/se', locator: '第三阶段' }
    const bundle = { course: { id: 'stage3-demo', name: '软件工程 · 合成演示课程' }, materials: [{ title: '迭代验收说明（合成示例）', category: '课程说明', content: '演示资料导入、字幕整理、确认学习任务。', source }], deadlines: [{ title: '第三阶段演示准备（示例）', due: '2026-11-19T09:00:00+08:00', source }], schedules: [{ title: '软件工程课程（示例）', weekday: 4, startTime: '09:00', endTime: '10:50', location: '示例教室', rawText: '周四 09:00-10:50 示例教室', source }] }
    const post = () => page.request.post(`${base}/api/imports`, { data: bundle })
    assert.equal((await (await post()).json()).inserted, 3)
    assert.equal((await (await post()).json()).unchanged, 3)
    await page.getByRole('button', { name: '资料收集', exact: false }).click()
    await page.getByRole('button', { name: '刷新导入结果' }).click()
    await page.getByLabel('搜索资料').fill('迭代验收')
    await page.getByRole('heading', { name: '迭代验收说明（合成示例）' }).waitFor()
    await page.getByRole('button', { name: '查看历史版本' }).click()
    await page.locator('.version-list details').waitFor()
  })
  await check('dashboard timetable and deadlines', async () => {
    await page.getByRole('button', { name: '课程看板', exact: false }).click()
    await page.getByRole('heading', { name: /星期四 09:00/ }).waitFor()
    const past = page.locator('.deadline-group > summary').filter({hasText:'历史截止'})
    if (await past.count()) await past.click()
    await page.getByRole('heading', { name: '第三阶段演示准备（示例）' }).waitFor()
    await page.getByLabel('筛选学习任务').selectOption('all')
    await page.screenshot({ path: path.join(root, 'test-results/dashboard-desktop.png'), fullPage: true })
  })
  await check('768px layout and deep-link refresh', async () => {
    await page.setViewportSize({ width: 768, height: 1024 })
    await page.getByRole('button', { name: '整理课程回放', exact: true }).click()
    await page.getByRole('heading', { name: '章节与知识点' }).waitFor()
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    await page.screenshot({ path: path.join(root, 'test-results/replay-768.png'), fullPage: true })
    await page.reload()
    await page.getByRole('heading', { name: '章节与知识点' }).waitFor()
    await page.goto(`${base}/test/hello`)
    await page.getByRole('heading', { name: '没有这个页面', exact: true }).waitFor()
    await page.goto(`${base}/demo/replay`)
    await page.getByRole('heading', { name: '没有这个页面', exact: true }).waitFor()
  })
  await checkRecordings(browser, base, check)
  await check('no browser exceptions', async () => assert.deepEqual(errors, []))
  await writeFile(path.join(root, 'test-results/e2e-report.json'), JSON.stringify({ browser: await browser.version(), checks, passed: checks.length, errors }, null, 2))
} catch (error) {
  await writeFile(path.join(root, 'test-results/e2e-failure.txt'), String(error.stack) + '\n' + serverLog)
  console.error(error)
  process.exitCode = 1
} finally {
  await browser?.close()
  server.kill()
  model.close()
}
