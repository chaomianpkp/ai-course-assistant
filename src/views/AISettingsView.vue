<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { request, useCourseStore } from '../composables/useCourseStore'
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

const { data } = useCourseStore()
const names = { codex:'Codex', claude:'Claude Code', 'claude-cogai':'Claude Code · cogai', api:'自定义 API' }
const claude = ref('claude')
const verified = ref({})
const editor = ref('')
const removing = ref('')
const directory = ref('')
function manage(id, remove = false) {
  error.value = message.value = ''
  editor.value = remove ? '' : id
  removing.value = remove ? id : ''
  directory.value = settings.value.directories?.[id] || '~/.' + id
}
const apiForm = ref(null)
const guide = ref(null)
function showGuide() {
  guide.value.open = true
  guide.value.scrollIntoView({behavior:'smooth'})
}
const cards = computed(() => ['codex', claude.value, 'api'])
const configured = id => settings.value?.configured.includes(id)
const count = computed(() => [configured('codex'), configured('claude') || configured('claude-cogai'), configured('api')].filter(Boolean).length)
async function choose(provider, action) {
  if (busy.value || !settings.value) return
  busy.value = provider
  error.value = message.value = ''
  try {
    const result = await request('/api/settings/ai', {method:'POST', body:JSON.stringify({
      provider, action, revision:settings.value.revision,
      ...(action === 'configure' ? {directory:directory.value.trim()} : {}),
      ...(action === 'unlink' ? {confirmed:removing.value === provider} : {})
    })})
    settings.value = result
    editor.value = removing.value = ''
    if (action === 'unlink') {
      delete verified.value[provider]
      message.value = '已解除 ' + names[provider] + ' 的课迹配置，本机登录已保留。'
      return
    }
    verified.value[provider] = true
    if (action === 'configure') {
      message.value = names[provider] + ' 已验证登录并保存配置。'
      return
    }
    message.value = action !== 'select' ? names[provider] + ' 登录验证通过。' : '当前服务已切换为 ' + names[provider] + '，新任务将使用该服务。'
  } catch (e) {
    if (provider !== 'api' && !editor.value && !removing.value) verified.value[provider] = false
    error.value = e.message
  } finally { busy.value = '' }
}
function apply(value) {
  settings.value = value
  editor.value = removing.value = ''
  claude.value = value.active?.startsWith('claude') ? value.active : value.configured.includes('claude-cogai') ? 'claude-cogai' : 'claude'
  verified.value = {}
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
      message.value = action === 'disable' ? '自定义 API 已停用，本机保存的密钥已清除。' : action === 'environment' ? '已恢复后端环境配置。' : '设置已保存并立即生效。可前往回放整理选择 AI 摘要。'
    }
  } catch (e) { error.value = e.message }
  finally { busy.value = '' }
}
onMounted(reload)
</script>

<template>
  <main class="page ai-settings-page">
    <h1>AI 服务设置</h1>
    <div class="summary-line" role="status">
      <span>当前使用 <strong>{{ settings ? settings.activeLabel || '尚未选择' : '读取中…' }}</strong><span v-if="settings?.active && !settings.activeReady"> · 配置不可用</span></span>
      <span>已配置 {{ count }} / 3</span>
    </div>
    <p class="meta">课程助手和回放整理共用当前服务。切换会保留其他配置，正在运行的任务不受影响。</p>
    <div class="services" v-if="settings">
      <section v-for="id in cards" :key="id" class="service" :class="{chosen:settings.active === id || (id.startsWith('claude') && settings.active.startsWith('claude'))}" :aria-label="names[id]">
        <div class="service-head">
          <h2>{{ id.startsWith('claude') ? 'Claude Code' : names[id] }}</h2>
          <span v-if="settings.active === id || (id.startsWith('claude') && settings.active.startsWith('claude'))" class="current">✓ 当前使用{{ settings.active !== id ? (settings.active === 'claude' ? ' · 默认' : ' · cogai') : '' }}</span>
        </div>
        <div class="status-line" :class="{ready:configured(id), failed:verified[id] === false}">
          {{ verified[id] === false ? '登录验证失败' : verified[id] && id !== 'api' ? '已验证登录' : configured(id) ? '已配置' : '未配置' }}
        </div>
        <p v-if="id === 'api'" class="meta">{{ settings.model || 'OpenAI 兼容接口' }}</p>
        <template v-else>
          <label v-if="id.startsWith('claude') && settings.localOwner" class="meta">账号
            <select v-model="claude" :disabled="!!busy" aria-label="Claude 账号" @change="editor=removing=''">
              <option value="claude">默认{{ configured('claude') ? ' · 已配置' : '' }}</option>
              <option value="claude-cogai">cogai{{ configured('claude-cogai') ? ' · 已配置' : '' }}</option>
            </select>
          </label>
          <code v-if="configured(id)" class="directory">{{ settings.directories?.[id] || '使用本机指定目录' }}</code>
          <p v-else class="meta">关联已登录的本机客户端</p>
        </template>
        <form v-if="editor === id" class="profile-form" @submit.prevent="choose(id,'configure')">
          <label>配置目录<input v-model="directory" required maxlength="512" autocomplete="off" spellcheck="false" :disabled="!!busy" /></label>
          <p class="meta">使用主目录下的 {{ id === 'codex' ? '~/.codex' : '~/.claude' }} 或带账号后缀的目录。无需填写密码或密钥。</p>
          <p v-if="configured(id)" class="meta">保存后将断开此账号的旧助手会话。</p>
          <div class="service-actions">
            <button class="primary" :disabled="!!busy || !directory.trim()">{{ busy === id ? '验证中…' : '验证并保存' }}</button>
            <button type="button" class="ghost" :disabled="!!busy" @click="editor='';error=''">取消</button>
          </div>
        </form>
        <div v-else-if="removing === id" class="profile-form">
          <strong>解除 {{ names[id] }} 的配置？</strong>
          <p class="meta">将断开对应的课迹助手会话，保留本机目录和客户端登录。{{ settings.active === id ? '解除后需重新选择当前服务。' : '' }}</p>
          <div class="service-actions">
            <button class="ghost danger" :disabled="!!busy" @click="choose(id,'unlink')">确认解除</button>
            <button class="ghost" :disabled="!!busy" @click="removing='';error=''">取消</button>
          </div>
        </div>
        <div v-else class="service-actions">
          <button v-if="id === 'api'" class="ghost" @click="apiForm?.scrollIntoView({behavior:'smooth'})">{{ configured(id) ? '编辑配置' : '配置 API' }}</button>
          <template v-else>
            <button class="ghost" :disabled="!!busy" @click="settings.localOwner ? manage(id) : showGuide()">{{ configured(id) ? '修改配置' : '配置' }}</button>
            <button v-if="configured(id)" class="ghost" :disabled="!!busy" @click="choose(id,'verify')">{{ busy === id ? '验证中…' : '验证登录' }}</button>
          </template>
          <button v-if="configured(id) && settings.active !== id" class="primary" :disabled="!!busy" @click="choose(id,'select')">设为当前</button>
          <button v-if="id !== 'api' && configured(id)" class="unlink" :disabled="!!busy" @click="manage(id,true)">解除配置</button>
        </div>
        <p v-if="error && (editor === id || removing === id)" class="note block" role="alert">{{ error }}</p>
      </section>
    </div>
    <details ref="guide" class="local-guide">
      <summary>本机账号与数据范围</summary>
      <p>Codex 和 Claude Code 使用本机登录，支持课程助手和回放字幕。整份课件与视频画面整理需支持对应输入的自定义 API。</p>
      <p>原生客户端沿用所选账号的工具和权限设置。文件、网络和其他 MCP 服务的访问范围可能超出所选课程。后台运行时，需要交互确认的工具可能无法使用。</p>
      <p v-if="!settings?.localOwner">首次使用时，在数据库同目录的 agent-local.json 指定本机所有者，再重新载入设置。当前账号配置示例 <code>{{ JSON.stringify({userId:data.user?.id}) }}</code></p>
      <p>课迹不会复制登录凭据。提问和检索出的课程材料会发送给所选模型。切换后请结束旧助手会话，再重新连接。</p>
    </details>
    <p v-if="error && !editor && !removing" class="note block" role="alert">{{ error }}</p>
    <p v-if="message" class="note" role="status">{{ message }}</p>

    <div class="ai-settings-layout">
      <section ref="apiForm" class="card ai-connection" aria-label="模型连接配置">
        <div class="section-title"><h2>自定义 API</h2><span class="meta">{{ sourceLabel }} · {{ settings?.enabled ? 'AI 已配置' : '未配置' }}</span></div>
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
          <p class="meta">API 设置由本机服务共享，密钥以明文保存在本机。请仅在个人电脑上使用。</p>
          <div class="actions">
            <button class="ghost" :disabled="!!busy" @click="reload">重新载入设置</button>
            <button v-if="settings?.enabled || settings?.source === 'invalid'" class="ghost" :disabled="!!busy" @click="run('disable')">停用并清除自定义 API</button>
            <button v-if="settings?.hasEnvironment && settings.source !== 'environment'" class="ghost" :disabled="!!busy" @click="run('environment')">改用后端环境变量</button>
          </div>
          <p class="meta">设置修改只影响新任务；已经提交的生成任务会用提交时的配置完成。</p>
        </div>
      </section>

      <aside class="card ai-help" aria-label="AI 使用教程">
        <h2>自定义 API 使用说明</h2>
        <a class="cite" href="/guide/replay" @click.prevent="push('/guide/replay')">多模态使用教程与有声示例 →</a>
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

<style scoped>
.summary-line,.service-head,.service-actions { display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap }
.summary-line { color:#285d51;margin:22px 0 8px }
.summary-line strong { font-size:20px;margin-left:8px }
.services { display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;margin:22px 0 14px }
.service { display:flex;flex-direction:column;gap:14px;border:1px solid var(--color-line);border-radius:16px;padding:20px;background:white;overflow-wrap:anywhere }
.service.chosen { border-color:#287963;background:#f2faf6;box-shadow:inset 0 0 0 1px #287963 }
.service h2 { margin:0;font-size:19px }
.current { color:white;background:#195d4e;border-radius:20px;font-size:12px;padding:4px 9px }
.status-line { color:#646e72;font-size:14px }
.status-line:before { content:'';display:inline-block;background:currentColor;width:8px;height:8px;border-radius:50%;margin-right:7px }
.ready { color:#17644a }
.failed { color:#a74922 }
.service-actions { margin-top:auto;justify-content:flex-start }
.service-actions button { font-size:14px;padding:8px 12px }
.directory { font-size:14px;color:#355b52;overflow-wrap:anywhere }
.profile-form { display:grid;gap:12px;min-width:0 }
.profile-form input { display:block;width:100%;min-width:0;padding:10px;border-radius:8px;border:1px solid #adc3ba;margin-top:6px;font:inherit }
.service-actions .unlink,.service-actions .danger { color:#a33a2d }
.service-actions .unlink { padding:8px 2px;background:transparent;border:0 }
.service .meta { margin:0 }
.service select { max-width:100%;display:block;margin-top:4px;font:inherit }
.local-guide { overflow-wrap:anywhere;margin:16px 0;color:var(--color-muted);font-size:14px }
.local-guide summary { cursor:pointer;color:#195d4e }
@media(max-width:1000px){.services{grid-template-columns:1fr}.service{gap:9px;padding:15px}}
</style>
