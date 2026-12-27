import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium, expect } from 'playwright/test'

const port = Number(process.env.KEJI_DEPLOY_TEST_PORT || 18922)
const origin = 'http://127.0.0.1:' + port
const work = await mkdtemp(path.join(tmpdir(), 'keji-deployment-'))
const python = process.env.KEJI_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('KEJI_')))
let server, browser
const errors = []
const password = randomUUID()
async function start() {
  const child = server = spawn(python, ['server/app.py', '--port', String(port), '--public-origin', origin,
    '--db', path.join(work,'courses.sqlite3')], { env, windowsHide:true })
  let log = ''
  child.stderr.on('data', chunk => { log += chunk })
  child.on('error', error => { log += error.message })
  for (let i=0; i<100; i++) {
    if (child.exitCode !== null || !child.pid) break
    if (child.stdout.readableLength) {
      const health = await (await fetch(origin+'/api/health')).json()
      assert.equal(health.mode, 'server')
      assert.equal(health.status, 'ok')
      assert.ok(health.build)
      return
    }
    await delay(100)
  }
  throw new Error('服务启动失败 ' + log)
}
async function stop() {
  if (server?.pid && server.exitCode === null && !server.signalCode) {
    const closed = once(server,'exit')
    server.kill()
    await closed
  }
}
async function student(email, register=true) {
  const page = await browser.newPage({ viewport:{width:1280,height:900} })
  page.setDefaultTimeout(8000)
  page.on('pageerror', e => errors.push(e.message))
  await page.goto(origin)
  if (register) await page.getByRole('button',{name:'还没有账号？去注册'}).click()
  await page.getByLabel('邮箱').fill(email)
  await page.getByLabel('密码').fill(password)
  await page.getByRole('button',{name:register ? '注册并登录' : '登录',exact:true}).click()
  await page.locator('.rail-foot .account').waitFor()
  return page
}
try {
  await mkdir('test-results',{recursive:true})
  await start()
  browser = await chromium.launch({headless:true})
  const a = await student('first@example.edu')
  await a.getByRole('button',{name:'导入课程文件',exact:true}).click()
  const choose = a.getByLabel('选择课程文件')
  await choose.setInputFiles({name:'invalid.json',mimeType:'application/json',buffer:Buffer.from('{')})
  await expect(a.getByRole('alert')).toContainText('有效的 JSON')
  const upload = a.waitForEvent('filechooser')
  await a.getByRole('button',{name:'选择文件',exact:true}).click()
  await (await upload).setFiles('examples/software-engineering.json')
  const confirm = a.getByRole('button',{name:'确认导入',exact:true})
  await expect(confirm).toBeVisible()
  const catalog = async page => (await page.request.get(origin+'/api/catalog')).json()
  assert.equal((await catalog(a)).courses.length,0)
  await confirm.click()
  await expect(a.getByText('课程已导入',{exact:true})).toBeVisible()
  await a.screenshot({path:'test-results/server-import.png'})
  await a.goto(origin+'/settings/ai')
  await expect(a.getByText('服务器暂未配置 AI')).toBeVisible()
  await expect(a.getByRole('button',{name:'配置',exact:true})).toHaveCount(0)
  console.log('PASS 注册、无效文件、预览后导入、AI 设置只读')
  const b = await student('second@example.edu')
  assert.equal((await catalog(b)).courses.length,0)
  await b.close()
  await a.close()
  await stop()
  await start()
  const again = await student('first@example.edu', false)
  assert.equal((await catalog(again)).courses[0].id,'example-software-engineering')
  await again.goto(origin+'/materials')
  await expect(again.getByRole('region',{name:'资料列表'})).toBeVisible()
  await again.getByRole('button',{name:'退出登录'}).click()
  await expect(again.getByRole('heading',{name:'登录课迹'})).toBeVisible()
  assert.equal((await again.request.get(origin+'/api/catalog')).status(),401)
  assert.deepEqual(errors,[])
  console.log('PASS 不同账号隔离、重启后新浏览器会话读取、退出后拒绝访问')
} finally {
  await browser?.close()
  await stop()
  await rm(work,{recursive:true,force:true})
}
