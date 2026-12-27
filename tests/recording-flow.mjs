import assert from 'node:assert/strict'
import { createCipheriv } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import { expect } from 'playwright/test'
import { loginStudent } from './e2e-support.mjs'

// Exercise both real origin checks and the extension's DOM code without contacting PKU.
export async function checkRecordings(chromium, browser, base, check) {
  const ext = path.resolve('browser-extension')
  const context = await chromium.launchPersistentContext('', {
    channel:'chromium', headless:true, viewport:{width:390,height:844},
    args:['--disable-extensions-except='+ext, '--load-extension='+ext, '--no-proxy-server',
      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'],
  })
  const page = context.pages()[0]
  const worker = context.serviceWorkers()[0] || await context.waitForEvent('serviceworker', {timeout:10000})
  const tabs = () => worker.evaluate(async () => (await chrome.tabs.query({})).map(t =>
    ({id:t.id, active:t.active, muted:t.mutedInfo.muted})))
  const [original] = await tabs()
  await worker.evaluate(() => {
    globalThis.activated = []
    chrome.tabs.onActivated.addListener(({tabId}) => globalThis.activated.push(tabId))
  })
  const site = 'https://course.pku.edu.cn'
  const player = 'https://onlineroomse.pku.edu.cn'
  const entry = 'https://yjapise.pku.edu.cn/casapi/index.php'
  const root = site + '/webapps/bb-streammedia-hqy-BBLEARN/'
  const media = 'https://resourcese.pku.edu.cn'
  let mediaRequests = 0, available = false, hls = '', holdSegment = false, expired = false
  const hlsRequests = []
  const selectedTitle = () => hls || '第三讲'
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  const file = await readFile('examples/voice-demo.mp4')
  const ts = await readFile('tests/voice-demo.ts')
  // Encrypt the way the player's HLS stream is, with the media sequence number as the IV.
  const hlsKey = Buffer.alloc(16, 7), firstSequence = 5
  const cut = Math.ceil(ts.length / 188 / 3) * 188
  const segments = [0, 1, 2].map(i => {
    const iv = Buffer.alloc(16)
    iv.writeUInt32BE(firstSequence + i, 12)
    const cipher = createCipheriv('aes-128-cbc', hlsKey, iv)
    return Buffer.concat([cipher.update(ts.subarray(i * cut, (i + 1) * cut)), cipher.final()])
  })
  const playlist = '#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXT-X-MEDIA-SEQUENCE:' + firstSequence +
    '\n#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\n' + segments.map((_, i) => `#EXTINF:3,\n${i}.ts\n`).join('') + '#EXT-X-ENDLIST\n'
  const real = process.env.KEJI_REAL_SPEECH_TEST === '1'
  const lesson = {title:'第三讲',time:'2026-10-13 13:00:00'}
  const lessonPage = `<div id="breadcrumbs"><a href="/courseMain?course_id=_42_1">测试课程</a></div>
    <div id="content"><table><tr><th>名称</th><th>时间</th><th>教师</th><th>操作</th></tr>
    <tr><th>第一讲</th><td>2026-09-10 08:00:00</td><td>教师</td><td><a href="playVideo.action?token=first">观看</a></td></tr>
    <tr><th>第二讲</th><td>2026-09-17 08:00:00</td><td>教师</td><td><a href="playVideo.action?token=second">观看</a></td></tr>
    <tr><th>第四讲</th><td>2026-10-14 08:00:00</td><td>教师</td><td><a href="playVideo.action?token=fourth">观看</a></td></tr>
    <tr><th>第三讲</th><td>${lesson.time}</td><td>教师</td><td><a href="playVideo.action?token=fixture">观看</a></td></tr></table></div>`
  try {
    await loginStudent(page, base, 'recordings@example.edu')
    await context.route('https://**/*', async route => {
      const url = new URL(route.request().url())
      const html = body => route.fulfill({contentType:'text/html; charset=utf-8',body})
      if (url.href.startsWith(root+'videoList.action')) return html(lessonPage)
      if (url.href.startsWith(root+'playVideo.action')) return html(`<iframe src="${entry}?test=1"></iframe>`)
      if (url.href === entry+'?test=1') return html(`<script>location.replace("${player}/player")</script>`)
      if (url.origin === player && url.pathname === '/player') {
        if (hls) return html(`<title>北大播放器</title><video></video><script>
          const xhr = new XMLHttpRequest()
          xhr.open('GET', '/get-sub-info-by-auth-data')
          setTimeout(() => xhr.send(), 100)</script>`)
        return html('<title>测试课程第三讲</title>' + (available ? '<a href="/sample.mp4" download>下载回放</a>' :
          '<button>下载客户端</button><video preload="none" src="blob:https://onlineroomse.pku.edu.cn/example"></video>'))
      }
      if (url.origin === player && url.pathname === '/sample.mp4') {
        mediaRequests++
        return route.fulfill({contentType:'video/mp4',body:file})
      }
      if (url.origin === player && url.pathname === '/get-sub-info-by-auth-data') {
        return route.fulfill({json:{list:[{title:'测试课程', sub_title:hls, lecturer_name:'教师',
          sub_content:JSON.stringify({save_playback:{is_m3u8:'yes', contents:[{preview:media+'/lesson/index.m3u8?sign=temporary'}]}})}]}})
      }
      if (url.origin === media) {
        hlsRequests.push(url.pathname)
        const headers = {'Access-Control-Allow-Origin':player, 'Access-Control-Allow-Credentials':'true'}
        const name = url.pathname.split('/').pop()
        if (name === 'index.m3u8') return route.fulfill({headers, body:playlist})
        if (name === 'key.bin') return route.fulfill(expired ? {headers, status:403} : {headers, body:hlsKey})
        if (holdSegment && name === '2.ts') return
        return route.fulfill({headers, body:segments[Number(name[0])]})
      }
      return route.abort()
    })
    if (!real) {
      await page.route('**/api/capabilities', async route => {
        const response = await route.fetch()
        await route.fulfill({json:{...await response.json(),audioTranscription:true}})
      })
      await page.route('**/api/speech/media**', async route => {
        if (route.request().method()==='DELETE') return route.fulfill({status:204})
        if (route.request().url().includes('/transcribe')) return route.fulfill({json:{cues:[{start:1,end:4,text:'合成字幕'}]}})
        if (!hls) assert.deepEqual(route.request().postDataBuffer(),file)
        return route.fulfill({json:{id:'a'.repeat(32),duration:8}})
      })
    }
    const catalog = page.getByRole('region',{name:'教学网课堂实录'})
    const importCourse = () => page.request.post(base+'/api/imports',{data:{
      course:{id:'pku_42_1',name:'测试课程'}, collection:{provider:'pku-blackboard',courseKey:'_42_1',
        checkedAt:'2026-10-14T02:00:00Z', sections:Object.fromEntries(['notices','assignments','courseware'].map(
          k => [k,{count:0,url:site+'/'+k+'?course_id=_42_1'}])),recordings:[lesson,{...lesson,title:'第一讲',time:'2026-09-10 08:00:00'},
          {title:'第二讲',time:'2026-09-17 08:00:00'},{title:'第四讲',time:'2026-10-14 08:00:00'}]},
    }})
    async function selectLesson(action = '开始分析') {
      const scope = action === '重新分析' ? catalog : catalog.locator('article').filter({hasText:selectedTitle()})
      // Let Playwright attach its offline routes to the blank tab before the
      // extension navigates. Keep the real tab, mute, URL and message flow.
      await worker.evaluate(() => {
        const create = chrome.tabs.create
        const attached = new Promise(resolve => {
          globalThis.releaseTab = () => {
            chrome.tabs.create = create
            delete globalThis.releaseTab
            resolve()
          }
        })
        chrome.tabs.create = async options => {
          chrome.tabs.create = create
          const tab = await create.call(chrome.tabs, options)
          await attached
          return tab
        }
      })
      try {
        const [tab] = await Promise.all([
          context.waitForEvent('page', {timeout:6000}),
          scope.getByRole('button',{name:action}).click({timeout:6000}),
        ])
        await tab.waitForLoadState('domcontentloaded', {timeout:6000})
        return tab
      } finally {
        await worker.evaluate(() => globalThis.releaseTab())
      }
    }
    await check('课堂实录按课程和日期筛选，浏览目录时不获取媒体',async () => {
      assert.ok((await importCourse()).ok())
      await page.goto(base+'/materials')
      await page.getByRole('button',{name:/课堂实录 4 讲/}).click()
      await expect(catalog.locator('article')).toHaveCount(4)
      await catalog.getByRole('searchbox').fill('10-13')
      await expect(catalog.locator('article')).toHaveCount(1)
      assert.equal(mediaRequests,0)
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    })
    await check('没有助手时只提示更新，不打开前台标签页', async () => {
      const plain = await browser.newContext({storageState:await context.storageState()})
      try {
        const local = await plain.newPage()
        await local.route('**/api/capabilities', route => route.fulfill({json:{audioTranscription:true}}))
        await local.goto(base+'/replay')
        const region = local.getByRole('region',{name:'教学网课堂实录'})
        await region.getByRole('button',{name:'只转写'}).first().click({timeout:6000})
        await expect(region.getByRole('alert')).toContainText('导入助手 0.14')
        assert.equal(plain.pages().length,1)
      } finally { await plain.close() }
    })
    await check('读不到播放信息时报告失败，不创建空白回放', async () => {
      const tab = await selectLesson()
      await expect(catalog.getByRole('alert')).toContainText('没有读到本讲的播放信息', {timeout:75000})
      await catalog.getByRole('button',{name:'查看转写帮助'}).click()
      const help = page.getByRole('dialog',{name:'使用帮助'})
      await expect(help.getByRole('heading',{name:'选一讲回放，转成字幕'})).toBeVisible()
      await help.getByText('没有读到本讲的播放信息？').click()
      await expect(help.getByText(/先确认教学网没有退出登录/)).toBeVisible()
      await help.getByRole('button',{name:'关闭帮助'}).click()
      assert.equal(await catalog.getByRole('searchbox').inputValue(), '10-13')
      assert.equal(mediaRequests,0)
      assert.equal((await (await page.request.get(base+'/api/catalog')).json()).replays.length,0)
      await expect.poll(() => tab.isClosed()).toBe(true)
    })
    await check('获取选中课次，保存字幕并生成摘要，再次同步和打开不重复下载',async () => {
      available=true
      await selectLesson()
      await expect(page.getByRole('heading',{name:'章节与知识点'})).toBeVisible({timeout:20000})
      assert.ok((await importCourse()).ok())
      await page.reload()
      await catalog.getByRole('button',{name:'查看回放'}).click()
      await expect(page.locator('.replay-detail h2').first()).toHaveText(lesson.title)
      await expect(catalog.getByText('已有摘要')).toBeVisible()
      const status = catalog.getByLabel('按转写状态筛选')
      await status.selectOption('saved')
      await expect(catalog.locator('article')).toHaveCount(1)
      await status.selectOption('new')
      await expect(catalog.locator('article')).toHaveCount(3)
      await status.selectOption('all')
      assert.equal(mediaRequests,1)
      assert.deepEqual(errors,[])
      await page.screenshot({path:'test-results/recordings-mobile.png'})
      await page.setViewportSize({width:1280,height:900})
      await page.screenshot({path:'test-results/recordings-desktop.png'})
    })
    const replayCount = async () => (await (await page.request.get(base+'/api/catalog')).json()).replays.length
    await check('分段回放由 PKU Art 下载解密，传入转写的文件与原视频一致', async () => {
      hls = '第一讲'
      await catalog.getByRole('searchbox').fill('')
      const posted = path => page.waitForRequest(req => req.url() === base+path && req.method() === 'POST')
      const [upload, saved, tab] = await Promise.all([
        posted('/api/speech/media'), posted('/api/replays'), selectLesson(),
      ])
      await expect(catalog.locator('article').filter({hasText:hls})).toContainText('已有摘要', {timeout:35000})
      assert.deepEqual(upload.postDataBuffer(), ts)
      assert.doesNotMatch(saved.postData(), /sign=|m3u8|https:/)
      assert.ok(tab.isClosed())
      assert.equal(await replayCount(), 2)
      assert.deepEqual(errors, [])
    })
    const background = page.locator('.global-recording')
    await check('切去看板再返回不丢失下载进度，主动取消才关闭播放页', async () => {
      hls = '第二讲'
      holdSegment = true
      const tab = await selectLesson()
      await expect(catalog.getByRole('status')).toContainText('PKU Art 下载回放 66%（2 / 3')
      const open = await tabs()
      assert.equal(open.length, 2)
      assert.equal(open.find(t => t.active).id, original.id)
      assert.ok(open.find(t => !t.active).muted)
      assert.equal(new URL(tab.url()).origin, player)
      assert.equal(new URL(page.url()).pathname, '/replay')
      await page.screenshot({path:'test-results/replay-download.png'})
      await page.getByRole('button',{name:'课程看板'}).click()
      await expect(background).toContainText('第二讲')
      await expect(background).toContainText('66%')
      assert.ok(!tab.isClosed())
      await background.getByRole('button',{name:'返回回放'}).click()
      await expect(catalog.getByRole('status')).toContainText('66%')
      await catalog.getByRole('button',{name:'取消'}).click()
      await expect.poll(() => tab.isClosed()).toBe(true)
      await expect(catalog.getByRole('status')).toHaveCount(0)
      await expect(catalog.getByRole('alert')).toContainText('已取消')
      assert.equal(await page.evaluate(() => sessionStorage.getItem('keji-pending-recording')), null)
      assert.equal(await replayCount(), 2)
    })
    await check('刷新前提醒，刷新后显示中断课次和重试入口，不自动提交', async () => {
      const tab = await selectLesson()
      await expect(catalog.getByRole('status')).toContainText('66%')
      let warned = false
      page.once('dialog', async dialog => {
        warned = dialog.type() === 'beforeunload'
        await dialog.accept()
      })
      await page.reload()
      assert.ok(warned)
      await expect(catalog.getByRole('alert')).toContainText('上次处理已中断')
      await expect(catalog.getByRole('alert')).toContainText('第二讲')
      await expect(catalog.getByRole('button',{name:'重新分析'})).toBeEnabled()
      await expect.poll(() => tab.isClosed()).toBe(true)
      const retryTab = await selectLesson('重新分析')
      await expect(catalog.getByRole('status')).toContainText('第二讲')
      await expect(catalog.getByRole('status')).toContainText('66%')
      await catalog.getByRole('button',{name:'取消'}).click()
      await expect.poll(() => retryTab.isClosed()).toBe(true)
      await catalog.getByRole('button',{name:'关闭提示'}).click()
      holdSegment = false
      assert.equal(await replayCount(), 2)
    })
    await check('只转写时手动关闭后台标签，课迹保留课次并允许重试', async () => {
      holdSegment = true
      const tab = await selectLesson('只转写')
      await expect(catalog.getByRole('status')).toContainText('66%')
      await tab.close()
      await expect(catalog.getByRole('alert')).toContainText('后台回放标签已关闭')
      await expect(catalog.getByRole('button',{name:'重新转写'})).toBeEnabled()
      assert.equal(await replayCount(), 2)
      holdSegment = false
    })
    await check('密钥被拒绝时报告下载失败，提示中不含播放地址', async () => {
      hls = '第四讲'
      expired = true
      const tab = await selectLesson()
      await expect(catalog.getByRole('alert')).toContainText('PKU Art 未能下载本讲', {timeout:20000})
      assert.doesNotMatch(await catalog.getByRole('alert').textContent(), /http|sign=/)
      await expect.poll(() => tab.isClosed()).toBe(true)
      expired = false
      assert.equal(await replayCount(), 2)
    })
    await check('点一次「开始分析」后在资料页等待转写完成，查看本讲摘要', async () => {
      hls = '第四讲'
      const tab = await selectLesson()
      await page.getByRole('button',{name:'资料收集'}).click()
      await expect(background).toContainText('第四讲')
      await background.getByRole('button',{name:'查看处理结果'}).click({timeout:35000})
      await expect(catalog.locator('article').filter({hasText:hls})).toContainText('已有摘要', {timeout:35000})
      assert.ok(tab.isClosed())
      assert.equal(await replayCount(), 3)
    })
    await check('只转写在后台保存字幕，不提交摘要，全程没有激活教学网或播放器', async () => {
      hls = '第二讲'
      const tab = await selectLesson('只转写')
      await expect(catalog.locator('article').filter({hasText:hls})).toContainText('已转写', {timeout:35000})
      await expect.poll(() => tab.isClosed()).toBe(true)
      assert.equal(await replayCount(), 4)
      assert.deepEqual(await tabs(), [original])
      assert.deepEqual(await worker.evaluate(() => globalThis.activated), [])
      hls = '第四讲'
    })
    await check('不经课迹也能在播放器把整讲保存为 TS 文件', async () => {
      const tab = await context.newPage()
      await tab.goto(player+'/player')
      await tab.addScriptTag({path:'browser-extension/playback.js'})
      await tab.evaluate(() => {
        const xhr = new XMLHttpRequest()
        xhr.open('GET','/get-sub-info-by-auth-data')
        xhr.send()
      })
      await tab.waitForLoadState('networkidle')
      await tab.addScriptTag({path:'browser-extension/vendor/pku-art/hls.js'})
      await tab.addScriptTag({path:'browser-extension/transfer.js'})
      const check = await tab.evaluate(() => window.KejiPlayerCheck())
      assert.equal(check.hls, true)
      assert.doesNotMatch(JSON.stringify(check), /http|sign=/)
      const pending = tab.waitForEvent('download')
      assert.match(await tab.evaluate(() => window.KejiSaveReplay()), /下载完成/)
      const download = await pending
      assert.equal(download.suggestedFilename(), '测试课程 - 第四讲 - 教师.ts')
      assert.deepEqual(await readFile(await download.path()), ts)
      await tab.close()
      assert.deepEqual(errors, [])
    })
  } finally { await context.close() }
}
