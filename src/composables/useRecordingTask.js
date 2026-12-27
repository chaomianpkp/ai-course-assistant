import { computed, ref, watch } from 'vue'
import { request, useCourseStore } from './useCourseStore'
import { getRecording } from '../utils/recordings'
import { transcribeMedia } from '../utils/speech'

// The recording bridge belongs to the app window. Changing a Vue route
// must not dispose its listener or abort a transcription in that window.
const { data, load } = useCourseStore()
const task = ref(null)
const busy = computed(() => !!task.value?.running)
const marker = 'keji-pending-recording'
let controller

function storeMarker(value) {
  try {
    if (value) sessionStorage.setItem(marker, JSON.stringify(value))
    else sessionStorage.removeItem(marker)
  } catch { /* Running in memory still works with site storage disabled. */ }
}

function warnOnClose(event) {
  event.preventDefault()
  event.returnValue = true
}

function clear() {
  controller?.abort()
  controller = null
  task.value = null
  storeMarker(null)
  window.removeEventListener('beforeunload', warnOnClose)
}

export function trackRecordingSession() {
  watch(() => data.user?.id, (_, previous) => {
    if (previous) clear()
  }, { flush:'sync' })

  watch(() => data.loaded, loaded => {
    if (!loaded || task.value || !data.user) return
    let pending
    try { pending = JSON.parse(sessionStorage.getItem(marker)) } catch { return }
    if (!pending) return
    if (pending.user !== data.user.id) return clear()
    const collection = data.collections.find(c => c.courseId === pending.courseId)
    const item = collection?.recordings?.find(r => r.id === pending.id)
    if (!item || data.replays.some(r => r.recordingId === item.id)) return clear()
    task.value = {
      ...item, courseId:collection.courseId, analyze:pending.analyze === true,
      error:'上次处理已中断，尚未保存字幕。可以重新开始。',
    }
  }, { immediate:true })
}

async function start(item, analyze, capabilities) {
  if (busy.value || !data.user) return
  const user = data.user.id
  task.value = {id:item.id, courseId:item.courseId, title:item.title, analyze}
  const current = task.value
  if (!capabilities?.audioTranscription) {
    current.error = '本机语音识别尚未就绪，请先安装语音组件。'
    return
  }
  const service = capabilities.active
  controller = new AbortController()
  const { signal } = controller
  const update = text => { current.progress = text }
  current.running = true
  current.canCancel = true
  storeMarker({user, id:item.id, courseId:item.courseId, analyze})
  window.addEventListener('beforeunload', warnOnClose)
  try {
    const file = await getRecording(item, signal, update)
    const result = await transcribeMedia(file, {
      language:'auto', signal, progress:text => update('回放已下载。' + text),
    })
    signal.throwIfAborted()
    if (data.user?.id !== user || (await request('/api/auth/me')).user.id !== user) throw new Error('登录账号已变化，请重新打开回放。')
    signal.throwIfAborted()
    current.canCancel = false
    update('正在保存字幕…')
    const saved = await request('/api/replays', { method:'POST', body:JSON.stringify({
      courseId:item.courseId, recordingId:item.id, title:item.title, filename:'课堂实录.srt', content:result.content,
    }) })
    current.replayId = saved.id
    if (analyze && !saved.duplicate && !signal.aborted) {
      update('正在提交摘要…')
      await request('/api/replays/' + saved.id + '/jobs', { method:'POST',
        body:JSON.stringify({provider:'ai', service, modalities:['subtitle']}) })
      current.submitted = true
    }
  } catch (e) {
    current.error = signal.aborted ? '已取消本次处理。' : (current.replayId ? '字幕已保存，摘要提交未确认。' : '') + e.message
  } finally {
    if (current.replayId && !signal.aborted) await load()
    if (task.value === current) {
      controller = null
      current.running = false
      window.removeEventListener('beforeunload', warnOnClose)
      if (current.replayId || signal.aborted) storeMarker(null)
    }
  }
}

export function useRecordingTask() {
  return { task, busy, start, clear, cancel:() => controller?.abort() }
}
