<script setup>
import { onMounted, ref } from 'vue'
import { request, useCourseStore } from '../composables/useCourseStore'
import '../../browser-extension/vault.js'

const { data } = useCourseStore()
const userId = data.user.id
const vault = globalThis.KejiVault
const home = 'https://course.pku.edu.cn/'
const campus = home + 'webapps/bb-sso-BBLEARN/login.html'
const dialog = ref(null)
const revision = ref('')
const available = ref(false)
const connected = ref(false)
const busy = ref(false)
const loaded = ref(false)
const student = ref('')
const password = ref('')
const error = ref('')
const message = ref('')
const removing = ref(false)
const editing = ref(false)

function settings(action, options = {}) {
  return request('/api/settings/teaching', {
    method:'POST', redirect:'error', body:JSON.stringify({action, userId, ...options}),
  })
}
function reset() {
  student.value = password.value = error.value = ''
  removing.value = editing.value = false
}
async function refresh() {
  busy.value = true
  loaded.value = false
  document.dispatchEvent(new Event('keji-login-check'))
  connected.value = document.documentElement.dataset.kejiLogin === '1'
  try {
    const result = await settings('status')
    revision.value = result.revision
    available.value = !!revision.value && !!await vault.get(revision.value).catch(() => null)
    loaded.value = true
  } catch {
    error.value = '无法读取登录设置，请检查课迹服务是否已更新并重试。'
  } finally { busy.value = false }
}
onMounted(refresh)
function configure() {
  reset()
  message.value = ''
  dialog.value.showModal()
  refresh()
}
async function save() {
  if (busy.value || !loaded.value) return
  const previous = revision.value
  const clear = removing.value
  busy.value = true
  error.value = ''
  let sealed
  try {
    if (!clear) {
      if (!/^[0-9]+$/.test(student.value.trim()) || !password.value) {
        error.value = '请填写数字学号和教学网密码。'
        return
      }
      try {
        sealed = await vault.seal(userId, student.value.trim(), password.value)
      } catch {
        error.value = '无法加密保存。请允许此浏览器使用课迹站点数据，或手动登录。'
        return
      }
    }
    const result = await settings(clear ? 'clear' : 'save', {revision:previous, ...sealed})
    revision.value = result.revision
    available.value = !clear
    if (previous) await vault.remove(previous).catch(() => {})
    message.value = clear ? '课迹已忘记教学网账号。已登录的教学网页面需另行退出。' : '账号已加密保存，尚未验证校园密码。'
    dialog.value.close()
  } catch (e) {
    if (sealed && e.status >= 400 && e.status < 500) await vault.remove(sealed.keyId).catch(() => {})
    error.value = e.status === 409 ? '设置已变化，请关闭弹窗后重试。' : '保存未完成，请重新打开设置核对。'
  } finally {
    password.value = ''
    busy.value = false
  }
}
</script>

<template>
  <a v-if="available && connected" class="primary" :href="campus" :data-keji-campus="revision"
    target="_blank" rel="noopener noreferrer">登录并打开教学网 ↗</a>
  <a v-else class="primary" :href="home" target="_blank" rel="noopener noreferrer">打开教学网 ↗</a>
  <button type="button" class="cite" aria-haspopup="dialog" :disabled="busy" @click="configure">教学网登录设置</button>
  <a v-if="available && connected" class="cite" :href="home" target="_blank" rel="noopener noreferrer">手动登录 ↗</a>
  <p v-if="message" role="status" class="meta">{{ message }}</p>
  <p v-if="loaded && revision && !available" class="meta">当前浏览器缺少密钥，请重新配置教学网账号。</p>
  <p v-else-if="available && !connected" class="meta">自动登录需要课迹导入助手 0.13 和 127.0.0.1 地址。更新插件后请刷新页面。</p>
  <dialog ref="dialog" aria-labelledby="teaching-login-title" @close="reset" @cancel="busy && $event.preventDefault()">
    <header>
      <h2 id="teaching-login-title">教学网登录设置</h2>
      <button type="button" class="close" :disabled="busy" aria-label="关闭教学网登录设置" @click="dialog.close()">×</button>
    </header>
    <form autocomplete="off" @submit.prevent="save">
      <template v-if="!loaded">
        <p v-if="busy">正在读取设置…</p>
        <button v-else type="button" class="ghost" @click="refresh">重新载入</button>
      </template>
      <template v-else-if="removing">
        <strong>忘记已保存的学号和密码？</strong>
        <p>将删除当前课迹账号的教学网登录配置。课程资料和学校网站的登录状态不受影响。</p>
      </template>
      <template v-else-if="revision && !editing">
        <strong>{{ available ? '已加密保存校园卡账号' : '当前浏览器没有对应的密钥' }}</strong>
        <p>{{ available ? '点击「登录并打开教学网」时，助手会尝试登录北大统一身份认证。' : '请换回原来的浏览器，或在这里重新填写。保存会替换旧配置。' }}</p>
        <div class="options">
          <button type="button" class="ghost" @click="editing=true">更换账号或密码</button>
          <button type="button" class="ghost danger" @click="removing=true">忘记账号</button>
        </div>
      </template>
      <template v-else>
        <label>学号<input v-model="student" type="text" required maxlength="20" inputmode="numeric" placeholder="北大校园卡学号" :disabled="busy" /></label>
        <label>教学网密码<input v-model="password" type="password" required maxlength="256" autocomplete="new-password" placeholder="北大统一身份认证密码" :disabled="busy" /></label>
        <p>课迹加密保存学号和密码，密钥保存在此浏览器。清除站点数据或换浏览器后需重新填写。请仅在个人电脑上使用。</p>
        <p class="meta">首次登录需授权助手访问统一认证页。验证码和二次验证由你完成。退出课迹不会退出教学网。</p>
      </template>
      <p v-if="error" class="note block" role="alert">{{ error }}</p>
      <footer>
        <button type="button" class="ghost" :disabled="busy" @click="dialog.close()">取消</button>
        <button v-if="loaded && (removing || editing || !revision)" class="primary" type="submit" :disabled="busy">
          {{ busy ? '处理中…' : removing ? '确认忘记' : '加密保存' }}
        </button>
      </footer>
    </form>
  </dialog>
</template>

<style scoped>
dialog {
  width:min(500px, calc(100% - 28px)); max-height:90dvh; margin:auto; padding:0;
  color:var(--color-ink); border:0; border-radius:18px; background:white; font-size:14px;
  box-shadow:0 18px 75px #10282c30; overscroll-behavior:contain;
}
dialog::backdrop { background:#10282c77 }
:global(body:has(dialog[aria-labelledby="teaching-login-title"][open])) { overflow:hidden }
header, footer, .options { display:flex; gap:10px; align-items:center; flex-wrap:wrap }
header { justify-content:space-between; padding:14px 20px; border-bottom:1px solid var(--color-line) }
h2 { margin:0; font-size:20px }
.close { width:34px; height:34px; font-size:23px; background:var(--color-paper); border-radius:50%; line-height:1 }
form { padding:18px 20px }
label { display:grid; gap:5px; font-weight:600; margin-bottom:14px }
input { width:100%; min-width:0; padding:9px 12px; border:1px solid #c8d6d5; border-radius:8px; font:inherit; font-weight:400 }
p { margin:8px 0; line-height:1.65 }
.options { margin-top:16px }
.danger { color:var(--color-cinnabar) }
footer { justify-content:flex-end; border-top:1px solid var(--color-line); margin-top:18px; padding-top:14px }
</style>
