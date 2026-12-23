<script setup>
import { inject, ref } from 'vue'
import { useCourseStore } from '../composables/useCourseStore'

const showHelp = inject('showHelp')
const { data, login, register } = useCourseStore()
const mode = ref('login')
const email = ref('')
const password = ref('')
const newPassword = ref('')
const resetting = ref(false)
const busy = ref(false)
const error = ref('')

async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (mode.value === 'register') await register(email.value, password.value)
    else await login(email.value, password.value, resetting.value ? newPassword.value : undefined)
  } catch (failure) {
    if (failure.status === 428) resetting.value = true
    else error.value = failure.message
  } finally {
    busy.value = false
  }
}

function switchMode(next) {
  resetting.value = false
  password.value = newPassword.value = ''
  mode.value = next
  error.value = ''
}
</script>

<template>
  <main class="page login-page">
    <form class="card login-card" @submit.prevent="submit">
      <div class="page-heading">
        <p class="kicker">课迹</p>
        <button type="button" class="cite" aria-haspopup="dialog" @click="showHelp('login')">登录帮助</button>
      </div>
      <template v-if="resetting">
        <h1>设置新密码</h1>
        <p class="lead">{{ email }}</p>
        <label>新密码
          <input v-model="newPassword" type="password" required minlength="8" maxlength="128"
            autocomplete="new-password" placeholder="8 至 128 位" :disabled="busy" />
        </label>
      </template>
      <template v-else>
        <h1>{{ mode === 'login' ? '登录课迹' : '注册课迹账号' }}</h1>
        <p class="lead">
          {{ mode === 'login' ? '用邮箱和密码登录，查看课程看板、资料和回放。' : '用邮箱和密码注册，注册后直接登录。' }}
        </p>
        <label for="login-email">
          邮箱
          <input id="login-email" v-model.trim="email" type="email" autocomplete="username" required maxlength="254" :disabled="busy" />
        </label>
        <label for="login-password">
          密码
          <input id="login-password" v-model="password" type="password" :autocomplete="mode === 'login' ? 'current-password' : 'new-password'" required minlength="8" maxlength="128" :disabled="busy" />
        </label>
        </template>
      <p v-if="error || data.error" class="note block" role="alert">{{ error || data.error }}</p>
      <div class="actions">
        <button class="primary" type="submit" :disabled="busy">{{ busy ? '正在提交…' : resetting ? '保存并登录' : mode === 'login' ? '登录' : '注册并登录' }}</button>
        <button v-if="resetting" type="button" class="ghost" :disabled="busy" @click="switchMode('login')">返回登录</button>
        <button v-else class="ghost" type="button" :disabled="busy" @click="switchMode(mode === 'login' ? 'register' : 'login')">
          {{ mode === 'login' ? '还没有账号？去注册' : '已有账号？去登录' }}
        </button>
      </div>
    </form>
  </main>
</template>

<style scoped>
.login-page {
  display: grid;
  min-height: 100vh;
  place-items: center;
}

.login-card {
  width: min(440px, 100%);
  padding: 32px 28px;
}

.login-card label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 18px;
  font-size: 14px;
}

.login-card input {
  border: 1px solid var(--color-line);
  border-radius: 8px;
  background: #fffdf9;
  padding: 11px;
  font: inherit;
}
</style>
