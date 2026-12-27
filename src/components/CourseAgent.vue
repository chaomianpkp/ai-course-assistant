<script setup>
import { inject, ref, computed, watch, onUnmounted, nextTick } from 'vue'
import { request, useCourseStore } from '../composables/useCourseStore'
import { useRouter } from '../router'
import { usePlatform } from '../composables/usePlatform'

const showHelp = inject('showHelp')
const emit = defineEmits(['saved'])
const product = ref('')
const formats = { draft:'作业草稿', quiz:'模拟卷', outline:'复习大纲' }
const { data } = useCourseStore()
const { state } = usePlatform()
const { push } = useRouter()
const providers = { api: '自定义 API', codex: 'Codex', claude: 'Claude Code', 'claude-cogai': 'Claude Code · cogai' }
const skills = {
  'course-qa': ['课程问答', '这门课最近讲了什么？列出课件依据。'],
  'homework-assistant': ['作业辅导', '拆解这份作业的要求，结合课件列出思路和初稿。'],
  'exam-preparation': ['备考练习', '根据课程材料制定复习计划，出三道自测题。'],
  'lecture-summary': ['回放整理', '整理最近一讲的要点和老师提到的安排，注明时间。'],
  'deadline-check': ['核查截止', '核对未完成的任务、截止时间和冲突。'],
}
const tools = { list_courses:'确认课程', get_schedule:'查看课表', get_deadlines:'核对截止',
  list_assignments:'读取作业', get_announcements:'查阅通知', search_materials:'检索资料',
  read_material:'阅读原文', search_transcripts:'搜索回放' }
const open = ref(false), provider = ref('codex'), courseId = ref(''), skill = ref('course-qa')
const recordId = ref(''), question = ref(''), room = ref({}), busy = ref(false)
const error = ref(''), hint = ref(''), feed = ref(null), disconnecting = ref(false)
const editing = ref(''), draft = ref('')
const requested = ref(null)
const conflict = computed(() => requested.value && room.value.course && requested.value.courseId !== room.value.course.id)
const targetName = computed(() => data.courses.find(c => c.id === requested.value?.courseId)?.name)
const course = computed(() => data.courses.find(c => c.id === courseId.value))
const records = computed(() => [...data.deadlines, ...data.materials].filter(r => r.courseId === courseId.value))
const last = computed(() => room.value.turns?.at(-1))
const active = computed(() => ['queued','working'].includes(last.value?.state))
const canLaunch = computed(() => provider.value === 'api' ? room.value.selected === 'api' : room.value.available?.includes(provider.value))
const needsChoice = computed(() => !room.value.selected && room.value.available?.length)
const isClaude = computed(() => room.value.provider?.startsWith('claude'))
let timer, seq = 0
const client = (action, extra = {}) => request('/api/agent', {
  method:'POST', body:JSON.stringify({ action, courseId:courseId.value, ...extra }),
})
function preselect() {
  courseId.value = requested.value?.courseId || (state.courseId === 'all' ? '' : state.courseId)
}
watch(() => state.courseId, () => {
  if (room.value.course || busy.value) return
  requested.value = null
  preselect()
})
watch(courseId, () => { recordId.value = ''; question.value = '' }, { flush:'sync' })
watch([skill, recordId], () => { product.value = '' }, {flush:'sync'})
function applyRequest() {
  const target = requested.value
  if (!target || conflict.value || active.value || editing.value || question.value.trim()) return
  if (!room.value.course) preselect()
  if (!room.value.connected) return
  skill.value = target.skill
  recordId.value = target.recordId || ''
  product.value = target.product || ''
  question.value = target.question || ''
  requested.value = null
}
function start(context) {
  open.value = true
  if (active.value || editing.value || question.value.trim() || busy.value) {
    hint.value = '请先处理当前问题或草稿，再选择其他资料。'
    return
  }
  requested.value = context
  hint.value = ''
  applyRequest()
}
defineExpose({ start })
async function sync(action = 'status') {
  if (busy.value) return
  const id = ++seq
  const prev = last.value
  if (action !== 'status') { busy.value = true; hint.value = '' }
  try {
    const next = await client(action, {
      ...['pair', 'launch'].includes(action) ? { provider:provider.value } : {},
      ...action === 'ask' ? { skill:skill.value, recordId:recordId.value, question:question.value, product:product.value } : {},
      ...action === 'cancel' ? { turn:prev?.id } : {},
    })
    if (id !== seq) return
    if (!next.course && room.value.course) {
      hint.value = action === 'clear' ? '会话已清空。' : '会话已过期，请重新连接。'
      editing.value = draft.value = question.value = ''
      recordId.value = ''
      skill.value = 'course-qa'
      preselect()
    }
    error.value = ''
    if (!next.course) provider.value = next.selected || (provider.value === 'api' ? 'codex' : provider.value)
    room.value = next
    if (next.course) courseId.value = next.course.id
    if (action === 'clear' || next.connected) applyRequest()
    if (action === 'ask') {
      question.value = ''
      product.value = ''
    }
    if (last.value?.studyId && last.value.studyId !== prev?.studyId) emit('saved')
    if (action === 'clear') disconnecting.value = false
    const changed = prev?.state !== last.value?.state || prev?.log.length !== last.value?.log.length
    if (changed && !editing.value) {
      await nextTick()
      if (feed.value) feed.value.scrollTop = feed.value.scrollHeight
    }
  } catch (e) {
    if (id === seq) error.value = e.message
  } finally { if (id === seq) busy.value = false }
}
watch(() => open.value || active.value, polling => {
  clearInterval(timer)
  if (polling) timer = setInterval(() => { if (!document.hidden && room.value.course) sync() }, 1400)
})
watch(open, visible => {
  if (visible) {
    if (!room.value.course) preselect()
    sync()
  } else if (!busy.value && (!room.value.course || conflict.value)) {
    requested.value = null
  }
})
onUnmounted(() => { clearInterval(timer); seq++ })
async function copy(value) {
  try { await navigator.clipboard.writeText(value); hint.value = '已复制。' }
  catch { error.value = '复制失败，请手动选择文字。' }
}
function openStudy(turn) {
  open.value = false
  push((turn.product === 'draft' ? '/homework' : '/practice') + '?id=' + turn.studyId)
}
function startEdit(turn) {
  editing.value = turn.id
  const refs = Object.entries(turn.sources).map(([id, s]) => '[' + id + '] ' + sourceLabel(s))
  draft.value = [turn.answer, '', '## 参考资料', ...refs].join('\n')
}
function sourceLabel(s) {
  return [s.title, s.page && '第 ' + s.page + ' 页', s.start != null && s.start + '–' + s.end + ' 秒',
    s.due, s.weekday && '星期' + '一二三四五六日'[s.weekday-1], s.startTime, s.endTime, s.location, s.beijingTime].filter(Boolean).join(' · ')
}
function save() {
  const href = URL.createObjectURL(new Blob([draft.value], {type:'text/markdown;charset=utf-8'}))
  const a = document.createElement('a')
  a.href = href
  a.download = room.value.course.name.replace(/[^\p{L}\p{N}-]/gu, '_') + '-课迹草稿.md'
  a.click()
  setTimeout(() => URL.revokeObjectURL(href), 1000)
}
</script>

<template>
  <button class="agent-launch" type="button" :aria-expanded="open" @click="open = !open">
    <span aria-hidden="true">✦</span> 课程助手<span v-if="!open && active"> · 处理中</span>
  </button>
  <Teleport to="body">
    <aside v-if="open" class="agent-panel" aria-label="课程助手" @keydown.esc="open=false">
      <header>
        <div><strong>课程助手</strong><small>{{ room.course?.name || '选择一门课程开始' }}</small></div>
        <div class="panel-tools">
          <button type="button" aria-haspopup="dialog" @click="showHelp('agent')">使用帮助</button>
          <button class="ghost" @click="open=false">收起</button>
        </div>
      </header>
      <section v-if="!room.course" class="setup">
        <h2>连接 AI 服务</h2>
        <p>所选课程的资料、附件文字、作业状态和字幕可能随提问发送给模型。</p>
        <p v-if="requested" class="context">{{ skills[requested.skill][0] }} · {{ requested.title || targetName || '请选择课程' }}</p>
        <label>授权课程<select v-model="courseId" :disabled="busy" @change="requested = null"><option value="">请选择课程</option>
          <option v-for="c in data.courses" :key="c.id" :value="c.id">{{ c.name }}</option>
        </select></label>
        <button v-if="!data.courses.length" class="text-btn" @click="open=false;push('/materials?import=1')">先导入课程 →</button>
        <p v-if="room.selected">当前使用 <strong>{{ providers[room.selected] }}</strong></p>
        <button type="button" class="text-btn" @click="open=false;push('/settings/ai')">AI 服务设置 →</button>
        <p v-if="data.user?.shared && !room.selected">服务器暂未配置 AI，请联系管理员。</p>
        <p v-else-if="needsChoice">已检测到本机配置。请先在 AI 服务设置里选择当前服务。</p>
        <template v-else>
        <label v-if="!room.selected">原生客户端<select v-model="provider" :disabled="busy">
          <option v-for="key in ['codex','claude','claude-cogai']" :key="key" :value="key">{{ providers[key] }}{{ room.available?.includes(key) ? ' · 可一键连接' : '' }}</option>
        </select></label>
        <p v-if="provider === 'api'">使用已保存的 API 服务，发送问题时才调用模型。</p>
        <p v-else-if="canLaunch">使用本机已登录的 {{ providers[provider] }}，发送问题时才调用模型。无需打开终端。</p>
        <p v-else-if="provider === 'claude-cogai'">手动配对使用 zsh 中的 claude-cogai 别名。</p>
        <button v-if="canLaunch" class="primary" :disabled="!course || busy" @click="sync('launch')">{{ busy ? '正在检查登录…' : '一键连接 ' + providers[provider] }}</button>
        <button v-if="provider !== 'api'" :class="canLaunch ? 'text-btn' : 'primary'" :disabled="!course || busy" @click="sync('pair')">{{ canLaunch ? '改用终端配对' : '生成一次性配对码' }}</button>
        </template>
        <p>课迹检索工具只读取所选课程。<span v-if="!data.user?.shared && provider !== 'api'">本机客户端已禁用命令执行。</span>连接持续 1 小时，随时可以断开。</p>
      </section>
      <template v-else>
        <div class="connection">
          <span><i :class="{online:room.connected}"></i>{{ providers[room.provider] }} · {{ room.connected ? '已连接' : room.code ? '等待配对' : '已离线' }}</span>
          <button v-if="!disconnecting" class="text-btn" @click="disconnecting=true">结束会话</button>
        </div>
        <div v-if="conflict" class="warning" role="status">当前会话仍在「{{ room.course.name }}」。请先导出草稿，再结束会话以切换到「{{ targetName }}」。
          <button class="text-btn" @click="requested=null">保留当前课程</button>
        </div>
        <div v-if="room.local && room.provider !== room.selected && !disconnecting" class="warning">服务已切换，结束旧会话后可连接新服务。</div>
        <div v-if="disconnecting" class="warning">
          断开并清空本次对话？请先导出需要的内容。
          <button class="text-btn" @click="disconnecting=false">返回</button>
          <button class="ghost" :disabled="busy" @click="sync('clear')">确认清空</button>
        </div>
        <section v-if="room.code" class="setup">
          <h2>在本机终端配对</h2>
          <p>1. 复制命令，粘贴到终端运行。Windows 请用 PowerShell。</p>
          <code>{{ room.command }}</code><button class="ghost" @click="copy(room.command)">复制启动命令</button>
          <p>2. 在提示处输入下方临时码，输入时不会显示字符。不要发到聊天中。</p>
          <strong class="code">{{ room.code }}</strong>
          <p v-if="isClaude">3. 启动时确认本地开发通道 server:keji。保持 Claude Code 打开，后续问题自动接收。</p>
          <p>5 分钟内有效。请保持终端打开，完成配对后此处会自动更新。</p>
        </section>
        <template v-else>
          <div ref="feed" class="feed" aria-live="polite">
            <p v-if="!last">可以问课程安排、查阅原文或准备练习。只保留最近 12 轮，结束前请导出需要的答案。</p>
            <article v-for="t in room.turns" :key="t.id">
              <small>{{ skills[t.skill][0] }} {{ t.context?.title }}</small>
              <div class="question">{{ t.question }}</div>
              <div v-if="t.log.length" class="trace"><span v-for="(step,i) in t.log" :key="i">{{ tools[step] || step }}</span></div>
              <p v-if="t.state==='queued'">{{ room.provider === 'api' ? '正在请求自定义 API…' : room.local ? '正在启动本机客户端…' : isClaude ? '等待 Claude Code 自动接收…若长时间等待，请检查终端中的通道授权。' : '正在等待本机 Codex 接收…' }}</p>
              <p v-if="t.state==='working'">正在整理依据…</p>
              <p v-if="t.state==='cancelled'">已取消，后续结果不再接收。</p>
              <p v-if="t.error" class="warning">{{ t.error }}</p>
              <template v-if="t.state==='done'">
                <div class="answer">{{ t.answer }}</div>
                <button v-if="t.studyId" class="primary" @click="openStudy(t)">{{ t.product === 'quiz' ? '开始答题' : t.product === 'outline' ? '查看复习大纲' : '查看作业记录' }}</button>
                <details v-if="Object.keys(t.sources).length"><summary>查看来源 · {{ Object.keys(t.sources).length }}</summary>
                  <div v-for="(s,k) in t.sources" :key="k" class="source">
                    <b>[{{ k }}] {{ sourceLabel(s) }}</b><p>{{ s.excerpt }}</p>
                    <a v-if="s.fileId" :href="'/api/records/'+s.recordId+'/files/'+s.fileId" class="cite">下载原件</a>
                  </div>
                </details>
                <button v-if="!editing && !(t.studyId && t.product==='quiz')" class="text-btn" @click="startEdit(t)">核对与导出</button>
                <template v-if="editing===t.id">
                  <textarea v-model="draft" aria-label="修改草稿" rows="8"></textarea>
                  <button class="primary" :disabled="!draft.trim()" @click="save">保存 Markdown</button>
                  <button class="ghost" @click="copy(draft)">复制</button>
                  <button class="text-btn" @click="editing=''">结束编辑</button>
                </template>
              </template>
            </article>
          </div>
          <form v-if="room.connected && !conflict" @submit.prevent="sync('ask')">
            <div class="choices">
              <select v-model="skill" aria-label="助手任务"><option v-for="(s,k) in skills" :key="k" :value="k">{{ s[0] }}</option></select>
              <select v-model="recordId" aria-label="指定作业或资料"><option value="">全课范围</option>
                <option v-for="r in records" :key="r.id" :value="r.id">{{ r.category || '作业' }} · {{ r.title }}</option>
              </select>
            </div>
            <label v-if="skill === 'exam-preparation' || skill === 'homework-assistant'">生成结果
              <select v-model="product" aria-label="生成结果">
                <option value="">仅在会话中回答</option>
                <template v-if="skill === 'exam-preparation'">
                  <option value="outline">保存为复习大纲</option>
                  <option value="quiz">保存为单选模拟卷</option>
                </template>
                <option v-else-if="records.some(r => r.id === recordId && (r.kind === 'deadline' || r.category === '作业要求'))" value="draft">保存为作业草稿</option>
              </select>
            </label>
            <small v-if="product">发送后，{{ formats[product] }}和引用会保存在当前课程，供你核对。</small>
            <textarea v-model="question" rows="3" maxlength="3000" aria-label="提问" :placeholder="skills[skill][1]"></textarea>
            <div class="send">
              <small>{{ room.provider === 'api' ? '自定义 API' : room.local ? '本机自动运行 · 无需终端' : isClaude ? 'Claude Code 自动接收 · 请保持终端打开' : '发送后由本机 Codex 处理' }}</small>
              <button v-if="active" type="button" :disabled="busy" class="ghost" @click="sync('cancel')">取消本轮</button>
              <button v-else class="primary" :disabled="busy || !question.trim()">发送</button>
            </div>
          </form>
        </template>
      </template>
      <div v-if="error || hint" :role="error ? 'alert':'status'" class="warning">{{ error || hint }}</div>
    </aside>
  </Teleport>
</template>

<style scoped>
.panel-tools { display:flex; gap:12px; flex:none; align-items:center }
.agent-launch { flex:none; background:#e2f2ec; color:#0e5d4e; border:1px solid #bddbd0; border-radius:20px; padding:7px 15px; font-weight:600 }
.context { padding:10px 12px; color:var(--color-pine); background:#eaf6f2; border-radius:8px; }
.agent-panel { position:fixed; z-index:60; inset:12px 12px 12px auto; display:flex; flex-direction:column; width:min(440px,calc(100vw - 24px)); border:1px solid var(--color-line); border-radius:18px; background:white; box-shadow:0 12px 52px #0d312b29; overflow:auto; overflow-wrap:anywhere; font-size:14px; line-height:1.65 }
header,.connection,.send,.choices { display:flex; align-items:center; justify-content:space-between; gap:10px }
header,form,.setup,.feed { padding:18px 20px }
header { background:#153c36; color:white }
header strong { font-size:18px }
header small { color:#d1e8e0 }
small { display:block; color:var(--color-muted) }
.connection,.warning { padding:10px 20px; background:#f2f7f5 }
.connection i { display:inline-block; width:8px; height:8px; border-radius:50%; margin-right:7px; background:#ba7227 }
.connection .online { background:var(--color-pine) }
.setup { overflow-y:auto; display:grid; gap:14px }
.setup h2 { font-size:18px; margin:0 }
.setup label { display:grid; gap:6px; min-width:0 }
select,textarea,code { width:100%; min-width:0; border-radius:9px; padding:9px; border:1px solid var(--color-line); font:inherit; background:white }
code,.code { background:#f2f7f5; font-family:monospace; padding:12px; border-radius:9px; word-break:break-all }
.code { font-size:20px; text-align:center; letter-spacing:2px }
.feed { flex:1; min-height:120px; overflow-y:auto }
article+article { margin-top:20px; border-top:1px solid var(--color-line); padding-top:16px }
.question,.answer { white-space:pre-wrap; margin:9px 0 }
.question { background:#e5f4ef; border-radius:10px; padding:10px 13px }
.trace span { display:inline-block; font-size:12px; color:var(--color-muted); margin-right:10px }
.source { border-left:2px solid var(--color-pine); padding:5px 10px; margin:8px 0; font-size:13px }
summary { cursor:pointer; color:var(--color-pine) }
form { border-top:1px solid var(--color-line) }
.choices select:first-child { flex:0 0 112px }
textarea { margin:10px 0; display:block; resize:vertical }
.text-btn { color:var(--color-pine); font-weight:600; padding:5px; background:none; border:none }
.warning { color:#864422; background:#fff5e7 }
</style>
