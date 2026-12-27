<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useCourseStore } from '../composables/useCourseStore'
import { finished, submitted, statusLabels } from '../utils/deadlines'
import { beijingMinute, deadlineStatus } from '../utils/homework'
import { useRouter } from '../router'
import HomeworkEditor from './HomeworkEditor.vue'

const { data, history, setDone } = useCourseStore()
const { push } = useRouter()
const props = defineProps({ assignments: { type: Array, required: true } })
const filter = defineModel('filter', { type:String, required:true })
const editing = ref(null)
const now = ref(Date.now())
const saving = ref(new Set())
const message = ref('')
const error = ref('')
const versions = ref({})
const expanded = ref(new Set())
const courseName = id => data.courses.find(c => c.id === id)?.name || id
const format = value => beijingMinute(value).replace('T', ' ')
const identity = d => JSON.stringify([d.courseId, d.title, Date.parse(d.due)])
const imported = computed(() => new Set(data.deadlines.filter(d => !d.manual).map(identity)))
const groups = computed(() => {
  const rows = props.assignments.filter(d=>filter.value==='all' || finished(d)===(filter.value==='done'))
  const dated = rows.filter(d=>d.due).sort((a,b)=>Date.parse(a.due)-Date.parse(b.due))
  return [
    {name:'即将截止',rows:dated.filter(d=>Date.parse(d.due)>now.value)},
    {name:'截止待确认',rows:rows.filter(d=>!d.due)},
    {name:'历史截止',rows:dated.filter(d=>Date.parse(d.due)<=now.value).reverse()},
  ].filter(group => group.rows.length).map(group => ({
    ...group,
    rows: group.rows.map(item => ({ item, status: deadlineStatus(item, now.value) })),
  }))
})
const byCourse = computed(() => {
  const groups = new Map()
  for (const m of data.materials) {
    if (!groups.has(m.courseId)) groups.set(m.courseId, [])
    groups.get(m.courseId).push(m)
  }
  return groups
})

let timer
function tick() { now.value = Date.now() }
onMounted(() => {
  timer = setInterval(tick, 30000)
  document.addEventListener('visibilitychange', tick)
})
onUnmounted(() => {
  clearInterval(timer)
  document.removeEventListener('visibilitychange', tick)
})

function open(item) {
  message.value = error.value = ''
  editing.value = { item }
}
function saved(result) {
  editing.value = null
  message.value = data.error ? '作业已保存，列表刷新失败，请重新加载。' : '已保存作业 · 版本 ' + result.version
  const record = data.deadlines.find(item => item.id === result.id)
  if (record && filter.value !== 'all') filter.value = record.done ? 'done' : 'pending'
  tick()
}
async function change(item, checkbox) {
  const value = checkbox.checked
  checkbox.checked = item.done
  if (saving.value.has(item.id)) return
  saving.value.add(item.id)
  message.value = error.value = ''
  try { await setDone(item.id, value) }
  catch (e) { error.value = e.message }
  finally { saving.value.delete(item.id) }
}
async function showHistory(item, details) {
  if (!details.open) return
  const key = item.id + ':' + item.version
  try {
    const result = await history(item.id)
    versions.value[key] = result.versions
  } catch (e) {
    details.open = false
    error.value = e.message
  }
}
</script>

<template>
  <section aria-label="截止清单">
    <div class="section-title">
      <h2>截止清单</h2>
      <div class="controls">
        <select v-model="filter" aria-label="按完成状态筛选">
          <option value="pending">待完成</option><option value="done">已完成</option><option value="all">全部</option>
        </select>
        <button class="primary" :disabled="data.loading" @click="open()">添加作业</button>
      </div>
    </div>
    <p class="meta hint">按北京时间排序。网页内提示临期，勾选仅记录个人进度。</p>
    <p v-if="message" class="note ok" role="status">{{ message }}</p>
    <p v-if="error" class="note block" role="alert">{{ error }}</p>
    <details v-for="group in groups" :key="filter + group.name" class="deadline-group"
      :open="group.name !== '历史截止' || filter !== 'pending'">
      <summary>{{ group.name }} · {{ group.rows.length }} 项</summary>
      <div class="stack">
        <article v-for="{ item, status } in group.rows" :key="item.id" class="task" :class="{ done: finished(item) }">
          <input v-if="item.due" type="checkbox" :checked="finished(item)" :disabled="submitted(item) || saving.has(item.id)"
            :aria-label="'标记完成：' + item.title" @change="change(item, $event.target)">
          <div>
            <header class="page-heading">
              <span class="badges">
                <span class="badge" :class="status.tone">{{ status.label }}</span>
                <span v-if="!finished(item) && item.submissionStatus" class="badge">{{ statusLabels[item.submissionStatus] }}</span>
                <span class="meta">{{ courseName(item.courseId) }}</span>
              </span>
              <time v-if="item.due" :datetime="item.due">{{ format(item.due) }}</time>
              <span v-else>{{ item.dueInfo?.activityDay || '时间待确认' }}</span>
            </header>
            <h3>{{ item.title }}</h3>
            <p v-if="item.manual && imported.has(identity(item))" class="note">同课有同名、同一截止时间的导入项。两份记录独立记录进度。</p>
            <p v-if="item.dueInfo?.note" class="note" :class="{ block: item.dueInfo.conflict }">{{ item.dueInfo.note }}</p>
              <details v-if="item.dueInfo?.evidence?.length || item.dueInfo?.activityDay">
                <summary>查看截止依据</summary>
                <p v-for="(v,i) in item.dueInfo.evidence" :key="i" class="meta">{{v.source}} · {{v.text}}</p>
                <p v-if="item.dueInfo.activityDay" class="meta">成绩页日期 · {{item.dueInfo.activityDay}}</p>
              </details>
            <p v-if="item.manual">提交方式 · {{ item.submission }}</p>
            <div class="page-heading">
              <span class="meta">{{ item.source.title }}{{ item.source.locator ? ' · ' + item.source.locator : '' }} · 版本 {{ item.version }}</span>
              <div class="controls">
                <button v-if="item.manual" class="cite" @click="open(item)">更新作业</button>
                <a v-else class="cite" :href="item.source.url" target="_blank" rel="noopener noreferrer">核对原始要求 ↗</a>
                <button class="cite" @click="push('/homework?course=' + encodeURIComponent(item.courseId) + '&amp;record=' + item.id)">✦ 作业辅导</button>
              </div>
            </div>
            <details v-if="item.manual" @toggle="$event.target.open ? expanded.add(item.id) : expanded.delete(item.id)">
              <summary>查看要求、原文与同课资料</summary>
              <template v-if="expanded.has(item.id)">
                <div class="source-content">{{ item.requirements }}</div>
                <blockquote v-if="item.sourceText" class="source-content">{{ item.sourceText }}</blockquote>
                <div class="meta">同课资料 · 按课程关联</div>
                <ul v-if="byCourse.has(item.courseId)">
                  <li v-for="m in byCourse.get(item.courseId)" :key="m.id"><a class="cite" :href="m.source.url" target="_blank" rel="noopener noreferrer">{{ m.title }} ↗</a></li>
                </ul>
                <span v-else class="meta">这门课还没有已导入的资料。</span>
              </template>
            </details>
            <details v-if="item.due && item.version > 1" :key="item.version" @toggle="showHistory(item, $event.currentTarget)">
              <summary>查看变更历史</summary>
              <div v-if="!versions[item.id + ':' + item.version]" class="meta">正在读取…</div>
              <div v-for="v in versions[item.id + ':' + item.version]" :key="v.version" class="revision">
                <strong>v{{ v.version }} · {{ v.record.title }}</strong>
                <div>截止 {{ format(v.record.due) }} · 记录于 {{ format(v.recordedAt) }}</div>
                <template v-if="v.record.manual">
                  <div>提交方式 · {{ v.record.submission }}</div>
                  <div class="source-content">{{ v.record.requirements }}</div>
                  <blockquote v-if="v.record.sourceText" class="source-content">{{ v.record.sourceText }}</blockquote>
                </template>
              </div>
            </details>
          </div>
        </article>
      </div>
    </details>
    <p v-if="!groups.length" class="empty">{{ data.loading ? '正在读取…' : filter === 'done' ? '还没有已完成的作业。' : filter === 'pending' && assignments.length ? '当前课程的作业都已完成。' : '暂无作业，可在上方添加。' }}</p>
    <HomeworkEditor v-if="editing" :item="editing.item" @close="editing = null" @saved="saved" />
  </section>
</template>

<style scoped>
.task > div:only-child { grid-column: 1 / -1; }
.deadline-group {margin:14px 0}
.deadline-group > summary {cursor:pointer;font-weight:600;padding:8px 0;color:var(--color-muted)}

.controls, .badges { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.controls select { padding: 7px 10px; font-size: 14px; }
.hint { margin: -4px 0 12px; }
[role] { margin-bottom: 10px; }
time { font-size: 14px; font-weight: 600; font-variant-numeric: tabular-nums; }
h3 { margin-bottom: 6px; }
details { font-size: 14px; }
blockquote, .revision { margin: 8px 0; padding: 10px 14px; border-left: 3px solid var(--color-line); background: var(--color-paper); }
</style>
