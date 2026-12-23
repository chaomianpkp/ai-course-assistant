import { checkStudy } from './study-flow.mjs'
import { checkAgent } from './agent-flow.mjs'
import { loginStudent } from './e2e-support.mjs'
import { checkHomework } from './homework-flow.mjs'
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createRequire } from 'node:module'
import { mkdir, mkdtemp, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright')
const root = path.resolve(import.meta.dirname, '..')
await mkdir(path.join(root, 'test-results'), { recursive: true })
await mkdir(path.join(root, '.runtime'), { recursive: true })
const work = await mkdtemp(path.join(root, '.runtime', 'auth-e2e-'))
const port = Number(process.env.KEJI_AUTH_E2E_PORT || 8768)
const base = `http://127.0.0.1:${port}`
const python = process.env.KEJI_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
const server = spawn(python, ['server/app.py', '--port', String(port), '--db', path.join(work, 'test.sqlite3')], { cwd: root, windowsHide: true, stdio: 'pipe',
  env: { ...process.env, KEJI_AI_BASE_URL:'', KEJI_AI_API_KEY:'', KEJI_AI_MODEL:'' } })
let serverLog = ''
server.stdout.on('data', data => { serverLog += data })
server.stderr.on('data', data => { serverLog += data })
server.on('error', error => { serverLog += error.message })
const email = 'student@example.edu', password = 'keji-test-password'
const source = { title: '课程作业页', url: 'https://course.pku.edu.cn/coursework', locator: '第二次作业' }
const bundle = { course: { id: 'se', name: '软件工程' }, materials: [{ title: '第二次作业', category: '作业要求', content: '完成OOA分析与设计', source }], deadlines: [{ title: '第二次作业', due: '2026-11-24T23:59:00+08:00', source }] }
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
  const loginHeading = page.getByRole('heading', { name: '登录课迹' })
  const dashboard = page.getByRole('heading', { name: '课程看板' })
  const signIn = async () => {
    await page.getByLabel('邮箱').fill(email)
    await page.getByLabel('密码').fill(password)
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await dashboard.waitFor()
  }
  const stored = () => page.evaluate(() => JSON.stringify({ html: document.documentElement.outerHTML, local: { ...localStorage }, session: { ...sessionStorage } }))
  const courseListed = () => page.waitForFunction(() => document.querySelector('.course-select').textContent.includes('软件工程'))

  await check('未登录只显示登录页，看不到导航和课程', async () => {
    await page.goto(`${base}/`)
    await loginHeading.waitFor()
    assert.equal(await page.getByRole('button', { name: /课程看板/ }).count(), 0)
    assert.equal(await page.locator('.rail-foot').count(), 0)
    assert.equal((await page.request.get(`${base}/api/catalog`)).status(), 401)
    await page.screenshot({ path: path.join(root, 'test-results/login-desktop.png'), fullPage: true })
  })

  const help = page.getByRole('dialog', {name:'使用帮助'})
  const closeHelp = async () => {
    await help.getByRole('button', {name:'关闭帮助'}).click()
    await help.waitFor({state:'detached'})
  }
  await check('登录帮助支持键盘关闭，保留输入且不显示课程跳转', async () => {
    await page.getByLabel('邮箱').fill(email)
    const button = page.getByRole('button',{name:'登录帮助'})
    await button.click()
    await help.getByRole('heading', {name:'登录自己的课迹账号'}).waitFor()
    await help.getByRole('button', {name:'导入教学网'}).click()
    assert.equal(await help.getByRole('button', {name:/去导入教学网/}).count(), 0)
    await page.keyboard.press('Escape')
    await help.waitFor({state:'detached'})
    assert.equal(await page.getByLabel('邮箱').inputValue(), email)
    assert.ok(await button.evaluate(el => el === document.activeElement))
  })

  await check('注册后直接登录，侧栏显示当前学生，刷新后仍在', async () => {
    await page.getByRole('button', { name: '还没有账号？去注册' }).click()
    await page.getByRole('heading', { name: '注册课迹账号' }).waitFor()
    await page.getByLabel('邮箱').fill(email)
    await page.getByLabel('密码').fill(password)
    await page.getByRole('button', { name: '注册并登录' }).click()
    await dashboard.waitFor()
    assert.equal(await page.locator('.rail-foot .account').textContent(), email)
    await page.screenshot({ path: path.join(root, 'test-results/dashboard-account-desktop.png'), fullPage: true })
    await page.getByRole('heading', { name:'先添加一门课' }).waitFor()
    await page.getByRole('button', { name:'导入教学网课程' }).click()
    const importer = page.getByRole('region', {name:'教学网导入'})
    await importer.getByRole('link',{name:/打开教学网/}).waitFor()
    assert.ok(!await importer.getByText('复制导入连接码').isVisible())
    await importer.getByText('无法自动连接？手动配对').click()
    await importer.getByRole('button', {name:'复制导入连接码'}).waitFor()
    assert.equal(await importer.locator('details strong').textContent(), String(port))
    await importer.getByText('无法自动连接？手动配对').click()
    await page.getByRole('button', { name:'课程看板' }).click()
    await page.reload()
    await dashboard.waitFor()
    assert.equal(await page.locator('.rail-foot .account').textContent(), email)
    assert.ok(!(await stored()).includes(password))
    const cookie = (await context.cookies()).find(item => item.name === 'keji_session')
    assert.ok(cookie?.httpOnly && cookie.sameSite === 'Lax' && !cookie.value.includes(password))
  })

  await check('教学网密码加密保存，取消、替换和忘记均不回显，存储失败不提交', async () => {
    await page.getByRole('button',{name:'导入教学网课程'}).click()
    const settings = page.getByRole('button',{name:'教学网登录设置',exact:true})
    const dialog = page.getByRole('dialog',{name:'教学网登录设置'})
    const id = dialog.getByLabel('学号',{exact:true})
    const secret = dialog.getByLabel('教学网密码',{exact:true})
    const save = dialog.getByRole('button',{name:'加密保存'})
    const sample = 'test-' + Math.random()
    const calls = []
    page.on('request', req => {
      if (req.url() === base+'/api/settings/teaching') calls.push(req.postDataJSON())
    })
    await settings.click()
    await id.fill('not-digits')
    await secret.fill(sample)
    await save.click()
    await dialog.getByRole('alert').waitFor()
    await page.keyboard.press('Escape')
    await dialog.waitFor({state:'hidden'})
    await settings.click()
    assert.equal(await secret.inputValue(),'')
    await page.setViewportSize({width:390,height:844})
    assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth))
    await page.screenshot({path:path.join(root,'test-results/teaching-login.png')})
    await id.fill('0001234567')
    await secret.fill(sample)
    await save.click()
    await dialog.waitFor({state:'hidden'})
    await page.getByText(/账号已加密保存/).waitFor()
    const payload = calls.find(row => row.action === 'save')
    assert.ok(payload.sealed && !JSON.stringify(calls).includes(sample) && !JSON.stringify(calls).includes('0001234567'))
    assert.ok(!(await stored()).includes(sample))
    await page.reload()
    await settings.click()
    await dialog.getByText('已加密保存校园卡账号').waitFor()
    assert.equal(await secret.count(),0)
    await dialog.getByRole('button',{name:'更换账号或密码'}).click()
    assert.equal(await secret.inputValue(),'')
    await id.fill('0001234568')
    await secret.fill(sample+'2')
    await save.click()
    await dialog.waitFor({state:'hidden'})
    assert.notEqual(calls.filter(row=>row.action==='save').at(-1).keyId,payload.keyId)
    await settings.click()
    await dialog.getByRole('button',{name:'忘记账号'}).click()
    await dialog.getByRole('button',{name:'取消'}).click()
    await settings.click()
    await dialog.getByRole('button',{name:'忘记账号'}).click()
    await dialog.getByRole('button',{name:'确认忘记'}).click()
    await page.getByText(/课迹已忘记教学网账号/).waitFor()
    await settings.click()
    await id.fill('0001234567')
    await secret.fill(sample)
    await page.evaluate(() => { IDBFactory.prototype.open = () => { throw new Error('blocked') } })
    await save.click()
    await dialog.getByText(/无法加密保存/).waitFor()
    assert.equal(calls.filter(row=>row.action==='save').length,2)
    await dialog.getByRole('button',{name:'取消'}).click()
    await page.setViewportSize({width:1440,height:1000})
    await page.reload()
    await page.getByRole('button',{name:'课程看板'}).click()
    await dashboard.waitFor()
  })

  await check('新手可搜索帮助、展开匹配问题、清空无结果的搜索并进入导入页', async () => {
    await page.getByRole('button',{name:'帮助',exact:true}).click()
    await help.getByRole('heading',{name:'先添加一门课'}).waitFor()
    const search = help.getByRole('searchbox')
    await search.fill('备考')
    await help.getByText('让课程助手带着资料回答').waitFor()
    await search.fill('连接码 无效')
    await help.getByText(/允许浏览器写入剪贴板/).waitFor()
    await search.fill('没有相关内容-404')
    await help.getByText('没有找到相关帮助').waitFor()
    await help.getByRole('button',{name:'查看全部主题'}).click()
    await help.getByRole('button',{name:'导入教学网',exact:true}).click()
    await page.screenshot({path:path.join(root,'test-results/help-desktop.png')})
    await help.getByRole('button',{name:/去导入教学网课程/}).click()
    await page.getByRole('link',{name:/打开教学网/}).waitFor()
    await page.getByRole('button',{name:/首次安装与导入排错/}).click()
    await help.getByText('用 Chrome 同步一门课').waitFor()
    await closeHelp()
    await page.getByRole('button',{name:'课程看板'}).click()
    await dashboard.waitFor()
  })

  await check('登录时能看到课程，退出后页面不再包含课程内容', async () => {
    assert.equal((await page.request.post(`${base}/api/imports`, { data: bundle })).status(), 200)
    await page.reload()
    await courseListed()
    await page.getByRole('button', { name: '退出登录' }).click()
    await loginHeading.waitFor()
    assert.ok(!(await stored()).includes('软件工程'))
    await page.reload()
    await loginHeading.waitFor()
    assert.ok(!(await stored()).includes('软件工程'))
    assert.equal((await page.request.get(`${base}/api/catalog`)).status(), 401)
  })

  await check('一个标签页退出后，其他已打开的标签页立即回到登录页', async () => {
    await signIn()
    const second = await context.newPage()
    second.on('pageerror', error => errors.push(error.message))
    await second.goto(`${base}/`)
    await second.getByRole('heading', { name: '课程看板' }).waitFor()
    await page.getByRole('button', { name: '退出登录' }).click()
    await loginHeading.waitFor()
    await second.getByRole('heading', { name: '登录课迹' }).waitFor()
    assert.ok(!(await second.content()).includes('软件工程'))
    await second.close()
  })

  await check('未登录标签页迟到的 401 不会把已登录的标签页踢下线', async () => {
    const second = await context.newPage()
    second.on('pageerror', error => errors.push(error.message))
    // The server answers 401 at once; hold that response until the other tab has finished signing in.
    let release
    const gate = new Promise(resolve => { release = resolve })
    await second.route('**/api/auth/me', async route => { const response = await route.fetch(); await gate; await route.fulfill({ response }) })
    const opening = second.goto(`${base}/`)
    await second.waitForRequest(request => request.url().endsWith('/api/auth/me'))
    await signIn()
    release()
    await opening
    await second.getByRole('heading', { name: '登录课迹' }).waitFor()
    await dashboard.waitFor()
    assert.equal(await page.locator('.rail-foot .account').textContent(), email)
    await second.close()
    await page.getByRole('button', { name: '退出登录' }).click()
    await loginHeading.waitFor()
  })

  await check('服务不可达时点退出不会假装已退出', async () => {
    await signIn()
    await page.route('**/api/auth/logout', route => route.abort())
    await page.getByRole('button', { name: '退出登录' }).click()
    await page.getByRole('alert').filter({ hasText: '退出失败' }).waitFor()
    assert.equal(await page.locator('.rail-foot .account').textContent(), email)
    await page.unroute('**/api/auth/logout')
    await page.getByRole('button', { name: '退出登录' }).click()
    await loginHeading.waitFor()
    assert.equal(await page.getByRole('alert').count(), 0)
  })

  await check('错误密码给出明确提示，不显示哈希或内部错误', async () => {
    const other = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN' })
    const guest = await other.newPage()
    guest.on('pageerror', error => errors.push(error.message))
    await guest.goto(`${base}/replay`)
    await guest.getByRole('heading', { name: '登录课迹' }).waitFor()
    await guest.getByLabel('邮箱').fill(email)
    await guest.getByLabel('密码').fill('wrong-password')
    await guest.getByRole('button', { name: '登录', exact: true }).click()
    const alert = guest.getByRole('alert')
    await alert.waitFor()
    assert.equal(await alert.textContent(), '邮箱或密码不正确')
    assert.ok(!(await guest.content()).includes('scrypt'))
    assert.equal(await guest.getByRole('heading', { name: '登录课迹' }).count(), 1)
    await other.close()
  })

  await check('重新登录后看到原有课程', async () => {
    await signIn()
    await courseListed()
  })

  await check('768 宽度下登录页和侧栏都可用', async () => {
    await page.getByRole('button', { name: '退出登录' }).click()
    await loginHeading.waitFor()
    await page.setViewportSize({ width: 768, height: 1024 })
    await page.screenshot({ path: path.join(root, 'test-results/login-768.png'), fullPage: true })
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    await signIn()
    await courseListed()
    assert.ok(await page.locator('.rail-foot .account').isVisible())
    assert.equal(await page.locator('.rail-foot .account').textContent(), email)
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    await page.screenshot({ path: path.join(root, 'test-results/dashboard-account-768.png'), fullPage: true })
  })

  await checkHomework(browser, base, check)
  await checkAgent(browser, base, check)
  await checkStudy(browser, base, check)
  await check('返回长资料列表还原搜索和位置，退出账号后不向下一位学生还原', async () => {
    const tab = await browser.newPage({ viewport: { width:1280, height:800 } })
    tab.setDefaultTimeout(6000)
    try {
      await loginStudent(tab, base, 'library@example.edu')
      const materials = Array.from({length:18}, (_,i) => ({
        title:'课程阅读 ' + i, category:'讲义', content:'阅读要求和课堂练习',
        source:{title:'讲义',url:'https://example.org/notes/' + i},
      }))
      const add = async name => {
        const result = await tab.request.post(base+'/api/imports', {data:{course:{name,id:'library'},materials}})
        assert.ok(result.ok())
      }
      await add('示例课甲')
      await tab.goto(base+'/materials')
      const input = tab.getByLabel('搜索资料')
      const click = name => tab.getByRole('button', {name,exact:true}).click()
      await input.fill('阅读 课堂')
      await tab.getByRole('button', {name:/加载更多/}).click()
      await tab.locator('.entry').last().scrollIntoViewIfNeeded()
      const y = await tab.evaluate(() => scrollY)
      assert.ok(y > 800)
      await click('课程看板')
      await tab.goBack()
      assert.equal(await input.inputValue(), '阅读 课堂')
      assert.equal(await tab.locator('.entry').count(), 18)
      await tab.waitForFunction(before => Math.abs(scrollY - before) < 4, y)
      await tab.goForward()
      await click('退出登录')
      await click('还没有账号？去注册')
      await tab.getByLabel('邮箱').fill('another-library@example.edu')
      await tab.getByLabel('密码').fill(password)
      await click('注册并登录')
      await tab.getByRole('heading',{name:'先添加一门课'}).waitFor()
      await add('示例课乙')
      await tab.goBack()
      await tab.getByRole('button',{name:'刷新导入结果'}).click()
      assert.equal(await input.inputValue(), '')
      assert.equal(await tab.locator('.entry').count(), 12)
    } finally { await tab.close() }
  })
  await check('no browser exceptions', async () => assert.deepEqual(errors, []))
  await writeFile(path.join(root, 'test-results/auth-e2e-report.json'), JSON.stringify({ browser: await browser.version(), checks, passed: checks.length, errors }, null, 2))
} catch (error) {
  await writeFile(path.join(root, 'test-results/auth-e2e-failure.txt'), String(error.stack) + '\n' + serverLog)
  console.error(error)
  process.exitCode = 1
} finally {
  await browser?.close()
  server.kill()
}
