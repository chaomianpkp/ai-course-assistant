<script setup>
import { ref } from 'vue'
import { useCourseStore } from '../composables/useCourseStore'

const { data, login, register } = useCourseStore()
const mode = ref('login')
const email = ref('')
const password = ref('')
const busy = ref(false)
const error = ref('')

async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (mode.value === 'register') await register(email.value, password.value)
    else await login(email.value, password.value)
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}

function switchMode(next) {
  mode.value = next
  error.value = ''
}
</script>

<template>
  <main class="page login-page">
    <form class="card login-card" @submit.prevent="submit">
      <p class="kicker">课迹</p>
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
      <p v-if="error || data.error" class="note block" role="alert">{{ error || data.error }}</p>
      <div class="actions">
        <button class="primary" type="submit" :disabled="busy">{{ busy ? '正在提交…' : mode === 'login' ? '登录' : '注册并登录' }}</button>
        <button class="ghost" type="button" :disabled="busy" @click="switchMode(mode === 'login' ? 'register' : 'login')">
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
