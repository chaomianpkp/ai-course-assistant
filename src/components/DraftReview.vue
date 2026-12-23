<script setup>
import { ref } from 'vue'
const props = defineProps({ item:Object, latest:Boolean, current:Boolean, saving:Boolean })
const emit = defineEmits(['update'])
const editing = ref(false)
const text = ref(props.item.content)
defineExpose({ dirty: editing })
function download() {
  const appendix = Object.entries(props.item.sources).map(([ref,s]) =>
    ['[' + ref + ']', s.title, s.page && '第 ' + s.page + ' 页', s.start != null && s.start + '–' + s.end + ' 秒', s.excerpt].filter(Boolean).join(' '))
  const blob = new Blob([[props.item.content, '## 参考资料', ...appendix].join('\n\n')], {type:'text/markdown;charset=utf-8'})
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = props.item.title.replace(/[^\p{L}\p{N}-]/gu,'_').slice(0,80) + '-v' + props.item.version + '.md'
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
</script>
<template>
  <p class="kicker">草稿 v{{ item.version }} · {{ item.author === 'ai' ? 'AI 生成' : '本人修订' }} · {{ item.confirmedAt ? '已确认' : '待核对' }}</p>
  <h2>{{ item.title }}</h2>
  <p v-if="!current" class="note">作业要求已更新，请根据最新要求重新生成。</p>
  <p v-else-if="!latest" class="note">正在查看历史版本。请切换到最新版本修改或确认。</p>
  <template v-if="editing">
    <textarea v-model="text" aria-label="编辑作业草稿" maxlength="16000" rows="12" :disabled="saving"></textarea>
    <p class="meta">每段保留来源编号，例如 [S1]。保存后会新增版本，保留旧稿及其确认记录。</p>
    <div class="actions">
      <button class="primary" :disabled="saving || !text.trim() || !latest || !current" @click="emit('update',{action:'edit',content:text})">保存新版本</button>
      <button class="ghost" :disabled="saving" @click="text=item.content;editing=false">取消编辑</button>
    </div>
  </template>
  <template v-else>
    <p class="draft-text">{{ item.content }}</p>
    <div class="actions">
      <button v-if="latest && current && !item.confirmedAt" class="primary" :disabled="saving" @click="emit('update',{action:'confirm'})">确认本版草稿</button>
      <button v-if="latest && current" class="ghost" :disabled="saving" @click="editing=true">编辑草稿</button>
      <button class="cite" @click="download">导出 Markdown ↓</button>
    </div>
  </template>
</template>
<style scoped>
.draft-text { white-space:pre-wrap; line-height:1.9; margin:18px 0 }
textarea { width:100%; font:inherit; line-height:1.8; margin:14px 0 6px; border:1px solid var(--color-line); padding:12px; border-radius:10px }
.actions { margin-top:16px }
</style>
