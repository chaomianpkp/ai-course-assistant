<script setup>
import { computed, inject } from 'vue'
import { useRecordingTask } from '../composables/useRecordingTask'
import { useCourseStore } from '../composables/useCourseStore'
import { usePlatform } from '../composables/usePlatform'
import { useRouter } from '../router'

const props = defineProps({ capabilities:Object, disabled:Boolean })
const emit = defineEmits(['open'])
const { task, busy, cancel, clear, start } = useRecordingTask()
const { data } = useCourseStore()
const { state } = usePlatform()
const { path, push } = useRouter()
const showHelp = inject('showHelp')
const course = computed(() => data.courses.find(c => c.id === task.value?.courseId)?.name)
const replay = computed(() => data.replays.find(r => r.recordingId === task.value?.id))
const item = computed(() => {
  const collection = data.collections.find(c => c.courseId === task.value?.courseId)
  const lesson = collection?.recordings?.find(r => r.id === task.value?.id)
  return lesson && {...lesson, key:collection.courseKey, courseId:collection.courseId}
})

function view() {
  const id = task.value.replayId || replay.value?.id
  state.courseId = task.value.courseId
  if (id && !busy.value) {
    if (path.value === '/replay') emit('open', id)
    else push('/replay?id=' + id)
    clear()
  } else {
    push('/replay')
  }
}
</script>

<template>
  <section v-if="task" class="recording-progress" :class="{failed:task.error}" :id="busy ? 'course-edit-hint' : undefined"
    :role="task.error ? 'alert' : 'status'">
    <div>
      <strong>{{ course }} · {{ task.title }}</strong>
      <p>{{ busy ? task.progress : task.error || (task.submitted ? '字幕已保存，已提交摘要任务。' : '字幕已保存。') }}</p>
    </div>
    <div class="controls">
      <button v-if="path !== '/replay' && busy" class="ghost" @click="view">返回回放</button>
      <button v-if="busy && task.canCancel" class="ghost" @click="cancel">取消</button>
      <template v-if="!busy">
        <button v-if="task.replayId || replay" class="ghost" :disabled="disabled" @click="view">查看处理结果</button>
        <button v-else-if="path !== '/replay'" class="ghost" @click="view">前往回放整理</button>
        <button v-else-if="item && (!task.analyze || capabilities?.aiConfigured)" class="ghost"
          data-keji-recording :disabled="disabled || !capabilities?.audioTranscription" @click="start(item, task.analyze, capabilities)">
          {{ task.analyze ? '重新分析' : '重新转写' }}
        </button>
        <button v-if="task.error" class="cite" aria-haspopup="dialog" @click="showHelp('replay')">查看转写帮助</button>
        <button class="cite" @click="clear">关闭提示</button>
      </template>
    </div>
  </section>
</template>

<style scoped>
.recording-progress,.controls { display:flex; align-items:center; gap:8px 14px; flex-wrap:wrap }
.recording-progress { justify-content:space-between; padding:12px 16px; margin:12px 0; background:#e9f5ef; color:#195d4e; font-size:14px; border-radius:12px; overflow-wrap:anywhere }
.recording-progress.failed { color:#7a3226; background:#f8e6e1 }
.recording-progress p { margin-top:4px }
.controls .ghost { font-size:13px; padding:6px 10px }
</style>
