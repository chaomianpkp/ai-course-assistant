// Keep the worker connection on the initiating document across Vue route changes.
(() => {
  if (window !== top || location.hostname !== '127.0.0.1') return
  let click, active
  document.addEventListener('click', event => {
    if (!event.isTrusted || !event.target.closest?.('button[data-keji-recording]')) return
    click = event
    setTimeout(() => { if (click === event) click = null }, 0)
  }, true)

  document.addEventListener('keji-recording-start', event => {
    const user = document.querySelector('[data-keji-import]')?.dataset.kejiImport
    if (!click || active || !user || location.pathname !== '/replay' || !chrome.runtime?.id) return
    click = null
    const { id, key, title, time } = JSON.parse(event.detail)
    const port = chrome.runtime.connect({name:'recording'})
    active = id
    event.preventDefault()
    const parts = []
    let size = 0
    function stop() {
      if (active !== id) return
      active = null
      document.removeEventListener('keji-recording-stop', cancel)
      window.removeEventListener('pagehide', stop)
      port.disconnect()
    }
    function cancel(e) { if (e.detail === id) stop() }
    function send(message) {
      window.postMessage({...message, type:'keji-recording', id}, location.origin)
      if (['media','error'].includes(message.step)) stop()
    }
    document.addEventListener('keji-recording-stop', cancel)
    window.addEventListener('pagehide', stop)
    port.onDisconnect.addListener(() => {
      if (active === id) send({step:'error', message:'后台回放连接中断，请刷新课迹后重试。'})
    })
    port.onMessage.addListener(message => {
      if (active !== id) return
      if (document.querySelector('[data-keji-import]')?.dataset.kejiImport !== user) return stop()
      // Older Chromium releases use JSON extension messages. Acknowledge each
      // bounded chunk only after retaining its bytes in a Blob.
      if (message.step === 'chunk') {
        const bytes = atob(message.data)
        size += bytes.length
        if (size > 2 * 1024 ** 3) return send({step:'error', message:'本讲超过 2 GiB。'})
        const buffer = new Uint8Array(bytes.length)
        for (let i = 0; i < bytes.length; i++) buffer[i] = bytes.charCodeAt(i)
        parts.push(new Blob([buffer]))
        port.postMessage({type:'ack'})
      } else if (message.step === 'media' && parts.length) {
        if (message.size !== size) return send({step:'error', message:'回放传输不完整，请重试。'})
        send({step:'media', file:new Blob(parts, {type:message.mime})})
      } else send(message)
    })
    port.postMessage({type:'start', item:{key, title, time}, probe:new Blob()})
  })
})()
