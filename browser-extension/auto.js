// Ordinary school tabs do nothing. Only a task owned by the extension worker
// or an explicit request from an older local opener can start a transfer.
(root => {
  async function run(origin, channel) {
    if (location.pathname === '/player') {
      for (let i = 0; i < 60; i++) {
        const state = root.KejiPlayerCheck()
        if (state.busy) return
        if (state.hls || state.direct) break
        await new Promise(resolve => setTimeout(resolve, 500))
      }
    }
    await root.KejiTransfer(origin, channel)
  }

  const post = (step, extra) => chrome.runtime.sendMessage({type:'recording', step, ...extra})
  async function background() {
    const session = await post('ready')
    if (!session) return
    async function send(step, extra) {
      if (step === 'media' && !session.binary) {
        const {file} = extra
        const chunk = 1024 * 1024
        for (let offset = 0; offset < file.size; offset += chunk) {
          const data = await new Promise((resolve, reject) => {
            const reader = new FileReader()
            reader.onload = () => resolve(reader.result.split(',')[1])
            reader.onerror = reject
            reader.readAsDataURL(file.slice(offset, offset + chunk))
          })
          if (!await post('chunk', {data})) throw new Error('后台传输已中断，请重新选讲。')
        }
        return post('media', {mime:file.type, size:file.size})
      }
      return post(step, extra)
    }
    await run(null, {item:session.item, send})
  }
  if (!window.opener) {
    if (root.chrome?.runtime?.id) background().catch(() => post('error', {message:'后台获取回放失败，请重新选讲。'}).catch(() => {}))
    return
  }
  let started = false
  window.addEventListener('message', async event => {
    if (started || event.source !== window.opener || event.data?.type !== 'keji-start' ||
        !/^http:\/\/127\.0\.0\.1:\d+$/.test(event.origin)) return
    started = true
    await run(event.origin)
  })
})(globalThis)
