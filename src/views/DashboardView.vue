<script setup>
import ScheduleImport from '../components/ScheduleImport.vue'
import { combineSchedules } from '../utils/timetable'
import { submitted, finished, deadlineLabel } from '../utils/deadlines'
const now = ref(Date.now())
const clockTimer = setInterval(() => { now.value=Date.now() }, 30000)
onUnmounted(()=>clearInterval(clockTimer))
import EvidenceImages from '../components/EvidenceImages.vue'
import { computed, ref, onUnmounted } from 'vue'
import { useCourseStore } from '../composables/useCourseStore'
import { usePlatform } from '../composables/usePlatform'
import { useRouter } from '../router'

const { data, load, setDone, setTaskDone } = useCourseStore()
const { state } = usePlatform()
const { push } = useRouter()
const error = ref('')
const saving = ref([])
const filter = ref('pending')
const taskFilter = ref('pending')
const courseName = (id) => data.courses.find((c) => c.id === id)?.name || id
const matches = (item) => state.courseId === 'all' || item.courseId === state.courseId
const schedules = computed(() => combineSchedules(data.schedules.filter(matches)))
const weekdayLabel = n => '一二三四五六日'[n - 1] || String(n)
const scheduleDays = computed(() => {
  const groups = []
  for (const item of schedules.value) {
    const last = groups[groups.length - 1]
    if (!last || last.weekday !== item.weekday) groups.push({ weekday: item.weekday, label: weekdayLabel(item.weekday), items: [item] })
    else last.items.push(item)
  }
  return groups
})
const materials = computed(() => data.materials.filter(matches))
const assignments = computed(() => {
  const known = data.deadlines.filter(matches)
  const keys = new Set(known.map(d=>JSON.stringify([d.courseId,d.source.url,d.source.locator])))
  const undated = materials.value.filter(d=>d.category==='作业要求' && d.dueInfo && !d.dueInfo.due &&
    !keys.has(JSON.stringify([d.courseId,d.source.url,d.source.locator])))
  return [...known, ...undated]
})
const pending = computed(() => assignments.value.filter(d=>!finished(d)).length)
const groups = computed(() => {
  const rows = assignments.value.filter(d=>filter.value==='all' || finished(d)===(filter.value==='done'))
  const dated = rows.filter(d=>d.due).sort((a,b)=>Date.parse(a.due)-Date.parse(b.due))
  return [
    {name:'即将截止',rows:dated.filter(d=>Date.parse(d.due)>=now.value)},
    {name:'截止待确认',rows:rows.filter(d=>!d.due)},
    {name:'历史截止',rows:dated.filter(d=>Date.parse(d.due)<now.value).reverse()},
  ].filter(group=>group.rows.length)
})
const tasks = computed(() => data.tasks.filter(matches).filter(t => taskFilter.value === 'all' || (taskFilter.value === 'done' ? t.done : !t.done)))
const pendingTasks = computed(() => data.tasks.filter(matches).filter(t => !t.done).length)
async function changeTask(item, done) {
  saving.value.push(item.id)
  error.value = ''
  try { await setTaskDone(item.id, done) }
  catch (e) { error.value = e.message }
  finally { saving.value = saving.value.filter(id => id !== item.id) }
}
async function change(item, done) {
  saving.value.push(item.id)
  error.value = ''
  try { await setDone(item.id, done) }
  catch (e) { error.value = e.message }
  finally { saving.value = saving.value.filter((id) => id !== item.id) }
}
const format = (due) => new Date(due).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const clock = value => {
  const secs = Math.floor(value)
  return [Math.floor(secs / 3600), Math.floor(secs / 60) % 60, secs % 60].map(n => String(n).padStart(2, '0')).join(':')
}
const sourceSummary = chapter => {
  const parts = []
  if (chapter.citations?.length && chapter.start != null) parts.push(`字幕 ${clock(chapter.start)}–${clock(chapter.end)}`)
  const pages = chapter.pages || []
  if (pages.length) parts.push(`课件 ${pages[0].filename} ${pages.map(page => `第${page.page}页`).join('、')}`)
  return parts.join(' · ')
}
</script>
<template>
  <main class="page">
    <h1>课程看板</h1>
    <div class="stats"><article><strong>{{ data.courses.length }}</strong><span>已导入课程</span></article><article><strong>{{ materials.length }}</strong><span>当前课程资料</span></article><article><strong>{{ pending + pendingTasks }}</strong><span>待办作业与学习任务</span></article></div>
    <div class="actions"><button class="primary" @click="push('/materials')">添加或查找资料</button><button class="ghost" @click="push('/replay')">整理课程回放</button><button class="ghost" :disabled="data.loading" @click="load">刷新课程数据</button></div>
    <p v-if="error" class="note block" role="alert">{{ error }}</p>
    <div class="section-title"><h2>截止清单</h2><select v-model="filter" aria-label="按完成状态筛选"><option value="pending">待完成</option><option value="done">已完成</option><option value="all">全部</option></select></div>
    <p v-if="!groups.length" class="empty">{{ data.loading ? '正在读取…' : '没有符合筛选条件的作业。' }}</p>
    <details v-for="group in groups" :key="filter+group.name" class="deadline-group"
      :open="group.name!=='历史截止' || filter!=='pending'">
      <summary>{{ group.name }} · {{ group.rows.length }} 项</summary>
      <div class="stack">
        <article v-for="item in group.rows" :key="item.id" class="task" :class="{done: finished(item)}">
          <input v-if="item.due" type="checkbox" :checked="finished(item)" :disabled="submitted(item)||saving.includes(item.id)"
            :aria-label="'标记完成：'+item.title" @change="change(item, $event.target.checked)" />
          <div>
            <span class="badge" :class="!finished(item) && Date.parse(item.due)-now<259200000 ? 'alert':'pine'">{{ deadlineLabel(item,now) }}</span>
            <h3>{{item.title}}</h3>
            <p>{{ courseName(item.courseId) }} · {{ item.due ? format(item.due)+'（北京时间）' : item.dueInfo?.activityDay || '时间待确认' }}</p>
            <p v-if="item.dueInfo?.note" class="note" :class="{block:item.dueInfo.conflict}">{{item.dueInfo.note}}</p>
            <details v-if="item.dueInfo?.evidence?.length || item.dueInfo?.activityDay">
              <summary>查看截止依据</summary>
              <p v-for="(v,i) in item.dueInfo.evidence" :key="i" class="meta">{{v.source}} · {{v.text}}</p>
              <p v-if="item.dueInfo.activityDay" class="meta">成绩页日期 · {{item.dueInfo.activityDay}}</p>
            </details>
            <a class="cite" :href="item.source.url" target="_blank" rel="noopener noreferrer">核对原始要求 ↗</a>
          </div>
        </article>
      </div>
    </details>
    <section aria-label="回放学习任务">
      <div class="section-title"><h2>回放学习任务</h2><select v-model="taskFilter" aria-label="筛选学习任务"><option value="pending">待完成</option><option value="done">已完成</option><option value="all">全部</option></select></div>
      <div class="stack"><article v-for="item in tasks" :key="item.id" class="task" :class="{ done: item.done }">
        <input type="checkbox" :checked="item.done" :disabled="saving.includes(item.id)" :aria-label="`完成学习任务：${item.title}`" @change="changeTask(item, $event.target.checked)" />
        <div><span class="badge pine">{{ item.done ? '已完成复习' : '已确认 · 待复习' }}</span><h3>{{ item.title }}</h3><p class="meta">{{ courseName(item.courseId) }} · {{ item.sourceTitle }} · 摘要 v{{ item.version }}</p>
          <details><summary>查看已确认知识点和引用</summary><article v-for="chapter in item.chapters" :key="chapter.id">
            <h4>{{ chapter.title }}</h4><p class="source-content">{{ chapter.summary }}</p>
            <EvidenceImages :citations="chapter.citations" :replay-id="item.replayId" :sources="item.sourceRecords" />
            <p v-if="sourceSummary(chapter)" class="meta">{{ sourceSummary(chapter) }}</p>
          </article></details>
          <button class="cite" @click="push(`/replay?id=${item.replayId}&version=${item.version}`)">返回确认时的回放摘要 →</button>
        </div>
      </article><p v-if="!tasks.length" class="empty">{{ taskFilter === 'done' ? '还没有已完成的复习任务。' : '暂无符合条件的学习任务。在回放页核对摘要后，可确认加入看板。' }}</p></div>
    </section>
    <section aria-label="课程课表"><div class="section-title"><h2>课程课表</h2></div>
      <ScheduleImport />
      <div v-for="day in scheduleDays" :key="day.weekday" class="stack">
        <h3>星期{{ day.label }}</h3>
        <article v-for="item in day.items" :key="item.id" class="material"><span class="badge">{{ courseName(item.courseId) }}</span><h3>星期{{ day.label }} {{ item.startTime }}–{{ item.endTime }}（北京时间）</h3><p>第 {{ item.periods || '待确认' }} 节 · {{ item.location }}</p><p v-if="item.note" class="meta">{{ item.note }}</p><a v-if="item.source.title!=='手动补充'" class="cite" :href="item.source.url" target="_blank" rel="noopener noreferrer">核对课表原页 ↗</a><details><summary>查看课表原文</summary><p>{{ item.rawText }}</p><p class="meta">{{ item.source.title }} · {{ item.source.locator }} · 版本 {{ item.version }}</p></details></article>
      </div>
    </section>
    <div class="section-title"><h2>最近保存的资料</h2><button class="ghost" @click="push('/materials')">查看全部资料</button></div>
    <div class="stack"><article v-for="item in materials.slice(0, 5)" :key="item.id" class="material"><span class="badge">{{ courseName(item.courseId) }}</span><h3>{{ item.title }}</h3><p class="meta">{{ item.source.title }} · {{ item.category }} · 版本 {{ item.version }}</p></article></div>
  </main>
</template>

<style scoped>
.deadline-group {margin:14px 0}
.deadline-group > summary {cursor:pointer;font-weight:600;padding:8px 0;color:var(--color-muted)}
</style>
