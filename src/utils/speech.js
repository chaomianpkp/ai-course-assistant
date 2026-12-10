function timestamp(seconds) {
  const ms = Math.round(seconds * 1000)
  const sec = Math.floor(ms / 1000)
  return [Math.floor(sec / 3600), Math.floor(sec / 60) % 60, sec % 60]
    .map(n => String(n).padStart(2, '0')).join(':') + ',' + String(ms % 1000).padStart(3, '0')
}

export function makeSrt(cues) {
  return cues.map((c, i) => `${i + 1}\n${timestamp(c.start)} --> ${timestamp(c.end)}\n${c.text}`).join('\n\n')
}

export async function transcribeMedia(file, { start = 0, end, language, signal, progress }) {
  progress('正在用 ffmpeg 读取音轨…')
  const created = await fetch('/api/speech/media', {
    method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file, signal,
  })
  const meta = await created.json()
  if (!created.ok) throw new Error(meta.error || '无法读取音轨。')
  try {
    const from = Number(start || 0)
    const to = end == null || end === '' ? meta.duration : Number(end)
    if (!(Number.isFinite(from) && Number.isFinite(to) && from >= 0 && from < to && from < meta.duration)) {
      throw new Error('选段内没有可识别的音轨，请检查起止时间。')
    }
    signal.throwIfAborted()
    progress('正在本机识别语音，整段完成后返回字幕…')
    const query = new URLSearchParams({ language, start: String(from), end: String(to) })
    const response = await fetch(`/api/speech/media/${meta.id}/transcribe?${query}`, { method: 'POST', signal })
    const result = await response.json()
    if (!response.ok) throw new Error(result.error || '语音识别失败，请重试。')
    const cues = []
    for (const cue of result.cues) {
      const low = Math.max(cue.start, from)
      const high = Math.min(cue.end, to)
      if (high > low) cues.push({ start: low, end: high, text: cue.text })
    }
    if (!cues.length) throw new Error('所选时段没有识别到人声。请检查原视频是否静音，或选择字幕文件。')
    return { filename: file.name.replace(/\.[^.]+$/, '') + '.srt', content: makeSrt(cues), count: cues.length }
  } finally {
    fetch(`/api/speech/media/${meta.id}`, { method: 'DELETE' }).catch(() => {})
  }
}

export async function readCaptionFile(file) {
  if (!/\.(srt|vtt)$/i.test(file.name) || file.size > 5 * 1024 * 1024) throw new Error('请选择不超过 5 MiB 的 SRT 或 VTT 字幕。')
  try { return new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()) }
  catch { throw new Error('无法读取 UTF-8 字幕，请转换编码后重试。') }
}
