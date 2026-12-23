<script setup>
import { inject, computed, onMounted, reactive, ref } from 'vue'
import { request, useCourseStore } from '../composables/useCourseStore'
import { usePlatform } from '../composables/usePlatform'
import { beijingMinute, dueInstant, parseNotice } from '../utils/homework'

const showHelp = inject('showHelp')
const props = defineProps({ item: Object })
const emit = defineEmits(['close', 'saved'])
const { data, load } = useCourseStore()
const { state } = usePlatform()
const dialog = ref(null)
const reviewing = ref(false)
const busy = ref(false)
const error = ref('')
const hint = ref('')
const original = ref(props.item)
const existing = props.item
const draft = reactive({
  courseId: existing?.courseId || (state.courseId === 'all' ? data.courses[0]?.id || '' : state.courseId),
  title: existing?.title || '', due: beijingMinute(existing?.due),
  submission: existing?.submission || '', requirements: existing?.requirements || '',
  sourceText: existing?.sourceText || '',
})
const newCourse = reactive({ id: '', name: '' })
const courseName = computed(() => data.courses.find(c => c.id === draft.courseId)?.name || newCourse.name)
const fields = { title: '作业名称', due: '截止时间（北京）', submission: '提交方式', requirements: '具体要求', sourceText: '通知原文' }
const previous = computed(() => original.value && { ...original.value, due: beijingMinute(original.value.due) })
const display = (key, value) => (key === 'due' ? value.replace('T', ' ') : value) || '无'
onMounted(() => dialog.value.showModal())

function extract() {
  const result = parseNotice(draft.sourceText, existing ? draft : {})
  Object.assign(draft, result)
  const missing = Object.keys(result).filter(key => !result[key]).map(key => fields[key])
  hint.value = missing.length ? '请补全或核对：' + missing.join('、') : '请对照原文核对下方四项。'
}

function review() {
  error.value = ''
  if (!draft.courseId && (!newCourse.name.trim() || !newCourse.id.trim())) {
    error.value = '请填写新课程的名称与编号。'
  } else if (!draft.courseId && ['all', '__new__'].includes(newCourse.id)) {
    error.value = '该编号用于课程选择，请换一个编号。'
  } else if (!dueInstant(draft.due)) {
    error.value = '请填写完整有效的北京时间，精确到分钟。'
  } else if (!draft.title.trim() || !draft.submission.trim() || !draft.requirements.trim()) {
    error.value = '请填写作业名称、提交方式和具体要求。'
  } else if (draft.title.length > 200 || draft.submission.length > 500 || draft.requirements.length > 5000) {
    error.value = '名称、提交方式和具体要求分别限 200、500、5000 字，请精简后重试。'
  } else {
    for (const key of Object.keys(fields)) draft[key] = draft[key].trim()
    reviewing.value = true
    dialog.value.scrollTop = 0
  }
}

async function save() {
  if (busy.value || !reviewing.value) return
  busy.value = true
  error.value = ''
  const id = original.value?.id
  let createdCourse = false
  try {
    if (!draft.courseId) {
      await request('/api/courses', { method: 'POST', body: JSON.stringify(newCourse) })
      draft.courseId = newCourse.id
      createdCourse = true
      if (!data.courses.some(c => c.id === draft.courseId)) data.courses.push({ ...newCourse })
    }
    const body = { ...draft, due: dueInstant(draft.due), confirmed: true, baseVersion: original.value?.version }
    const result = await request(id ? '/api/homework/' + id : '/api/homework', {
      method: id ? 'PATCH' : 'POST', body: JSON.stringify(body),
    })
    await load()
    if (state.courseId !== 'all') state.courseId = draft.courseId
    emit('saved', result)
  } catch (e) {
    error.value = (createdCourse ? '课程已保存。' : '') + e.message
    if (id && e.status === 409) {
      await load()
      const latest = data.deadlines.find(item => item.id === id)
      if (latest && latest.version !== original.value.version) {
        original.value = latest
        error.value = '其他窗口已更新这项作业。已展示最新版本，你的草稿仍在，请重新核对后再确认。'
      }
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <dialog ref="dialog" aria-labelledby="homework-heading" @cancel.prevent="!busy && emit('close')">
    <header class="page-heading">
      <h2 id="homework-heading">{{ reviewing ? '核对作业信息' : existing ? '更新作业' : '添加作业' }}</h2>
      <span class="meta">{{ reviewing ? '2 / 2　确认' : '1 / 2　填写' }}</span>
    </header>
    <form v-if="!reviewing" @submit.prevent="review">
      <button type="button" class="cite" aria-haspopup="dialog" @click="showHelp('work')">填写帮助</button>
      <label class="notice">通知原文（选填）
        <textarea v-model="draft.sourceText" rows="4" maxlength="10000"
          placeholder="作业名称：迭代报告&#10;截止时间：年-月-日 时:分&#10;提交方式：教学网&#10;具体要求：附上测试记录"></textarea>
      </label>
      <div class="page-heading">
        <button type="button" class="ghost" :disabled="!draft.sourceText.trim()" @click="extract">按通知重新填写</button>
        <span class="meta">{{ existing ? '按标签更新，请核对未提及的原值。' : '逐行识别标签，会替换下方四项。可直接手填。' }}</span>
      </div>
      <p v-if="hint" role="status" class="note">{{ hint }}</p>
      <div class="import-form">
        <label>所属课程<select v-model="draft.courseId" :disabled="!!existing">
          <option v-for="course in data.courses" :key="course.id" :value="course.id">{{ course.name }} · {{ course.id }}</option>
          <option value="">新建课程</option>
        </select></label>
        <label>作业名称<input v-model="draft.title" maxlength="200" required></label>
        <template v-if="!draft.courseId">
          <label>新课程名称<input v-model.trim="newCourse.name" required maxlength="200"></label>
          <label>新课程编号<input v-model.trim="newCourse.id" required pattern="[A-Za-z0-9_\-]+" maxlength="80" placeholder="字母、数字、下划线或短横线"></label>
        </template>
        <label>截止时间（北京时间）<input v-model="draft.due" type="datetime-local" required></label>
        <label>提交方式<input v-model="draft.submission" required maxlength="500"></label>
        <label class="span-all">具体要求<textarea v-model="draft.requirements" rows="3" required maxlength="5000"></textarea></label>
      </div>
      <p v-if="error" role="alert" class="note block">{{ error }}</p>
      <footer class="actions">
        <button type="button" class="ghost" @click="emit('close')">取消</button>
        <button type="submit" class="primary">预览并核对</button>
      </footer>
    </form>
    <template v-else>
      <p class="lead">{{ courseName }} · {{ draft.courseId || newCourse.id }}{{ draft.courseId ? '' : '（确认时先新建课程）' }}</p>
      <p v-if="existing" class="meta">当前版本 v{{ original.version }}。更新会保留历史和完成状态。</p>
      <dl>
        <div v-for="(label, key) in fields" :key="key">
          <dt>{{ label }}</dt>
          <dd>
            <del v-if="previous && previous[key] !== draft[key]">{{ display(key, previous[key]) }}</del>
            {{ display(key, draft[key]) }}
          </dd>
        </div>
      </dl>
      <p v-if="error" role="alert" class="note block">{{ error }}</p>
      <footer class="actions">
        <button class="ghost" :disabled="busy" @click="emit('close')">取消</button>
        <button class="ghost" :disabled="busy" @click="reviewing = false">返回修改</button>
        <button class="primary" :disabled="busy" @click="save">{{ busy ? '正在保存…' : existing ? '确认更新' : '确认保存' }}</button>
      </footer>
    </template>
  </dialog>
</template>

<style scoped>
dialog {
  margin: auto;
  width: min(660px, 94vw);
  max-height: 92dvh;
  padding: clamp(16px, 4vw, 28px);
  border-radius: 18px;
  background: white;
  color: var(--color-ink);
  box-shadow: 0 12px 60px #162a3038;
}
dialog::backdrop { background: #10282c66; }
h2 { font-size: 21px; }
.notice { display: block; margin-top: 16px; font-size: 14px; }
textarea { margin: 0; }
.notice textarea { margin: 6px 0 10px; }
.actions { justify-content: flex-end; }
@media (max-width: 600px), (max-height: 740px) {
  dialog { padding: 16px; }
  .notice textarea { min-height: 4.5em; height: 5em; }
  .actions { position: sticky; bottom: -16px; background: #fff; padding: 10px 0; border-top: 1px solid var(--color-line); }
}
dl { margin-top: 14px; }
dl > div { display: grid; grid-template-columns: 30% 1fr; gap: 12px; border-top: 1px solid var(--color-line); padding: 12px 0; font-size: 14px; }
dt { color: var(--color-muted); }
dd { white-space: pre-wrap; }
del { display: block; color: var(--color-cinnabar); }
</style>
