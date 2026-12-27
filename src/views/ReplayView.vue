<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import ReplayImport from '../components/ReplayImport.vue'
import RecordingCatalog from '../components/RecordingCatalog.vue'
import ReplaySelection from '../components/ReplaySelection.vue'
import EvidenceImages from '../components/EvidenceImages.vue'
import AttachCaptions from '../components/AttachCaptions.vue'
import { evidenceTime, exportEvidence, framePath, originLabel } from '../utils/replayEvidence'
import { request, useCourseStore } from '../composables/useCourseStore'
import { useRecordingTask } from '../composables/useRecordingTask'
import { usePlatform } from '../composables/usePlatform'
import { useRouter } from '../router'
import { matchesTerms, searchTerms } from '../utils/search'
import MatchedText from '../components/MatchedText.vue'

const { data, load } = useCourseStore()
const { state } = usePlatform()
const { query, push } = useRouter()
const linkedId = query.value.id
const selectedId = ref(linkedId || '')
const selected = ref(null)
const modalities = ref([])
const available = computed(() => [...new Set((selected.value?.cues || []).map(c => c.kind === 'frame' ? 'frame' : 'subtitle'))]
  .filter(kind => kind !== 'frame' || !capabilities.value?.textOnly))
const isVideo = computed(() => modalities.value.includes('frame'))
const modalityLabel = kind => kind === 'frame' ? '视频画面' : '字幕'
function versionSources(value) {
  if (!value?.modalities) return ''
  const names = value.modalities.map(modalityLabel)
  const file = (value.chapters || []).flatMap(chapter => chapter.pages || []).find(page => page.filename)
  if (file) names.push(`课件《${file.filename}》`)
  return names.join('、')
}
const result = ref(null)
const capabilities = ref(null)
const checkingCapabilities = ref(true)
const aiConfigured = computed(() => capabilities.value?.aiConfigured === true)
const provider = ref('')
const summaryMode = computed({
  get() {
    if (!aiConfigured.value || !modalities.value.length) return ''
    if (!isVideo.value) return provider.value
    return modalities.value.includes('subtitle') ? 'joint' : 'visual'
  },
  set(mode) {
    modalities.value = mode === 'joint' ? ['frame', 'subtitle'] : [mode === 'visual' ? 'frame' : 'subtitle']
    provider.value = 'ai'
  },
})
watch(aiConfigured, configured => { provider.value = configured ? 'ai' : '' }, { flush: 'sync' })
const error = ref('')
const message = ref('')
const busy = ref(false)
const detailLoading = ref(false)
const chosen = ref([])
const viewingVersion = ref('latest')
const versionLoading = ref(false)
const editing = ref(false)
const { busy: recordingBusy } = useRecordingTask()
defineExpose({ editingReplay: computed(() => editing.value || recordingBusy.value) })
const draft = ref([])
const activeCue = ref('')
let citationOrigin = null
const search = ref('')
const transcript = ref(null)
const terms = computed(() => searchTerms(search.value))
const cuePage = ref(0)
let pollTimer, generation = 0, versionRequest = 0, disposed = false
const visible = computed(() => data.replays.filter(r => state.courseId === 'all' || r.courseId === state.courseId))
const hasCatalog = computed(() => data.collections.some(c =>
  (state.courseId === 'all' || c.courseId === state.courseId) && c.recordings?.length))
const detailPanel = ref(null)
async function openDetail(id) {
  await select(id)
  await focusDetail(id)
}
async function focusDetail(id) {
  await nextTick()
  if (selected.value?.id === id && !disposed) {
    detailPanel.value?.focus({ preventScroll:true })
    detailPanel.value?.scrollIntoView({ block:'start' })
  }
}
const inProgress = computed(() => ['queued', 'running'].includes(selected.value?.job?.status))
const filteredCues = computed(() => (selected.value?.cues || []).filter(c => matchesTerms(terms.value, [c.text])))
const shownCues = computed(() => filteredCues.value.slice(cuePage.value * 50, (cuePage.value + 1) * 50))
const courseName = id => data.courses.find(c => c.id === id)?.name || id
const materialKey = ref('')
const courseFiles = computed(() => {
  if (!selected.value) return []
  return data.materials.filter(item => item.courseId === selected.value.courseId).flatMap(item =>
    (item.files || []).map(file => ({ recordId: item.id, fileId: file.id, pageCount: file.pageCount,
      label: `${item.title} · ${file.filename}` })))
})
watch(selectedId, () => { materialKey.value = '' })
const modeLabel = value => ({ local: '本地原文摘录', ai: 'AI 生成 · 待核对', manual: '人工编辑' }[value] || value)
const statusLabel = value => ({ queued: '排队中', running: '正在整理', succeeded: '整理完成', failed: '整理失败' }[value] || '待整理')
const isBehind = detail => detail?.job?.status === 'succeeded' && detail.job.resultVersion > (detail.versions?.[0]?.version || 0)
watch(search, () => {
  cuePage.value = 0
  activeCue.value = ''
}, { flush:'sync' })
watch([selectedId, editing, () => result.value?.version], () => {
  activeCue.value = ''
  citationOrigin = null
})
watch([search, cuePage], () => {
  if (transcript.value) transcript.value.scrollTop = 0
}, { flush:'post' })
let initialList = true
watch(visible, list => {
  if (!data.loaded) return
  if (initialList) {
    initialList = false
    const linked = data.replays.find(r => r.id === linkedId)
    if (linked && state.courseId !== 'all' && state.courseId !== linked.courseId) {
      state.courseId = linked.courseId
      return
    }
  }
  // An import already in flight can change the course after editing starts.
  if (editing.value && selected.value && state.courseId !== 'all' && state.courseId !== selected.value.courseId) {
    state.courseId = selected.value.courseId
    return
  }
  if (list.length && !list.some(r => r.id === selectedId.value)) select(list[0].id, true)
  else if (!list.length) {
    selectedId.value = ''
    selected.value = result.value = null
    message.value = ''
    detailLoading.value = false
    generation++
    clearTimeout(pollTimer)
    if (query.value.id) push('/replay', { replace:true })
  }
}, { immediate: true })
watch(() => query.value.id, async id => {
  if (!id || id === selectedId.value || editing.value) return
  const linked = data.replays.find(r => r.id === id)
  if (!linked) return
  if (state.courseId !== 'all') state.courseId = linked.courseId
  const version = query.value.version
  await select(id, true, version)
  if (selected.value?.id === id && version) {
    viewingVersion.value = version
    await loadVersion()
  }
})

function select(id, replace = false, version = '') {
  if (editing.value) { message.value = '请先保存或取消当前编辑，再切换回放。'; return }
  message.value = ''
  selectedId.value = id
  viewingVersion.value = 'latest'
  push(`/replay?id=${id}` + (version ? '&version=' + encodeURIComponent(version) : ''), { replace })
  return refreshDetail(true)
}
async function refreshDetail(reset = false) {
  if (!selectedId.value) return
  const ticket = ++generation
  const id = selectedId.value
  clearTimeout(pollTimer)
  if (reset) { selected.value = null; result.value = null; detailLoading.value = true; error.value = ''; search.value = ''; cuePage.value = 0; activeCue.value = '' }
  try {
    const detail = await request(`/api/replays/${id}`)
    if (ticket !== generation || disposed) return
    const listed = data.replays.find(row => row.id === id)
    const wasProcessing = [selected.value, listed].some(row => ['queued', 'running'].includes(row?.job?.status)) || isBehind(selected.value)
    selected.value = detail
    if (reset) {
      modalities.value = [...available.value]
      provider.value = aiConfigured.value ? 'ai' : ''
    }
    error.value = ''
    if (!editing.value && viewingVersion.value === 'latest') {
      result.value = detail.result
      chosen.value = detail.result?.chapters.map(c => c.id) || []
    }
    // A detail older than the job it reports leaves the replay list stale as well: keep polling, then reload the list.
    if (['queued', 'running'].includes(detail.job?.status) || isBehind(detail)) pollTimer = setTimeout(() => refreshDetail(), 1000)
    else if (wasProcessing) await load()
  } catch (e) { if (ticket === generation) error.value = `${e.message} 可点击“刷新结果”重新连接。` }
  finally { if (ticket === generation) detailLoading.value = false }
}
async function loadVersion() {
  const ticket = ++versionRequest
  const id = selectedId.value
  error.value = ''
  versionLoading.value = true
  try {
    const value = viewingVersion.value === 'latest' ? selected.value.result : await request(`/api/replays/${id}/versions/${viewingVersion.value}`)
    if (ticket !== versionRequest || id !== selectedId.value || disposed) return
    result.value = value
    chosen.value = value?.chapters.map(c => c.id) || []
  } catch (e) {
    if (ticket === versionRequest && id === selectedId.value) {
      error.value = e.message
      viewingVersion.value = result.value ? String(result.value.version) : 'latest'
    }
  }
  finally { if (ticket === versionRequest) versionLoading.value = false }
}
async function generate() {
  busy.value = true
  error.value = message.value = ''
  try {
    const body = { provider: provider.value, service:capabilities.value?.active, modalities: modalities.value }
    const file = courseFiles.value.find(item => `${item.recordId}:${item.fileId}` === materialKey.value)
    if (provider.value === 'ai' && file) body.materialFile = { recordId: file.recordId, fileId: file.fileId }
    const job = await request(`/api/replays/${selectedId.value}/jobs`, { method: 'POST', body: JSON.stringify(body) })
    selected.value.job = job
    viewingVersion.value = 'latest'
    message.value = '处理任务已创建。你可以离开页面，稍后回来查看结果。'
    await refreshDetail()
    await load()
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
async function confirmTask() {
  busy.value = true
  error.value = message.value = ''
  try {
    const response = await request(`/api/replays/${selectedId.value}/tasks`, { method: 'POST', body: JSON.stringify({ confirmed: true, version: result.value.version, chapterIds: chosen.value }) })
    selected.value.taskId = response.id
    message.value = response.duplicate ? '这讲的学习任务已经在看板中，未重复创建。' : '学习任务已加入看板，引用保留在当前摘要版本。'
    await load()
    if (data.error) throw new Error(`任务已保存，但看板刷新失败：${data.error}`)
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
function edit() {
  draft.value = result.value.chapters.map(c => ({ title: c.title, summary: c.summary, cueIds: [...c.cueIds],
    pageIds: (c.pages || []).map(page => page.id) }))
  editing.value = true
}
async function saveEdit() {
  busy.value = true
  error.value = message.value = ''
  const id = selectedId.value
  try {
    await request(`/api/replays/${id}/summary`, { method: 'PATCH', body: JSON.stringify({ baseVersion: result.value.version, chapters: draft.value }) })
    editing.value = false
    viewingVersion.value = 'latest'
    await refreshDetail()
    await load()
    if (selectedId.value !== id || disposed) return
    if (error.value || data.error) error.value = '编辑已保存，但刷新失败，请重新打开这讲回放。'
    else message.value = '编辑已保存为新版本，原摘要仍可查看。'
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
async function focusCue(cue, button) {
  const index = selected.value.cues.findIndex(c => c.id === cue.id)
  if (index < 0) return
  citationOrigin = { button, keyword:search.value, page:cuePage.value, top:transcript.value.scrollTop }
  search.value = ''
  activeCue.value = cue.id
  cuePage.value = Math.floor(index / 50)
  await nextTick()
  const row = document.getElementById(`cue-${cue.id}`)
  row?.focus({ preventScroll:true })
  row?.scrollIntoView({ block:'center' })
}
async function returnToCitation() {
  const origin = citationOrigin
  if (!origin) return
  citationOrigin = null
  activeCue.value = ''
  search.value = origin.keyword
  cuePage.value = origin.page
  await nextTick()
  if (transcript.value) transcript.value.scrollTop = origin.top
  origin.button.focus({ preventScroll:true })
  origin.button.scrollIntoView({ block:'center' })
}
async function download() {
  if (busy.value || versionLoading.value || !result.value) return
  busy.value = true
  error.value = ''
  try {
    const output = await exportEvidence(selected.value, result.value)
    const url = URL.createObjectURL(new Blob([JSON.stringify(output, null, 2)], { type: 'application/json;charset=utf-8' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `keji-summary-v${output.version}.json`
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (e) { error.value = '导出失败：' + e.message }
  finally { busy.value = false }
}
onMounted(async () => {
  try { capabilities.value = await request('/api/capabilities') }
  catch (e) { error.value = e.message }
  finally { checkingCapabilities.value = false }
  if (!data.loaded) await load()
  if (selectedId.value && !selected.value) await refreshDetail(true)
  if (query.value.version && selected.value) { viewingVersion.value = query.value.version; await loadVersion() }
  if (linkedId) await focusDetail(linkedId)
})
onUnmounted(() => { disposed = true; generation++; versionRequest++; clearTimeout(pollTimer) })
</script>

<template>
  <main class="page replay-page">
    <header class="page-heading"><h1>回放整理</h1><a v-if="!editing" class="cite" href="/guide/replay" @click.prevent="push('/guide/replay')">导入指南与示例 →</a></header>
    <p v-if="error" class="note block" role="alert">{{ error }}</p>
    <button v-if="error && !selected && selectedId" class="ghost" :disabled="detailLoading" @click="refreshDetail(true)">重试读取回放</button>
    <p v-if="message" class="note ok" role="status">{{ message }}</p>
    <RecordingCatalog v-if="!data.user?.shared" :capabilities="capabilities" :disabled="editing || busy || checkingCapabilities"
      @open="openDetail" />
    <div :inert="recordingBusy">
    <p v-if="data.loaded && !hasCatalog" class="catalog-help">找不到教学网回放？<button class="cite" :disabled="editing" @click="push('/materials?import=1')">同步课堂实录目录 →</button></p>
    <ReplayImport :editing="editing" @imported="openDetail" />
    <div v-if="visible.length || detailLoading" class="replay-layout">
      <ReplaySelection :records="visible" :selected-id="selectedId" :disabled="editing || busy" @select="openDetail" />
      <article v-if="selected" ref="detailPanel" tabindex="-1" class="detail replay-detail">
        <span class="badge">{{ courseName(selected.courseId) }}</span><h2>{{ selected.title }}</h2>
        <p v-if="selected.sourceRecords" class="meta">原始回放：{{ selected.sourceRecords.map(r => r.title).join('、') }}。引用时间对应各自的原始回放。</p>
        <p v-if="selected.sampling" class="meta">取样范围 {{ evidenceTime(selected.sampling.start) }} 至 {{ evidenceTime(selected.sampling.end) }} · {{ selected.sampling.mode === 'interval' ? '每 ' + selected.sampling.interval + ' 秒' : '均匀取样' }} · 上限 {{ selected.sampling.limit }} 张</p>
        <a v-if="selected.sourceUrl" :href="selected.sourceUrl" target="_blank" rel="noopener noreferrer" class="cite">打开原始回放 ↗</a>
        <section v-if="result" aria-label="回放摘要">
          <div class="summary-version">
            <select aria-label="摘要版本" v-model="viewingVersion" :disabled="editing || busy" @change="loadVersion">
              <option value="latest">最新版本</option>
              <option v-for="v in selected.versions" :key="v.version" :value="String(v.version)">v{{ v.version }} · {{ modeLabel(v.provider) }}</option>
            </select>
            <span class="badge">v{{ result.version }} · {{ modeLabel(result.provider) }}</span>
            <span v-if="versionSources(result)" class="version-source">来源：{{ versionSources(result) }}</span>
            <time class="meta" :datetime="result.createdAt" :title="new Date(result.createdAt).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) + '（北京时间）'">
              {{ new Date(result.createdAt).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short' }) }}
            </time>
          </div>
          <div class="section-title knowledge-head">
            <h2>章节与知识点</h2>
            <button class="primary" :disabled="busy || versionLoading || !chosen.length || !!selected.taskId" @click="confirmTask">{{ selected.taskId ? '已加入学习任务' : `确认成学习任务（${chosen.length} 个知识点）` }}</button>
          </div>
          <form v-if="editing" @submit.prevent="saveEdit">
            <p id="course-edit-hint" class="note" role="status">请先保存或取消编辑，再切换课程或导入回放。</p>
            <div v-for="(chapter, index) in draft" :key="index" class="edit-chapter"><label>章节 {{ index + 1 }} 标题<input v-model="chapter.title" required maxlength="160" /></label><label>知识点摘要<textarea v-model="chapter.summary" rows="5" required maxlength="5000" /></label><p class="meta">保留此章节原有字幕引用，请确保修改内容仍有原文依据。</p></div>
            <div class="actions"><button class="primary" :disabled="busy">保存为新版本</button><button type="button" class="ghost" :disabled="busy" @click="editing = false">取消编辑</button></div>
          </form>
          <template v-else>
            <article v-for="chapter in result.chapters" :key="chapter.id" class="summary-chapter">
              <label class="chapter-heading"><input v-model="chosen" type="checkbox" :value="chapter.id" :aria-label="`选择知识点：${chapter.title}`" /><strong>{{ chapter.title }}</strong></label>
              <p class="source-content">{{ chapter.summary }}</p>
              <EvidenceImages :citations="chapter.citations" :replay-id="selected.id" :sources="selected.sourceRecords" />
              <div class="citation-buttons"><button v-for="cue in chapter.citations" :key="cue.id" class="cite" @click="focusCue(cue, $event.currentTarget)">{{ originLabel(cue, selected.sourceRecords) }}{{ cue.kind === 'frame' ? evidenceTime(cue.start) + ' · 查看画面' : evidenceTime(cue.start) + '–' + evidenceTime(cue.end) + ' · 查看原文' }}</button><a v-for="page in chapter.pages || []" :key="page.id" class="cite" :href="`/api/records/${page.recordId}/files/${page.fileId}`">课件 {{ page.filename }} 第 {{ page.page }} 页</a></div>
            </article>
            <div class="actions"><button class="ghost" :disabled="busy || versionLoading || inProgress || result.version !== selected.versions[0]?.version" @click="edit">编辑摘要</button><button class="ghost" :disabled="busy || versionLoading" @click="download">导出摘要与引用</button><button class="ghost" @click="push('/')">回到看板</button></div>
            <p v-if="selected.taskId" class="meta">重新生成摘要不会更改已确认的任务。</p>
          </template>
        </section>
        <fieldset class="generation-sources" :disabled="busy || editing || inProgress">
          <legend>本次整理使用的来源</legend>
          <label v-for="kind in ['frame', 'subtitle']" :key="kind"><input v-model="modalities" type="checkbox" :value="kind" :disabled="!available.includes(kind)" />{{ modalityLabel(kind) }}<small v-if="!available.includes(kind)">（未导入）</small></label>
        </fieldset>
        <template v-if="!available.includes('subtitle') && selected.sourceKind === 'video'">
          <p class="meta">这条回放只保存了画面。添加字幕后，可单独整理字幕，也可与画面联合整理。</p>
          <AttachCaptions :key="selected.id" :replay="selected" @open="select" />
        </template>
        <p v-if="capabilities?.activeLabel" class="meta">当前服务 · {{ capabilities.activeLabel }}<span v-if="capabilities.textOnly"> · 仅整理字幕，画面和整份课件需使用兼容的自定义 API。</span></p>
        <div class="processing-controls">
          <label>整理方式<select v-model="summaryMode" :disabled="checkingCapabilities || busy || inProgress || editing || !aiConfigured" aria-label="整理方式">
            <option v-if="!aiConfigured" value="" disabled>请先配置模型</option>
            <option v-else-if="!modalities.length" value="" disabled>请选择来源</option>
            <option v-if="aiConfigured && available.includes('subtitle')" value="ai">AI 字幕整理</option>
            <option v-if="aiConfigured && available.includes('frame')" value="visual">AI 视频画面整理</option>
            <option v-if="aiConfigured && available.length === 2" value="joint">AI 画面与字幕联合整理</option>
            <option v-if="aiConfigured && !available.includes('subtitle')" disabled value="missing-captions">字幕整理（需先添加字幕）</option>
          </select></label>
          <label>课件<select v-model="materialKey" :disabled="capabilities?.textOnly || busy || inProgress || editing || !aiConfigured" aria-label="课件"><option value="">不附带课件</option><option v-for="file in courseFiles" :key="file.fileId" :value="`${file.recordId}:${file.fileId}`">{{ file.label }}{{ file.pageCount ? ` · ${file.pageCount} 页` : '' }}</option></select></label>
          <button class="primary" :disabled="!modalities.length || busy || inProgress || editing || !aiConfigured" @click="generate">{{ inProgress ? statusLabel(selected.job.status) + '…' : selected.job?.status === 'failed' ? '重试整理' : result ? '重新生成新版本' : '生成摘要' }}</button>
          <button class="ghost" :disabled="busy || editing" @click="refreshDetail()">刷新结果</button>
        </div>
        <p v-if="!modalities.length" class="meta">请至少勾选一种来源。</p>
        <p v-else-if="aiConfigured" class="meta">生成时会向模型发送所选来源<span v-if="materialKey">和整份课件</span>。<span v-if="materialKey">请核对课件引用内容。</span></p>
        <p v-if="checkingCapabilities" class="note" role="status">正在读取可用整理方式…</p>
        <p v-else :class="aiConfigured ? 'meta' : 'note'">{{ !capabilities ? '无法读取 AI 状态，可重新打开此页。' : aiConfigured ? '' : '请先配置模型，再生成摘要。' }} <button class="cite" @click="push('/settings/ai')">{{ aiConfigured ? '管理 AI 服务 →' : '配置 AI 服务 →' }}</button></p>
        <p v-if="selected.job && selected.job.status !== 'succeeded'" class="note" :class="selected.job.status === 'failed' ? 'block' : ''" role="status">{{ statusLabel(selected.job.status) }}{{ selected.job.error ? '：' + selected.job.error : '' }}<span v-if="inProgress"> · 结果会自动更新，已有摘要继续保留。</span></p>
        <p v-if="!result && !selected.job && aiConfigured" class="empty">来源已保存。点击“生成摘要”开始整理。</p>
        <section aria-label="字幕原文">
          <div class="section-title"><h2>{{ available.includes('frame') ? '原始画面与字幕' : '字幕原文' }}</h2><span>{{ filteredCues.length }} 段</span></div>
          <input v-model="search" type="search" maxlength="120" class="transcript-search" placeholder="搜索字幕中的词句" aria-label="搜索字幕" />
          <div ref="transcript" class="transcript">
            <p v-for="cue in shownCues" :id="`cue-${cue.id}`" :key="cue.id" class="line" tabindex="-1" :class="{ active: activeCue === cue.id }">
              <span class="cue-times">
                <time :datetime="`PT${cue.start}S`">{{ evidenceTime(cue.start) }}</time>
                <time v-if="cue.kind !== 'frame'" :datetime="`PT${cue.end}S`">{{ evidenceTime(cue.end) }}</time>
              </span>
              <span class="cue-text">
                {{ originLabel(cue, selected.sourceRecords) }}<MatchedText :text="cue.text" :terms="terms" />
                <img v-if="cue.kind === 'frame'" :src="framePath(selected.id, cue)" loading="lazy" :alt="cue.text" />
                <button v-if="activeCue === cue.id" class="cite return-citation" @click="returnToCitation">↑ 返回刚才的知识点</button>
              </span>
            </p>
            <p v-if="!shownCues.length" class="empty">没有匹配的来源。</p>
          </div>
          <div v-if="filteredCues.length > 50" class="actions"><button class="ghost" :disabled="cuePage === 0" @click="cuePage--">上一页</button><span>第 {{ cuePage + 1 }} / {{ Math.ceil(filteredCues.length / 50) }} 页</span><button class="ghost" :disabled="(cuePage + 1) * 50 >= filteredCues.length" @click="cuePage++">下一页</button></div>
        </section>
      </article>
      <p v-else class="empty">{{ detailLoading ? '正在读取回放…' : '选择一讲回放，查看字幕和摘要。' }}</p>
    </div>
    </div>
  </main>
</template>

<style scoped>
.catalog-help { margin-top:16px; font-size:14px; color:var(--color-muted) }
.replay-detail { scroll-margin-top:16px }
.replay-detail:focus { outline:none }
.return-citation { display:block; font-weight:600; margin-top:4px }
.generation-sources { border: 0; padding: 0; margin: 24px 0 12px; min-width: 0; }
.generation-sources legend { margin-bottom: 8px; font-size: 15px; font-weight: 600; }
.generation-sources label { font-size: 14px; display: inline-flex; align-items: center; gap: 6px; margin-right: 1.25rem; }
</style>
