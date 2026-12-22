// Isolated world, on the recording list and the player only. Stay idle unless the local
// 课迹 page that opened this very tab asks to start. Ordinary visits are never touched.
(root => {
  if (!window.opener) return
  let started = false
  window.addEventListener('message', async event => {
    if (started || event.source !== window.opener || event.data?.type !== 'keji-start' ||
        !/^http:\/\/127\.0\.0\.1:\d+$/.test(event.origin)) return
    started = true
    if (location.pathname === '/player') {
      // The player loads its lesson after the page itself.
      for (let i = 0; i < 60; i++) {
        const state = root.KejiPlayerCheck()
        if (state.busy) return
        if (state.hls || state.direct) break
        await new Promise(resolve => setTimeout(resolve, 500))
      }
    }
    root.KejiTransfer(event.origin)
  })
})(globalThis)
