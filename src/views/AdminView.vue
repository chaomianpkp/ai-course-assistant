<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { request } from '../composables/useCourseStore'

const users = ref([])
const orphans = ref([])
const query = ref('')
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')
const dialog = ref(null)
const target = ref(null)
const action = ref('')
const input = ref('')
const dataChoice = ref('')
const problem = ref('')
const labels = { email: '更改邮箱', reset: '重置密码', delete: '删除账号' }
const title = computed(() => (action.value === 'purge' ? '删除数据' : labels[action.value]))
const filtered = computed(() => users.value.filter(user => user.email.includes(query.value.trim().toLowerCase())))
const date = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short' })

async function refresh() {
  loading.value = true
  error.value = ''
  try {
    const [studentList, orphanList] = await Promise.all([request('/api/admin/users'), request('/api/admin/orphans')])
    users.value = studentList.users
    orphans.value = orphanList.orphans
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}
onMounted(refresh)

async function open(user, operation) {
  target.value = user
  action.value = operation
  input.value = problem.value = notice.value = dataChoice.value = ''
  await nextTick()
  dialog.value.showModal()
}

async function submit() {
  if (busy.value) return
  busy.value = true
  problem.value = ''
  const { id, email } = target.value
  const body = { currentEmail: email }
  let path = `/api/admin/users/${id}/${action.value}`
  try {
    if (action.value === 'email') body.email = input.value.trim()
    if (action.value === 'delete') {
      body.currentEmail = input.value.trim()
      body.data = dataChoice.value
    }
    if (action.value === 'purge') {
      body.currentEmail = input.value.trim()
      path = `/api/admin/orphans/${id}/delete`
    }
    if (action.value === 'reset') {
      body.password = Array.from(crypto.getRandomValues(new Uint8Array(16)),
        byte => byte.toString(16).padStart(2, '0')).join('')
      try {
        await navigator.clipboard.writeText(body.password)
      } catch {
        problem.value = '无法复制，密码未重置。请允许剪贴板写入后重试。'
        return
      }
    }
    await request(path, { method: 'POST', body: JSON.stringify(body) })
    notice.value = {
      email: '邮箱已更新，请使用新邮箱登录。',
      reset: '临时密码已复制，请私下交给学生并清理剪贴板。',
      delete: dataChoice.value === 'delete' ? '学生账号及其课程数据已删除。' : '学生账号已删除，课程数据保留在「无主数据」。',
      purge: '无主数据已删除。',
    }[action.value]
    dialog.value.close()
    query.value = ''
    await refresh()
  } catch (failure) {
    problem.value = failure.message + (action.value === 'reset' ? ' 请勿转交剪贴板内容。' : '')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="page admin">
    <h1>用户管理</h1>
    <section aria-label="学生账号">
    <div class="section-title">
      <h2>学生账号 <span class="badge">{{ filtered.length }}</span></h2>
      <input v-model="query" type="search" placeholder="搜索邮箱" aria-label="搜索邮箱" />
    </div>
    <p v-if="notice" role="status" class="note ok">{{ notice }}</p>
    <div v-if="error" role="alert" class="note block">
      {{ error }} <button class="ghost" @click="refresh">重试</button>
    </div>
    <p v-else-if="loading" class="meta">正在加载…</p>
    <div v-else class="card directory">
      <p v-if="!filtered.length" class="empty">{{ query ? '没有匹配的邮箱' : '暂无学生账号' }}</p>
      <article v-for="user in filtered" :key="user.id" :aria-label="user.email">
        <div>
          <strong>{{ user.email }}</strong>
          <p class="meta">注册于 {{ date.format(new Date(user.createdAt)) }}</p>
        </div>
        <div class="operations">
          <button v-for="(label, key) in labels" :key="key" :class="{ danger: key === 'delete' }"
            @click="open(user, key)">{{ label }}</button>
        </div>
      </article>
    </div>
    </section>
    <section aria-label="无主数据">
      <div class="section-title">
        <h2>无主数据 <span class="badge">{{ orphans.length }}</span></h2>
      </div>
      <div class="card directory">
        <p v-if="!orphans.length" class="empty">暂无无主数据</p>
        <article v-for="orphan in orphans" :key="orphan.userId" :aria-label="orphan.email">
          <div>
            <strong>{{ orphan.email }}</strong>
            <p class="meta">账号删除于 {{ date.format(new Date(orphan.deletedAt)) }}</p>
            <p class="meta">课程 {{ orphan.data.courses }} · 资料 {{ orphan.data.records }} · 回放 {{ orphan.data.replays }} · 学习任务 {{ orphan.data.tasks }} · 课件文件 {{ orphan.data.files }}（{{ Math.ceil(orphan.data.bytes / 1024) }} KB）</p>
          </div>
          <div class="operations">
            <button class="danger" @click="open({ id: orphan.userId, email: orphan.email }, 'purge')">删除数据</button>
          </div>
        </article>
      </div>
    </section>
    <dialog ref="dialog" aria-labelledby="operation" @cancel="busy && $event.preventDefault()">
      <form v-if="target" @submit.prevent="submit">
        <h2 id="operation">{{ title }}</h2>
        <strong>{{ target.email }}</strong>
        <template v-if="action === 'email'">
          <label>新邮箱<input v-model="input" type="email" required maxlength="254" /></label>
          <p class="meta">学生需要用新邮箱重新登录。</p>
        </template>
        <p v-else-if="action === 'reset'">
          旧密码和所有登录会话将失效。临时密码有效期为 30 分钟，学生首次登录时须设置新密码。
        </p>
        <template v-else>
          <p>{{ action === 'delete' ? '账号无法恢复。' : '这些课程数据删除后无法恢复。' }}</p>
          <fieldset v-if="action === 'delete'">
            <legend>这个学生的课程数据</legend>
            <label><input v-model="dataChoice" type="radio" value="keep" /> 保留，之后可在「无主数据」中删除</label>
            <label><input v-model="dataChoice" type="radio" value="delete" /> 一并删除，无法恢复</label>
          </fieldset>
          <label>输入该学生的邮箱确认删除<input v-model="input" type="email" required autocomplete="off" /></label>
        </template>
        <p v-if="problem" class="note block" role="alert">{{ problem }}</p>
        <div class="actions">
          <button type="button" class="ghost" :disabled="busy" @click="dialog.close()">取消</button>
          <button class="primary" :class="{ remove: action === 'delete' }"
            :disabled="busy || (action !== 'reset' && action !== 'email' && (input.trim() !== target.email || (action === 'delete' && !dataChoice)))">
            {{ action === 'email' ? '保存邮箱' : action === 'reset' ? '重置并复制临时密码' : '确认删除' }}
          </button>
        </div>
      </form>
    </dialog>
  </main>
</template>

<style scoped>
.admin { max-width: 1100px; margin: 0 auto; padding-top: 48px; }
.admin input { border: 1px solid var(--color-line); padding: 10px 14px; border-radius: 9px; width: 100%; font: inherit; }
.section-title { gap: 14px; margin: 32px 0 16px; }
.section-title input { max-width: 280px; }
.directory { padding: 0 22px; }
article { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; padding: 20px 0; }
article + article { border-top: 1px solid var(--color-line); }
article > div, form > * { min-width: 0; }
strong { overflow-wrap: anywhere; }
.meta { margin-top: 5px; }
.operations { display: flex; gap: 14px; flex-wrap: wrap; }
.operations button { padding: 8px 0; background: none; border: none; color: var(--color-pine); font-size: 14px; }
.operations button:hover { text-decoration: underline; }
.operations .danger { color: var(--color-cinnabar); }
.empty { text-align: center; color: var(--color-muted); padding: 50px 0; }
dialog { margin: auto; width: min(420px, 92vw); border: none; padding: 24px; border-radius: 16px; color: var(--color-ink); }
dialog::backdrop { background: rgb(15 35 38 / 42%); }
form, label { display: grid; gap: 14px; }
label { gap: 6px; }
form p { line-height: 1.7; }
fieldset { border: 1px solid var(--color-line); border-radius: 9px; padding: 12px 14px; display: grid; gap: 10px; }
legend { padding: 0 6px; }
fieldset label { display: flex; gap: 8px; align-items: flex-start; }
.admin input[type="radio"] { width: auto; padding: 0; margin-top: 4px; }
.actions { justify-content: flex-end; }
.primary.remove { background: var(--color-cinnabar); }
</style>
