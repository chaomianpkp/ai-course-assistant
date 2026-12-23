// Runs in Chrome's isolated world after a student clicks the extension.
// Fresh playback links stay inside the school origin and never enter the catalog.
(function (root) {
  const site = 'https://course.pku.edu.cn'
  const player = 'https://onlineroomse.pku.edu.cn'
  const playerEntry = 'https://yjapise.pku.edu.cn'
  const maximum = 2 * 1024 ** 3
  const noMedia = '平台未提供可直接获取的媒体，或仅支持在线播放。请在教学网观看，或使用有权导入的本地文件。'

  const noPlayback = '没有读到本讲的播放信息。请刷新播放器页面，等画面出现后再点击插件。'

  function playback() {
    let lesson = null
    const receive = event => { try { lesson = JSON.parse(event.detail) } catch { lesson = null } }
    document.addEventListener('keji-playback', receive)
    document.dispatchEvent(new CustomEvent('keji-playback-request'))
    document.removeEventListener('keji-playback', receive)
    if (!lesson) return null
    const url = new URL(lesson.url)
    if (url.protocol !== 'https:' || !url.hostname.endsWith('.pku.edu.cn') || url.username || url.password) return null
    return lesson
  }

  // PKU Art fetches and decrypts the segments with the player's own session. The browser
  // moves large blobs to disk, so segments are collected without a separate temporary file.
  async function downloadReplay(lesson, limit, onProgress) {
    const parts = []
    let size = 0, problem
    const stop = message => { problem = message; throw new Error(message) }
    const output = {
      type: 'blob',
      async write(chunk) {
        if (!size && new Uint8Array(chunk)[0] !== 0x47) stop('回放分片不是有效视频，请检查登录后重试。')
        size += chunk.byteLength
        if (size > limit) stop('本讲超过 2 GiB，无法传给课迹。请改用「下载视频到本机」，截短或压缩后再导入。')
        parts.push(new Blob([chunk]))
      },
      async close() {},
      async abort() { parts.length = 0 },
    }
    try {
      await root.PkuArt.create(async () => output).downloadHlsVideo({
        playlistUrl: lesson.url, fileName: '', signal: new AbortController().signal,
        onProgress(p) {
          if (p.totalSegments) onProgress({done:p.completedSegments, total:p.totalSegments,
            bytes:p.downloadedBytes, remaining:p.remainingSeconds})
        },
      })
    } catch {
      // Upstream messages contain the playback address, so they stay in this page.
      throw new Error(problem || 'PKU Art 未能下载本讲，请检查网络和登录，刷新播放器后重试。')
    }
    return new Blob(parts, {type:'video/mp2t'})
  }

  const describe = p => '正在下载 ' + p.done + ' / ' + p.total + ' 个分片，' +
    (p.bytes / 1024 ** 2).toFixed(0) + ' MiB' + (p.remaining == null ? '' : '，约剩 ' + Math.ceil(p.remaining / 60) + ' 分钟')

  function mediaOptions(doc, base) {
    const links = [...doc.querySelectorAll('a[href]')].filter(a =>
      /^(下载视频|下载回放|下载录像)$/.test(a.textContent.trim()) ||
      (a.hasAttribute('download') && /\.(mp4|webm|wav|mp3|m4a)([?#]|$)/i.test(a.getAttribute('href'))))
    const tags = [...doc.querySelectorAll('video,audio')]
    const sources = links.map(a => a.getAttribute('href'))
    const kinds = new Set()
    for (const el of tags) {
      if (el.mediaKeys || el.controlsList?.contains('nodownload')) {
        kinds.add('播放器限制下载')
        continue
      }
      sources.push(el.currentSrc || el.getAttribute('src'))
      for (const child of el.querySelectorAll('source[src]')) sources.push(child.getAttribute('src'))
    }
    const files = []
    for (const value of sources.filter(Boolean)) {
      let url
      try { url = new URL(value, base) } catch { continue }
      if (url.protocol === 'blob:') kinds.add('浏览器内媒体（blob），需读取播放信息')
      else if (/\.(m3u8|mpd)$/i.test(url.pathname)) kinds.add('分段播放列表')
      else if (url.protocol === 'https:' && url.origin !== location.origin) kinds.add('跨站媒体')
      else if (url.protocol === 'https:' && !url.username && !url.password) files.push(url)
    }
    if (files.length) kinds.add('有同站媒体候选，获取时需核验格式')
    return { files, description: [...kinds].join('、') || '未发现可直接获取的文件' }
  }

  function playerFrame(doc, base) {
    const allowed = []
    for (const frame of doc.querySelectorAll('iframe[src]')) {
      let url
      try { url = new URL(frame.getAttribute('src'), base) } catch { continue }
      if (url.username || url.password) continue
      if ((url.origin === playerEntry && url.pathname === '/casapi/index.php') ||
          (url.origin === player && url.pathname === '/player')) allowed.push(url)
    }
    return allowed.length === 1 ? allowed[0] : null
  }
  async function readViewer(play) {
    const response = await fetch(play, {credentials:'same-origin', mode:'same-origin', redirect:'error',
      cache:'no-store', signal:AbortSignal.timeout(20000)})
    if (!response.ok) throw new Error('观看页读取失败，请检查教学网登录。')
    return new DOMParser().parseFromString(await response.text(),'text/html')
  }
  root.KejiOpenPlayer = async () => {
    if (location.origin !== site || location.pathname !== '/webapps/bb-streammedia-hqy-BBLEARN/playVideo.action') return false
    // The embedded player already used its own launch link. Request a new entry from the official viewer.
    const doc = await readViewer(location.href)
    const url = playerFrame(doc, location.href)
    if (!url) return false
    location.assign(url.href)
    return true
  }
  root.KejiPlayerCheck = () => {
    if (root.kejiTransferring) return {busy:true, text:root.kejiProgress || '正在获取本讲，请保持标签页打开。'}
    if (playerFrame(document, location.href)) return { open:true, text:'单独打开播放器后再点击插件检查媒体类型。播放器可能自动播放。' }
    const lesson = location.origin === player ? playback() : null
    if (lesson?.hls) return {text:'已识别「' + lesson.title + '」，可用 PKU Art ' + root.PkuArt.version + ' 下载。', hls:true}
    const media = mediaOptions(document, location.href)
    return {text: (location.origin === player && !lesson && !media.files.length ? noPlayback + '\n页面媒体：' : '') + media.description,
      direct:media.files.length > 0}
  }

  async function mediaFile(doc, base) {
    const { files, description } = mediaOptions(doc, base)
    if (!files.length && location.origin === player) throw new Error(description + '。' + noMedia)
    for (const url of files) {
      const response = await fetch(url, {credentials:'same-origin', mode:'same-origin', redirect:'error',
        cache:'no-store', signal:AbortSignal.timeout(1200000)})
      const length = Number(response.headers.get('Content-Length'))
      const kind = response.headers.get('Content-Type') || ''
      if (length > maximum) {
        await response.body?.cancel()
        throw new Error('本讲超过 2 GiB，请选用较小的授权视频。')
      }
      if (response.status !== 200 || !/^(video\/(mp4|webm)|audio\/(mp4|mpeg|wav|webm)|application\/octet-stream)(;|$)/i.test(kind)) {
        await response.body?.cancel()
        continue
      }
      const file = await response.blob()
      if (!file.size || file.size > maximum) throw new Error('媒体为空或超过 2 GiB。')
      const first = new Uint8Array(await file.slice(0,16).arrayBuffer())
      const signature = String.fromCharCode(...first)
      if (signature.slice(4,8) !== 'ftyp' && !signature.startsWith('RIFF') && !signature.startsWith('ID3') &&
          !signature.startsWith('\x1a\x45\xdf\xa3') && !(first[0] === 255 && first[1] >= 224)) continue
      return file
    }
    return null
  }

  function getSelection(origin) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        window.removeEventListener('message', receive)
        reject(new Error('请从课迹的课堂实录重新选择本讲。'))
      }, 6000)
      function receive(event) {
        if (event.source !== window.opener || event.origin !== origin || event.data?.type !== 'keji-lesson') return
        window.removeEventListener('message', receive)
        clearTimeout(timer)
        resolve(event.data)
      }
      window.addEventListener('message', receive)
      window.opener.postMessage({type:'keji-recording',step:'ready'}, origin)
    })
  }

  root.KejiSaveReplay = async () => {
    if (location.origin !== player || location.pathname !== '/player') return '请先打开北大播放器。'
    if (root.kejiTransferring) return '正在获取本讲，请勿重复操作。'
    root.kejiTransferring = true
    root.kejiProgress = '正在读取视频信息…'
    try {
      const lesson = playback()
      if (!lesson) throw new Error(noPlayback)
      if (!lesson.hls) throw new Error('本讲不是分段视频，请使用播放器或 PKU Art 脚本自带的下载入口。')
      const file = await downloadReplay(lesson, Infinity, p => { root.kejiProgress = describe(p) })
      const link = document.createElement('a')
      const url = URL.createObjectURL(file)
      link.href = url
      link.download = lesson.title.replace(/[\\/:*?"<>|\s]+/g, ' ').trim().slice(0, 150) + '.ts'
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 300000)
      return '下载完成，浏览器正在保存 TS 文件，请留意下载列表。'
    } catch (error) {
      return error.constructor === Error ? error.message : '未能下载本讲，请刷新播放器后重试。'
    } finally {
      root.kejiTransferring = false
      root.kejiProgress = ''
    }
  }

  root.KejiTransfer = async (origin, channel) => {
    if (!channel && (!window.opener || !/^http:\/\/127\.0\.0\.1:\d+$/.test(origin))) return '请从课迹重新打开本讲。'
    if (root.kejiTransferring) return '正在获取本讲，请回到课迹查看进度或取消。'
    root.kejiTransferring = true
    const send = channel?.send || ((step, extra) => window.opener.postMessage({type:'keji-recording',step,...extra}, origin))
    try {
      const item = channel?.item || await getSelection(origin)
      let file
      if (location.origin === site && location.pathname === '/webapps/bb-streammedia-hqy-BBLEARN/videoList.action') {
        if (new URL(location.href).searchParams.get('course_id') !== item.key) throw new Error('课程不匹配。')
        const play = await root.KejiRecordings.catalog(item.key, item)
        const doc = await readViewer(play)
        file = await mediaFile(doc, play)
        if (!file) {
          const frame = playerFrame(doc, play)
          if (frame) {
            await send('player')
            location.replace(frame.href)
            return '请在播放器中再次点击课迹插件。'
          }
        }
      } else if (location.origin === player && location.pathname === '/player') {
        const lesson = playback()
        if (!(document.title + ' ' + (lesson?.title || '')).includes(item.title)) throw new Error('播放器标题与所选课次不符，请重新打开本讲。')
        if (lesson?.hls) {
          send('downloading', {done:0, total:0, bytes:0})
          file = await downloadReplay(lesson, maximum, p => {
            root.kejiProgress = describe(p)
            send('downloading', p)
          })
        } else if (!lesson && !mediaOptions(document, location.href).files.length) throw new Error(noPlayback)
        else file = await mediaFile(document, location.href)
      }
      if (!file) throw new Error(noMedia)
      await send('media', {file})
      return '已传给课迹，请回到回放整理。'
    } catch (error) {
      const message = error.constructor === Error ? error.message : '未能获取本讲，请检查登录和播放权限后重试。'
      if (channel && message === noPlayback) {
        await send('error', {message:'没有读到本讲的播放信息。请确认教学网已登录并且本讲可以播放，再重新选讲。'})
      } else await send('error', {message})
      return message
    } finally {
      root.kejiTransferring = false
      root.kejiProgress = ''
    }
  }
})(globalThis)
