import assert from 'node:assert/strict'
import { createCipheriv } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { expect } from 'playwright/test'
import { loginStudent } from './e2e-support.mjs'

// Exercise both real origin checks and the extension's DOM code without contacting PKU.
export async function checkRecordings(browser, base, check) {
  const context = await browser.newContext({viewport:{width:390,height:844}})
  const page = await context.newPage()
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
  const scripts = (await Promise.all(['recordings.js','vendor/pku-art/hls.js','transfer.js','auto.js'].map(
    name => readFile('browser-extension/'+name, 'utf8')))).map(code => `<script>${code}</script>`).join('')
  let auto = false
  const hook = await readFile('browser-extension/playback.js', 'utf8')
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
      if (url.href.startsWith(root+'videoList.action')) return html(lessonPage + (auto ? scripts : ''))
      if (url.href.startsWith(root+'playVideo.action')) return html(`<iframe src="${entry}?test=1"></iframe>`)
      if (url.href === entry+'?test=1') return html(`<script>location.replace("${player}/player")</script>`)
      if (url.origin === player && url.pathname === '/player') {
        if (hls) return html(`<title>北大播放器</title><script>${hook}</script><video></video><script>
          const xhr = new XMLHttpRequest()
          xhr.open('GET', '/get-sub-info-by-auth-data')
          setTimeout(() => xhr.send(), ${auto ? 1200 : 0})</script>` + (auto ? scripts : ''))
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
    async function selectLesson() {
      const pop = page.waitForEvent('popup')
      const title = selectedTitle()
      await catalog.locator('article').filter({hasText:title}).getByRole('button',{name:'开始分析'}).click()
      const tab = await pop
      await tab.waitForURL(root+'videoList.action**')
      const inject = async () => {
        await tab.addScriptTag({path:'browser-extension/recordings.js'})
        await tab.addScriptTag({path:'browser-extension/vendor/pku-art/hls.js'})
        await tab.addScriptTag({path:'browser-extension/transfer.js'})
        await tab.evaluate(origin => { window.KejiTransfer(origin) }, base)
      }
      await inject()
      await tab.waitForURL(player+'/player')
      await tab.waitForLoadState('networkidle')
      await inject()
      return tab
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
    await check('读不到播放信息时报告失败，不创建空白回放', async () => {
      const tab = await selectLesson()
      await expect(catalog.getByRole('alert')).toContainText('没有读到本讲的播放信息')
      assert.equal(mediaRequests,0)
      assert.equal((await (await page.request.get(base+'/api/catalog')).json()).replays.length,0)
      await tab.close()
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
      const upload = page.waitForRequest(req => req.url() === base+'/api/speech/media' && req.method() === 'POST')
      const saved = page.waitForRequest(req => req.url() === base+'/api/replays' && req.method() === 'POST')
      const tab = await selectLesson()
      await expect(catalog.locator('article').filter({hasText:hls})).toContainText('已有摘要', {timeout:35000})
      assert.deepEqual((await upload).postDataBuffer(), ts)
      assert.doesNotMatch((await saved).postData(), /sign=|m3u8|https:/)
      assert.ok(tab.isClosed())
      assert.equal(await replayCount(), 2)
      assert.deepEqual(errors, [])
    })
    await check('下载时显示进度，取消会关闭播放页，不创建回放', async () => {
      hls = '第二讲'
      holdSegment = true
      const tab = await selectLesson()
      await expect(catalog.getByRole('status')).toContainText('PKU Art 下载回放 66%（2 / 3')
      await page.screenshot({path:'test-results/replay-download.png'})
      await catalog.getByRole('button',{name:'取消'}).click()
      await expect.poll(() => tab.isClosed()).toBe(true)
      await expect(catalog.getByRole('status')).toHaveCount(0)
      holdSegment = false
      assert.equal(await replayCount(), 2)
    })
    await check('密钥被拒绝时报告下载失败，提示中不含播放地址', async () => {
      hls = '第四讲'
      expired = true
      const tab = await selectLesson()
      await expect(catalog.getByRole('alert')).toContainText('PKU Art 未能下载本讲', {timeout:20000})
      assert.doesNotMatch(await catalog.getByRole('alert').textContent(), /http|sign=/)
      await tab.close()
      expired = false
      assert.equal(await replayCount(), 2)
    })
    await check('点一次「开始分析」即自动完成匹配、下载、转写和摘要，不操作插件', async () => {
      hls = '第四讲'
      auto = true
      const pop = page.waitForEvent('popup')
      await catalog.locator('article').filter({hasText:hls}).getByRole('button',{name:'开始分析'}).click()
      const tab = await pop
      await expect(catalog.locator('article').filter({hasText:hls})).toContainText('已有摘要', {timeout:35000})
      assert.ok(tab.isClosed())
      assert.equal(await replayCount(), 3)
      auto = false
    })
    await check('不经课迹也能在播放器把整讲保存为 TS 文件', async () => {
      const tab = await context.newPage()
      await tab.goto(player+'/player')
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
