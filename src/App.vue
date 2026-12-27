<script setup>
import { computed, watch, onMounted, onUnmounted, provide, ref } from 'vue'
import HelpCenter from './components/HelpCenter.vue'
import RecordingProgress from './components/RecordingProgress.vue'
import { trackRecordingSession } from './composables/useRecordingTask'
import CourseAgent from './components/CourseAgent.vue'
import StudyView from './views/StudyView.vue'
import DashboardView from './views/DashboardView.vue'
import MaterialsView from './views/MaterialsView.vue'
import ReplayView from './views/ReplayView.vue'
import AISettingsView from './views/AISettingsView.vue'
import ReplayGuideView from './views/ReplayGuideView.vue'
import AdminView from './views/AdminView.vue'
import LoginView from './views/LoginView.vue'
import { useCourseStore, refreshImports } from './composables/useCourseStore'
import { usePlatform } from './composables/usePlatform'
import { formatToday } from './data/catalog'
import { clearListHistory, useRouter } from './router'

const studentNav = [
  { to: '/', label: '课程看板', compact: '看板', icon: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z' },
  { to: '/materials', label: '资料收集', compact: '资料', icon: 'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M3 10h18' },
  { to: '/replay', label: '回放整理', compact: '回放', icon: 'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z M10 8l6 4-6 4z' },
  { to: '/homework', label: '作业辅导', compact: '作业', icon: 'M4 4h10M4 4v16h16V10M9 15l1-4 8-8 3 3-8 8-4 1z' },
  { to: '/practice', label: '备考练习', compact: '备考', icon: 'M3 5q5-2 9 1 4-3 9-1v14q-5-2-9 1-4-3-9-1z M12 6v14' },
  { to: '/settings/ai', label: 'AI 服务设置', compact: '设置', icon: 'M3 6h5m4 0h9M3 12h11m4 0h3M3 18h5m4 0h9 M8 4h4v4H8z M14 10h4v4h-4z M8 16h4v4H8z' },
]

const views = {
  '/': DashboardView,
  '/materials': MaterialsView,
  '/replay': ReplayView,
  '/homework': StudyView,
  '/practice': StudyView,
  '/settings/ai': AISettingsView,
  '/guide/replay': ReplayGuideView,
}

const titles = {
  '/admin': '用户管理',
  '/': '课程看板',
  '/materials': '资料收集',
  '/replay': '回放整理',
  '/homework': '作业辅导',
  '/practice': '备考练习',
  '/settings/ai': 'AI 服务设置',
  '/guide/replay': '回放导入说明',
}

const { path, push } = useRouter()
const { state } = usePlatform()
const { data, load, logout } = useCourseStore()
trackRecordingSession()
const admin = computed(() => data.user?.isAdmin)
const nav = computed(() => admin.value ? [{ to: '/admin', label: '用户管理', hint: '学生账号' }] : studentNav)
watch([() => data.user, path], ([user, route]) => {
  if (user?.isAdmin && route !== '/admin') push('/admin')
  if (user && !user.isAdmin && route === '/admin') push('/')
})
const courses = computed(() => data.courses)
let syncTimer
function syncVisible() {
  if (['/', '/materials', '/replay'].includes(path.value)) refreshImports()
}
onMounted(() => {
  load()
  syncTimer = setInterval(syncVisible, 6000)
  document.addEventListener('visibilitychange', syncVisible)
  window.addEventListener('focus', syncVisible)
})
onUnmounted(() => {
  clearInterval(syncTimer)
  document.removeEventListener('visibilitychange', syncVisible)
  window.removeEventListener('focus', syncVisible)
})
watch(path, syncVisible)
watch([path, () => data.courses.length, () => data.loaded], () => {
  if (!data.loaded) return
  if (state.courseId !== 'all' && !courses.value.some((c) => c.id === state.courseId)) state.courseId = 'all'
})
const view = computed(() => admin.value ? AdminView : views[path.value] || null)
const activeView = ref(null)
const agent = ref(null)
const studyRevision = ref(0)
provide('studyRevision', studyRevision)
provide('openAgent', context => agent.value?.start(context))
const todayLabel = formatToday()
const help = ref(null)
const helpByPage = { '/homework':'draft', '/practice':'practice', '/materials':'files', '/replay':'replay', '/settings/ai':'ai', '/guide/replay':'local' }
function showHelp(topic) {
  const allowLinks = !topic && ['/', '/materials'].includes(path.value)
  const current = path.value === '/materials' && !data.courses.length ? 'import' : helpByPage[path.value]
  help.value = { topic:topic || current || (data.courses.length ? 'work' : 'start'), allowLinks }
}
provide('showHelp', showHelp)
watch([() => data.user?.id, path], () => { help.value = null })
watch(() => data.user?.id, clearListHistory, { flush: 'sync' })

watch(
  path,
  (value) => {
    document.title = `${titles[value] || '课迹'} · 课迹`
    window.scrollTo(0, 0)
  },
  { immediate: true },
)

function open(to) {
  push(to)
}

async function signOut() {
  try {
    await logout()
    state.courseId = 'all'
  } catch (error) {
    data.error = `退出失败：${error.message}`
  }
}
</script>

<template>
  <div class="shell">
    <aside class="rail">
      <div class="brand">
        <span class="logo">迹</span>
        <div>
          <strong>课迹</strong>
          <em>可追溯的课程辅导</em>
        </div>
      </div>
      <nav v-if="data.user" class="nav" aria-label="功能">
        <button
          v-for="item in nav"
          :key="item.to"
          type="button"
          :aria-label="item.label"
          :aria-current="path === item.to ? 'page' : undefined"
          @click="open(item.to)"
        >
          <svg v-if="item.icon" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path :d="item.icon" /></svg>
          <span :class="{ 'full-label': item.compact }">{{ item.label }}</span>
          <span v-if="item.compact" class="compact-label">{{ item.compact }}</span>
        </button>
        <button v-if="!admin" type="button" aria-haspopup="dialog" @click="showHelp()">
          <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
            <circle cx="12" cy="12" r="9.5"/><path d="M9 9a3 3 0 1 1 4.5 2.6Q12 12.4 12 14M12 17h.01"/>
          </svg>
          帮助
        </button>
      </nav>
      <div v-if="data.user" class="rail-foot">
        <p>{{ admin ? '管理员' : '当前学生' }}</p>
        <strong class="account" :data-keji-import="admin ? null : data.user.id">{{ data.user.email }}</strong>
        <button type="button" @click="signOut">退出登录</button>
      </div>
    </aside>

    <div class="stage">
      <template v-if="data.user">
        <header v-if="!admin" class="topbar">
          <p>{{ todayLabel }}</p>
          <label v-if="['/', '/materials', '/replay'].includes(path)" class="course-select">
            <span>查看课程</span>
            <select v-model="state.courseId" aria-label="按课程筛选" :disabled="activeView?.editingReplay"
              :aria-describedby="activeView?.editingReplay ? 'course-edit-hint' : undefined">
              <option value="all">全部课程</option>
              <option v-for="course in courses" :key="course.id" :value="course.id">
                {{ course.name }}
              </option>
            </select>
          </label>
          <CourseAgent @saved="studyRevision++" ref="agent" :key="data.user.id" />
        </header>
        <RecordingProgress v-if="!admin && path !== '/replay'" class="global-recording" />
        <div v-if="data.error" class="page"><p class="note block" role="alert">{{ data.error }}</p><button class="ghost" @click="load">重新连接</button></div>
        <component :is="view" v-if="view" ref="activeView" />
        <main v-else class="page">
          <p class="kicker">课迹</p>
          <h1>没有这个页面</h1>
          <p class="lead">地址没有对应的功能。可以回到课程看板，或从资料收集、回放整理继续。</p>
          <div class="actions">
            <button class="primary" type="button" @click="open('/')">回到看板</button>
            <button class="ghost" type="button" @click="open('/materials')">去资料收集</button>
            <button class="ghost" type="button" @click="open('/replay')">去回放整理</button>
          </div>
        </main>
      </template>
      <main v-else-if="!data.ready" class="page"><p class="lead">正在连接本地课程服务…</p></main>
      <LoginView v-else />
    </div>
  </div>
  <HelpCenter v-if="help" v-bind="help" @close="help = null" />
</template>

<style scoped>
.stage .global-recording { margin:14px clamp(12px, 3vw, 28px) 0 }
.compact-label { display:none }
@media (max-width: 650px) {
  .full-label { display:none }
  .compact-label { display:inline }
}
.rail-foot .account {
  overflow-wrap: anywhere;
  color: #f6f1e8;
  font-weight: 600;
}
</style>
