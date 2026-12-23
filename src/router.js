import { computed, nextTick, onMounted, ref, watch } from 'vue'

// Only an opaque key goes into browser history. Searches belong to this signed-in tab.
const lists = new Map()
let sequence = 0
const session = Date.now()
export function clearListHistory() {
  lists.clear()
}

export function useListState(defaults, platform) {
  const key = window.history.state?.listKey
  let entry = lists.get(key)
  if (!entry) {
    const listKey = session + '-' + sequence++
    window.history.replaceState({ ...window.history.state, listKey }, '')
    const fields = Object.fromEntries(Object.entries(defaults).map(([name, value]) => [name, ref(value)]))
    entry = { fields, courseId: platform.courseId, top: 0 }
    lists.set(listKey, entry)
    if (lists.size > 24) lists.delete(lists.keys().next().value)
  } else {
    platform.courseId = entry.courseId
    onMounted(() => nextTick(() => window.scrollTo(0, entry.top)))
  }
  const path = current.value.path
  watch(() => current.value.path, () => { entry.top = window.scrollY }, { flush: 'sync' })
  watch(() => platform.courseId, id => {
    if (current.value.path === path) entry.courseId = id
  })
  return entry.fields
}

function readLocation() {
  const url = new URL(window.location.href)
  let path = url.pathname
  if (path.length > 1 && path.endsWith('/')) path = path.slice(0, -1)
  return {
    path,
    query: Object.fromEntries(url.searchParams.entries()),
  }
}

const current = ref(readLocation())

window.addEventListener('popstate', () => {
  current.value = readLocation()
})

export function useRouter() {
  function push(to, { replace = false } = {}) {
    const url = new URL(to, window.location.origin)
    const next = url.pathname + url.search
    if (next !== window.location.pathname + window.location.search) {
      if (replace) window.history.replaceState(window.history.state, '', next)
      else window.history.pushState({}, '', next)
    }
    current.value = readLocation()
  }

  return {
    path: computed(() => current.value.path),
    query: computed(() => current.value.query),
    push,
  }
}
