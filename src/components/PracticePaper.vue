<script setup>
import { computed, ref } from 'vue'
const props = defineProps({ item:Object, saving:Boolean })
const emit = defineEmits(['update'])
const letters = ['A','B','C','D']
const answers = ref([])
const attemptId = ref(crypto.randomUUID())
const viewing = ref(props.item.attempts[0]?.id || '')
const result = computed(() => props.item.attempts.find(a => a.id === viewing.value))
const answered = computed(() => answers.value.filter(Boolean).length)
defineExpose({ dirty: computed(() => !result.value && answered.value > 0) })
function restart() {
  viewing.value = ''
  answers.value = []
  attemptId.value = crypto.randomUUID()
}
</script>

<template>
  <p class="kicker">AI 模拟题 · 单选 · 共 {{ item.questions.length }} 题</p>
  <h2>{{ item.title }}</h2>
  <header v-if="result">
    <div class="score">
      <strong>{{ Math.round(100 * result.correct / item.questions.length) }} 分</strong>
      <span>答对 {{ result.correct }} / {{ item.questions.length }} 题</span>
    </div>
    <div class="actions">
      <select v-model="viewing" aria-label="历史答卷">
        <option v-for="(a,i) in item.attempts" :key="a.id" :value="a.id">第 {{ item.attempts.length-i }} 次 · {{ new Date(a.submittedAt).toLocaleString('zh-CN') }}</option>
      </select>
      <button class="ghost" @click="restart">重新练习</button>
    </div>
    <p class="meta">成绩按生成时的参考答案计算。请结合课程原文核对解析。</p>
  </header>
  <div v-else class="meter">
    <progress :value="answered" :max="item.questions.length" aria-label="作答进度"></progress>
    <span>已答 {{ answered }} / {{ item.questions.length }}</span>
  </div>
  <form @submit.prevent="emit('update',{action:'submit',attemptId,answers})">
    <fieldset v-for="(q,index) in item.questions" :key="index" :disabled="saving">
      <legend>{{ index + 1 }}. {{ q.prompt }}</legend>
      <label v-for="(option,n) in q.options" :key="n"
        :class="{chosen:!result && answers[index] === letters[n], right:result && q.answer === letters[n],
          wrong:result && result.answers[index] === letters[n] && letters[n] !== q.answer}">
        <input v-if="!result" type="radio" :name="'q'+index" v-model="answers[index]" :value="letters[n]">
        <span>{{ letters[n] }}. {{ option }}</span>
      </label>
      <div v-if="result" class="explanation">
        <b>{{ result.answers[index] === q.answer ? '答对了' : '答错了' }} · 你的答案 {{ result.answers[index] }} · 参考答案 {{ q.answer }}</b>
        <p>{{ q.explanation }}</p>
      </div>
    </fieldset>
    <div v-if="!result" class="actions">
      <button type="submit" class="primary" :disabled="saving || answered !== item.questions.length">{{ saving ? '评分中…' : '交卷并查看解析' }}</button>
      <button v-if="item.attempts.length" type="button" class="cite" @click="viewing=item.attempts[0].id">返回上次答卷</button>
      <button v-else-if="answered" type="button" :disabled="saving" class="cite" @click="restart">清空选择</button>
    </div>
  </form>
</template>
<style scoped>
header { margin:18px 0 }
.score,.meter { display:flex; align-items:center; gap:12px; color:var(--color-pine); margin:14px 0; font-size:14px }
.score { background:#e9f6f1; padding:14px; border-radius:12px }
.score strong { font-size:24px }
progress { flex:1; min-width:0; accent-color:var(--color-pine); height:7px; border:0; border-radius:8px; overflow:hidden }
progress::-webkit-progress-bar { background:#e4edeb }
progress::-webkit-progress-value { background:var(--color-pine) }
select { max-width:100%; padding:8px; border:1px solid var(--color-line); border-radius:8px; font-size:14px }
fieldset { margin:24px 0; min-width:0; border:0 }
legend { font-weight:600; line-height:1.7; margin-bottom:4px }
label { display:flex; align-items:baseline; gap:10px; padding:10px 14px; margin-top:8px; border-radius:10px; border:1px solid var(--color-line); line-height:1.6; font-size:15px }
label:has(input) { cursor:pointer }
input { accent-color:var(--color-pine) }
.chosen,.right { border-color:#5ba893; background:#edf9f4; color:var(--color-pine) }
.wrong { border-color:#df9c8d; background:#fff4f1; color:#963d27 }
.explanation { font-size:14px; line-height:1.75; margin-top:14px }
</style>
