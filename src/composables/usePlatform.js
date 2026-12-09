import { reactive, watch } from 'vue'

const STORAGE_KEY = 'keji-course-filter'

function loadState() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY)) || JSON.parse(localStorage.getItem('keji-demo-v1')) || {}
  } catch {
    return {}
  }
}

const saved = loadState()

export const state = reactive({
  courseId: saved.courseId || 'all',
})

watch(
  state,
  () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ courseId: state.courseId }))
  },
  { deep: true },
)

export function usePlatform() {
  return { state }
}
