import { computed, onMounted, onUnmounted, ref } from 'vue'
import { request } from './useCourseStore'

const providers = { api:'自定义 API', codex:'Codex', claude:'Claude Code', 'claude-cogai':'Claude Code · cogai' }
const steps = { list_courses:'核对课程', get_schedule:'查看课表', get_deadlines:'核对截止',
  list_assignments:'读取作业要求', get_announcements:'查阅通知', search_materials:'检索资料',
  read_material:'阅读原文', search_transcripts:'检索回放字幕' }
const products = { draft:'作业草稿', outline:'复习大纲', quiz:'模拟卷' }

export function useStudyTask(onSaved) {
  const service = ref(null)
  const task = ref(null)
  const pending = ref('')
  const problem = ref('')
  const starting = ref('')
  const running = computed(() => ['queued','working'].includes(task.value?.state))
  const busy = computed(() => !!pending.value || running.value)
  const provider = computed(() => providers[service.value?.selected])
  const title = computed(() => products[starting.value || task.value?.product])
  const progress = computed(() => {
    if (pending.value === 'study-cancel') return '正在取消…'
    if (starting.value) return '正在连接 ' + provider.value + '…'
    const t = task.value
    if (!t) return ''
    if (t.state === 'queued') return '等待 ' + providers[t.provider] + ' 开始处理…'
    const last = t.log.at(-1)
    return steps[last] || last || '正在分析课程内容…'
  })
  let timer, sequence = 0
  let stopped = false

  async function run(action = 'study-status', extra = {}) {
    if (stopped || pending.value) return
    clearTimeout(timer)
    const seq = ++sequence
    const previous = task.value
    if (action !== 'study-status') pending.value = action
    starting.value = extra.product || ''
    if (action !== 'study-status') problem.value = ''
    try {
      const result = await request('/api/agent', {method:'POST', body:JSON.stringify({action, ...extra})})
      if (stopped || sequence !== seq) return
      problem.value = ''
      service.value = { selected:result.selected, ready:result.ready }
      task.value = result.task || null
      if (previous && ['queued','working'].includes(previous.state)) {
        if (!task.value) problem.value = '任务已中断或过期，请先检查历史记录。'
        else if (task.value.studyId && previous.id === task.value.id) onSaved(task.value)
      }
    } catch (e) {
      if (stopped || sequence !== seq) return
      problem.value = e.message
      // A lost response may hide an accepted job. Only retry reads, never generation.
      if (action === 'generate' && (!e.status || e.status === 409)) service.value = null
    } finally {
      if (!stopped && sequence === seq) {
        pending.value = starting.value = ''
        if (running.value || (action === 'generate' && !service.value)) {
          timer = setTimeout(() => run(), problem.value ? 2500 : 1100)
        }
      }
    }
  }
  function start(payload) {
    if (busy.value || !service.value?.ready) return
    return run('generate', { ...payload, provider:service.value.selected })
  }
  function cancel() {
    if (running.value) return run('study-cancel', {turn:task.value.id})
  }
  onMounted(() => run())
  onUnmounted(() => { stopped = true; clearTimeout(timer) })
  return { service, provider, task, busy, running, problem, title, progress, start, cancel, refresh:() => run() }
}
