<script setup>
import { computed, inject, ref, watch } from 'vue'
import { statusLabels } from '../utils/deadlines'
import { useCourseStore } from '../composables/useCourseStore'
import { usePlatform } from '../composables/usePlatform'
import { useListState, useRouter } from '../router'
import { matchesTerms, searchTerms } from '../utils/search'
import MatchedText from '../components/MatchedText.vue'
import TeachingLogin from '../components/TeachingLogin.vue'

const port = import.meta.env.DEV ? '8765' : window.location.port
const { data, history, connector, load, importBundle } = useCourseStore()
const { state } = usePlatform()
const { push, query } = useRouter()
const openAgent = inject('openAgent')
const showHelp = inject('showHelp')
const message = ref('')
const error = ref('')
const filePicker = ref(null)
const pending = ref(null)
const saving = ref(false)
async function chooseFile(event) {
  const file = event.target.files[0]
  event.target.value = ''
  pending.value = null
  error.value = message.value = ''
  if (!file) return
  saving.value = true
  try {
    if (file.size > 2 * 1024 * 1024) throw new Error('课程文件不能超过 2 MB')
    const bundle = JSON.parse(await file.text())
    if (typeof bundle?.course?.name !== 'string' || !Array.isArray(bundle.materials) ||
        !Array.isArray(bundle.deadlines)) throw new Error('请使用包含课程、资料和截止事项的课迹 JSON 文件')
    pending.value = bundle
    showImport.value = true
  } catch (e) {
    error.value = e instanceof SyntaxError ? '无法读取，请选择有效的 JSON 文件' : e.message
  } finally { saving.value = false }
}
async function confirmFile() {
  saving.value = true
  error.value = ''
  try {
    await importBundle(pending.value)
    pending.value = null
    message.value = '课程已导入'
  } catch (e) { error.value = e.message }
  finally { saving.value = false }
}
const { keyword, category, limit, showImport } = useListState({
  keyword:'', category:'all', limit:12, showImport:null,
}, state)
const expanded = ref('')
const versions = ref([])
const matches = item => state.courseId === 'all' || item.courseId === state.courseId
const courseName = id => data.courses.find(c => c.id === id)?.name || id
const syncs = computed(() => data.collections.filter(matches))
const library = computed(() => data.materials.filter(matches))
const categories = computed(() => [...new Set(library.value.map(item => item.category))])
const recordings = computed(() => syncs.value.filter(s => s.recordings?.length))
const replays = computed(() => data.replays.filter(matches))
const importing = computed(() => showImport.value ?? (query.value.import === '1' || (data.loaded && !data.courses.length)))
const terms = computed(() => searchTerms(keyword.value))
const visible = computed(() => library.value.filter(item => {
  if (category.value !== 'all' && item.category !== category.value) return false
  if (!terms.value.length) return true
  return matchesTerms(terms.value, [item.title, item.content, courseName(item.courseId), item.source.title,
    item.source.locator, ...(item.files || []).map(f => f.filename), ...(item.attachments || []).map(f => f.title)])
}))
const replaySources = computed(() => replays.value.filter(r =>
  matchesTerms(terms.value, [r.title, courseName(r.courseId), r.filename])))
const longText = text => text.length > 180 || text.split('\n').length > 4
const fileStem = name => (name || '').replace(/\.[a-z0-9]{1,5}$/i, '').replace(/\s+/g, '').toLowerCase()
const pendingLinks = item => (item.attachments || []).filter(link => !(item.files || []).some(file =>
  file.sourceUrl ? file.sourceUrl === link.url : fileStem(file.filename) === fileStem(link.title)))
const showContent = item => {
  const text = (item.content || '').trim()
  if (!text) return false
  const listing = text.startsWith('已附加文件') || /^已发布\d+个附件/.test(text)
  return !(listing && (item.files?.length || item.attachments?.length))
}

function resetFilters() {
  keyword.value = ''
  category.value = 'all'
}
watch(() => state.courseId, resetFilters)
watch(() => query.value.import, () => { showImport.value = null })
watch([terms, category, () => state.courseId], () => {
  limit.value = 12
  expanded.value = ''
})

async function copyConnection() {
  message.value = error.value = ''
  try {
    const { pairingCode } = await connector()
    await navigator.clipboard.writeText(pairingCode)
    message.value = '连接码已复制，请粘贴到教学网导入助手。'
  } catch (e) { error.value = e.message }
}

async function showHistory(id) {
  if (expanded.value === id) { expanded.value = ''; return }
  expanded.value = id
  versions.value = []
  error.value = ''
  try {
    const result = await history(id)
    if (expanded.value === id) versions.value = result.versions
  } catch (e) {
    if (expanded.value === id) { error.value = e.message; expanded.value = '' }
  }
}
</script>

<template>
  <main class="page">
    <header class="page-heading">
      <h1>课程资料</h1>
      <div class="actions">
        <button class="ghost" :disabled="data.loading" @click="load">刷新导入结果</button>
        <button class="primary" :aria-expanded="importing" aria-controls="import" @click="showImport = !importing">
          {{ importing ? '收起导入' : data.user?.shared ? '导入课程' : '导入教学网课程' }}
        </button>
      </div>
    </header>
    <p v-if="error" class="note block" role="alert">{{ error }}</p>
    <section v-if="data.user?.shared" v-show="importing" id="import" class="detail import-box" aria-label="导入课程">
      <h2>导入课程文件</h2>
      <p class="meta">选择课迹 JSON 文件，核对后保存到当前账号。教学网助手仅支持本机版。</p>
      <input ref="filePicker" hidden type="file" accept=".json,application/json" aria-label="选择课程文件" :disabled="saving" @change="chooseFile">
      <div class="actions">
        <button class="ghost" :disabled="saving" @click="filePicker.click()">{{ pending ? '重新选择' : '选择文件' }}</button>
        <span v-if="message" class="note ok" role="status">{{ message }}</span>
      </div>
      <template v-if="pending">
        <p>{{ pending.course.name }} · 资料 {{ pending.materials.length }} 条 · 截止事项 {{ pending.deadlines.length }} 条</p>
        <div class="actions">
          <button class="primary" :disabled="saving" @click="confirmFile">确认导入</button>
          <button class="ghost" :disabled="saving" @click="pending=null">取消</button>
        </div>
      </template>
    </section>
    <section v-else v-show="importing" id="import" class="detail import-box" aria-label="教学网导入">
      <h2>从北大教学网导入</h2>
      <p>进入教学网课程，点 Chrome 工具栏的「课迹导入助手」。核对课程和账号后，点「确认导入课迹」。</p>
      <div class="actions">
        <TeachingLogin v-if="data.user" :key="data.user.id" />
        <button type="button" class="link" aria-haspopup="dialog" @click="showHelp('import')">首次安装与导入排错 →</button>
      </div>
      <p class="meta">助手 0.14 会自动连接本页。导入时可切换标签，请保留课程页和导入页。回放只同步目录。</p>
      <details>
        <summary>无法自动连接？手动配对</summary>
        <p>在助手中展开「手动连接」，粘贴连接码，端口填 <strong>{{ port }}</strong>。退出账号或重启服务后需重新复制。</p>
        <button class="ghost" @click="copyConnection">复制导入连接码</button>
        <p v-if="message" class="note ok" role="status">{{ message }}</p>
      </details>
      <article v-for="sync in syncs" :key="sync.courseId" class="sync-summary">
        <strong>{{ courseName(sync.courseId) }}</strong>
        <p class="meta">最近核查 {{ new Date(sync.checkedAt).toLocaleString('zh-CN') }}</p>
        <span class="badge">通知 {{ sync.sections.notices.count }} 条</span>
        <span class="badge">作业 {{ sync.sections.assignments.count }} 项</span>
        <span class="badge">课件目录 {{ sync.sections.courseware.count }} 项</span>
        <span v-if="sync.timetable" class="badge">课表 {{ sync.timetable.count }} 项{{ sync.timetable.status === 'unrecognized' ? '（待补充）' : '' }}</span>
      </article>
    </section>
    <section aria-label="资料列表" v-if="data.courses.length">
      <div class="filters">
        <input v-model="keyword" class="search" type="search" aria-label="搜索资料" maxlength="120" placeholder="搜课程、文件名或正文，多个词用空格隔开" />
        <select v-model="category" aria-label="按资料类型筛选">
          <option value="all">全部资料 · {{ library.length }}</option>
          <option v-for="kind in categories" :key="kind">{{ kind }}</option>
          <option v-if="replays.length" value="__replays">已保存回放 · {{ replays.length }}</option>
        </select>
        <button v-if="terms.length || category !== 'all'" class="link" @click="resetFilters">清除筛选</button>
      </div>
      <div v-if="!data.user?.shared && recordings.length" class="recordings">
        <button v-for="s in recordings" :key="s.courseId" class="link" @click="state.courseId = s.courseId; push('/replay')">
          {{ state.courseId === 'all' ? courseName(s.courseId) + ' · ' : '' }}课堂实录 {{ s.recordings.length }} 讲{{ s.recordingsStale ? '（上次目录）' : '' }} →
        </button>
      </div>
      <template v-if="category === '__replays'">
        <article v-for="item in replaySources" :key="item.id" class="entry">
          <span class="meta">{{ courseName(item.courseId) }} · {{ item.latestVersion ? '已保存摘要' : '待整理' }}</span>
          <h3><button class="link" @click="push('/replay?id=' + item.id)"><MatchedText :text="item.title" :terms="terms" /> →</button></h3>
        </article>
        <p v-if="!replaySources.length" class="empty">找不到匹配的回放，请调整关键词。</p>
      </template>
      <template v-else>
        <div class="meta count" role="status">
          <span v-if="terms.length || category !== 'all'">找到 {{ visible.length }} 条资料</span>
          <button v-if="category === 'all' && replaySources.length && (terms.length || !library.length)" class="link"
            @click="category = '__replays'">查看 {{ replaySources.length }} 条已保存回放 →</button>
        </div>
        <article v-for="item in visible.slice(0, limit)" :key="item.id" class="entry">
          <header class="page-heading">
            <div>
              <span class="badge pine">{{ item.category }}</span>
              <span v-if="state.courseId === 'all'" class="meta">{{ courseName(item.courseId) }}</span>
              <span v-if="item.submissionStatus" class="badge">{{ statusLabels[item.submissionStatus] }}</span>
            </div>
            <button class="link" @click="openAgent({ skill:'course-qa', courseId:item.courseId, recordId:item.id, title:item.title })">✦ 问这份资料</button>
          </header>
          <h3><MatchedText :text="item.title" :terms="terms" /></h3>
          <p v-if="item.dueInfo?.activityDay" class="meta">成绩页到期日期 {{ item.dueInfo.activityDay }}</p>
          <p v-if="item.dueInfo?.note" class="note" :class="{ block: item.dueInfo.conflict }">{{ item.dueInfo.note }}</p>
          <template v-if="showContent(item)">
            <template v-if="longText(item.content)">
              <p v-if="terms.length" class="snippet"><MatchedText :text="item.content" :terms="terms" preview /></p>
              <details>
                <summary>查看完整正文</summary><p class="source-content">{{ item.content }}</p>
              </details>
            </template>
            <p v-else class="source-content"><MatchedText :text="item.content" :terms="terms" /></p>
          </template>
          <ul v-if="item.files?.length" class="attachment-list">
            <li v-for="file in item.files" :key="file.id"><a :href="'/api/records/' + item.id + '/files/' + file.id">本机文件 · <MatchedText :text="file.filename" :terms="terms" /></a><span class="meta"> {{ Math.ceil(file.size / 1024) }} KB<span v-if="file.pageCount"> · {{ file.pageCount }} 页</span></span></li>
          </ul>
          <ul v-if="pendingLinks(item).length" class="attachment-list"><li v-for="file in pendingLinks(item)" :key="file.url"><a :href="file.url" target="_blank" rel="noopener noreferrer">仅链接 · {{ file.title }} ↗</a></li></ul>
          <details v-if="item.dueInfo?.evidence?.length"><summary>查看截止依据</summary><p v-for="(v,index) in item.dueInfo.evidence" :key="index" class="meta">{{ v.source }}：{{ v.text }} {{ v.inferredYear ? '（年份按采集日期推定）' : '' }}</p></details>
          <footer>
            <a :href="item.source.url" target="_blank" rel="noopener noreferrer">{{ item.source.title }} · {{ item.source.locator || '全文' }} ↗</a>
            <button :aria-expanded="expanded === item.id" @click="showHistory(item.id)">{{ expanded === item.id ? '收起历史版本' : '查看历史版本' }}</button>
          </footer>
          <div v-if="expanded === item.id" class="version-list">
            <details v-for="v in versions" :key="v.version"><summary>版本 {{ v.version }} · {{ new Date(v.recordedAt).toLocaleString('zh-CN') }}</summary><p class="source-content">{{ v.record.content }}</p></details>
          </div>
        </article>
        <button v-if="visible.length > limit" class="ghost more" @click="limit += 12">加载更多 · 剩余 {{ visible.length - limit }} 条</button>
        <p v-if="!visible.length && !(category === 'all' && replaySources.length)" class="empty">{{ data.loading ? '正在读取资料…' : terms.length || category !== 'all' ? '没有匹配的资料，请调整搜索词或清除筛选。' : '这门课暂无资料，可在上方导入课程。' }}</p>
      </template>
    </section>
  </main>
</template>

<style scoped>
.filters { margin:24px 0 14px; align-items:center; flex-wrap:wrap }
.filters .search { flex:1 1 260px; width:auto; min-width:0 }
.filters .link { border:0; padding:8px }
.filters select { max-width:100% }
.count { display:flex; align-items:center; gap:12px; flex-wrap:wrap; margin:12px 0 8px }
.entry,.recordings .link { overflow-wrap:anywhere }
.recordings,footer,.entry header > div { display:flex; flex-wrap:wrap; align-items:center; gap:6px 12px; min-width:0 }
.link { font-weight:600; font-size:14px; color:var(--color-pine); text-align:left; padding:5px 0 }
.entry { padding:16px 20px; border:1px solid var(--color-line); border-radius:12px; background:white; margin-bottom:10px; font-size:14px }
.snippet:not(:empty) { margin:10px 0; line-height:1.75; color:var(--color-muted) }
.entry h3 { font-size:16px; margin:6px 0 }
h3 .link { font-size:inherit }
.entry .page-heading { gap:4px 12px }
footer { justify-content:space-between; margin-top:12px; color:var(--color-muted); font-size:13px }
.link:hover,footer > :hover { text-decoration:underline }
.import-box { background:#f1f8f5; font-size:14px; line-height:1.8 }
.import-box h2 { margin:0 }
.import-box .actions { align-items:center; gap:16px; margin:12px 0 }
.import-box summary { font-size:14px; cursor:pointer; color:var(--color-pine) }
.import-box details { margin-top:8px }
.import-box details p { margin:6px 0 }
.more { display:block; margin:16px auto }
</style>
