// Standalone Chromium MV3 test. Never send fixtures to a real school service.
// The isolated test copy pre-grants the optional origin instead of accepting a browser prompt.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { cp, mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright'
import { loginStudent } from './e2e-support.mjs'

const port = Number(process.env.KEJI_CAMPUS_TEST_PORT || 8788)
const base = 'http://127.0.0.1:' + port
const auth = 'https://iaaa.pku.edu.cn/iaaa/oauth.jsp'
const entry = 'https://course.pku.edu.cn/webapps/bb-sso-BBLEARN/login.html'
await mkdir('.runtime',{recursive:true})
const work = await mkdtemp(path.resolve('.runtime/teaching-login-'))
const ext = path.join(work,'extension')
await cp('browser-extension',ext,{recursive:true})
const manifest = JSON.parse(await readFile(ext+'/manifest.json'))
manifest.host_permissions.push(...manifest.optional_host_permissions)
delete manifest.optional_host_permissions
await writeFile(ext+'/manifest.json',JSON.stringify(manifest))
// chrome.tabs.create can navigate before Playwright installs routing on a new tab.
const script = await readFile(ext+'/campus.js','utf8')
await writeFile(ext+'/campus.js', script.replace(entry,base+'/#campus-fixture'))
const server = spawn(process.env.KEJI_PYTHON || (process.platform === 'win32' ? 'python' : 'python3'),
  ['server/app.py','--port',String(port),'--db',work+'/test.db'])
let browser
try {
  for (let i=0; i<60; i++) {
    if (server.exitCode !== null) throw new Error('Test server failed to start')
    const health = await fetch(base+'/api/health').then(r=>r.json()).catch(()=>null)
    if (health?.pid === server.pid) break
    if (i === 59) throw new Error('Test server unavailable')
    await delay(100)
  }
  browser = await chromium.launchPersistentContext(work+'/profile', {headless:true,channel:'chromium',
    args:['--disable-extensions-except='+ext,'--load-extension='+ext,'--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']})
  const app = browser.pages()[0]
  let mode = 'normal'
  const events = []
  const fake = 'synthetic-' + Math.random()
  browser.on('page', page => page.on('pageerror', e=>events.push(e.message)))
  await browser.addInitScript(({url,auth})=>{
    if (location.href === url) setTimeout(()=>location.replace(auth),250)
  },{url:base+'/#campus-fixture',auth})
  await browser.route('**/*', async route => {
    const url = route.request().url()
    if (url.startsWith(base+'/') || url.startsWith('chrome-extension://')) return route.continue()
    if (url !== auth || route.request().method() !== 'GET') return route.abort()
    const user = mode === 'different' ? '0007654321' : mode.startsWith('prefill') ? '0001234567' : ''
    const existing = user || mode === 'unknown' ? 'fixture-old' : ''
    await route.fulfill({contentType:'text/html',body:`<form onsubmit="event.preventDefault();document.title='submitted'">
      <input type="hidden" id="appid" value="${mode === 'other' ? 'another' : 'blackboard'}">
      <input id="user_name" name="userName" value="${user}"><input type="password" id="password" value="${existing}">
      <input id="valid_code" ${mode.endsWith('challenge') ? '' : 'hidden'}>
      <input id="logon_button" type="submit"></form>`})
  })
  await loginStudent(app,base)
  await app.goto(base+'/materials?import=1')
  await app.getByRole('button',{name:'教学网登录设置'}).click()
  await app.getByLabel('学号',{exact:true}).fill('0001234567')
  await app.getByLabel('教学网密码',{exact:true}).fill(fake)
  await app.getByRole('button',{name:'加密保存'}).click()
  const open = app.getByRole('link',{name:/登录并打开教学网/})
  await open.waitFor({timeout:5000})
  assert.ok(!(await readFile(work+'/test.db')).includes(Buffer.from(fake)))
  for (mode of ['normal','challenge','other','prefill','prefill-challenge','different','unknown']) {
    const created = browser.waitForEvent('page',{predicate:p=>p.url().includes('/campus.html#'),timeout:6000})
    const target = browser.waitForEvent('page',{predicate:p=>p.url().startsWith(base),timeout:6000})
    await open.click()
    const assistant = await created
    const page = await target
    await page.waitForURL(auth,{timeout:5000})
    if (!assistant.isClosed()) await assistant.waitForEvent('close',{timeout:5000}).catch(async()=>{
      throw new Error('助手没有完成操作 ' + (await assistant.locator('#status').textContent()))
    })
    const untouched = ['different','unknown','other'].includes(mode)
    const original = mode === 'different' ? '0007654321' : ''
    assert.equal(await page.locator('#user_name').inputValue(),untouched ? original : '0001234567')
    const oldPassword = mode === 'other' ? '' : 'fixture-old'
    assert.ok((await page.locator('#password').inputValue()) === (untouched ? oldPassword : fake))
    assert.equal(await page.title(),!untouched && !mode.endsWith('challenge') ? 'submitted' : '')
    await page.close()
    console.log('PASS login fixture ' + mode)
  }
  assert.deepEqual(events,[])
} finally {
  await browser?.close()
  server.kill()
}
