<script setup>
import { statusLabels } from '../utils/deadlines'
const port = import.meta.env.DEV ? '8765' : window.location.port
import { computed, ref } from 'vue'
import { useCourseStore } from '../composables/useCourseStore'
import { usePlatform } from '../composables/usePlatform'
import { useRouter } from '../router'

const { data, history, connector, load } = useCourseStore()
const { state } = usePlatform()
const { push } = useRouter()
const pairingCode = ref('')
async function copyConnection() {
  try { pairingCode.value = (await connector()).pairingCode; await navigator.clipboard.writeText(pairingCode.value); message.value = '连接码已复制，请粘贴到教学网导入助手。'; }
  catch(e) { error.value = e.message }
}
const syncs = computed(() => data.collections.filter(item => state.courseId === 'all' || item.courseId === state.courseId))
const keyword = ref('')
const category = ref('all')
const message = ref('')
const error = ref('')
const expanded = ref('')
const versions = ref([])
const matches = (item) => state.courseId === 'all' || item.courseId === state.courseId
const visible = computed(() => data.materials.filter((item) => matches(item) &&
  (category.value === 'all' || item.category === category.value) &&
  `${item.title} ${item.content} ${item.source.title} ${item.source.locator}`.toLocaleLowerCase().includes(keyword.value.trim().toLocaleLowerCase())))
const categories = computed(() => [...new Set(data.materials.map((item) => item.category))])
const replaySources = computed(() => data.replays.filter(item => matches(item) && `${item.title} ${item.filename}`.toLowerCase().includes(keyword.value.trim().toLowerCase())))
const courseName = (id) => data.courses.find((c) => c.id === id)?.name || id
const fileStem = (name) => (name || '').replace(/\.[a-z0-9]{1,5}$/i, '').replace(/\s+/g, '').toLocaleLowerCase()
const pendingLinks = (item) => (item.attachments || []).filter((link) => !(item.files || []).some((file) => file.sourceUrl ? file.sourceUrl === link.url : fileStem(file.filename) === fileStem(link.title)))
const showContent = (item) => {
  const text = (item.content || '').trim()
  if (!text) return false
  const listing = text.startsWith('已附加文件') || /^已发布\d+个附件/.test(text)
  return !(listing && ((item.files || []).length || (item.attachments || []).length))
}

async function showHistory(id) {
  expanded.value = id
  versions.value = []
  try { versions.value = (await history(id)).versions }
  catch (e) { error.value = e.message }
}
</script>

<template>
  <main class="page">
    <h1>课程资料</h1>
    <section v-if="replaySources.length" aria-label="课程字幕资料"><div class="section-title"><h2>课程字幕资料</h2><button class="ghost" @click="push('/replay')">导入视频</button></div><div class="stack"><article v-for="item in replaySources" :key="item.id" class="material"><span class="badge pine">{{ courseName(item.courseId) }}</span><h3>{{ item.title }}</h3><p class="meta">{{ item.cueCount }} 段原文 · {{ item.latestVersion ? '已保存摘要' : '待整理' }}</p><button class="cite" @click="push(`/replay?id=${item.id}`)">查看字幕、摘要与来源 →</button></article></div></section>
    <p v-if="message" class="note ok" role="status">{{ message }}</p>
    <p v-if="error" class="note block" role="alert">{{ error }}</p>
    <section class="detail import-box" aria-label="教学网导入">
      <h2>从北大教学网导入</h2>
      <p>使用 0.11 版助手，填写课迹端口 {{ port }} 和连接码。课堂实录只同步目录，进入回放整理后再选讲。确认导入后保持弹窗打开，文件保存后列表自动更新。</p>
      <div class="actions"><a class="ghost" href="https://course.pku.edu.cn/" target="_blank" rel="noopener noreferrer">打开教学网 ↗</a><button class="primary" @click="copyConnection">复制导入连接码</button><button class="ghost" :disabled="data.loading" @click="load">刷新导入结果</button></div>
      <details><summary>首次安装导入助手</summary><p>在Chrome扩展管理页开启开发者模式，选择“加载已解压的扩展程序”，选项目中的 browser-extension 文件夹。只需安装一次；每次采集均由你点击触发。</p><p>连接码只用于本机课迹，重启服务后失效。助手只核对作业状态和到期日期，不采集分数、密码和答案。</p></details>
      <article v-for="sync in syncs" :key="sync.courseId" class="sync-summary">
        <strong>{{ courseName(sync.courseId) }}</strong><p class="meta">最近核查：{{ new Date(sync.checkedAt).toLocaleString('zh-CN') }}</p>
        <span class="badge">通知 {{ sync.sections.notices.count }} 条</span> <span class="badge">作业 {{ sync.sections.assignments.count }} 项</span> <span class="badge">课件目录 {{ sync.sections.courseware.count }} 项</span>
        <span v-if="sync.timetable" class="badge">课表 {{ sync.timetable.count }} 项{{ sync.timetable.status === 'unrecognized' ? '（待补充）' : '' }}</span>
        <button v-if="sync.recordings" class="cite" @click="state.courseId = sync.courseId; push('/replay')">课堂实录 {{ sync.recordings.length }} 讲{{ sync.recordingsStale ? '（上次目录）' : '' }} →</button>
        <p class="meta" v-if="sync.sections.notices.count === 0">本次成功检查通知栏，未见通知。</p>
      </article>
      <p v-if="!syncs.length" class="meta">尚无本课程的教学网采集记录。</p>
    </section>
    <div class="section-title"><h2>资料列表</h2><span>{{ visible.length }} 条</span></div>
    <div class="filters">
      <input v-model="keyword" class="search" type="search" aria-label="搜索资料" placeholder="搜索标题、正文或来源" />
      <select v-model="category" aria-label="按资料类型筛选"><option value="all">全部类型</option><option v-for="kind in categories" :key="kind">{{ kind }}</option></select>
    </div>
    <div class="stack">
      <article v-for="item in visible" :key="item.id" class="material">
        <header><span class="badge pine">{{ courseName(item.courseId) }}</span><span class="meta">{{ item.category }} · 版本 {{ item.version }}</span></header>
        <h3>{{ item.title }}</h3>
        <span v-if="item.submissionStatus" class="badge pine">{{ statusLabels[item.submissionStatus] }}</span>
        <p v-if="item.dueInfo?.activityDay" class="meta">成绩页到期日期 {{ item.dueInfo.activityDay }}</p>
        <p class="meta">来源：{{ item.source.title }} · {{ item.source.locator || '全文' }}</p>
        <p v-if="item.dueInfo?.note" class="note" :class="item.dueInfo.conflict ? 'block' : ''">{{ item.dueInfo.note }}</p>
        <p v-if="showContent(item)" class="source-content">{{ item.content }}</p>
        <ul v-if="item.files?.length" class="attachment-list"><li v-for="file in item.files" :key="file.id"><a :href="`/api/records/${item.id}/files/${file.id}`">本机文件 · {{ file.filename }}</a><span class="meta"> {{ Math.ceil(file.size / 1024) }} KB<span v-if="file.pageCount"> · {{ file.pageCount }} 页</span></span></li></ul>
        <ul v-if="pendingLinks(item).length" class="attachment-list"><li v-for="file in pendingLinks(item)" :key="file.url"><a :href="file.url" target="_blank" rel="noopener noreferrer">仅链接 · {{ file.title }} ↗</a></li></ul>
        <details v-if="item.dueInfo?.evidence?.length"><summary>查看截止依据</summary><p v-for="(v,index) in item.dueInfo.evidence" :key="index" class="meta">{{ v.source }}：{{ v.text }} {{ v.inferredYear ? '（年份按采集日期推定）' : '' }}</p></details>
        <div class="actions"><a class="cite" :href="item.source.url" target="_blank" rel="noopener noreferrer">打开原始来源 ↗</a><button class="ghost" @click="showHistory(item.id)">查看历史版本</button></div>
        <div v-if="expanded === item.id" class="version-list">
          <details v-for="v in versions" :key="v.version"><summary>版本 {{ v.version }} · {{ new Date(v.recordedAt).toLocaleString('zh-CN') }}</summary><p class="source-content">{{ v.record.content }}</p></details>
        </div>
      </article>
      <p v-if="!visible.length" class="empty">{{ data.loading ? '正在读取资料…' : '暂无符合条件的资料。先添加材料，或调整课程和搜索条件。' }}</p>
    </div>
  </main>
</template>
