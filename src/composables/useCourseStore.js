import { reactive } from 'vue'

const data = reactive({ user: null, revision: '', courses: [], materials: [], deadlines: [], schedules: [], collections: [], replays: [], tasks: [], loading: false, loaded: false, ready: false, error: '' })

// Sign-out and expired sessions must leave no course content in memory for the next student.
function clear() {
  Object.assign(data, { user: null, revision: '', courses: [], materials: [], deadlines: [], schedules: [], collections: [], replays: [], tasks: [], loaded: false, error: '' })
}

// Other open tabs keep rendering course content after one tab signs out, so tell them to clear as well.
const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('keji-auth') : null
channel?.addEventListener('message', event => { if (event.data === 'signed-out') clear() })

function clearEverywhere() {
  clear()
  channel?.postMessage('signed-out')
}

export async function request(path, options = {}) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 30000)
  try {
    const response = await fetch(path, { ...options, signal: controller.signal, headers: { 'Content-Type': 'application/json', ...options.headers } })
    const body = await response.json().catch(() => ({ error: '服务没有返回有效数据，请检查本地课程服务。' }))
    if (!response.ok) {
      if (response.status === 401 && path !== '/api/auth/login') {
        // A tab that was never signed in must not sign out tabs that are: its 401 can be older than their login.
        if (data.user) clearEverywhere()
        else clear()
      }
      const failure = new Error(body.error || '请求失败，请重试。')
      failure.status = response.status
      throw failure
    }
    return body
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('请求超时，请检查连接后重试；已保存的数据会保留。')
    if (error instanceof TypeError) throw new Error('无法连接本地课程服务，请检查服务是否正在运行。')
    throw error
  } finally {
    clearTimeout(timer)
  }
}

async function load() {
  data.loading = true
  data.error = ''
  try {
    data.user = (await request('/api/auth/me')).user
    if (!data.user.isAdmin) Object.assign(data, await request('/api/catalog'), { loaded: true })
  } catch (error) {
    if (error.status !== 401) data.error = error.message
  } finally {
    data.loading = false
    data.ready = true
  }
}

// Poll the small account-local revision only while the board or materials are visible.
let checking = false
let refreshError = null
export async function refreshImports() {
  if (checking || data.loading || !data.user || data.user.isAdmin || document.hidden) return
  const current = data.user
  checking = true
  try {
    const result = await request('/api/catalog/revision')
    if (data.user !== current || data.loading) return
    if (result.userId !== current.id) return clear()
    if (result.revision === data.revision) {
      if (refreshError === data.error) data.error = ''
      refreshError = null
      return
    }
    const catalog = await request('/api/catalog')
    if (data.user === current && !data.loading) {
      Object.assign(data, catalog)
      if (refreshError === data.error) data.error = ''
      refreshError = null
    }
  } catch (error) {
    // Offline: keep the existing board. A 401 has already cleared the session.
    if (error.status !== 401 && data.user === current && (!data.error || data.error === refreshError)) {
      refreshError = error.message
      data.error = refreshError
    }
  } finally { checking = false }
}

async function login(email, password, newPassword) {
  data.error = ''
  await request('/api/auth/login', { method: 'POST', body: JSON.stringify({ email, password, newPassword }) })
  await load()
}

async function register(email, password) {
  data.error = ''
  await request('/api/auth/register', { method: 'POST', body: JSON.stringify({ email, password }) })
  await login(email, password)
}

async function logout() {
  try {
    await request('/api/auth/logout', { method: 'POST' })
  } catch (error) {
    // The cookie is HttpOnly, so a failed request leaves the session valid: stay signed in and report it.
    if (error.status !== 401) throw error
  }
  clearEverywhere()
}

async function importBundle(bundle) {
  const result = await request('/api/imports', { method: 'POST', body: JSON.stringify(bundle) })
  await load()
  if (data.error) throw new Error(`已保存，但刷新列表失败：${data.error}`)
  return result
}

async function setDone(id, done) {
  const result = await request(`/api/deadlines/${id}`, { method: 'PATCH', body: JSON.stringify({ done }) })
  const record = data.deadlines.find((item) => item.id === id)
  if (record) record.done = result.done
}

async function setTaskDone(id, done) {
  const result = await request(`/api/tasks/${id}`, { method: 'PATCH', body: JSON.stringify({ done }) })
  const record = data.tasks.find((item) => item.id === id)
  if (record) record.done = result.done
}

export function useCourseStore() {
  return { data, load, login, register, logout, importBundle, setDone, setTaskDone, connector: () => request('/api/connector'), history: (id) => request(`/api/records/${id}/history`) }
}
