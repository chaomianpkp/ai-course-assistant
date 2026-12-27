<script setup>
import DeadlineList from '../components/DeadlineList.vue'
import ScheduleImport from '../components/ScheduleImport.vue'
import { combineSchedules } from '../utils/timetable'
import { finished } from '../utils/deadlines'
import EvidenceImages from '../components/EvidenceImages.vue'
import { computed, inject, ref, watch } from 'vue'
import { useCourseStore } from '../composables/useCourseStore'
import { usePlatform } from '../composables/usePlatform'
import { useListState, useRouter } from '../router'
import { matchesTerms, searchTerms } from '../utils/search'

const { data, load, setTaskDone } = useCourseStore()
const { state } = usePlatform()
const { push } = useRouter()
const openAgent = inject('openAgent')
const courses = computed(() => {
  const counts = new Map()
  for (const item of data.materials) counts.set(item.courseId, (counts.get(item.courseId) || 0) + 1)
  const lectures = new Map(data.collections.map(c => [c.courseId, c.recordings?.length || 0]))
  return data.courses.filter(c => state.courseId === 'all' || c.id === state.courseId)
    .map(c => ({ ...c, files: counts.get(c.id) || 0, lectures: lectures.get(c.id) || 0 }))
})
function visit(course, path) {
  state.courseId = course.id
  push(path)
}
const error = ref('')
const saving = ref([])
const { courseSearch, taskFilter, deadlineFilter } = useListState({
  courseSearch:'', taskFilter:'pending', deadlineFilter:'pending',
}, state)
watch(() => state.courseId, () => { courseSearch.value = '' })
const results = computed(() => {
  const terms = searchTerms(courseSearch.value)
  return courses.value.filter(c => matchesTerms(terms, [c.name, c.id]))
})
const courseName = (id) => data.courses.find((c) => c.id === id)?.name || id
const matches = (item) => state.courseId === 'all' || item.courseId === state.courseId
const schedules = computed(() => combineSchedules(data.schedules.filter(matches)))
const weekdayLabel = n => '一二三四五六日'[n - 1] || String(n)
const materials = computed(() => data.materials.filter(matches))
const assignments = computed(() => {
  const known = data.deadlines.filter(matches)
  const keys = new Set(known.map(d=>JSON.stringify([d.courseId,d.source.url,d.source.locator])))
  const undated = materials.value.filter(d=>d.category==='作业要求' && d.dueInfo && !d.dueInfo.due &&
    !keys.has(JSON.stringify([d.courseId,d.source.url,d.source.locator])))
  return [...known, ...undated]
})
const pending = computed(() => assignments.value.filter(d=>!finished(d)).length)
const tasks = computed(() => data.tasks.filter(matches).filter(t => taskFilter.value === 'all' || (taskFilter.value === 'done' ? t.done : !t.done)))
const pendingTasks = computed(() => data.tasks.filter(matches).filter(t => !t.done).length)
async function changeTask(item, done) {
  saving.value.push(item.id)
  error.value = ''
  try { await setTaskDone(item.id, done) }
  catch (e) { error.value = e.message }
  finally { saving.value = saving.value.filter(id => id !== item.id) }
}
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
    <header class="page-heading">
      <div>
        <h1>课程看板</h1>
        <p v-if="courses.length" class="overview">{{ courses.length }} 门课程　·　{{ pending }} 项作业待完成　·　{{ pendingTasks }} 项待复习</p>
      </div>
      <div v-if="courses.length" class="actions">
        <button class="ghost" :disabled="data.loading" @click="load">{{ data.loading ? '刷新中…' : '刷新课程数据' }}</button>
        <button class="primary" @click="push('/materials?import=1')">{{ data.user?.shared ? '导入课程文件' : '导入教学网课程' }}</button>
      </div>
    </header>
    <section v-if="data.loaded && !data.courses.length" class="welcome">
      <div>
        <h2>先添加一门课</h2>
        <p>{{ data.user?.shared ? '导入课程文件，或添加作业来创建课程。' : '从教学网同步通知、作业、课件和回放目录。也可以直接添加作业，创建自己的课程。' }}</p>
        <div class="actions">
          <button class="primary" @click="push('/materials?import=1')">{{ data.user?.shared ? '导入课程文件' : '导入教学网课程' }}</button>
          <button class="ghost" @click="push('/replay')">导入本地视频</button>
        </div>
      </div>
      <svg viewBox="0 0 240 154" fill="none" aria-hidden="true">
        <path fill="#bbdcd2" d="M18 55Q16 48 25 48h70l13 13h112v78H27z"/>
        <g transform="rotate(-9 104 72)"><rect x="55" y="14" width="112" height="111" rx="7" fill="#fff" stroke="#80b7a8" stroke-width="2"/>
          <path stroke="#89bbae" stroke-width="4" d="M71 34h37M71 48h78M71 60h78"/></g>
        <path fill="#227662" d="M25 79q0-6 7-6h74l10-10h105q8 0 6 9l-10 59q-1 8-9 8H36z"/>
        <path fill="#449782" d="M27 79h177l-8 60H36z"/>
        <circle cx="180" cy="105" r="25" fill="#fdf9e9"/>
        <path d="M170 105l7 7 14-16" stroke="#24735f" stroke-width="5" stroke-linejoin="round" stroke-linecap="round"/>
      </svg>
    </section>
    <div class="board" :class="{ single: !courses.length }">
      <div>
        <p v-if="error" class="note block" role="alert">{{ error }}</p>
        <DeadlineList v-model:filter="deadlineFilter" :assignments="assignments" />
        <section v-if="data.tasks.some(matches)" aria-label="回放学习任务">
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
      </div>
      <div v-if="courses.length">
        <section class="course-list" aria-label="我的课程">
          <div class="page-heading">
            <h2>我的课程</h2>
            <button v-if="state.courseId !== 'all' && data.courses.length > 1" class="quiet" @click="state.courseId = 'all'">显示全部</button>
          </div>
          <input v-if="courses.length > 4 || courseSearch" v-model="courseSearch" class="search" type="search"
            maxlength="100" aria-label="搜索我的课程" placeholder="输入课程名或编号" />
          <p v-if="!results.length" class="meta">没有匹配的课程。<button class="quiet" @click="courseSearch = ''">清除搜索</button></p>
          <article v-for="c in results" :key="c.id">
            <h3>{{ c.name }}</h3>
            <div class="links">
              <button @click="visit(c, '/materials')">资料 {{ c.files }}</button>
              <button @click="visit(c, '/replay')">{{ c.lectures ? '课堂实录 ' + c.lectures + ' 讲' : '回放' }}</button>
              <button @click="openAgent({ skill:'course-qa', courseId:c.id })">问答</button>
              <button @click="push('/practice?course=' + encodeURIComponent(c.id))">备考</button>
            </div>
          </article>
        </section>
        <section aria-label="课程课表">
          <div class="section-title"><h2>课程课表</h2><span v-if="schedules.length">北京时间</span></div>
          <ScheduleImport />
          <div v-if="schedules.length" class="stack schedule">
            <article v-for="item in schedules" :key="item.id" class="material">
              <span class="badge">{{ courseName(item.courseId) }}</span>
              <h3>星期{{ weekdayLabel(item.weekday) }} {{ item.startTime }}–{{ item.endTime }}</h3>
              <p>{{ item.periods ? '第 ' + item.periods + ' 节' : '节次待确认' }} · {{ item.location }}</p>
              <p v-if="item.note" class="meta">{{ item.note }}</p>
              <details>
                <summary>查看课表来源</summary>
                <p>{{ item.rawText }}</p>
                <p class="meta">{{ item.source.title }} · {{ item.source.locator }} · 版本 {{ item.version }}</p>
                <a v-if="item.source.title !== '手动补充'" class="cite" :href="item.source.url" target="_blank" rel="noopener noreferrer">核对课表原页 ↗</a>
              </details>
            </article>
          </div>
        </section>
      </div>
    </div>
  </main>
</template>

<style scoped>
.board { display:grid; grid-template-columns:minmax(0, 1.55fr) minmax(320px, 1fr); gap:28px; margin-top:26px }
.board > div { min-width:0; overflow-wrap:anywhere }
.schedule { margin-top:12px }
.board.single { grid-template-columns:minmax(0, 1fr) }
.board :deep([aria-label="截止清单"] > .section-title) { margin-top:0 }
.overview,.welcome p { margin-top:7px; color:var(--color-muted); line-height:1.7; font-size:14px }
.welcome { display:flex; margin-top:24px; justify-content:space-between; gap:24px; align-items:center; padding:28px 32px; background:linear-gradient(110deg,#e6f4ed,#f0f6f2); border:1px solid #cce4da; border-radius:16px }
.welcome h2 { font-size:23px; color:#154d43; margin:0 }
.welcome p { max-width:31em; margin-bottom:20px }
.welcome svg { width:clamp(145px,21vw,220px); flex:none }
.course-list { background:white; border:1px solid var(--color-line); border-radius:14px; padding:0 18px }
.course-list .search { width:100%; margin-bottom:12px; font-size:14px }
.course-list h2 { font-size:18px; margin:0 }
.course-list .page-heading { padding:16px 0 }
.course-list article { padding:14px 0 11px; border-top:1px solid var(--color-line) }
.course-list h3 { font-size:15px; line-height:1.5; margin:0 }
.links { display:flex; gap:4px 16px; flex-wrap:wrap; margin-top:6px }
.links button,.quiet { font-size:13px; color:var(--color-pine); padding:5px 0; font-weight:600 }
.links button:hover,.quiet:hover { text-decoration:underline }
@media (max-width:1050px) { .board { grid-template-columns:minmax(0,1fr) } }
@media (max-width:650px) { .welcome { padding:20px } .welcome svg { display:none } .links button { min-height:36px } }
</style>
