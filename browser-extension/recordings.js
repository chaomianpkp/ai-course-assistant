// Injected on the course origin. Only plain lesson metadata may leave the catalog scan.
(function (root) {
  const base = 'https://course.pku.edu.cn/webapps/bb-streammedia-hqy-BBLEARN/'
  function clean(node, separateNumbers = false) {
    if (!node) return ''
    const copy = node.cloneNode(true)
    copy.querySelectorAll('script,style,noscript,[hidden],.hideme,.contextMenuContainer').forEach(el => el.remove())
    // Keep the end of the result range separate from adjacent pagination buttons.
    if (separateNumbers) {
      for (const el of copy.querySelectorAll('a,span,div,li,strong,b,button')) el.prepend(' ')
    }
    return copy.textContent.replace(/[\u200b-\u200f\ufeff]/g, '').replace(/\s+/g, ' ').trim()
  }
  function invalid(reason) {
    const error = new Error('课堂实录目录未能完整读取：' + reason)
    error.catalogIssue = true
    throw error
  }

  function listUrl(key, offset = 0) {
    if (!/^_\d+_1$/.test(key)) invalid(`课程编号无效`)
    const url = new URL('videoList.action', base)
    url.searchParams.set('course_id', key)
    url.searchParams.set('mode', 'view')
    // Blackboard can resume at the last viewed page when startIndex is omitted.
    for (const [name, value] of Object.entries({ startIndex:offset, numResults:25, sortDir:'ASCENDING', editPaging:false })) {
      url.searchParams.set(name, value)
    }
    return url.href
  }

  function parsePage(doc, key, offset) {
    const breadcrumb = doc.querySelector('#breadcrumbs a[href*="courseMain"]')
    if (!breadcrumb || new URL(breadcrumb.getAttribute('href'), base).searchParams.get('course_id') !== key) invalid(`课程导航不匹配`)
    const content = doc.querySelector('#content')
    if (!content || doc.querySelector('input[type="password"]')) invalid(`登录已失效或缺少内容区`)
    const table = [...content.querySelectorAll('table')].find(el => {
      const header = clean(el.querySelector('tr'))
      return header.includes('名称') && header.includes('时间') && header.includes('操作')
    })
    const visible = clean(content, true)
    const empty = /没有可显示的项目|没有找到任何项目|没有要显示的项目|没有可显示的条目|没有可显示的记录/.test(visible)
    const summary = visible.match(/显示\s*(\d+)\s*项\s*的\s*(\d+)\s*到\s*(\d+)/)
    if (!table) {
      if (!offset && empty) return { rows:[], total:0 }
      invalid(`未找到名称、时间和操作列`)
    }
    const rows = []
    for (const row of [...table.querySelectorAll('tr')].slice(1)) {
      const cells = [...row.children].filter(el => /^(TH|TD)$/.test(el.tagName))
      if (!cells.length) continue
      if (cells.length === 1 && empty) continue
      const title = clean(cells[0])
      const number = offset + rows.length + 1
      if (!title || title.length > 200) invalid(`第${number}项的名称无效（${title.length}字）`)
      const stamps = clean(cells[1]).match(/\b\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d\b/g)
      if (stamps?.length !== 1) invalid(`第${number}项的时间不明确（${clean(cells[1]).length}字）`)
      const time = stamps[0].replace('T', ' ')
      const link = [...row.querySelectorAll('a[href]')].find(a => clean(a) === '观看')
      if (!link) invalid(`第${offset + rows.length + 1}项缺少观看入口`)
      const play = new URL(link.getAttribute('href'), base)
      if (play.origin + play.pathname !== base + 'playVideo.action' || play.username || play.password) invalid(`观看地址不属于课堂实录`)
      rows.push({ title, time, link })
    }
    if (!rows.length && !empty && summary?.[1] !== '0') invalid(`无法确认空目录`)
    if (summary && rows.length && (+summary[2] !== offset + 1 || +summary[3] !== offset + rows.length)) {
      invalid(`分页显示第${summary[2]}至${summary[3]}项，预期从第${offset+1}项开始，实际读取${rows.length}项`)
    }
    if (!summary && (offset || rows.length >= 25 || /下一页|页面\s*1\s*共\s*[2-9]/.test(visible))) invalid(`未识别分页总数（本页${rows.length}项）`)
    const total = summary ? +summary[1] : rows.length
    if (total > 500 || offset + rows.length > total || (!rows.length && total)) invalid(`总数超出范围`)
    return { rows, total }
  }

  async function catalog(key, selected) {
    const lessons = [], seen = new Set()
    let total, selectedLink
    do {
      const url = listUrl(key, lessons.length)
      const response = await fetch(url, { credentials:'same-origin', mode:'same-origin', cache:'no-store', signal:AbortSignal.timeout(20000) })
      const final = new URL(response.url)
      if (!response.ok || final.origin + final.pathname !== base + 'videoList.action' ||
          final.searchParams.get('course_id') !== key) invalid(`目录请求失败或跳转到其他页面`)
      const doc = new DOMParser().parseFromString(await response.text(), 'text/html')
      const page = parsePage(doc, key, lessons.length)
      if (total !== undefined && total !== page.total) invalid(`读取期间总数发生变化`)
      total = page.total
      for (const {title,time,link} of page.rows) {
        const identity = time + ' ' + title
        if (seen.has(identity)) invalid(`检测到重复课次`)
        seen.add(identity)
        if (selected && title === selected.title && time === selected.time) selectedLink = new URL(link.getAttribute('href'), base)
        lessons.push({title,time})
      }
    } while (lessons.length < total)
    if (selectedLink) return selectedLink
    if (selected) throw new Error('本讲已不在当前目录，请重新同步。')
    return lessons
  }
  root.KejiRecordings = { catalog, listUrl, parsePage }
})(globalThis)
