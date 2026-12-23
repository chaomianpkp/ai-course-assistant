// Open only the bundled authorization page, linked to the exact initiating tab.
chrome.runtime.onMessage.addListener((request, sender, reply) => {
  if (request?.type !== 'campus-login' || !/^[a-f0-9-]{36}$/.test(request.nonce) ||
      sender.frameId !== 0 || !sender.tab || !/^http:\/\/127\.0\.0\.1:\d+\/materials(?:[?#]|$)/.test(sender.url)) return
  chrome.tabs.create({
    windowId:sender.tab.windowId, openerTabId:sender.tab.id,
    url:chrome.runtime.getURL('campus.html#' + request.nonce),
  }).then(() => reply(true), () => reply(false))
  return true
})

// One document port owns one inactive tab. Never take a navigation URL or a
// tab ID from the page. A login redirect outside the two allowed pages times out.
const recordings = new Map()
const listPage = 'https://course.pku.edu.cn/webapps/bb-streammedia-hqy-BBLEARN/videoList.action'
const playerPage = 'https://onlineroomse.pku.edu.cn/player'

chrome.runtime.onConnect.addListener(port => {
  const sender = port.sender
  if (port.name !== 'recording' || sender.frameId !== 0 || !sender.tab ||
      !/^http:\/\/127\.0\.0\.1:\d+\//.test(sender.url) ||
      !/^http:\/\/127\.0\.0\.1:\d+\/replay(?:[?#]|$)/.test(sender.tab.url)) return port.disconnect()
  const task = {port, page:listPage}
  let closed = false, keepAlive
  function close() {
    closed = true
    clearInterval(keepAlive)
    clearTimeout(task.timeout)
    task.ack?.(false)
    if (recordings.delete(task.tab)) chrome.tabs.remove(task.tab).catch(() => {})
  }
  function fail(message) {
    if (!closed) port.postMessage({step:'error', message})
    close()
  }
  task.fail = fail
  task.waitForPage = () => {
    task.document = null
    task.timeout = setTimeout(() => fail('后台未能打开回放，请确认教学网已登录，再重新选讲。'), 45000)
  }
  port.onDisconnect.addListener(close)
  port.onMessage.addListener(async request => {
    if (closed) return
    if (request.type === 'ack') {
      task.ack?.(true)
      task.ack = null
      return
    }
    if (task.item || request.type !== 'start') return
    const item = request.item
    if (!/^_\d+_1$/.test(item?.key) || typeof item.title !== 'string' || typeof item.time !== 'string') {
      return fail('课次信息无效，请重新同步。')
    }
    task.item = item
    task.binary = request.probe instanceof Blob
    try {
      const tab = await chrome.tabs.create({windowId:sender.tab.windowId, active:false, url:'about:blank'})
      if (closed) return chrome.tabs.remove(tab.id).catch(() => {})
      task.tab = tab.id
      recordings.set(tab.id, task)
      task.waitForPage()
      // Keep the MV3 worker alive during quiet intervals in long downloads.
      keepAlive = setInterval(() => chrome.tabs.get(tab.id).catch(() => fail('后台回放标签已关闭。')), 20000)
      await chrome.tabs.update(tab.id, {muted:true, url:listPage + '?course_id=' + item.key + '&mode=view#keji-recording'})
    } catch { fail('无法在后台打开教学网，请重新加载导入助手并刷新课迹。') }
  })
})

chrome.tabs.onRemoved.addListener(id => recordings.get(id)?.fail('后台回放标签已关闭，请重试。'))

chrome.runtime.onMessage.addListener((request, sender, reply) => {
  if (request?.type !== 'recording' || sender.frameId !== 0) return
  const task = recordings.get(sender.tab?.id)
  if (!task || !sender.documentId) return
  const url = new URL(sender.url)
  if (url.origin + url.pathname !== task.page) return
  const {step, ...extra} = request
  if (step === 'ready') {
    if (task.document || (task.page === listPage && url.searchParams.get('course_id') !== task.item.key)) return
    clearTimeout(task.timeout)
    task.document = sender.documentId
    task.port.postMessage({step})
    reply({item:task.item, binary:task.binary})
    return
  }
  if (task.document !== sender.documentId) return
  if (step === 'player' && task.page === listPage) {
    task.page = playerPage
    task.waitForPage()
  } else if (step === 'chunk' && !task.binary && !task.ack) {
    task.ack = reply
    task.port.postMessage({step, data:extra.data})
    return true
  } else if (!['media', 'downloading', 'error'].includes(step)) return
  task.port.postMessage(request)
  reply(true)
})
