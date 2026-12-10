import assert from 'node:assert/strict'
import { test } from 'node:test'
import { makeSrt, readCaptionFile, transcribeMedia } from '../src/utils/speech.js'

test('a video is recognized once and subtitles keep the lecture timeline', async () => {
  const calls = []
  globalThis.fetch = async (url, init) => {
    calls.push(url)
    if (url === '/api/speech/media') {
      assert.equal(init.headers['Content-Type'], 'application/octet-stream')
      return Response.json({ id: 'a'.repeat(32), duration: 125 })
    }
    if (String(url).includes('/transcribe')) {
      assert.equal(url, '/api/speech/media/' + 'a'.repeat(32) + '/transcribe?language=zh&start=3.125&end=124')
      return Response.json({ cues: [
        { start: 3.125, end: 4.225, text: '口述' },
        { start: 63.125, end: 64.225, text: '口述' },
        { start: 123.125, end: 124, text: '口述' },
      ] })
    }
    if (init.method === 'DELETE') return new Response(null, { status: 204 })
    throw new Error(url)
  }
  const video = new File(['audio'], '试验.mp4')
  const opts = { start: 3.125, end: 124, progress() {}, language: 'zh', signal: new AbortController().signal }
  const result = await transcribeMedia(video, opts)
  assert.equal(result.filename, '试验.srt')
  assert.equal(result.count, 3)
  assert.match(result.content, /00:00:03,125 --> 00:00:04,225/)
  assert.match(result.content, /00:01:03,125 --> 00:01:04,225/)
  assert.match(result.content, /00:02:03,125 --> 00:02:04,000/)
  await assert.rejects(transcribeMedia(video, { ...opts, start: 126 }), /选段/)
  assert.equal(calls.filter(url => String(url).includes('/transcribe')).length, 1)
})

test('a long lecture is still one recognition, not a chain of one-minute requests', async () => {
  const calls = []
  globalThis.fetch = async (url, init) => {
    calls.push(url)
    if (url === '/api/speech/media') {
      assert.equal(init.body.size, 33 * 1024 * 1024)
      return Response.json({ id: 'a'.repeat(32), duration: 125 })
    }
    if (String(url).includes('/transcribe')) {
      return Response.json({ cues: [{ start: 3, end: 4.1, text: '课堂' }, { start: 63, end: 64.1, text: '课堂' }] })
    }
    if (init.method === 'DELETE') return new Response(null, { status: 204 })
    throw new Error(url)
  }
  const video = new File([new Uint8Array(33 * 1024 * 1024)], '软件工程.mp4')
  const result = await transcribeMedia(video, { start: 3, end: 70, progress() {}, language: 'zh', signal: new AbortController().signal })
  assert.deepEqual(calls.slice(0, 2), [
    '/api/speech/media',
    '/api/speech/media/' + 'a'.repeat(32) + '/transcribe?language=zh&start=3&end=70',
  ])
  assert.equal(calls.at(-1), '/api/speech/media/' + 'a'.repeat(32))
  assert.equal(result.count, 2)
  assert.match(result.content, /00:00:03,000 --> 00:00:04,100/)
  assert.match(result.content, /00:01:03,000 --> 00:01:04,100/)
})

test('subtitle text round trips with SRT timestamps and invalid files are rejected', async () => {
  const cue = makeSrt([{ start: .001, end: 3601.025, text: '复习' }])
  assert.equal(cue, '1\n00:00:00,001 --> 01:00:01,025\n复习')
  assert.equal(await readCaptionFile(new File([cue], '示例.srt')), cue)
  await assert.rejects(readCaptionFile(new File([''], 'bad.mp4')), /SRT/)
  await assert.rejects(readCaptionFile(new File([Uint8Array.of(0xff)], 'bad.vtt')), /UTF-8/)
})
