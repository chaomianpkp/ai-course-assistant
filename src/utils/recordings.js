const limit = 2 * 1024 ** 3
const stall = 10 * 60 * 1000

// The extension owns the inactive school tab. No foreground popup fallback.
export function getRecording(item, signal, progress) {
  if (location.hostname !== '127.0.0.1') throw new Error('请使用 127.0.0.1 地址打开课迹，再选择实录。')
  if (!/^_\d+_1$/.test(item.key)) throw new Error('课程信息无效，请重新同步。')
  signal.throwIfAborted()
  const id = crypto.randomUUID()
  return new Promise((resolve, reject) => {
    let last = -1
    let timer = setTimeout(() => fail('后台获取超时，请检查教学网登录后重试。'), stall)
    function cleanup() {
      clearTimeout(timer)
      window.removeEventListener('message', receive)
      window.removeEventListener('pagehide', cancel)
      signal.removeEventListener('abort', cancel)
      document.dispatchEvent(new CustomEvent('keji-recording-stop', {detail:id}))
    }
    function fail(message) {
      cleanup()
      reject(new Error(message))
    }
    function cancel() { fail('已取消') }
    function receive(event) {
      if (event.source !== window || event.origin !== location.origin ||
          event.data?.type !== 'keji-recording' || event.data.id !== id) return
      const { step, file, message, done, total, bytes, remaining } = event.data
      if (step === 'ready') progress('正在后台匹配课次，获取本讲媒体…')
      else if (step === 'player') progress('已匹配课次，正在后台加载北大播放器…')
      else if (step === 'downloading') {
        if (![done, total, bytes].every(n => Number.isFinite(n) && n >= 0)) return
        // Upstream reports every retry of a slow segment. Only a finished segment counts as progress.
        if (done > last) {
          last = done
          clearTimeout(timer)
          timer = setTimeout(() => fail('下载长时间没有进展，请检查网络后重试。'), stall)
        }
        progress(!total ? '正在用 PKU Art 读取视频信息…' : `正在用 PKU Art 下载回放 ${Math.floor(done / total * 100)}%（${done} / ${total}，` +
          `${(bytes / 1024 ** 2).toFixed(0)} MiB）` + (Number.isFinite(remaining) ? `，约剩 ${Math.ceil(remaining / 60)} 分钟` : ''))
      } else if (step === 'error') {
        fail(typeof message === 'string' ? message.slice(0,120) : '未能获取本讲，请刷新教学网后重试。')
      } else if (step === 'media') {
        if (!(file instanceof Blob) || !file.size || file.size > limit) return fail('媒体为空或超过 2 GiB。')
        cleanup()
        resolve(new File([file], file.type === 'video/mp2t' ? '课堂实录.ts' : '课堂实录.mp4', {type:file.type}))
      }
    }
    window.addEventListener('message', receive)
    window.addEventListener('pagehide', cancel)
    signal.addEventListener('abort', cancel, { once:true })
    progress('正在后台打开教学网…')
    const event = new CustomEvent('keji-recording-start', {cancelable:true,
      detail:JSON.stringify({id, key:item.key, title:item.title, time:item.time})})
    if (document.dispatchEvent(event)) fail('后台转写需要课迹导入助手 0.14 或更高版本。请在扩展管理页重新加载助手，再刷新课迹。')
  })
}
