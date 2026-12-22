const teaching = 'https://course.pku.edu.cn'
const player = 'https://onlineroomse.pku.edu.cn'
const limit = 2 * 1024 ** 3
const stall = 10 * 60 * 1000

// Only the tab opened by this click may reply. No cookies or playback URLs cross this channel.
export function getRecording(item, signal, progress) {
  if (location.hostname !== '127.0.0.1') throw new Error('请使用 127.0.0.1 地址打开课迹，再选择实录。')
  if (!/^_\d+_1$/.test(item.key)) throw new Error('课程信息无效，请重新同步。')
  const url = new URL('/webapps/bb-streammedia-hqy-BBLEARN/videoList.action', teaching)
  url.searchParams.set('course_id', item.key)
  url.searchParams.set('mode', 'view')
  url.hash = 'keji-recording'
  const tab = window.open(url.href, '_blank')
  if (!tab) throw new Error('请允许课迹打开教学网标签页，然后重试。')
  progress('已打开教学网，正在等待插件自动匹配课次…')
  return new Promise((resolve, reject) => {
    let expected = teaching
    let accepted = false
    let last = -1
    // The tab's origin changes on the way to the player. The browser drops a request sent to
    // any other origin, so repeat until the extension on the expected page answers.
    let waited = 0
    const start = setInterval(() => {
      if (accepted) return
      tab.postMessage({ type:'keji-start' }, expected)
      if (++waited === 20) progress(expected === teaching
        ? '教学网还没有响应。如果出现登录页，请登录后取消并重新选讲。也请确认插件为 0.11 或更高版本。'
        : '播放器还没有响应。请查看播放器标签，或在那里点击课迹插件，选择「下载并交给课迹转写」。')
    }, 1000)
    let timer = setTimeout(() => fail('获取超时，请检查登录和插件版本后重试。'), 30 * 60 * 1000)
    const check = setInterval(() => {
      if (tab.closed) fail('回放标签已关闭或连接中断，请重试。')
    }, 1000)
    function cleanup() {
      clearTimeout(timer)
      clearInterval(check)
      clearInterval(start)
      window.removeEventListener('message', receive)
      window.removeEventListener('pagehide', cancel)
      signal.removeEventListener('abort', cancel)
    }
    function fail(message) {
      cleanup()
      reject(new Error(message))
    }
    function cancel() { tab.close(); fail('已取消') }
    function receive(event) {
      if (event.source !== tab || event.origin !== expected || event.data?.type !== 'keji-recording') return
      const { step, file, message, done, total, bytes, remaining } = event.data
      if (step === 'ready' && !accepted) {
        accepted = true
        tab.postMessage({ type:'keji-lesson', key:item.key, title:item.title, time:item.time }, expected)
        progress('正在匹配课次，获取本讲媒体…')
      } else if (step === 'player' && accepted && expected === teaching) {
        expected = player
        accepted = false
        waited = 0
        progress('已匹配课次，正在进入北大播放器…')
      } else if (step === 'downloading' && accepted && expected === player) {
        if (![done, total, bytes].every(n => Number.isFinite(n) && n >= 0)) return
        // Upstream reports every retry of a slow segment. Only a finished segment counts as progress.
        if (done > last) {
          last = done
          clearTimeout(timer)
          timer = setTimeout(() => {
            tab.close()
            fail('下载长时间没有进展，请检查网络后重试。')
          }, stall)
        }
        progress(!total ? '正在用 PKU Art 读取视频信息…' : `正在用 PKU Art 下载回放 ${Math.floor(done / total * 100)}%（${done} / ${total}，` +
          `${(bytes / 1024 ** 2).toFixed(0)} MiB）` + (Number.isFinite(remaining) ? `，约剩 ${Math.ceil(remaining / 60)} 分钟` : ''))
      } else if (step === 'error') {
        fail(typeof message === 'string' ? message.slice(0,120) : '未能获取本讲，请刷新教学网后重试。')
      } else if (step === 'media' && accepted && file instanceof Blob) {
        if (!file.size || file.size > limit) return fail('媒体为空或超过 2 GiB。')
        cleanup()
        tab.close()
        resolve(new File([file], file.type === 'video/mp2t' ? '课堂实录.ts' : '课堂实录.mp4', {type:file.type}))
      }
    }
    window.addEventListener('message', receive)
    window.addEventListener('pagehide', cancel)
    signal.addEventListener('abort', cancel, { once:true })
  })
}
