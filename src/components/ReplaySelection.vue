<script setup>
import { computed, ref, watch } from 'vue'
import { request, useCourseStore } from '../composables/useCourseStore'
import { usePlatform } from '../composables/usePlatform'
import { evidenceTime } from '../utils/replayEvidence'
import { matchesTerms, searchTerms } from '../utils/search'
import MatchedText from './MatchedText.vue'

const props = defineProps({ records: Array, selectedId: String, disabled: Boolean })
const emit = defineEmits(['select'])
const { data, load } = useCourseStore()
const { state } = usePlatform()
const picked = ref([])
const destination = ref('')
const title = ref('')
const saving = ref(false)
const error = ref('')
const courseName = id => data.courses.find(c => c.id === id)?.name || id
const keyword = ref('')
const terms = computed(() => searchTerms(keyword.value))
const results = computed(() => props.records.filter(r =>
  matchesTerms(terms.value, [r.title, courseName(r.courseId)])))
const hiddenPicks = computed(() => props.records.filter(r =>
  picked.value.includes(r.id) && !results.value.includes(r)))
watch(() => state.courseId, () => { keyword.value = '' })
const firstCourse = computed(() => props.records.find(r => r.id === picked.value[0])?.courseId || '')
watch(() => props.records, records => {
  if (records.length < 2) keyword.value = ''
  picked.value = picked.value.filter(id => records.some(r => r.id === id))
})
watch(firstCourse, course => { destination.value = course })
async function openPicked() {
  if (!picked.value.length || saving.value) return
  if (picked.value.length === 1) { emit('select', picked.value[0]); return }
  saving.value = true
  error.value = ''
  try {
    const courseId = destination.value
    const merged = await request('/api/replays/merge', { method: 'POST', body: JSON.stringify({
      replayIds: picked.value, courseId, title: title.value,
    }) })
    if (state.courseId !== 'all') state.courseId = courseId
    await load()
    if (data.error) throw new Error(data.error)
    picked.value = []
    keyword.value = ''
    title.value = ''
    emit('select', merged.id)
  } catch (e) { error.value = e.message }
  finally { saving.value = false }
}
</script>

<template>
  <section class="replay-list" aria-label="回放列表">
    <div class="section-title"><h2>已保存回放</h2><span>{{ results.length }} 条</span></div>
    <input v-if="records.length > 1" v-model="keyword" class="search" type="search" maxlength="120"
      aria-label="搜索已保存回放" placeholder="搜索课名或回放标题" />
    <p v-if="records.length > 1" class="meta">勾选多条可合并整理。</p>
    <div class="saved-list">
      <p v-if="!results.length" class="meta">没有匹配的回放。<button class="cite" @click="keyword = ''">清除搜索</button></p>
      <div v-for="item in results" :key="item.id" class="replay-row">
        <input v-if="records.length > 1" v-model="picked" type="checkbox" :value="item.id" :aria-label="'勾选回放：' + item.title" :disabled="disabled || saving" />
        <button class="lecture" :aria-pressed="selectedId === item.id" :disabled="disabled || saving" @click="emit('select', item.id)">
          <span class="badge pine">{{ courseName(item.courseId) }}</span><h3><MatchedText :text="item.title" :terms="terms" /></h3>
          <p class="meta">{{ item.sourceRecords ? item.sourceRecords.length + ' 条原始回放' : evidenceTime(item.duration) }} · {{ item.latestVersion ? '已保存 ' + item.latestVersion + ' 个摘要版本' : '等待首次整理' }}</p>
        </button>
      </div>
    </div>
    <form v-if="picked.length && records.length > 1" class="merge-form" @submit.prevent="openPicked">
      <div v-if="hiddenPicks.length" class="meta">
        搜索范围外还选了
        <button v-for="item in hiddenPicks" :key="item.id" class="cite" type="button" :disabled="saving || disabled"
          :aria-label="'取消勾选：' + item.title" @click="picked = picked.filter(id => id !== item.id)">{{ item.title }} ×</button>
      </div>
      <template v-if="picked.length > 1">
        <label>合并标题（可选）<input v-model="title" maxlength="200" /></label>
        <label>合并结果所属课程<select v-model="destination" required><option v-for="c in data.courses" :key="c.id" :value="c.id">{{ c.name }}</option></select></label>
      </template>
      <button class="primary" :disabled="disabled || saving">{{ picked.length === 1 ? '打开所选回放' : '合并所选回放（' + picked.length + '）' }}</button>
    </form>
    <p v-if="error" class="note block" role="alert">{{ error }}</p>
    <p v-if="!records.length" class="empty">还没有已保存的回放。可从课堂实录选讲，或导入本地视频。</p>
  </section>
</template>

<style scoped>
.search { width:100%; margin-bottom:10px; font-size:14px }
.merge-form .cite { overflow-wrap:anywhere; text-align:left }
.saved-list { max-height: 65vh; overflow-y: auto; padding: 4px; }
.replay-row { display: flex; align-items: start; gap: 9px; }
.replay-row .lecture { flex:1; min-width:0; }
@media (max-width:1150px) { .saved-list { max-height: 30vh; } }
.replay-row > input { margin-top: 18px; accent-color: var(--color-pine); }
.merge-form, .merge-form label { display: grid; gap: 7px; }
.merge-form { margin-top: 12px; }
.merge-form input, .merge-form select { width: 100%; min-width: 0; border: 1px solid #c8cfc7; border-radius: 6px; padding: 6px; }
</style>
