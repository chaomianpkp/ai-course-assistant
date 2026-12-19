import assert from 'node:assert/strict'
import path from 'node:path'
import { expect } from 'playwright/test'

function silentWav() {
  const data = Buffer.alloc(44 + 32000)
  data.write('RIFF'); data.writeUInt32LE(data.length - 8, 4); data.write('WAVEfmt ', 8)
  data.writeUInt32LE(16, 16); data.writeUInt16LE(1, 20); data.writeUInt16LE(1, 22)
  data.writeUInt32LE(16000, 24); data.writeUInt32LE(32000, 28); data.writeUInt16LE(2, 32)
  data.writeUInt16LE(16, 34); data.write('data', 36); data.writeUInt32LE(32000, 40)
  return { name: 'silent.wav', mimeType: 'audio/wav', buffer: data }
}

export async function testSpeechFlow(page, base, check) {
  const real = process.env.KEJI_REAL_SPEECH_TEST === '1'
  // WebM/Opus allows bundled Chromium on CI to read the same synthetic speech as the demo MP4.
  const media = real ? path.join(import.meta.dirname, '../examples/voice-demo.mp4') : path.join(import.meta.dirname, 'voice-demo.webm')
  if (real) {
    const engine = await (await page.request.get(base + '/api/speech')).json()
    assert.equal(engine.ready, true, 'the real speech engine must be present when requested')
  } else {
    let silent = false
    await page.route('**/api/speech/media**', async route => {
      const req = route.request()
      if (req.method() === 'DELETE') {
        await route.fulfill({ status: 204, body: '' })
        return
      }
      if (new URL(req.url()).pathname.endsWith('/transcribe')) {
        const cues = silent ? [] : [{ start: .25, end: 3.4, text: '选择视频和字幕' }]
        await route.fulfill({ json: { cues } })
        return
      }
      const body = req.postDataBuffer() || Buffer.alloc(0)
      silent = body.length <= 44 || body.subarray(44).every(value => value === 0)
      await route.fulfill({ json: { id: 'a'.repeat(32), duration: silent ? 1 : 8 } })
    })
  }
  const form = page.locator('.replay-import')
  const detail = page.locator('.replay-detail')
  const btn = (scope, name) => scope.getByRole('button', { name, exact: true })
  const choice = (scope, name) => scope.getByRole('checkbox', { name, exact: true })
  const source = detail.getByRole('group', { name: '本次整理使用的来源' })
  const mode = detail.getByLabel('整理方式')
  const selectedId = () => new URL(page.url()).searchParams.get('id')
  const read = async id => (await page.request.get(base + '/api/replays/' + id)).json()
  const openForm = async () => { if (!(await form.evaluate(el => el.open))) await form.locator('summary').click() }
  await check('sample video stays on the guide page and replay no longer links it from the sidebar', async () => {
    await page.goto(base + '/settings/ai')
    await page.getByRole('link', { name: '多模态使用教程与有声示例 →' }).click()
    await expect(page.getByRole('heading', { name: '多模态使用教程', exact: true })).toBeVisible()
    const link = page.getByRole('link', { name: /下载中文有声示例/ })
    const asset = await page.request.get(new URL(await link.getAttribute('href'), base).href)
    assert.equal(asset.status(), 200)
    assert.ok((await asset.body()).length > 30000)
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    await page.getByRole('link', { name: '打开回放整理 →' }).click()
    await expect(page.getByRole('button', { name: '多模态使用教程' })).toHaveCount(0)
    await openForm()
    await expect(page.getByText('选择有声视频，在本机生成字幕')).toBeVisible()
    assert.equal(await form.getByLabel('字幕内容（也可粘贴）').count(), 0)
    assert.equal(await choice(form, '视频画面').count(), 0)
  })

  await check('an existing frame-only replay can transcribe, review and attach its original audio', async () => {
    const jpeg = Buffer.from('/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////2wBDAf//////////////////////////////////////////////////////////////////////////////////////wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAj/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAAAAX/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIQAxAAAAGf/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABBQL/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAEDAQE/AX//xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAECAQE/AX//xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oACAEBAAY/Al//xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oACAEBAAE/IX//2gAMAwEAAgADAAAAEB//xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAEDAQE/EH//xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAECAQE/EH//xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oACAEBAAE/EH//2Q==', 'base64')
    await page.request.post(base + '/api/courses', { data: { id: 'speech-demo', name: '语音示例' } })
    const created = await page.request.post(base + '/api/replays', { data: {
      courseId: 'speech-demo', title: '有声音的旧回放', filename: 'old.mp4', sourceKind: 'video', durationSeconds: 8,
      frames: [{ time: 1, jpeg: jpeg.toString('base64') }, { time: 3, jpeg: jpeg.toString('base64') }],
    } })
    assert.equal(created.ok(), true, await created.text())
    await page.goto(base + '/replay?id=' + (await created.json()).id)
    await expect(detail.getByRole('heading', { name: '有声音的旧回放', exact: true })).toBeVisible()
    const original = selectedId()
    await expect(mode.locator('option[value="missing-captions"]')).toHaveJSProperty('disabled', true)
    const attach = detail.locator('.attach-captions')
    await attach.locator('summary').click()
    await attach.getByLabel('选择含声音的视频或音频').setInputFiles(media)
    await btn(attach, '从视频声音生成字幕').click()
    const draft = attach.getByLabel('核对补充字幕')
    await expect(draft).toHaveValue(/00:00:.* --> 00:00:.*\n.*字幕/s, { timeout: 90000 })
    await draft.fill((await draft.inputValue()).replace(/摘药/g, '摘要') + '（已核对）')
    await btn(attach, '保存字幕并打开联合回放').click()
    await expect(detail.getByRole('heading', { name: '有声音的旧回放 · 画面与字幕', exact: true })).toBeVisible()
    assert.notEqual(selectedId(), original)
    assert.equal((await read(original)).cues.length, 2)
    const combined = await read(selectedId())
    assert.ok(combined.cues.some(c => c.text.includes('已核对')))
    assert.deepEqual(await mode.locator('option').allTextContents(), ['AI 字幕整理', 'AI 视频画面整理', 'AI 画面与字幕联合整理'])
    await mode.selectOption('ai')
    await expect(choice(source, '字幕')).toBeChecked()
    await expect(choice(source, '视频画面')).not.toBeChecked()
    await mode.selectOption('visual')
    await expect(choice(source, '字幕')).not.toBeChecked()
    await mode.selectOption('joint')
    await expect(choice(source, '视频画面')).toBeChecked()
    await expect(choice(source, '字幕')).toBeChecked()
    await btn(detail, '生成摘要').click()
    await expect(detail.locator('.summary-chapter .evidence-images img')).toBeVisible({ timeout: 20000 })
    await expect(detail.locator('.citation-buttons').first().getByRole('button')).toHaveCount(2)
  })

  await check('video import reports silence and saves the generated transcript', async () => {
    await openForm()
    const file = form.getByLabel('选择视频文件')
    await file.setInputFiles(silentWav())
    await btn(form, '从视频声音生成字幕').click()
    await expect(form.getByRole('alert')).toContainText('没有识别到人声')
    await expect(form.locator('.caption-preview')).toHaveCount(0)
    await expect(btn(form, '校验并预览字幕')).toBeDisabled()
    await file.setInputFiles(media)
    await btn(form, '从视频声音生成字幕').click()
    await expect(form.locator('.caption-preview')).toContainText('字幕', { timeout: 90000 })
    // Catalog arrives after the form defaults to 新建课程; required course fields then block preview.
    await form.getByLabel('所属课程').selectOption('speech-demo')
    await form.getByLabel('回放标题').fill('单独从声音生成的字幕')
    await btn(form, '校验并预览字幕').click()
    await btn(form, '确认导入字幕').click()
    await expect(detail.getByRole('heading', { name: '单独从声音生成的字幕', exact: true })).toBeVisible()
    await expect(mode).toHaveValue('ai')
    assert.ok((await read(selectedId())).cues.every(c => c.kind !== 'frame'))
  })

  await check('choosing another video clears the transcript already generated', async () => {
    await openForm()
    await form.getByLabel('选择视频文件').setInputFiles(media)
    await btn(form, '从视频声音生成字幕').click()
    await expect(form.locator('.caption-preview')).toContainText('字幕', { timeout: 90000 })
    await form.getByLabel('选择视频文件').setInputFiles(silentWav())
    await expect(form.locator('.caption-preview')).toHaveCount(0)
    await expect(btn(form, '校验并预览字幕')).toBeDisabled()
  })
}
