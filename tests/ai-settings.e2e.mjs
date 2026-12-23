import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createRequire } from 'node:module'
import { createServer } from 'node:http'
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { loginStudent } from './e2e-support.mjs'

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright')
const root = path.resolve(import.meta.dirname, '..')
await mkdir(path.join(root, 'test-results'), { recursive: true })
await mkdir(path.join(root, '.runtime'), { recursive: true })
const work = await mkdtemp(path.join(root, '.runtime', 'ai-e2e-'))
const port = Number(process.env.KEJI_AI_E2E_PORT || 8767)
const base = `http://127.0.0.1:${port}`
const calls = []
const modelServer = createServer(async (req, res) => {
  const chunks = []
  for await (const chunk of req) chunks.push(chunk)
  const body = chunks.length ? JSON.parse(Buffer.concat(chunks)) : null
  calls.push({ method: req.method, path: req.url, body })
  res.setHeader('Content-Type', 'application/json')
  if (req.headers.authorization !== 'Bearer e2e-fake-key') { res.writeHead(401).end('{}'); return }
  if (req.url === '/v1/models') { res.end(JSON.stringify({ data: [{ id: 'summary-model' }] })); return }
  if (body?.model === 'simulate-error') { res.writeHead(429).end(JSON.stringify({ error: 'never show provider internals' })); return }
  if (req.url !== '/v1/chat/completions') { res.writeHead(404).end('{}'); return }
  const cues = JSON.parse(body.messages[1].content)
  if (cues.question) {
    const value = body.messages.length === 2 ? { tool:'list_courses', args:{} } : { answer:'设置页演示课程 [S1]' }
    res.end(JSON.stringify({ choices:[{message:{content:JSON.stringify(value)}}] }))
    return
  }
  const value = { chapters: [{ title: '需求与验收', summary: `模型归纳：${cues[0].text}`, cueIds: [body.model === 'bad-citation' ? 'invented' : cues[0].id] }] }
  res.end(JSON.stringify({ choices: [{ message: { content: JSON.stringify(value) } }] }))
})
await new Promise(resolve => modelServer.listen(0, '127.0.0.1', resolve))
const modelBase = `http://127.0.0.1:${modelServer.address().port}/v1`
const python = process.env.KEJI_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
const server = spawn(python, ['server/app.py', '--port', String(port), '--db', path.join(work, 'test.sqlite3')], {
  cwd: root, windowsHide: true, stdio: 'pipe',
  env: { ...process.env, KEJI_AI_BASE_URL: '', KEJI_AI_API_KEY: '', KEJI_AI_MODEL: '' },
})
let serverLog = '', browser
server.stdout.on('data', data => { serverLog += data })
server.stderr.on('data', data => { serverLog += data })
server.on('error', error => { serverLog += error.message })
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
  const context = await browser.newContext({ viewport: { width: 1440, height: 1100 }, locale: 'zh-CN' })
  const page = await context.newPage()
  page.on('pageerror', error => errors.push(error.message))
  const get = async endpoint => (await (await page.request.get(`${base}${endpoint}`)).json())
  await loginStudent(page, base)
  const { user } = await get('/api/auth/me')
  await page.goto(`${base}/settings/ai`)
  const profile = page.getByRole('dialog', {name:/Codex|Claude Code/})
  const directory = profile.getByLabel('配置目录')
  const codex = page.getByRole('region', {name:'Codex',exact:true})
  const claude = page.getByRole('region', {name:'Claude Code · cogai'})
  const clickProfile = name => profile.getByRole('button', {name,exact:true}).click()
  await check('首次配置在弹窗提示绑定本机账号，可原地重新载入', async () => {
    await codex.getByRole('button', {name:'配置',exact:true}).click()
    await profile.getByText('请先绑定本机账号').waitFor()
    assert.equal(await directory.count(), 0)
    await writeFile(path.join(work, 'agent-local.json'), JSON.stringify({userId:user.id, codex:'~/fake', 'claude-cogai':'~/fake2'}))
    await clickProfile('重新载入设置')
    await directory.waitFor()
    await clickProfile('关闭客户端配置')
    await profile.waitFor({state:'detached'})
  })
  await check('service overview separates configured clients from the current choice', async () => {
    await page.getByText('已配置 2 / 3').waitFor()
    await page.getByText('尚未选择').waitFor()
    assert.equal(await page.locator('.service.chosen').count(), 0)
    await page.setViewportSize({width:390,height:844})
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1))
    await page.setViewportSize({width:1440,height:1100})
  })
  await check('native clients explain tool scope in settings and the course assistant', async () => {
    const guide = page.getByText('本机账号与数据范围', {exact:true})
    await guide.click()
    await page.getByText(/原生客户端沿用所选账号的工具和权限设置/).waitFor()
    await guide.click()
    await page.getByRole('button', {name:/课程助手/}).click()
    const panel = page.getByRole('complementary', {name:'课程助手'})
    await panel.getByText(/客户端还可按自身权限使用文件、网络等工具/).waitFor()
    await panel.getByRole('button', {name:'收起'}).click()
  })
  await check('Codex 配置失败保留弹窗草稿，取消后可单独确认解除', async () => {
    const click = name => codex.getByRole('button', {name,exact:true}).click()
    assert.equal(await page.locator('#profile-settings').count(), 0)
    await click('修改配置')
    await directory.fill('~/.ssh')
    await clickProfile('验证并保存')
    await profile.getByRole('alert').waitFor()
    assert.equal(await directory.inputValue(), '~/.ssh')
    await page.screenshot({path:path.join(root,'test-results/codex-dialog-error.png')})
    await clickProfile('取消')
    await profile.waitFor({state:'detached'})
    assert.equal(await page.getByRole('alert').count(), 0)
    await click('解除配置')
    await clickProfile('取消')
    await click('解除配置')
    await clickProfile('确认解除')
    await page.getByText('已配置 1 / 3').waitFor()
    await page.reload()
    await click('配置')
    assert.equal(await directory.inputValue(),'~/.codex')
    await clickProfile('取消')
  })
  await check('Claude 移动端弹窗切换账号，Esc 放弃更改，模拟验证成功后更新卡片', async () => {
    await page.setViewportSize({width:390,height:844})
    const edit = claude.getByRole('button',{name:'修改配置'})
    const account = profile.getByLabel('Claude 账号',{exact:true})
    await edit.click()
    assert.equal(await account.inputValue(), 'claude-cogai')
    await page.screenshot({path:path.join(root,'test-results/claude-dialog-mobile.png')})
    assert.ok(await profile.evaluate(el => el.scrollWidth <= el.clientWidth + 1 && el.getBoundingClientRect().right <= window.innerWidth))
    await account.selectOption('claude')
    assert.equal(await directory.inputValue(),'~/.claude')
    await directory.fill('~/.claude-draft')
    await page.keyboard.press('Escape')
    await profile.waitFor({state:'detached'})
    assert.ok(await edit.evaluate(el => el === document.activeElement))
    await edit.click()
    assert.equal(await account.inputValue(), 'claude-cogai')
    await account.selectOption('claude')
    assert.equal(await directory.inputValue(),'~/.claude')
    await directory.fill('~/.claude-school')
    const before = await get('/api/settings/ai')
    let sent
    await page.route('**/api/settings/ai', route => {
      sent = route.request().postDataJSON()
      return route.fulfill({json:{...before, configured:[...before.configured,'claude'], directories:{...before.directories, claude:'~/.claude-school'}}})
    }, {times:1})
    await clickProfile('验证并保存')
    await profile.waitFor({state:'detached'})
    assert.deepEqual(sent, {provider:'claude',action:'configure',directory:'~/.claude-school',revision:before.revision})
    await page.getByText('~/.claude-school',{exact:true}).waitFor()
    await page.getByLabel('切换已配置的 Claude 账号').selectOption('claude-cogai')
    await claude.waitFor()
    await page.setViewportSize({width:1440,height:1100})
    await page.reload()
    await page.getByText('已配置 1 / 3').waitFor()
  })
  const dialog = page.getByRole('dialog', {name:'自定义 API'})
  const openApi = async name => {
    await page.getByRole('button', {name, exact:true}).click()
    await dialog.waitFor()
  }
  const cancelApi = async () => {
    await dialog.getByRole('button', {name:'取消', exact:true}).click()
    await dialog.waitFor({state:'detached'})
  }
  await check('API 配置默认不挂载，取消、关闭和 Esc 放弃草稿并归还焦点', async () => {
    assert.equal(await page.locator('#api-settings').count(), 0)
    await openApi('配置 API')
    await dialog.getByLabel('API Key', {exact:true}).fill('discard-me')
    await dialog.getByLabel('模型 ID', {exact:true}).fill('discard-me')
    await cancelApi()
    const trigger = page.getByRole('button', {name:'配置 API', exact:true})
    assert.ok(await trigger.evaluate(el => el === document.activeElement))
    await openApi('配置 API')
    assert.equal(await dialog.getByLabel('模型 ID', {exact:true}).inputValue(), '')
    assert.equal(await dialog.getByLabel('API Key', {exact:true}).inputValue(), '')
    await page.screenshot({path:path.join(root, 'test-results/api-dialog-desktop.png')})
    await dialog.getByLabel('模型 ID', {exact:true}).fill('not-saved')
    await dialog.getByText('管理已保存的设置').click()
    await dialog.getByRole('button', {name:'重新载入设置'}).click()
    await page.waitForFunction(() => document.querySelector('#api-settings input[list]')?.value === '')
    await page.keyboard.press('Escape')
    await dialog.waitFor({state:'detached'})
    assert.equal(await page.locator('#api-settings').count(), 0)
    await page.setViewportSize({width:390,height:844})
    await openApi('配置 API')
    assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().bottom <= innerHeight))
    assert.ok(await dialog.locator('.api-body').evaluate(el => el.scrollWidth <= el.clientWidth))
    await page.screenshot({path:path.join(root, 'test-results/api-dialog-mobile.png')})
    await dialog.getByRole('button', {name:'关闭 API 配置'}).click()
    await dialog.waitFor({state:'detached'})
    assert.equal((await get('/api/settings/ai')).enabled, false)
    await page.setViewportSize({width:1440,height:1100})
  })
  await check('settings load and optional model discovery with full endpoint', async () => {
    await openApi('配置 API')
    await page.getByLabel('API 地址', { exact: true }).fill(`${modelBase}/chat/completions`)
    await page.getByLabel('API Key', { exact: true }).fill('e2e-fake-key')
    await page.getByRole('button', { name: '读取模型列表（可选）' }).click()
    await page.getByText('已读取 1 个模型 ID', { exact: false }).waitFor()
    assert.equal(await page.locator('#ai-model-list option').first().getAttribute('value'), 'summary-model')
    assert.equal(calls[0].path, '/v1/models')
  })
  await check('probe validates summary but does not save or create tasks', async () => {
    await page.getByLabel('模型 ID', { exact: true }).fill('summary-model')
    await page.getByRole('button', { name: '测试连接与摘要', exact: true }).click()
    await page.getByRole('heading', { name: '连接测试通过', exact: true }).waitFor()
    assert.equal((await get('/api/settings/ai')).enabled, false)
    assert.equal((await get('/api/catalog')).tasks.length, 0)
    assert.equal((await get('/api/catalog')).replays.length, 0)
    assert.equal(JSON.parse(calls[1].body.messages[1].content).length, 2)
  })
  await check('saved settings activate immediately and key never returns', async () => {
    await page.getByRole('button', { name: '保存并启用', exact: true }).click()
    await page.getByText('设置已保存并立即生效', { exact: false }).waitFor()
    assert.ok((await get('/api/capabilities')).aiConfigured)
    assert.equal(await page.locator('#api-settings').count(), 0)
    await openApi('编辑配置')
    assert.equal(await dialog.getByLabel('API Key', { exact: true }).inputValue(), '')
    assert.equal(await dialog.getByLabel('模型 ID', {exact:true}).inputValue(), 'summary-model')
    await cancelApi()
    assert.equal((await get('/api/settings/ai')).baseUrl, modelBase)
    assert.ok(!JSON.stringify(await get('/api/settings/ai')).includes('e2e-fake-key'))
    await page.reload()
    await page.getByText('已配置 2 / 3').waitFor()
    await page.locator('.service.chosen').getByText('自定义 API').waitFor()
    assert.equal(await page.locator('#api-settings').count(), 0)
    await openApi('编辑配置')
    assert.equal(await dialog.getByLabel('API Key', { exact: true }).inputValue(), '')
    assert.equal(await dialog.getByLabel('模型 ID', {exact:true}).inputValue(), 'summary-model')
    await cancelApi()
    assert.ok(!(await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }))).includes('e2e-fake-key'))
    await page.screenshot({ path: path.join(root, 'test-results/ai-settings-desktop.png'), fullPage: true })
  })
  await check('configured model generates replay summary with source and no implicit confirmation', async () => {
    const srt = await readFile(path.join(root, 'examples/replay-demo.srt'), 'utf8')
    const course = await page.request.post(`${base}/api/courses`, { data: { id: 'ai-demo', name: '设置页演示课程' } })
    assert.equal(course.status(), 201)
    await page.reload()
    await page.getByRole('button', { name:/课程助手/ }).click()
    const panel = page.getByRole('complementary',{ name:'课程助手' })
    await panel.getByLabel('授权课程').selectOption('ai-demo')
    await panel.getByRole('button',{name:'一键连接 自定义 API'}).waitFor()
    assert.equal(await panel.getByText(/客户端还可按自身权限/).count(), 0)
    await panel.getByRole('button',{name:'一键连接 自定义 API'}).click()
    await panel.getByLabel('提问',{exact:true}).fill('课程叫什么？')
    await panel.getByRole('button',{name:'发送',exact:true}).click()
    await panel.getByText('设置页演示课程 [S1]',{exact:true}).waitFor({timeout:8000})
    await panel.getByRole('button',{name:'结束会话'}).click()
    await panel.getByRole('button',{name:'确认清空'}).click()
    await panel.getByRole('button',{name:'收起'}).click()
    const imported = await page.request.post(`${base}/api/replays`, { data: {
      courseId: 'ai-demo', title: '需求、设计与测试的可追溯关系（合成示例）', filename: 'replay-demo.srt', content: srt,
    } })
    assert.equal(imported.status(), 201)
    // The settings page already holds the catalog from before this import. Its replay link only changes the address.
    await page.reload()
    await page.getByRole('button', { name: '前往回放整理 →' }).click()
    await page.getByRole('button', { name: '生成摘要', exact: true }).waitFor()
    await page.getByLabel('整理方式').selectOption('ai')
    await page.getByRole('button', { name: '生成摘要', exact: true }).click()
    await page.getByRole('heading', { name: '章节与知识点' }).waitFor()
    await page.getByText('需求与验收', { exact: true }).waitFor()
    await page.locator('.citation-buttons button').first().click()
    await page.locator('.line.active').waitFor()
    assert.equal((await get('/api/catalog')).tasks.length, 0)
  })
  await check('failed model request retains last summary and reports actual failure', async () => {
    await page.getByRole('button', { name: '管理 AI 服务 →' }).click()
    await openApi('编辑配置')
    await page.getByLabel('模型 ID', { exact: true }).fill('simulate-error')
    await page.getByRole('button', { name: '测试连接与摘要', exact: true }).click()
    await page.getByRole('alert').filter({ hasText: 'HTTP 429' }).waitFor()
    assert.equal((await get('/api/settings/ai')).model, 'summary-model')
    await page.getByRole('button', { name: '保存并启用', exact: true }).click()
    await page.getByText('设置已保存并立即生效', { exact: false }).waitFor()
    await page.getByRole('button', { name: '前往回放整理 →' }).click()
    await page.getByLabel('整理方式').selectOption('ai')
    await page.getByRole('button', { name: '重新生成新版本', exact: true }).click()
    await page.getByRole('status').filter({ hasText: 'HTTP 429' }).waitFor()
    await page.getByText('需求与验收', { exact: true }).waitFor()
    const replay = (await get('/api/replays')).replays[0]
    assert.equal((await get(`/api/replays/${replay.id}`)).versions.length, 1)
  })
  await check('invalid source IDs rejected during connection test', async () => {
    await page.getByRole('button', { name: '管理 AI 服务 →' }).click()
    await openApi('编辑配置')
    await page.getByLabel('模型 ID', { exact: true }).fill('bad-citation')
    await page.getByRole('button', { name: '测试连接与摘要', exact: true }).click()
    await page.getByRole('alert').filter({ hasText: '实际存在的字幕' }).waitFor()
    assert.equal((await get('/api/settings/ai')).model, 'simulate-error')
  })
  await check('disable clears saved key and restores offline-only choice', async () => {
    await dialog.getByText('管理已保存的设置').click()
    await page.getByRole('button', { name: '停用并清除自定义 API', exact: true }).click()
    await page.getByText('自定义 API 已停用，本机保存的密钥已清除', { exact: false }).waitFor()
    assert.ok(!(await readFile(path.join(work, 'ai-config.json'), 'utf8')).includes('e2e-fake-key'))
    // Hold the real detail request until navigation has finished, reproducing the PR race on every runner.
    const detailPath = /\/api\/replays\/[0-9a-f]{24}$/
    let releaseDetail
    const gate = new Promise(resolve => { releaseDetail = resolve })
    await page.route(detailPath, async route => { await gate; await route.continue() })
    try {
      const [capabilities] = await Promise.all([
        page.waitForResponse(`${base}/api/capabilities`),
        page.waitForRequest(detailPath),
        page.getByRole('button', { name: '前往回放整理 →' }).click(),
      ])
      assert.equal((await capabilities.json()).aiConfigured, false)
      await page.getByRole('heading', { name: '回放整理' }).waitFor()
    } finally { releaseDetail() }
    await page.getByText('需求与验收', { exact: true }).waitFor()
    await page.unroute(detailPath)
    const method = page.getByLabel('整理方式', { exact: true })
    assert.equal(await method.inputValue(), '')
    assert.deepEqual(await method.locator('option').allTextContents(), ['请先配置模型'])
    // The failed request above leaves job.status === 'failed', so the control reads 重试整理 while it stays disabled.
    assert.equal(await page.getByRole('button', { name: '重试整理', exact: true }).isDisabled(), true)
  })
  await check('settings tutorial on narrow screen and no browser exceptions', async () => {
    await page.getByRole('button', { name: '配置 AI 服务 →' }).click()
    await page.setViewportSize({ width: 768, height: 1024 })
    await openApi('配置 API')
    await dialog.getByText('连接失败如何处理？', { exact: true }).click()
    await page.getByText('401/403：', { exact: false }).waitFor()
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    await cancelApi()
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.screenshot({ path: path.join(root, 'test-results/ai-settings-768.png'), fullPage: true })
    assert.deepEqual(errors, [])
  })
  await writeFile(path.join(root, 'test-results/ai-e2e-report.json'), JSON.stringify({ browser: await browser.version(), passed: checks.length, checks, errors, provider: 'local HTTP protocol fixture; no external AI' }, null, 2))
} catch (error) {
  await writeFile(path.join(root, 'test-results/ai-e2e-failure.txt'), String(error.stack) + '\n' + serverLog)
  console.error(error)
  process.exitCode = 1
} finally {
  await browser?.close()
  server.kill()
  await new Promise(resolve => modelServer.close(resolve))
}
