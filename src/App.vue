<script setup>
import { computed, watch, onMounted, onUnmounted, ref } from 'vue'
import CourseAgent from './components/CourseAgent.vue'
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
import { useRouter } from './router'

const studentNav = [
  { to: '/', label: '课程看板', hint: '课表、截止、学习任务' },
  { to: '/materials', label: '资料收集', hint: '通知、作业和课件' },
  { to: '/replay', label: '回放整理', hint: '视频、字幕和要点' },
  { to: '/settings/ai', label: 'AI 服务设置', hint: '配置与切换当前服务' },
]

const views = {
  '/': DashboardView,
  '/materials': MaterialsView,
  '/replay': ReplayView,
  '/settings/ai': AISettingsView,
  '/guide/replay': ReplayGuideView,
}

const titles = {
  '/admin': '用户管理',
  '/': '课程看板',
  '/materials': '资料收集',
  '/replay': '回放整理',
  '/settings/ai': 'AI 服务设置',
  '/guide/replay': '回放导入说明',
}

const { path, push } = useRouter()
const { state } = usePlatform()
const { data, load, logout } = useCourseStore()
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
watch([path, () => data.courses.length], () => {
  if (state.courseId !== 'all' && !courses.value.some((c) => c.id === state.courseId)) state.courseId = 'all'
})
const view = computed(() => admin.value ? AdminView : views[path.value] || null)
const activeView = ref(null)
const todayLabel = formatToday()

watch(
  path,
  (value) => {
    document.title = `${titles[value] || '课迹'} · 课迹`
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
          :aria-current="path === item.to ? 'page' : undefined"
          @click="open(item.to)"
        >
          {{ item.label }}
          <small>{{ item.hint }}</small>
        </button>
      </nav>
      <div v-if="data.user" class="rail-foot">
        <p>{{ admin ? '管理员' : '当前学生' }}</p>
        <strong class="account">{{ data.user.email }}</strong>
        <button type="button" @click="signOut">退出登录</button>
      </div>
    </aside>

    <div class="stage">
      <template v-if="data.user">
        <header v-if="!admin" class="topbar">
          <p>2026 秋季学期 · {{ todayLabel }}</p>
          <CourseAgent :key="data.user.id" />
          <label class="course-select">
            查看课程
            <select v-model="state.courseId" aria-label="按课程筛选" :disabled="activeView?.editingReplay"
              :aria-describedby="activeView?.editingReplay ? 'course-edit-hint' : undefined">
              <option value="all">全部课程</option>
              <option v-for="course in courses" :key="course.id" :value="course.id">
                {{ course.name }}
              </option>
            </select>
          </label>
        </header>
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
</template>

<style scoped>
.rail-foot .account {
  overflow-wrap: anywhere;
  color: #f6f1e8;
  font-weight: 600;
}
</style>
