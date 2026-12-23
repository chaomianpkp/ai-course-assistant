<script setup>
import { computed, inject, nextTick, onUnmounted, ref, watch } from 'vue'
import { request, useCourseStore } from '../composables/useCourseStore'
import { useStudyTask } from '../composables/useStudyTask'
import { usePlatform } from '../composables/usePlatform'
import { useRouter } from '../router'
import PracticePaper from '../components/PracticePaper.vue'
import DraftReview from '../components/DraftReview.vue'

const { data } = useCourseStore()
const { state } = usePlatform()
const { path, query, push } = useRouter()
const homework = computed(() => path.value === '/homework')
const openAgent = inject('openAgent')
const revision = inject('studyRevision')
const panel = ref(null)
const editor = ref(null)
const justSaved = ref('')
const { service, provider, task, busy, running, problem, title, progress, start, cancel, refresh } = useStudyTask(saved)
const sameScope = computed(() => task.value?.courseId === courseId.value &&
  (homework.value ? task.value.product === 'draft' && task.value.recordId === recordId.value : task.value.product !== 'draft'))
const taskCourse = computed(() => data.courses.find(c => c.id === task.value?.courseId)?.name)
const canGenerate = computed(() => service.value?.ready && !busy.value && !loading.value && !saving.value && !editor.value?.dirty)

const items = ref([]), selected = ref(null), loading = ref(false), saving = ref(false)
const error = ref(''), notice = ref('')
const courseId = ref('')
const recordId = ref('')
const scopeId = ref('')
const topic = ref('')
const labels = { draft:'草稿', gap:'材料不足', outline:'复习大纲', quiz:'模拟卷' }
const course = computed(() => data.courses.find(c => c.id === courseId.value))
const materials = computed(() => data.materials.filter(m => m.courseId === courseId.value))
const sourceKey = r => JSON.stringify([r.source.url, r.source.locator])
const assignments = computed(() => {
  const known = data.deadlines.filter(r => r.courseId === courseId.value)
  const requirements = new Map(materials.value.filter(m => m.category === '作业要求').map(m => [sourceKey(m), m]))
  const rows = known.map(r => {
    const match = requirements.get(sourceKey(r))
    requirements.delete(sourceKey(r))
    return {...r, content:r.requirements || match?.content}
  })
  return [...rows, ...requirements.values()]
})
const record = computed(() => assignments.value.find(r => r.id === recordId.value))
const history = computed(() => items.value.filter(item => item.courseId === courseId.value &&
  (homework.value ? ['draft','gap'].includes(item.kind) && item.recordId === recordId.value :
    ['quiz','outline'].includes(item.kind))))
const latestDraft = computed(() => history.value.find(i => i.kind === 'draft'))
const dateLabel = value => new Date(value).toLocaleString('zh-CN', {month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit'})
let sequence = 0
let disposed = false
onUnmounted(() => { disposed = true; sequence++ })

function chooseCourse(id) {
  courseId.value = id
  recordId.value = assignments.value[0]?.id || ''
  scopeId.value = topic.value = ''
}
function show(id) {
  const params = id ? {id} : {course:courseId.value}
  if (!id && homework.value && recordId.value) params.record = recordId.value
  push(path.value + '?' + new URLSearchParams(params))
}
async function read() {
  if (!data.loaded || disposed) return
  const current = ++sequence
  loading.value = true
  error.value = ''
  selected.value = null
  try {
    const list = (await request('/api/study')).items
    if (current !== sequence) return
    items.value = list
    const linked = list.find(i => i.id === query.value.id)
    if (query.value.id && (!linked || homework.value !== ['draft','gap'].includes(linked.kind))) {
      throw new Error('找不到这条学习记录，请从列表重新选择。')
    }
    const targetCourse = data.courses.find(c => c.id === query.value.course)
    const id = linked?.courseId || targetCourse?.id || courseId.value || (state.courseId !== 'all' && state.courseId) || data.courses[0]?.id
    if (id && id !== courseId.value) chooseCourse(id)
    if (homework.value) {
      const assignment = assignments.value.find(r => r.id === query.value.record)
      recordId.value = linked?.recordId || assignment?.id || record.value?.id || assignments.value[0]?.id || ''
      if (query.value.record && !assignment) throw new Error('找不到指定的作业，请从列表重新选择。')
    }
    const target = linked || history.value[0]
    if (target) {
      const detail = await request('/api/study/' + target.id)
      if (current === sequence) selected.value = detail
    }
  } catch (e) { if (current === sequence) error.value = e.message }
  finally { if (current === sequence) loading.value = false }
  if (current === sequence && selected.value && query.value.id && window.matchMedia('(max-width:900px)').matches) {
    await nextTick()
    panel.value?.scrollIntoView({block:'start'})
  }
}
watch([() => data.loaded, path, query], () => {
  notice.value = ''
  read()
}, {immediate:true})
watch(revision, refreshList)
async function refreshList() {
  if (!selected.value) return read()
  const current = sequence
  try {
    const list = await request('/api/study')
    if (sequence === current) items.value = list.items
  } catch (e) { if (sequence === current) error.value = e.message }
}

function saved(result) {
  if (sameScope.value && !saving.value && !editor.value?.dirty && !loading.value) {
    show(result.studyId)
  } else {
    justSaved.value = result.studyId
    refreshList()
  }
}
function openResult() {
  const route = task.value.product === 'draft' ? '/homework' : '/practice'
  push(route + '?id=' + task.value.studyId)
  justSaved.value = ''
}
function generate(product) {
  if (!canGenerate.value) return
  justSaved.value = notice.value = error.value = ''
  const prompts = {
    draft:'请核对这份作业的要求，依据本课资料撰写分段草稿。材料不足时请列出缺口。',
    outline:'复习大纲',
    quiz:'根据课程资料出 5 道单选模拟题，每题附解析与来源。',
  }
  start({courseId:courseId.value, skill:homework.value ? 'homework-assistant' : 'exam-preparation',
    product, recordId:homework.value ? recordId.value : scopeId.value,
    question:prompts[product] + (!homework.value && topic.value.trim() ? ' · ' + topic.value.trim() : '')})
}

async function update(body) {
  if (saving.value || !selected.value) return
  const id = selected.value.id
  saving.value = true
  notice.value = error.value = ''
  try {
    const result = await request('/api/study/' + id, {method:'PATCH',body:JSON.stringify(body)})
    if (disposed || selected.value?.id !== id) return
    if (result.id !== id) show(result.id)
    else {
      await read()
      if (!error.value) notice.value = body.action === 'confirm' ? '草稿已确认。请自行提交作业。' : '已交卷，成绩和解析已保存。'
    }
  } catch (e) { if (!disposed) error.value = e.message }
  finally { saving.value = false }
}
</script>

<template>
  <main class="page study">
    <header class="page-heading">
      <h1>{{ homework ? '作业辅导' : '备考练习' }}</h1>
      <label v-if="data.courses.length" class="course-select"><span>课程</span>
        <select aria-label="学习课程" :value="courseId" :disabled="saving || loading || editor?.dirty" @change="chooseCourse($event.target.value);show('')">
          <option v-for="c in data.courses" :key="c.id" :value="c.id">{{ c.name }}</option>
        </select>
      </label>
    </header>
    <p v-if="error" class="note block" role="alert">{{ error }} <button class="cite" v-if="!editor?.dirty" @click="show('')">重读列表</button></p>
    <p v-if="notice" class="note ok" role="status">{{ notice }}</p>
    <section v-if="data.loaded && !data.courses.length" class="detail">
      <h2>先添加一门课</h2>
      <p class="meta">导入课程后，助手可以依据作业、课件和回放字幕提供帮助。</p>
      <button class="primary" @click="push('/materials?import=1')">导入教学网课程</button>
      <button class="cite" @click="push('/')">去看板添加作业</button>
    </section>
    <template v-else-if="course">
      <section class="detail composer">
        <div class="setup">
          <template v-if="homework">
            <div v-if="record">
              <label>选择作业
                <select class="field" aria-label="选择作业" v-model="recordId" :disabled="saving || loading || editor?.dirty" @change="show('')">
                  <option v-for="r in assignments" :value="r.id" :key="r.id">{{ r.title }}{{ r.due ? ' · ' + dateLabel(r.due) : '' }}</option>
                </select>
              </label>
              <details class="requirements">
                <summary>核对作业要求 · {{ record.source.title }}</summary>
                <p class="body">{{ record.content || '请打开原始要求核对题目和附件。' }}</p>
                <p v-if="record.submission">提交方式 · {{ record.submission }}</p>
                <a v-if="record.source.url" class="cite" :href="record.source.url" target="_blank" rel="noopener noreferrer">打开原始要求 ↗</a>
              </details>
            </div>
            <div v-else>
              <h2>这门课还没有作业</h2>
              <p class="meta">在看板添加个人作业，或从教学网同步作业要求。</p>
            </div>
            <button v-if="record" class="primary" :disabled="!canGenerate" @click="generate('draft')">✦ 生成作业草稿</button>
            <button v-else class="ghost" @click="push('/')">去课程看板</button>
          </template>
          <template v-else>
            <label>重点资料
              <select class="field" aria-label="重点资料" v-model="scopeId" :disabled="busy">
                <option value="">全课范围</option>
                <option v-for="m in materials" :key="m.id" :value="m.id">{{ m.title }}</option>
              </select>
            </label>
            <label>复习重点（可选）
              <input v-model="topic" :disabled="busy" class="field" placeholder="例如，第 3 章的核心概念" maxlength="300">
            </label>
            <div class="actions">
              <button class="ghost" :disabled="!canGenerate" @click="generate('outline')">生成大纲</button>
              <button class="primary" :disabled="!canGenerate" @click="generate('quiz')">✦ 生成模拟卷</button>
            </div>
          </template>
        </div>
        <div v-if="record || !homework" class="service">
          <template v-if="service?.ready">
            <button class="provider" @click="push('/settings/ai')">{{ provider }} ↗</button>
            <span>生成时会将本课相关内容发送给所选服务，可能消耗额度。</span>
          </template>
          <template v-else-if="service">
            <strong>请先选择 AI 服务</strong>
            <button class="cite" @click="push('/settings/ai')">去配置 →</button>
            <button class="cite" @click="openAgent({ courseId, recordId:homework ? recordId : scopeId,
              skill:homework ? 'homework-assistant' : 'exam-preparation', product:homework ? 'draft' : '' })">手动连接课程助手</button>
          </template>
          <span v-else-if="!problem">正在检查 AI 服务…</span>
          <span v-if="editor?.dirty">{{ homework ? '请先保存或取消编辑。' : '请先交卷，再生成新内容。' }}</span>
        </div>
        <div v-if="busy" class="task" role="status">
          <span class="spinner" aria-hidden="true"></span>
          <div><strong>{{ running && !sameScope ? taskCourse + ' · ' : '' }}正在生成{{ title }}</strong>
            <p>{{ progress }}</p>
          </div>
          <button v-if="running" class="cite" @click="cancel">取消生成</button>
        </div>
        <p v-if="problem" class="note block" role="alert">{{ problem }} <button class="cite" @click="refresh">刷新状态</button></p>
        <div v-else-if="!busy && task && justSaved === task.studyId && selected?.id !== justSaved" class="task" role="status">
          <div>{{ taskCourse }} · {{ title }}已保存</div>
          <button :disabled="editor?.dirty" class="cite" @click="openResult">查看结果 →</button>
        </div>
        <template v-else-if="!busy && sameScope">
          <p v-if="task.error" class="note block" role="alert">{{ task.error }}
            <button class="cite" :disabled="!canGenerate" @click="generate(task.product)">重新生成</button>
          </p>
          <p v-else-if="task.state === 'cancelled'" class="meta feedback" role="status">已取消生成，历史记录已保留。</p>
          <p v-else-if="task.message" class="note" role="status">{{ task.message }}</p>
        </template>
      </section>
      <div class="study-layout">
        <section class="detail history" aria-label="学习记录">
          <h2>{{ homework ? '历史版本' : '复习记录' }} <small>{{ history.length }}</small></h2>
          <button v-for="item in history" :key="item.id" :aria-current="selected?.id === item.id ? 'true' : undefined"
            :disabled="saving || loading || editor?.dirty" @click="show(item.id)">
            <strong>{{ labels[item.kind] }}{{ item.kind === 'draft' ? ' v' + item.version : '' }}</strong>
            <span v-if="item.confirmedAt" class="badge pine">已确认</span>
            <p v-if="!homework">{{ item.title }}</p>
            <small>{{ dateLabel(item.createdAt) }}{{ item.kind === 'quiz' ? ' · 已答 ' + item.attempts + ' 次' : '' }}</small>
          </button>
          <p v-if="!history.length && !loading" class="meta">暂无记录</p>
        </section>
        <section ref="panel" class="detail detail-pane">
          <p v-if="loading" role="status">正在读取…</p>
          <template v-else-if="selected">
            <DraftReview ref="editor" v-if="selected.kind === 'draft'" :key="selected.id" :item="selected" :saving="saving"
              :latest="latestDraft?.id === selected.id" :current="selected.current && record?.version === selected.recordVersion" @update="update" />
            <PracticePaper ref="editor" v-else-if="selected.kind === 'quiz'" :key="selected.id" :item="selected" :saving="saving" @update="update"/>
            <template v-else>
              <p class="kicker">{{ selected.kind === 'gap' ? '材料不足 · 补齐后再生成' : '复习大纲 · AI 生成' }}</p>
              <h2>{{ selected.title }}</h2><p class="body">{{ selected.content }}</p>
            </template>
            <details v-if="Object.keys(selected.sources).length" class="sources">
              <summary>核对来源 · {{ Object.keys(selected.sources).length }}</summary>
              <div v-for="(s,k) in selected.sources" :key="k">
                <strong>[{{ k }}] {{ s.title }}</strong>
                <span v-if="s.page"> · 第 {{ s.page }} 页</span>
                <button v-if="s.replayId" class="cite" @click="push('/replay?id=' + s.replayId)">{{ s.start }}–{{ s.end }} 秒 · 回放 ↗</button>
                <a v-if="s.fileId" class="cite" :href="'/api/records/'+s.recordId+'/files/'+s.fileId">查看原件 ↗</a>
                <p class="body">{{ s.excerpt }}</p>
              </div>
            </details>
          </template>
          <template v-else-if="busy && (sameScope || !running)">
            <h2>生成后将在这里显示</h2>
            <p class="meta">可以切换页面，稍后回到这里查看结果。</p>
          </template>
          <template v-else>
            <h2>{{ homework ? '核对依据，再完善草稿' : '从大纲到自测' }}</h2>
            <p class="meta">{{ homework ? '草稿会标出每段依据。缺少材料时会列出待补充内容，确认后仍需自行提交。' : '生成大纲梳理重点，或用单选题自测。交卷后可核对解析和历次成绩。' }}</p>
          </template>
        </section>
      </div>
    </template>
  </main>
</template>

<style scoped>
.study { overflow-wrap:anywhere }
.page-heading { margin-bottom:22px }
.setup { display:flex; gap:16px; align-items:flex-end; flex-wrap:wrap }
.setup > label,.setup > div:not(.actions) { flex:1 1 215px; min-width:0 }
.setup label { font-size:14px; color:var(--color-muted) }
.field { display:block; width:100%; margin-top:6px; padding:10px 12px; height:44px; border:1px solid var(--color-line); border-radius:10px; background:white; color:var(--color-ink); text-overflow:ellipsis }
.composer { margin-bottom:20px }
.setup .actions { margin:0 }
.setup button { min-height:44px }
button:disabled { cursor:not-allowed; opacity:.56 }
.service,.task { display:flex; align-items:center; gap:10px; font-size:13px }
.service { margin-top:16px; padding-top:14px; border-top:1px solid var(--color-line); color:var(--color-muted); flex-wrap:wrap }
.provider { color:var(--color-pine); font-weight:600 }
.task { padding:12px 16px; border-radius:10px; background:#edf8f3; color:var(--color-pine); font-size:14px }
.task,.feedback { margin-top:14px }
.task div { flex:1; min-width:0 }
.task p { font-size:13px; margin-top:4px }
.spinner { width:16px; height:16px; border-radius:50%; border:2px solid #accfc5; border-top-color:var(--color-pine); animation:spin 1s linear infinite }
@keyframes spin { to { transform:rotate(360deg) } }
@media(prefers-reduced-motion:reduce) { .spinner { animation:none } }
.study-layout { display:grid; grid-template-columns: minmax(210px,28%) minmax(0,1fr); gap:18px; align-items:start }
.history { padding:16px; max-height:66vh; overflow:auto }
.history h2 { font-size:16px; margin:0 4px 12px }
.history button { width:100%; display:block; text-align:left; padding:12px; border-radius:10px; margin-top:4px; font-size:14px }
.history button:hover { background:var(--color-paper) }
.history button[aria-current] { color:var(--color-pine); background:#e8f5ef; box-shadow:inset 3px 0 var(--color-pine) }
.history button small { display:block; margin-top:5px }
.history small { font-size:13px; color:var(--color-muted) }
.history p { margin:5px 0; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden }
.history .badge { margin-left:10px }
.body { white-space:pre-wrap; line-height:1.85; margin:12px 0 }
.sources { border-top:1px solid var(--color-line); margin-top:20px; padding-top:16px }
.sources div { padding-top:16px; font-size:14px }
summary { cursor:pointer; color:var(--color-pine); font-size:14px }
.requirements { margin-top:12px }
@media(max-width:900px) {
  .study-layout { grid-template-columns:minmax(0,1fr) }
  .course-select > span { display:none }
  .course-select { flex:0 1 58% }
  .course-select select { width:100%; max-width:100% }
  .history { max-height:170px }
  .setup .actions,.setup > button { width:100% }
  .setup .actions button { flex:1 }
  .detail-pane { scroll-margin-top:12px }
  .detail { padding:16px }
}
</style>
