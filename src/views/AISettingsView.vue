<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { request } from '../composables/useCourseStore'
import { useRouter } from '../router'

const { push } = useRouter()
const settings = ref(null)
const form = reactive({ baseUrl: '', model: '', apiKey: '', timeout: 90, jsonMode: true })
const busy = ref('')
const error = ref('')
const message = ref('')
const models = ref([])
const test = ref(null)
const sourceLabel = computed(() => ({ local: '本机设置', environment: '后端环境变量', disabled: '已停用', none: '未配置', invalid: '需要重新配置' }[settings.value?.source] || '读取中'))
const changed = computed(() => settings.value && (form.apiKey || ['baseUrl', 'model', 'timeout', 'jsonMode'].some(key => form[key] !== settings.value[key])))
const endpoint = computed(() => {
  const value = form.baseUrl.trim().replace(/\/+$/, '')
  return value ? value.endsWith('/chat/completions') ? value : `${value}/chat/completions` : ''
})

function apply(value) {
  settings.value = value
  Object.assign(form, { baseUrl: value.baseUrl, model: value.model, timeout: value.timeout, jsonMode: value.jsonMode, apiKey: '' })
  models.value = []
  test.value = null
}
function edited() { message.value = ''; error.value = ''; test.value = null }
async function reload() {
  busy.value = 'load'; error.value = ''; message.value = ''
  try { apply(await request('/api/settings/ai')); error.value = settings.value.error }
  catch (e) { error.value = e.message }
  finally { busy.value = '' }
}
async function run(action) {
  if (busy.value || !settings.value) return
  busy.value = action; error.value = ''; message.value = ''; test.value = null
  const body = { ...form, revision: settings.value.revision, action }
  try {
    if (action === 'test') {
      test.value = await request('/api/settings/ai/test', { method: 'POST', body: JSON.stringify(body) })
    } else if (action === 'models') {
      const result = await request('/api/settings/ai/models', { method: 'POST', body: JSON.stringify(body) })
      models.value = result.models
      message.value = `已读取 ${models.value.length} 个模型 ID。请选择支持文本对话的模型，再测试摘要能力。`
    } else {
      apply(await request('/api/settings/ai', { method: 'POST', body: JSON.stringify(body) }))
      message.value = action === 'disable' ? 'AI 已停用，本机保存的密钥已清除。整理知识点需要重新配置模型。' : action === 'environment' ? '已恢复后端环境配置。' : '设置已保存并立即生效。可前往回放整理选择 AI 摘要。'
    }
  } catch (e) { error.value = e.message }
  finally { busy.value = '' }
}
onMounted(reload)
</script>

<template>
  <main class="page ai-settings-page">
    <h1>AI 服务设置</h1>
    <p><a class="cite" href="/guide/replay" @click.prevent="push('/guide/replay')">多模态使用教程与有声示例 →</a></p>
    <div class="ai-status note" role="status">
      <strong>{{ settings?.enabled ? 'AI 已配置' : '尚未配置模型' }}</strong>
      <span>配置来源：{{ sourceLabel }}</span>
      <span v-if="settings?.enabled">{{ settings.model }} · 连接状态以测试结果为准</span>
    </div>
    <p v-if="error" class="note block" role="alert">{{ error }}</p>
    <p v-if="message" class="note" role="status">{{ message }}</p>

    <div class="ai-settings-layout">
      <section class="card ai-connection" aria-label="模型连接配置">
        <div class="section-title"><h2>连接模型</h2><span class="meta">OpenAI 兼容 Chat Completions</span></div>
        <form @submit.prevent="run('save')" autocomplete="off">
          <fieldset :disabled="!!busy || !settings" @input="edited" @change="edited">
            <label>API 地址
              <input v-model="form.baseUrl" type="url" required maxlength="2000" placeholder="https://api.example.com/v1" spellcheck="false" aria-describedby="api-url-help" />
            </label>
            <p id="api-url-help" class="meta">填写服务商的 Base URL 或完整对话接口地址。</p>
            <p v-if="endpoint" class="meta api-endpoint">请求地址：{{ endpoint }}</p>
            <label>API Key
              <input v-model="form.apiKey" type="password" maxlength="4096" autocomplete="new-password" :placeholder="settings?.hasApiKey ? '已保存密钥；同一地址留空则继续使用' : '粘贴服务商签发的 API Key'" aria-describedby="api-key-help" />
            </label>
            <p id="api-key-help" class="meta">{{ settings?.hasApiKey ? '后端已有密钥，页面不会回显。更换 API 地址后请重新输入。' : '云服务需要密钥；无认证的本机模型服务可留空。' }}</p>
            <label>模型 ID
              <input v-model="form.model" list="ai-model-list" required maxlength="200" placeholder="从服务商控制台复制模型 ID" spellcheck="false" />
              <datalist id="ai-model-list"><option v-for="model in models" :key="model" :value="model" /></datalist>
            </label>
            <button class="ghost models-button" type="button" @click="run('models')">{{ busy === 'models' ? '正在读取…' : '读取模型列表（可选）' }}</button>
            <p class="meta">也可直接输入模型 ID，测试后再保存。</p>
            <div class="ai-options">
              <label>生成超时（秒）<input v-model.number="form.timeout" type="number" required min="5" max="300" step="1" /></label>
              <label class="checkbox-label"><input v-model="form.jsonMode" type="checkbox" />请求 JSON 模式</label>
            </div>
            <p class="meta">服务不支持 JSON 模式时可取消勾选。</p>
            <div class="actions">
              <button type="button" class="ghost" @click="run('test')">{{ busy === 'test' ? '正在验证摘要…' : '测试连接与摘要' }}</button>
              <button type="submit" class="primary">{{ busy === 'save' ? '正在保存…' : '保存并启用' }}</button>
            </div>
          </fieldset>
        </form>
        <p class="meta">测试发送两句示例字幕，可能消耗少量额度。测试通过后请保存。</p>
        <p v-if="changed" class="note">表单有未保存内容。离开页面不会应用这些修改。</p>
        <div v-if="test" class="ai-test-result" role="status">
          <h3>连接测试通过</h3>
          <p>{{ test.message }}</p>
          <p class="meta">{{ test.model }} · {{ test.latencyMs }} ms · {{ test.chapterCount }} 个章节</p>
          <p><strong>{{ test.sample.title }}</strong></p>
          <p class="source-content">{{ test.sample.summary }}</p>
          <p v-for="citation in test.sample.citations" :key="citation.id" class="meta">测试原文：{{ citation.text }}</p>
        </div>
        <div class="ai-storage">
          <p class="meta">密钥以明文保存在本机。共享电脑请使用服务端环境变量。</p>
          <div class="actions">
            <button class="ghost" :disabled="!!busy" @click="reload">重新载入设置</button>
            <button v-if="settings?.enabled || settings?.source === 'invalid'" class="ghost" :disabled="!!busy" @click="run('disable')">停用 AI 并清除本机配置</button>
            <button v-if="settings?.hasEnvironment && settings.source !== 'environment'" class="ghost" :disabled="!!busy" @click="run('environment')">改用后端环境变量</button>
          </div>
          <p class="meta">设置修改只影响新任务；已经提交的生成任务会用提交时的配置完成。</p>
        </div>
      </section>

      <aside class="card ai-help" aria-label="AI 使用教程">
        <h2>快速开始</h2>
        <ol>
          <li>填写服务地址、密钥和模型 ID。</li>
          <li>测试连接，核对示例摘要后保存。</li>
          <li>导入视频，生成摘要并核对引用，再将知识点加入学习任务。</li>
        </ol>
        <button type="button" class="primary" @click="push('/replay')">前往回放整理 →</button>
        <details>
          <summary>地址应该怎么填？</summary>
          <p>例如 DeepSeek 的兼容 Base URL 为 <code>https://api.deepseek.com</code>。其他服务按各自控制台提供的地址填写；地域与密钥应匹配，模型 ID 以当前账号可用列表为准。</p>
          <p>本机兼容服务可填 <code>http://127.0.0.1:端口/v1</code>。仅接受 Chat Completions 协议；原生 Anthropic、Gemini 或仅 Responses 接口不能直接使用。</p>
          <p><a class="cite" href="https://api-docs.deepseek.com/" target="_blank" rel="noopener noreferrer">DeepSeek 官方文档 ↗</a> · <a class="cite" href="https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope" target="_blank" rel="noopener noreferrer">百炼兼容接口文档 ↗</a></p>
        </details>
        <details>
          <summary>连接失败如何处理？</summary>
          <p>401/403：检查密钥、权限和地域。404：检查 API 路径与模型 ID。429：检查余额或限流。400：检查 JSON 模式支持。超时：确认后端网络，或选择响应更快的文本模型。</p>
          <p>“引用无效”表示模型没有按要求引用实际字幕 ID；本次结果不会保存，也不会改用本地结果冒充 AI。</p>
        </details>
        <details>
          <summary>转写字幕需要模型密钥吗？</summary>
          <p>语音转写在本机完成，无需密钥。生成摘要需要配置模型，整理旧回放中的画面还需要模型支持多图输入。</p>
        </details>
      </aside>
    </div>
  </main>
</template>
