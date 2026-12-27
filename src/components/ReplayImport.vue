<script setup>
import { computed, reactive, ref, shallowRef, watch } from 'vue'
import { request, useCourseStore } from '../composables/useCourseStore'
import { usePlatform } from '../composables/usePlatform'
import SpeechInput from './SpeechInput.vue'

const emit = defineEmits(['imported'])
const props = defineProps({ editing: Boolean })
const { data, load } = useCourseStore()
const { state } = usePlatform()
const form = reactive({ courseId: '', newId: '', newName: '', title: '', sourceUrl: '' })
const videoFile = shallowRef(null)
const spoken = reactive({ filename: '', content: '' })
const transcribing = ref(false)
const busy = ref(false)
const error = ref('')
const note = ref('')
const preview = ref(null)
const expanded = ref(false)
watch([() => data.loaded, () => state.courseId, () => data.replays.length], () => {
  if (!data.loaded || transcribing.value || videoFile.value) return
  const matches = item => state.courseId === 'all' || state.courseId === item.courseId
  expanded.value = !data.replays.some(matches) && !data.collections.some(c => matches(c) && c.recordings?.length)
}, { immediate:true })
function toggleImport(event) {
  event.preventDefault()
  expanded.value = !expanded.value
}
const isNew = computed(() => form.courseId === '__new__' || !data.courses.length)
const canPreview = computed(() => !transcribing.value && Boolean(videoFile.value) && Boolean(spoken.content.trim()))
const payload = computed(() => ({
  courseId: isNew.value ? form.newId : form.courseId, title: form.title, sourceUrl: form.sourceUrl,
  filename: spoken.filename || '视频字幕.srt', content: spoken.content,
}))
watch([payload, () => form.newName], () => { preview.value = null }, { flush: 'sync' })
watch(videoFile, () => { spoken.filename = ''; spoken.content = ''; note.value = ''; error.value = '' }, { flush: 'sync' })
watch(() => [state.courseId, data.courses.length, data.loaded], () => {
  if (state.courseId !== 'all') form.courseId = state.courseId
  else if (!form.courseId && data.loaded) form.courseId = data.courses[0]?.id || '__new__'
}, { immediate: true })
function chooseVideo(event) {
  const file = event.target.files?.[0]
  if (!file) return
  if (!form.title || form.title === videoFile.value?.name.replace(/\.[^.]+$/, '')) form.title = file.name.replace(/\.[^.]+$/, '')
  videoFile.value = file
}
function useTranscription(value) {
  Object.assign(spoken, { filename: value.filename, content: value.content })
  if (!form.title) form.title = value.filename.replace(/\.srt$/, '')
  note.value = '字幕已从这段视频生成，请预览后保存。'
}
async function check() {
  if (!canPreview.value || busy.value) return
  busy.value = true
  error.value = note.value = ''
  try {
    if (isNew.value && !form.newName.trim()) throw new Error('请填写课程名称。')
    preview.value = await request('/api/replays/preview', { method: 'POST', body: JSON.stringify(payload.value) })
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
async function save() {
  if (!preview.value || busy.value || props.editing) return
  busy.value = true
  error.value = ''
  const body = payload.value
  try {
    if (isNew.value) await request('/api/courses', { method: 'POST', body: JSON.stringify({ id: form.newId, name: form.newName }) })
    const result = await request('/api/replays', { method: 'POST', body: JSON.stringify(body) })
    state.courseId = body.courseId
    await load()
    if (data.error) throw new Error(`来源已保存，但刷新失败：${data.error}`)
    note.value = result.duplicate ? '相同来源已经保存，已打开原记录。' : '字幕已保存，可以生成摘要。'
    preview.value = null
    expanded.value = false
    emit('imported', result.id)
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
</script>

<template>
  <details class="detail replay-import" :open="expanded">
    <summary @click="toggleImport">导入一讲视频</summary>
    <p class="import-hint">选择有声视频，在本机生成字幕，预览后确认保存。</p>
    <form @submit.prevent="check">
      <fieldset :disabled="busy">
        <div class="form-grid">
          <label>选择视频文件<input type="file" accept="video/*,audio/*,.mp4,.webm,.wav" @change="chooseVideo" /></label>
          <label>所属课程<select v-model="form.courseId" required><option v-for="course in data.courses" :key="course.id" :value="course.id">{{ course.name }}</option><option value="__new__">新建课程</option></select></label>
          <label>回放标题<input v-model="form.title" required maxlength="200" /></label>
          <label v-if="isNew">课程编号<input v-model="form.newId" required maxlength="80" pattern="[A-Za-z0-9_\-]+" placeholder="例如 software-engineering" /></label>
          <label v-if="isNew">课程名称<input v-model="form.newName" required maxlength="200" /></label>
          <label>原始回放链接（可选）<input v-model="form.sourceUrl" type="url" maxlength="2000" placeholder="https://…" /></label>
        </div>
        <SpeechInput v-if="videoFile" :media="videoFile" @ready="useTranscription" @reset="spoken.content = ''" @busy="transcribing = $event" />
        <pre v-if="spoken.content" class="caption-preview">{{ spoken.content }}</pre>
        <div class="actions">
          <button type="submit" class="primary" :disabled="!canPreview">校验并预览字幕</button>
        </div>
      </fieldset>
    </form>
    <div v-if="preview" class="preview-box">
      <h3>已识别 {{ preview.cueCount }} 段字幕 · {{ preview.duration }} 秒</h3>
      <p v-for="cue in preview.sample" :key="cue.id" class="meta">{{ cue.start }}–{{ cue.end }} 秒 · {{ cue.text }}</p>
      <button class="primary" :disabled="busy || transcribing || editing" @click="save">确认导入字幕</button>
    </div>
    <p v-if="error" class="note block" role="alert">{{ error }}</p>
    <p v-if="note" class="note ok" role="status">{{ note }}</p>
  </details>
</template>

<style scoped>
.import-hint { margin: 12px 0 0; color: var(--color-muted); font-size: 14px; line-height: 1.7; }
.caption-preview { white-space: pre-wrap; max-height: 180px; overflow: auto; margin: 8px 0; }
</style>
