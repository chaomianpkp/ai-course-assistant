// Isolated world on loopback. Only a real click in the signed-in materials
// view can authorize one handoff. Never put credentials in page messages.
(() => {
  if (window !== top || location.hostname !== '127.0.0.1') return
  let pending
  const student = () => document.querySelector('[data-keji-import]')?.dataset.kejiImport
  const available = () => document.documentElement.setAttribute('data-keji-login', '1')
  available()
  document.addEventListener('keji-login-check', available)
  document.addEventListener('click', event => {
    const button = event.target.closest?.('[data-keji-campus]')
    if (!event.isTrusted || !button || location.pathname !== '/materials' || !student()) return
    event.preventDefault()
    if (!chrome.runtime?.id) {
      document.documentElement.removeAttribute('data-keji-login')
      return
    }
    const nonce = crypto.randomUUID()
    pending = {nonce, userId:student(), revision:button.dataset.kejiCampus, until:Date.now()+90000}
    chrome.runtime.sendMessage({type:'campus-login', nonce}).catch(() => {
      document.documentElement.removeAttribute('data-keji-login')
    })
  }, true)

  async function unlock({userId, revision}) {
    const key = await KejiVault.get(revision)
    if (!key || student() !== userId || location.pathname !== '/materials') return null
    const response = await fetch('/api/settings/teaching', {
      method:'POST', headers:{'Content-Type':'application/json'}, redirect:'error', cache:'no-store',
      body:JSON.stringify({action:'open', userId, revision}), signal:AbortSignal.timeout(5000),
    })
    if (!response.ok) return null
    const bytes = Uint8Array.from(atob((await response.json()).sealed), char => char.charCodeAt(0))
    const params = KejiVault.parameters(userId, revision, bytes.slice(0,12))
    const clear = await crypto.subtle.decrypt(params, key, bytes.slice(12))
    if (student() !== userId) return null
    return JSON.parse(new TextDecoder().decode(clear))
  }

  chrome.runtime.onMessage.addListener((message, sender, reply) => {
    if (sender.id !== chrome.runtime.id || !pending || Date.now() > pending.until ||
        sender.url !== chrome.runtime.getURL('campus.html#' + pending.nonce) ||
        message?.type !== 'unlock' || message.nonce !== pending.nonce) return
    const once = pending
    pending = null
    unlock(once).then(reply, () => reply(null))
    return true
  })
})()
