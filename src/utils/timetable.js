// 校本部作息 https://dean.pku.edu.cn/web/notice_details.php?id=738
export const periods = [
  ['08:00','08:50'], ['09:00','09:50'], ['10:10','11:00'], ['11:10','12:00'],
  ['13:00','13:50'], ['14:00','14:50'], ['15:10','16:00'], ['16:10','17:00'],
  ['17:10','18:00'], ['18:40','19:30'], ['19:40','20:30'], ['20:40','21:30'],
]

export function makeSlot(course, weekday, start, end, location, weeks, manual=false) {
  if (!course || !location.trim() || !periods[start-1] || !periods[end-1] || end<start || !(weekday>=1 && weekday<=7)) {
    throw new Error('请核对课程、星期、起止节次和地点')
  }
  const range = start===end ? String(start) : start+'–'+end
  return {
    title:'上课安排', weekday, startTime:periods[start-1][0], endTime:periods[end-1][1],
    location:location.trim(), periods:range, note:weeks,
    rawText:[course.name, '星期'+'一二三四五六日'[weekday-1], '第'+range+'节', weeks, location].join(' '),
    source:{title:manual?'手动补充':'北大门户 · 我的课表', url:'https://portal.pku.edu.cn/',
      locator:(manual?'manual':'portal')+'-'+weekday+'-'+start},
  }
}

// Rows have a period column, followed by Monday through Sunday. Keep empty cells.
export function parseGrid(rows, courses, semester='') {
  const slots=[], unmatched=new Set()
  const compact=s=>s.replace(/\s/g,'').replace(/第/g,'')
  const normalize=s=>s.replace(/\s/g,'').replace(/[（(](?:主|辅|双|双学位)[)）]$/,'')
  for (const row of rows) {
    const n=Number(row[0])
    if (row.length!==8 || !Number.isInteger(n) || !periods[n-1]) continue
    for (let day=1;day<=7;day++) {
      const match=row[day].replace(/\s+/g,' ').trim().match(/^(.+?)\s*上课信息[：:]\s*(.+?)(?=教师[：:]|考试信息[：:]|$)/)
      if (!match) continue
      const name=normalize(match[1])
      const candidates=courses.filter(c=>normalize(c.name.replace(/[（(]\d{2}-\d{2}学年第?\d学期[)）]$/,''))===name &&
        (!semester || compact(c.name).includes(compact(semester))))
      const info=match[2].trim().match(/^(.*?周(?:\s*(?:每周|单周|双周))?)\s+(.+)$/)
      if (candidates.length!==1 || !info) { unmatched.add(name); continue }
      const course=candidates[0], [,weeks,location]=info
      const last=slots.find(s=>s.course.id===course.id && s.day===day && s.location===location && s.weeks===weeks && s.end===n-1)
      if (last) last.end=n
      else slots.push({course,day,start:n,end:n,location,weeks})
    }
  }
  return {items:slots.map(s=>({course:s.course,slot:makeSlot(s.course,s.day,s.start,s.end,s.location,s.weeks)})),unmatched:[...unmatched]}
}

export function combineSchedules(rows) {
  const byTime=new Map()
  for (const row of rows) {
    const key=[row.courseId,row.weekday,row.startTime].join('|')
    const rank=r=>r.source.title==='手动补充'?3:r.source.title.startsWith('北大门户')?2:1
    if (!byTime.has(key)||rank(row)>rank(byTime.get(key))) byTime.set(key,row)
  }
  return [...byTime.values()].sort((a,b)=>a.weekday-b.weekday||a.startTime.localeCompare(b.startTime))
}
