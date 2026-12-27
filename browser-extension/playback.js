// Main world, player page only. Remember the lesson that the player itself has just loaded.
// Same response as PKU Art reads, but the login token in the request is never touched.
(() => {
  let lesson = ''
  const send = XMLHttpRequest.prototype.send
  XMLHttpRequest.prototype.send = function (...args) {
    this.addEventListener('load', () => {
      if (!this.responseURL.includes('get-sub-info-by-auth-data')) return
      lesson = ''
      try {
        const body = typeof this.response === 'string' ? JSON.parse(this.response) : this.response
        const item = body.list[0]
        const playback = JSON.parse(item.sub_content).save_playback
        const first = Array.isArray(playback.contents) ? playback.contents[0]?.preview || playback.contents[0] : playback.contents
        if (typeof first !== 'string' || !first) return
        lesson = JSON.stringify({
          url: new URL(first, location.href).href,
          hls: playback.is_m3u8 === 'yes' || /\.m3u8($|\?)/i.test(first),
          title: [item.title, item.sub_title, item.lecturer_name].filter(Boolean).join(' - '),
        })
      } catch { /* The popup asks for a refresh when no lesson was recognised. */ }
    })
    return send.apply(this, args)
  }
  // The isolated extension script asks through the DOM. Strings cross worlds unchanged.
  document.addEventListener('keji-playback-request', () => {
    document.dispatchEvent(new CustomEvent('keji-playback', {detail:lesson}))
  })
})()
