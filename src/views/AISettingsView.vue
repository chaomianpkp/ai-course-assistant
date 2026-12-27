<script setup>
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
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
const profile = ref('')
const profileDialog = ref(null)
const removing = ref(false)
const directory = ref('')
function selectProfile(id) {
  profile.value = id
  directory.value = settings.value.directories?.[id] || '~/.' + id
  error.value = ''
}
async function manage(id, remove = false) {
  if (busy.value) return
  message.value = ''
  removing.value = remove
  selectProfile(id)
  await nextTick()
  profileDialog.value?.showModal()
}
function closeProfile() {
  profileDialog.value?.close()
  profile.value = directory.value = error.value = ''
  removing.value = false
}
const apiOpen = ref(false)
const apiDialog = ref(null)
const feedback = ref(null)
async function openApi() {
  if (busy.value || !settings.value) return
  error.value = message.value = ''
  resetApiForm()
  apiOpen.value = true
  await nextTick()
  apiDialog.value?.showModal()
}
function closeApi() {
  apiDialog.value?.close()
  apiOpen.value = false
  resetApiForm()
  error.value = message.value = ''
}
async function revealFeedback() {
  await nextTick()
  feedback.value?.scrollIntoView({ block:'nearest' })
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
      ...(action === 'unlink' ? {confirmed:removing.value && profile.value === provider} : {})
    })})
    settings.value = result
    if (profile.value) closeProfile()
    if (provider.startsWith('claude')) {
      const other = provider === 'claude' ? 'claude-cogai' : 'claude'
      claude.value = action === 'unlink' && configured(other) ? other : provider
    }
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
    if (provider !== 'api' && !profile.value) verified.value[provider] = false
    error.value = e.message
  } finally { busy.value = '' }
}
function apply(value) {
  settings.value = value
  claude.value = value.active?.startsWith('claude') ? value.active : value.configured.includes('claude-cogai') ? 'claude-cogai' : 'claude'
  verified.value = {}
}
function resetApiForm() {
  const value = settings.value
  Object.assign(form, { baseUrl: value.baseUrl, model: value.model, timeout: value.timeout, jsonMode: value.jsonMode, apiKey: '' })
  models.value = []
  test.value = null
}
function edited() { message.value = ''; error.value = ''; test.value = null }
async function reload() {
  busy.value = 'load'; error.value = ''; message.value = ''
  try {
    apply(await request('/api/settings/ai'))
    if (apiOpen.value) resetApiForm()
    if (profile.value) selectProfile(profile.value)
    error.value = settings.value.error
  }
  catch (e) { error.value = e.message }
  finally {
    busy.value = ''
    if (apiOpen.value && error.value) revealFeedback()
  }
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
      const updated = await request('/api/settings/ai', { method:'POST', body:JSON.stringify(body) })
      apply(updated)
      closeApi()
      message.value = action === 'disable' ? '自定义 API 已停用，本机保存的密钥已清除。' : action === 'environment' ? '已恢复后端环境配置。' : '设置已保存并立即生效。可前往回放整理选择 AI 摘要。'
    }
  } catch (e) { error.value = e.message }
  finally {
    busy.value = ''
    if (apiOpen.value) revealFeedback()
  }
}
onMounted(reload)
</script>

<template>
  <main v-if="data.user?.shared" class="page ai-settings-page">
    <h1>AI 服务设置</h1>
    <p v-if="error" role="alert" class="note">{{ error }}</p>
    <section v-else class="detail" role="status">
      <h2>{{ !settings ? '正在读取…' : settings.activeReady ? '服务器 AI 已启用' : '服务器暂未配置 AI' }}</h2>
      <p>由管理员统一配置。生成时，问题和相关课程内容会发送给服务器指定的模型。</p>
    </section>
  </main>
  <main v-else class="page ai-settings-page">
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
          <label v-if="id.startsWith('claude') && configured('claude') && configured('claude-cogai')" class="meta">账号
            <select v-model="claude" :disabled="!!busy" aria-label="切换已配置的 Claude 账号" @change="error=message=''">
              <option value="claude">默认</option>
              <option value="claude-cogai">cogai</option>
            </select>
          </label>
          <p v-else-if="id.startsWith('claude') && configured(id)" class="meta">{{ id === 'claude' ? '默认账号' : 'cogai 账号' }}</p>
          <code v-if="configured(id)" class="directory">{{ settings.directories?.[id] || '使用本机指定目录' }}</code>
          <p v-else class="meta">关联已登录的本机客户端</p>
        </template>
        <div class="service-actions">
          <button v-if="id === 'api'" class="ghost" aria-haspopup="dialog" :disabled="!!busy" @click="openApi">{{ configured(id) ? '编辑配置' : '配置 API' }}</button>
          <template v-else>
            <button class="ghost" aria-haspopup="dialog" :disabled="!!busy" @click="manage(id)">{{ configured(id) ? '修改配置' : '配置' }}</button>
            <button v-if="configured(id)" class="ghost" :disabled="!!busy" @click="choose(id,'verify')">{{ busy === id ? '验证中…' : '验证登录' }}</button>
          </template>
          <button v-if="configured(id) && settings.active !== id" class="primary" :disabled="!!busy" @click="choose(id,'select')">设为当前</button>
          <button v-if="id !== 'api' && configured(id)" class="unlink" aria-haspopup="dialog" :disabled="!!busy" @click="manage(id,true)">解除配置</button>
        </div>
      </section>
    </div>
    <details class="local-guide">
      <summary>本机账号与数据范围</summary>
      <p>Codex 和 Claude Code 使用本机登录，支持课程助手和回放字幕。整份课件与视频画面整理需支持对应输入的自定义 API。</p>
      <p>课程助手只检索所选课程，字幕整理不接入课程工具。两者都禁用命令执行。</p>
      <p v-if="!settings?.localOwner">当前课迹账号 ID 为 <code>{{ data.user?.id }}</code>。点击客户端卡片上的「配置」查看绑定步骤。</p>
      <p>课迹不会复制登录凭据。提问和检索出的课程材料会发送给所选模型。切换后请结束旧助手会话，再重新连接。</p>
    </details>
    <p v-if="!apiOpen && error && !profile" class="note block" role="alert">{{ error }}</p>
    <button v-if="!settings && error" class="ghost" :disabled="!!busy" @click="reload">重新载入设置</button>
    <p v-if="!apiOpen && message" class="note" role="status">{{ message }}</p>
    <div class="guide-links">
      <a class="cite" href="/guide/replay" @click.prevent="push('/guide/replay')">多模态使用教程与有声示例 →</a>
      <button type="button" class="ghost" @click="push('/replay')">前往回放整理 →</button>
    </div>

    <dialog v-if="profile" ref="profileDialog" class="ai-connection profile-dialog" aria-labelledby="profile-title"
      @cancel.prevent="!busy && closeProfile()">
      <header>
        <h2 id="profile-title">{{ removing ? '解除 ' + names[profile] + ' 配置' : '配置 ' + (profile === 'codex' ? 'Codex' : 'Claude Code') }}</h2>
        <button class="dialog-close" type="button" aria-label="关闭客户端配置" :disabled="!!busy" @click="closeProfile">×</button>
      </header>
      <div class="api-body">
        <p v-if="removing" class="meta">将断开对应的课迹助手会话，保留本机目录和客户端登录。{{ settings.active === profile ? '解除后需重新选择当前服务。' : '' }}</p>
        <template v-else-if="!settings.localOwner">
          <strong>请先绑定本机账号</strong>
          <p class="meta">首次使用时，在数据库同目录的 <code>agent-local.json</code> 指定本机所有者。保存文件后，点击「重新载入设置」。</p>
          <p class="api-info">当前账号配置示例 <code>{{ JSON.stringify({userId:data.user?.id}) }}</code></p>
        </template>
        <form v-else id="profile-settings" autocomplete="off" @submit.prevent="choose(profile,'configure')">
          <fieldset :disabled="!!busy">
            <label v-if="profile.startsWith('claude')">Claude 账号
              <select :value="profile" aria-label="Claude 账号" @change="selectProfile($event.target.value)">
                <option value="claude">默认{{ configured('claude') ? ' · 已配置' : '' }}</option>
                <option value="claude-cogai">cogai{{ configured('claude-cogai') ? ' · 已配置' : '' }}</option>
              </select>
            </label>
            <label>配置目录
              <input v-model="directory" required autofocus maxlength="512" spellcheck="false" @input="error=''" />
            </label>
            <p class="meta">使用主目录下的 {{ profile === 'codex' ? '~/.codex' : '~/.claude' }} 或带账号后缀的目录。无需填写密码或密钥。</p>
            <p v-if="configured(profile)" class="api-info">保存后将断开此账号的旧助手会话。</p>
          </fieldset>
        </form>
        <p v-if="error" class="note block" role="alert">{{ error }}</p>
      </div>
      <footer>
        <button class="ghost" type="button" :disabled="!!busy" @click="closeProfile">取消</button>
        <button v-if="removing" class="ghost danger" :disabled="!!busy" @click="choose(profile,'unlink')">确认解除</button>
        <button v-else-if="!settings.localOwner" class="primary" :disabled="!!busy" @click="reload">重新载入设置</button>
        <button v-else class="primary" type="submit" form="profile-settings" :disabled="!!busy || !directory.trim()">{{ busy === profile ? '验证中…' : '验证并保存' }}</button>
      </footer>
    </dialog>

    <dialog v-if="apiOpen" ref="apiDialog" class="ai-connection" aria-labelledby="api-title"
      @cancel.prevent="!busy && closeApi()">
      <header>
        <h2 id="api-title">自定义 API</h2>
        <span class="meta">{{ changed ? '有未保存的修改' : sourceLabel }}</span>
        <button class="dialog-close" type="button" aria-label="关闭 API 配置" :disabled="!!busy" @click="closeApi">×</button>
      </header>
      <div class="api-body">
        <form id="api-settings" autocomplete="off" @submit.prevent="run('save')">
          <fieldset :disabled="!!busy" @input="edited" @change="edited">
            <label>API 地址
              <input v-model="form.baseUrl" type="url" autofocus required maxlength="2000" placeholder="https://api.example.com/v1" spellcheck="false" aria-describedby="api-url-help" />
            </label>
            <p id="api-url-help" class="meta">填写服务商的 Base URL 或完整对话接口地址。</p>
            <p v-if="endpoint" class="meta api-endpoint">请求地址：{{ endpoint }}</p>
            <label>API Key
              <input v-model="form.apiKey" type="password" maxlength="4096" autocomplete="new-password" :placeholder="settings?.hasApiKey ? '已保存密钥；同一地址留空则继续使用' : '粘贴服务商签发的 API Key'" aria-describedby="api-key-help" />
            </label>
            <p id="api-key-help" class="meta">{{ settings?.hasApiKey ? '后端已有密钥，页面不会回显。更换 API 地址后请重新输入。' : '云服务需要密钥；无认证的本机模型服务可留空。' }}</p>
            <div class="model-row">
              <label>模型 ID
                <input v-model="form.model" list="ai-model-list" required maxlength="200" placeholder="从服务商控制台复制模型 ID" spellcheck="false" />
                <datalist id="ai-model-list"><option v-for="model in models" :key="model" :value="model" /></datalist>
              </label>
              <button class="ghost models-button" type="button" @click="run('models')">{{ busy === 'models' ? '正在读取…' : '读取模型列表（可选）' }}</button>
            </div>
            <p class="meta">也可直接输入模型 ID，测试后再保存。</p>
            <div class="ai-options">
              <label>生成超时（秒）<input v-model.number="form.timeout" type="number" required min="5" max="300" step="1" /></label>
              <label class="checkbox-label"><input v-model="form.jsonMode" type="checkbox" />请求 JSON 模式</label>
            </div>
            <p class="meta">服务不支持 JSON 模式时可取消勾选。</p>
          </fieldset>
        </form>
        <div ref="feedback" aria-live="polite">
          <p v-if="error" class="note block" role="alert">{{ error }}</p>
          <p v-if="message" class="note" role="status">{{ message }}</p>
          <div v-if="test" class="ai-test-result" role="status">
            <h3>连接测试通过</h3>
            <p>{{ test.message }}</p>
            <p class="meta">{{ test.model }} · {{ test.latencyMs }} ms · {{ test.chapterCount }} 个章节</p>
            <p><strong>{{ test.sample.title }}</strong></p>
            <p class="source-content">{{ test.sample.summary }}</p>
            <p v-for="citation in test.sample.citations" :key="citation.id" class="meta">测试原文：{{ citation.text }}</p>
          </div>
        </div>
        <div class="api-info">
          <p>测试会发送两句示例字幕，可能消耗少量额度。测试通过后请保存。</p>
          <p>本机服务共享 API 设置，密钥以明文保存在本机。请仅在个人电脑上使用。</p>
        </div>
        <details class="storage">
          <summary>管理已保存的设置</summary>
          <p class="meta">重新载入会放弃未保存的修改。设置变更只影响新任务。</p>
          <div class="actions">
            <button class="ghost" :disabled="!!busy" @click="reload">重新载入设置</button>
            <button v-if="settings.enabled || settings.source === 'invalid'" class="ghost danger" :disabled="!!busy" @click="run('disable')">停用并清除自定义 API</button>
            <button v-if="settings.hasEnvironment && settings.source !== 'environment'" class="ghost" :disabled="!!busy" @click="run('environment')">改用后端环境变量</button>
          </div>
        </details>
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
      </div>
      <footer>
        <button type="button" class="ghost" :disabled="!!busy" @click="closeApi">取消</button>
        <button type="button" class="ghost" :disabled="!!busy" @click="run('test')">{{ busy === 'test' ? '正在验证摘要…' : '测试连接与摘要' }}</button>
        <button type="submit" form="api-settings" class="primary" :disabled="!!busy">{{ busy === 'save' ? '正在保存…' : '保存并启用' }}</button>
      </footer>
    </dialog>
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
.ai-connection.profile-dialog { width:min(500px, calc(100% - 24px)) }
.service-actions .unlink { padding:8px 2px;background:transparent;border:0 }
.service .meta { margin:0 }
.service select { max-width:100%;display:block;margin-top:4px;font:inherit }
.local-guide { overflow-wrap:anywhere;margin:16px 0;color:var(--color-muted);font-size:14px }
.local-guide summary { cursor:pointer;color:#195d4e }
@media(max-width:1000px){.services{grid-template-columns:1fr}.service{gap:9px;padding:15px}}
.guide-links, .ai-connection header, .ai-connection footer, .model-row, .ai-options {
  display:flex; align-items:center; gap:12px;
}
.guide-links { justify-content:space-between; flex-wrap:wrap; padding-top:16px; border-top:1px solid var(--color-line) }
:global(body:has(dialog.ai-connection[open])) { overflow:hidden }
.ai-connection {
  width:min(640px, calc(100% - 24px)); margin:auto; max-height:92dvh; padding:0;
  border:0; border-radius:18px; background:white; color:var(--color-ink); font-size:14px;
  box-shadow:0 18px 75px #10282c30; overflow:hidden;
}
.ai-connection[open] { display:flex; flex-direction:column }
.ai-connection::backdrop { background:#10282c77 }
.ai-connection header, .ai-connection footer { padding:14px 24px; flex:none }
.ai-connection header { border-bottom:1px solid var(--color-line) }
.ai-connection h2 { font-size:20px; margin:0 }
.dialog-close { margin-left:auto; background:var(--color-paper); border-radius:50%; width:34px; height:34px; line-height:1; font-size:23px }
.api-body { padding:18px 24px 12px; overflow:auto; overscroll-behavior:contain; overflow-wrap:anywhere }
fieldset { border:0; margin:0; padding:0; min-width:0 }
.ai-connection label { display:flex; flex-direction:column; gap:6px; font-weight:600; min-width:0 }
.api-body .meta { margin:4px 0 0; line-height:1.6 }
fieldset > label:not(:first-child), .model-row, .ai-options { margin-top:16px }
.ai-connection input:not([type=checkbox]), .ai-connection select {
  width:100%; min-width:0; padding:9px 12px; border:1px solid #c8d6d5; border-radius:8px;
  font:inherit; font-weight:400; background:white;
}
.ai-connection input:focus-visible { outline-color:var(--color-pine) }
.model-row, .ai-options { align-items:flex-end; flex-wrap:wrap; gap:8px 14px }
.model-row label { flex:1 1 230px }
.models-button { padding:9px 12px }
.ai-options label:first-child { max-width:152px }
.ai-options .checkbox-label { flex-direction:row; align-items:center; min-height:40px; font-weight:400 }
.checkbox-label input { accent-color:var(--color-pine) }
.ai-test-result { background:#eaf5ee; border-radius:10px; padding:14px; margin-top:16px; line-height:1.7 }
.ai-test-result h3 { color:var(--color-pine); margin:0 0 4px }
.api-info { padding:10px 12px; border-radius:8px; margin:16px 0; font-size:13px; line-height:1.7; color:var(--color-muted); background:var(--color-paper) }
.ai-connection details { border-top:1px solid var(--color-line); padding:2px 0; line-height:1.7 }
.ai-connection details[open] { padding-bottom:12px }
.ai-connection footer { border-top:1px solid var(--color-line); gap:8px; flex-wrap:wrap; justify-content:flex-end }
.ai-connection footer button:first-child { margin-right:auto }
.danger { color:var(--color-cinnabar) }
@media(max-width:540px) {
  .ai-connection header,.ai-connection footer,.api-body { padding:12px 14px }
  .ai-connection footer { gap:6px }
  .ai-connection footer button { padding:10px 8px; font-size:13px }
  .model-row label { flex-basis:100% }
  .ai-connection input:not([type=checkbox]), .ai-connection select { font-size:16px }
  .ai-options label:first-child { max-width:116px }
}
</style>
