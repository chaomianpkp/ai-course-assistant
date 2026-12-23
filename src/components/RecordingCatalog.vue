<script setup>
import { computed, ref, watch } from 'vue'
import { useCourseStore } from '../composables/useCourseStore'
import { usePlatform } from '../composables/usePlatform'
import { useRecordingTask } from '../composables/useRecordingTask'
import RecordingProgress from './RecordingProgress.vue'
import { matchesTerms, searchTerms } from '../utils/search'
import MatchedText from './MatchedText.vue'

const { task, busy, start, clear } = useRecordingTask()
const props = defineProps({ capabilities: Object, disabled: Boolean })
const emit = defineEmits(['open'])
const { data } = useCourseStore()
const { state } = usePlatform()
const keyword = ref('')
const terms = computed(() => searchTerms(keyword.value))
const scope = ref('all')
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
  (scope.value === 'all' || (scope.value === 'saved') === Boolean(item.replay)) &&
  matchesTerms(terms.value, [item.title, item.course, item.time])))
const status = item => {
  if (busy.value && task.value.id === item.id) return '处理中'
  if (!item.replay) return '未转写'
  if (['running','queued'].includes(item.replay.job?.status)) return '整理中'
  if (item.replay.job?.status === 'failed') return '整理失败'
  return item.replay.latestVersion ? '已有摘要' : '已转写'
}
watch(() => state.courseId, () => {
  keyword.value = ''
  scope.value = 'all'
}, { flush:'sync' })

function process(item, analyze) {
  if (props.disabled || busy.value) return
  if (item.replay) return emit('open', item.replay.id)
  start(item, analyze, props.capabilities)
}

// Open the result only while the student is still looking at this course.
watch(busy, running => {
  const current = task.value
  if (running || !current?.replayId || current.error || data.error) return
  if (state.courseId !== 'all' && state.courseId !== current.courseId) return
  const id = current.replayId
  clear()
  emit('open', id)
})
</script>

<template>
  <RecordingProgress v-if="!recordings.length" :capabilities="capabilities" :disabled="disabled" @open="emit('open', $event)" />
  <section v-else class="detail recordings" aria-label="教学网课堂实录">
    <div class="section-title">
      <h2>课堂实录 <small>{{ filtered.length }} / {{ recordings.length }} 讲</small></h2>
      <div class="actions">
        <input v-model="keyword" type="search" maxlength="120" aria-label="搜索课堂实录" placeholder="搜索课程、日期或课次" />
        <select v-model="scope" aria-label="按转写状态筛选">
          <option value="all">全部课次</option>
          <option value="new">未转写</option>
          <option value="saved">已转写</option>
        </select>
      </div>
    </div>
    <p class="meta">助手在后台静音下载，完成后自动关闭播放页。可在课迹内切换页面，字幕保存前请勿刷新或关闭课迹。<span v-if="capabilities?.aiConfigured">「只转写」在本机处理，「开始分析」会将字幕发给当前 AI 服务。</span></p>
    <p v-if="recordings.some(r => r.stale)" class="note">部分课程沿用上次的实录目录，请重新采集以更新。</p>
    <RecordingProgress :capabilities="capabilities" :disabled="disabled" @open="emit('open', $event)" />
    <div class="lessons">
      <article v-for="item in filtered" :key="item.id">
        <div><strong><MatchedText :text="item.title" :terms="terms" /></strong><p class="meta">{{ state.courseId === 'all' ? item.course + ' · ' : '' }}{{ item.time.slice(0,16) }}</p></div>
        <div class="actions">
          <span class="meta">{{ status(item) }}</span>
          <button v-if="item.replay" class="ghost" :disabled="disabled || busy" @click="process(item, false)">查看回放</button>
          <template v-else>
            <button data-keji-recording class="ghost" :disabled="disabled || busy" @click="process(item, false)">只转写</button>
            <button v-if="capabilities?.aiConfigured" data-keji-recording class="primary" :disabled="disabled || busy" @click="process(item, true)">开始分析</button>
          </template>
        </div>
      </article>
      <p v-if="!filtered.length" class="meta">没有匹配的课次。<button class="cite" @click="keyword=''; scope='all'">显示全部课次</button></p>
    </div>
  </section>
</template>

<style scoped>
.recordings { margin-top: 20px; }
.recordings .section-title { flex-wrap: wrap; gap: 10px; margin:0 0 10px }
.recordings h2,.recordings .actions { margin:0 }
.recordings .section-title .actions { min-width:0; flex:1; justify-content:flex-end }
.recordings select { font-size:14px; padding:8px }
.recordings small { color: var(--color-muted); font-size: 14px; font-weight: 400; margin-left: 8px; }
.recordings input { background: var(--color-paper); border: 1px solid var(--color-line); border-radius: 8px; padding: 8px 12px; max-width: 100%; min-width: 0; font-size: 14px; }
.lessons { max-height: 340px; overflow-y: auto; margin-top: 12px; }
.lessons article { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 14px 8px 14px 0; border-top: 1px solid var(--color-line); overflow-wrap: anywhere; }
.lessons .actions, .lessons p { margin: 0; }
.lessons strong { font-size: 15px; }
.lessons button { padding: 7px 12px; font-size: 14px; }
@media (max-width:700px) {
  .recordings .section-title .actions { flex-basis:100% }
  .recordings input { flex:1; width:0 }
  .lessons article { padding:12px 0 }
}
</style>
