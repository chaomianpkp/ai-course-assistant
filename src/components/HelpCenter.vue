<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { helpTopics } from '../data/help'
import { useRouter } from '../router'

const props = defineProps({ topic: { type:String, required:true }, allowLinks: Boolean })
const emit = defineEmits(['close'])
const { path, push } = useRouter()
const dialog = ref(null)
const content = ref(null)
const search = ref('')
const selected = ref(props.topic)
const terms = computed(() => search.value.trim().toLowerCase().split(/\s+/).filter(Boolean))
const results = computed(() => {
  if (!terms.value.length) return helpTopics
  const matches = text => terms.value.every(word => text.toLowerCase().includes(word))
  const found = helpTopics.filter(t => matches([t.label, t.title, t.keywords, ...t.steps, ...t.questions.flat()].join(' ')))
  // Prefer a matching topic over an incidental mention in another guide.
  const priority = t => matches(t.label) ? 2 : matches(t.title + ' ' + t.keywords) ? 1 : 0
  return found.sort((a, b) => priority(b) - priority(a))
})
const topic = computed(() => results.value.find(t => t.id === selected.value) || results.value[0])
const matchesQuestion = pair => terms.value.some(word => pair.join(' ').toLowerCase().includes(word))
const action = computed(() => {
  const link = topic.value?.link
  if (props.allowLinks && link && link[0].split('?')[0] !== path.value) return link
  return null
})
function follow() {
  const [url] = action.value
  dialog.value.close()
  push(url)
}
function clearSearch() {
  search.value = ''
  selected.value = props.topic
}
watch(search, () => { selected.value = terms.value.length ? results.value[0]?.id : props.topic })
watch([search, selected], async () => {
  await nextTick()
  if (content.value) content.value.scrollTop = 0
})
onMounted(() => dialog.value.showModal())
</script>

<template>
  <dialog ref="dialog" aria-labelledby="help-title" @close="emit('close')">
    <header>
      <h2 id="help-title">使用帮助</h2>
      <button class="close" type="button" autofocus aria-label="关闭帮助" @click="dialog.close()">×</button>
    </header>
    <div class="search-row">
      <svg aria-hidden="true" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2">
        <circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>
      </svg>
      <input v-model="search" type="search" aria-label="搜索帮助" placeholder="搜索帮助，例如连接码、转写、备考" />
      <button v-if="search" type="button" @click="clearSearch">清空</button>
    </div>
    <div v-if="topic" class="body">
      <div class="topics" aria-label="帮助主题" role="group">
        <button v-for="t in results" :key="t.id" type="button" :aria-pressed="topic.id === t.id" @click="selected = t.id">
          {{ t.label }}<span aria-hidden="true">›</span>
        </button>
      </div>
      <select :value="topic.id" aria-label="选择帮助主题" @change="selected = $event.target.value">
        <option v-for="t in results" :key="t.id" :value="t.id">{{ t.label }}</option>
      </select>
      <section ref="content" tabindex="0" aria-labelledby="topic-title">
        <h3 id="topic-title" aria-live="polite">{{ topic.title }}</h3>
        <ol>
          <li v-for="(step, index) in topic.steps" :key="step"><span aria-hidden="true">{{ index + 1 }}</span>{{ step }}</li>
        </ol>
        <button v-if="action" class="primary" type="button" @click="follow">{{ action[1] }} →</button>
        <h4>常见问题</h4>
        <details v-for="pair in topic.questions" :key="pair[0]" :open="matchesQuestion(pair)">
          <summary>{{ pair[0] }}</summary>
          <p>{{ pair[1] }}</p>
        </details>
      </section>
    </div>
    <div v-else class="nothing" role="status">
      <h3>没有找到相关帮助</h3>
      <p>试试更短的关键词，比如「插件」或「字幕」。</p>
      <button type="button" class="ghost" @click="clearSearch">查看全部主题</button>
    </div>
  </dialog>
</template>

<style scoped>
dialog {
  margin:auto; padding:0; width:min(800px, calc(100% - 28px)); height:min(668px, 90dvh);
  max-height:94dvh; border:0; border-radius:18px; color:var(--color-ink); background:white;
  box-shadow:0 18px 75px #10282c30; font-size:14px;
}
dialog[open] { display:flex; flex-direction:column }
dialog::backdrop { background:#10282c77 }
:global(body:has(dialog[aria-labelledby="help-title"][open])) { overflow:hidden }
header,.search-row,.topics button { display:flex; align-items:center; justify-content:space-between }
header { padding:16px 22px 10px }
h2,h3,h4 { margin:0 }
h2 { font-size:21px }
.close { width:36px; height:36px; border-radius:50%; background:var(--color-paper); font-size:24px; line-height:1 }
.search-row { margin:0 22px 16px; padding:0 12px; border:1px solid var(--color-line); background:var(--color-paper); border-radius:10px; gap:8px; color:var(--color-muted) }
.search-row:focus-within { border-color:var(--color-pine) }
.search-row input { min-width:0; flex:1; padding:11px 0; outline:none; color:var(--color-ink) }
.search-row button { color:var(--color-pine) }
.body { display:grid; grid-template-columns:186px minmax(0,1fr); flex:1; min-height:0; border-top:1px solid var(--color-line) }
.topics,section { overflow:auto; overscroll-behavior:contain }
.topics { background:#f6f8f8; padding:14px 10px }
.topics button { width:100%; padding:10px 14px; margin-bottom:3px; border-radius:9px; text-align:left }
.topics button:hover { background:#edf3f1 }
.topics button[aria-pressed=true] { color:#0c5c4a; background:#def0ea; font-weight:600 }
.topics span { visibility:hidden }
.topics button[aria-pressed=true] span { visibility:visible }
select { display:none }
section { padding:22px 28px 28px; line-height:1.75; overflow-wrap:anywhere; outline-offset:-3px }
h3 { font-size:19px; line-height:1.45 }
ol { margin:17px 0 }
li { display:flex; gap:12px; margin:12px 0 }
li span { flex:none; width:24px; height:24px; text-align:center; font-weight:600; color:var(--color-pine); background:#e4f3ec; border-radius:50% }
h4 { margin-top:22px; margin-bottom:6px; font-size:15px }
details { border-top:1px solid var(--color-line) }
summary { padding:10px 0; font-size:14px; cursor:pointer }
p { color:var(--color-muted); margin-bottom:14px }
.nothing { margin:auto; padding:24px; text-align:center; line-height:2 }
@media (max-width:650px) {
  header { padding:12px 16px 8px }
  .search-row { margin:0 16px 10px }
  .body { display:flex; flex-direction:column; border:0 }
  .topics { display:none }
  select { display:block; padding:9px; color:var(--color-pine); background:#e4f3ec; margin:0 16px 8px; border-radius:9px; font-weight:600 }
  section { padding:12px 16px 24px; border-top:1px solid var(--color-line) }
}
</style>
