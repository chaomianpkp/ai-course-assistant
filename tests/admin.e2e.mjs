import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdir, mkdtemp } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright')
const root = path.resolve(import.meta.dirname, '..')
const python = process.env.KEJI_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
const port = Number(process.env.KEJI_ADMIN_E2E_PORT || 8769)
const base = `http://127.0.0.1:${port}`
await mkdir('.runtime', { recursive: true })
await mkdir('test-results', { recursive: true })
const db = path.join(await mkdtemp(path.join(root, '.runtime', 'admin-')), 'test.sqlite3')
const owner = 'admin@example.edu'
const password = randomUUID()
const id = execFileSync(python, ['-c', `
import sys
from server.auth import Accounts
from server.repository import CourseRepository
accounts = Accounts(CourseRepository(sys.argv[1]))
password = sys.stdin.read()
for email in ['li@example.edu', 'chen@example.edu', 'wang@example.edu', sys.argv[2]]:
    user = accounts.register({'email': email, 'password': password})
print(user['id'])
`, db, owner], { input: password, encoding: 'utf8', cwd: root }).trim()
const server = spawn(python, ['server/app.py', '--port', String(port), '--db', db], {
  cwd: root, windowsHide: true, stdio: 'pipe',
  env: { ...process.env, KEJI_ADMIN_EMAIL: owner, KEJI_ADMIN_ID: id },
})
let browser
const button = (page, name) => page.getByRole('button', { name, exact: true })
  const source = { title: '课程作业页', url: 'https://course.pku.edu.cn/coursework', locator: '第二次作业' }
  const bundle = { course: { id: 'se', name: '软件工程' },
    materials: [{ title: '第二次作业', category: '作业要求', content: '完成OOA分析与设计', source }],
    deadlines: [{ title: '第二次作业', due: '2026-11-24T23:59:00+08:00', source }] }
async function login(page, email, secret) {
  await page.goto(base)
  await page.getByLabel('邮箱').fill(email)
  await page.getByLabel('密码').fill(secret)
  await button(page, '登录').click()
}
try {
  for (let i = 0; i < 80; i++) {
    if (server.exitCode !== null) throw new Error('管理测试服务启动失败')
    try { if ((await fetch(base + '/api/health')).ok) break } catch {}
    await delay(100)
  }
  browser = await chromium.launch({ headless: true, ...(process.env.KEJI_BROWSER_CHANNEL ? { channel: process.env.KEJI_BROWSER_CHANNEL } : {}) })
  const admin = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const student = await browser.newPage()
  const errors = []
  for (const page of [admin, student]) page.on('pageerror', error => errors.push(error.message))
  // Isolate clipboard writes from the developer's desktop.
  await admin.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async text => {
      if (!window.allowCopy) throw new Error('denied')
      window.copied = text
    } } })
  })
  await login(student, 'li@example.edu', password)
  await student.getByRole('heading', { name: '课程看板' }).waitFor()
  assert.equal((await student.request.post(base + '/api/imports', { data: bundle })).status(), 200)
  await student.goto(base + '/admin')
  await student.getByRole('heading', { name: '课程看板' }).waitFor()
  assert.equal(await student.getByText('用户管理').count(), 0)
  await login(admin, owner, password)
  const row = email => admin.getByRole('region', { name: '学生账号' }).getByRole('article', { name: email })
  const orphanRow = email => admin.getByRole('region', { name: '无主数据' }).getByRole('article', { name: email })
  await row('li@example.edu').waitFor()
  assert.equal(await admin.locator('article').count(), 3)
  await admin.screenshot({ path: 'test-results/admin-list.png' })
  await admin.getByLabel('搜索邮箱').fill('LI@')
  assert.equal(await admin.locator('article').count(), 1)
  await button(admin, '重置密码').click()
  await button(admin, '重置并复制临时密码').click()
  await admin.getByText(/无法复制/).waitFor()
  assert.equal((await student.request.get(base + '/api/auth/me')).status(), 200)
  await admin.evaluate(() => { window.allowCopy = true })
  await button(admin, '重置并复制临时密码').click()
  await admin.getByText(/临时密码已复制/).waitFor()
  const temporary = await admin.evaluate(() => window.copied)
  assert.ok(temporary && !(await admin.content()).includes(temporary))
  assert.equal((await student.request.get(base + '/api/auth/me')).status(), 401)
  await login(student, 'li@example.edu', temporary)
  await student.getByLabel('新密码').fill(randomUUID())
  await button(student, '保存并登录').click()
  await student.getByRole('heading', { name: '课程看板' }).waitFor()
  await button(row('li@example.edu'), '更改邮箱').click()
  await admin.getByLabel('新邮箱').fill('chen@example.edu')
  await button(admin, '保存邮箱').click()
  await admin.getByText('该邮箱已被使用').waitFor()
  await admin.getByLabel('新邮箱').fill('lin@example.edu')
  await button(admin, '保存邮箱').click()
  await row('lin@example.edu').waitFor()
  assert.equal((await student.request.get(base + '/api/auth/me')).status(), 401)
  await admin.setViewportSize({ width: 390, height: 844 })
  assert.ok(await admin.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await button(row('lin@example.edu'), '删除账号').click()
  assert.ok(await button(admin, '确认删除').isDisabled())
  const box = await admin.getByRole('dialog').boundingBox()
  assert.ok(Math.abs(box.x + box.width / 2 - 195) < 2)
  await admin.screenshot({ path: 'test-results/admin-confirm.png' })
  await admin.keyboard.press('Escape')
  await button(row('lin@example.edu'), '删除账号').click()
  await button(admin, '取消').click()
  await button(row('lin@example.edu'), '删除账号').click()
  await admin.getByLabel('输入该学生的邮箱确认删除').fill('lin@example.edu')
  assert.ok(await button(admin, '确认删除').isDisabled())
  await admin.getByRole('radio', { name: /保留/ }).check()
  await button(admin, '确认删除').click()
  await admin.getByText('学生账号已删除，课程数据保留在「无主数据」。').waitFor()
  await row('wang@example.edu').waitFor()
  assert.equal(await row('lin@example.edu').count(), 0)
  await orphanRow('lin@example.edu').waitFor()
  assert.match(await orphanRow('lin@example.edu').innerText(), /课程 1 · 资料 2/)
  await admin.screenshot({ path: 'test-results/admin-orphans.png' })
  await button(orphanRow('lin@example.edu'), '删除数据').click()
  await admin.getByLabel('输入该学生的邮箱确认删除').fill('lin@example.edu')
  await button(admin, '确认删除').click()
  await admin.getByText('无主数据已删除。').waitFor()
  await admin.getByText('暂无无主数据').waitFor()
  // 另一个学生选择一并删除：不留无主数据。
  assert.equal((await student.request.post(base + '/api/auth/login', { data: { email: 'wang@example.edu', password } })).status(), 200)
  assert.equal((await student.request.post(base + '/api/imports', { data: bundle })).status(), 200)
  await button(row('wang@example.edu'), '删除账号').click()
  await admin.getByLabel('输入该学生的邮箱确认删除').fill('wang@example.edu')
  await admin.getByRole('radio', { name: /一并删除/ }).check()
  await button(admin, '确认删除').click()
  await admin.getByText('学生账号及其课程数据已删除。').waitFor()
  await admin.getByText('暂无无主数据').waitFor()
  const long = 'a'.repeat(64) + '@example.edu'
  assert.equal((await student.request.post(base + '/api/auth/register', { data: { email: long, password } })).status(), 201)
  await admin.reload()
  await row(long).waitFor()
  assert.ok(await admin.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  assert.deepEqual(errors, [])
  console.log('PASS 管理员与学生权限、搜索、重置与强制改密、邮箱冲突、会话失效、删除时保留或删除数据、无主数据清除及窄屏布局')
} finally {
  await browser?.close()
  server.kill()
}
