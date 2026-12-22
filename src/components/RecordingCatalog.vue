<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { request, useCourseStore } from '../composables/useCourseStore'
import { usePlatform } from '../composables/usePlatform'
import { transcribeMedia } from '../utils/speech'
import { getRecording } from '../utils/recordings'

const props = defineProps({ capabilities: Object, disabled: Boolean })
const emit = defineEmits(['open', 'busy'])
const { data, load } = useCourseStore()
const { state } = usePlatform()
const keyword = ref('')
const active = ref('')
const progress = ref('')
const error = ref('')
let controller
const recordings = computed(() => {
  const saved = new Map(data.replays.filter(r => r.recordingId).map(r => [r.recordingId, r]))
  return data.collections.filter(c => state.courseId === 'all' || c.courseId === state.courseId)
    .flatMap(c => (c.recordings || []).map(r => ({
      ...r, courseId: c.courseId, key: c.courseKey, stale: c.recordingsStale,
      course: data.courses.find(course => course.id === c.courseId)?.name,
      replay: saved.get(r.id),
    }))).sort((a,b) => b.time.localeCompare(a.time))
})
const filtered = computed(() => recordings.value.filter(item =>
  [item.title, item.course, item.time].join(' ').toLowerCase().includes(keyword.value.trim().toLowerCase())))
const status = item => {
  if (active.value === item.id) return '处理中'
  if (!item.replay) return '未转写'
  if (['running','queued'].includes(item.replay.job?.status)) return '整理中'
  if (item.replay.job?.status === 'failed') return '整理失败'
  return item.replay.latestVersion ? '已有摘要' : '已转写'
}
watch(() => state.courseId, () => { keyword.value = ''; if (!active.value) error.value = '' }, { flush:'sync' })
onBeforeUnmount(() => controller?.abort())

async function process(item, analyze) {
  if (props.disabled || active.value) return
  error.value = ''
  if (item.replay) return emit('open', item.replay.id)
  if (!props.capabilities?.audioTranscription) {
    error.value = '本机语音识别尚未就绪，请先安装语音组件。'
    return
  }
  const user = data.user.id
  const service = props.capabilities.active
  controller = new AbortController()
  const { signal } = controller
  const update = text => { progress.value = text }
  active.value = item.id
  emit('busy', true)
  let id
  try {
    update('正在获取本讲…')
    const file = await getRecording(item, signal, update)
    const result = await transcribeMedia(file, { language:'auto', signal, progress:update })
    signal.throwIfAborted()
    if (data.user?.id !== user || (await request('/api/auth/me')).user.id !== user) throw new Error('登录账号已变化，请重新打开回放。')
    signal.throwIfAborted()
    update('正在保存字幕…')
    const saved = await request('/api/replays', { method: 'POST', body: JSON.stringify({
      courseId: item.courseId, recordingId: item.id, title: item.title, filename: '课堂实录.srt', content: result.content,
    }) })
    id = saved.id
    if (analyze && !saved.duplicate && !signal.aborted) {
      update('正在提交摘要…')
      await request('/api/replays/' + id + '/jobs', { method:'POST',
        body: JSON.stringify({ provider:'ai', service, modalities:['subtitle'] }) })
    }
  } catch (e) {
    if (!signal.aborted) error.value = (id ? '字幕已保存，摘要未启动。' : '') + e.message
  } finally {
    if (id && !signal.aborted) {
      await load()
      if (!signal.aborted && data.user?.id === user && !data.error) {
        state.courseId = item.courseId
        emit('open', id)
      } else if (data.error) error.value = data.error
    }
    active.value = ''
    progress.value = ''
    emit('busy', false)
  }
}
</script>

<template>
  <section v-if="recordings.length" class="detail recordings" aria-label="教学网课堂实录">
    <div class="section-title">
      <h2>课堂实录 <small>{{ filtered.length }} / {{ recordings.length }} 讲</small></h2>
      <input v-model="keyword" type="search" aria-label="搜索课堂实录" placeholder="搜索课程、日期或课次" />
    </div>
    <p class="meta">点一次即可，插件会自动打开教学网、下载回放并在本机转写。请保持教学网登录，完成前不要关闭课迹和新开的标签。<span v-if="capabilities?.aiConfigured">「只转写」在本机保存字幕，「开始分析」还会把完整字幕发送到当前 AI 服务。</span></p>
    <p v-if="recordings.some(r => r.stale)" class="note">部分课程沿用上次的实录目录，请重新采集以更新。</p>
    <div v-if="active" class="actions" role="status" id="course-edit-hint">{{ progress }} <button class="cite" @click="controller.abort()">取消</button></div>
    <p v-if="error" class="note block" role="alert">{{ error }}</p>
    <div class="lessons">
      <article v-for="item in filtered" :key="item.id">
        <div><strong>{{ item.title }}</strong><p class="meta">{{ item.course }} · {{ item.time.slice(0,16) }}</p></div>
        <div class="actions">
          <span class="meta">{{ status(item) }}</span>
          <button v-if="item.replay" class="ghost" :disabled="disabled || !!active" @click="process(item, false)">查看回放</button>
          <template v-else>
            <button class="ghost" :disabled="disabled || !!active" @click="process(item, false)">只转写</button>
            <button v-if="capabilities?.aiConfigured" class="primary" :disabled="disabled || !!active" @click="process(item, true)">开始分析</button>
          </template>
        </div>
      </article>
      <p v-if="!filtered.length" class="meta">没有匹配的课次。</p>
    </div>
  </section>
</template>

<style scoped>
.recordings { margin-top: 20px; }
.recordings .section-title { flex-wrap: wrap; gap: 10px; }
.recordings small { color: var(--color-muted); font-size: 14px; font-weight: 400; margin-left: 8px; }
.recordings input { background: var(--color-paper); border: 1px solid var(--color-line); border-radius: 8px; padding: 8px 12px; max-width: 100%; min-width: 0; font-size: 14px; }
.lessons { max-height: 340px; overflow-y: auto; margin-top: 12px; }
.lessons article { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 14px 8px 14px 0; border-top: 1px solid var(--color-line); overflow-wrap: anywhere; }
.lessons .actions, .lessons p { margin: 0; }
.lessons strong { font-size: 15px; }
.lessons button { padding: 7px 12px; font-size: 14px; }
</style>
