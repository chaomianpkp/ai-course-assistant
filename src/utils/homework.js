import { submitted, statusLabels } from './deadlines.js'
// Form values are wall-clock minutes in Beijing, including on devices in other time zones.
const hour = 3600000

export function beijingMinute(iso) {
  const ms = Date.parse(iso)
  if (!Number.isFinite(ms)) return ''
  return new Date(ms + 8 * hour).toISOString().slice(0, 16)
}

export function dueInstant(value) {
  if (!/^(?!0000)\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return ''
  const iso = value + ':00+08:00'
  return beijingMinute(iso) === value ? iso : ''
}

export function deadlineStatus(item, now) {
  if (submitted(item)) return { label: statusLabels[item.submissionStatus], tone: 'pine' }
  if (item.done) return { label: '已标记完成', tone: 'pine' }
  const remaining = Date.parse(item.due) - now
  if (!Number.isFinite(remaining)) return { label: '时间待确认', tone: 'warn' }
  if (remaining <= 0) return { label: '已逾期', tone: 'alert' }
  if (remaining <= 24 * hour) return { label: '24 小时内截止', tone: 'alert' }
  if (remaining <= 72 * hour) return { label: '3 天内截止', tone: 'warn' }
  return { label: '待完成', tone: '' }
}

// Extract only explicit fields. Never infer a due date from publication/opening times.
export function parseNotice(text, current = {}) {
  const fields = {}
  const labels = { 作业名称: 'title', 作业标题: 'title', 截止时间: 'due', 截止日期: 'due', 提交方式: 'submission', 具体要求: 'requirements', 作业要求: 'requirements' }
  for (const line of text.split(/\r?\n/)) {
    const match = line.trim().match(/^([^：:]+?)\s*[：:]\s*(.*)$/)
    if (!match || !Object.hasOwn(labels, match[1])) continue
    const key = labels[match[1]]
    // Conflicting or repeated fields must be checked manually.
    fields[key] = Object.hasOwn(fields, key) ? '' : match[2].trim()
  }
  const date = (fields.due || '').match(/^(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})日?[ T]+(\d{1,2})[:：](\d{2})$/)
  const [, year, month, day, hh, mm] = date || []
  const pad = n => n.padStart(2, '0')
  const minute = date ? year + '-' + pad(month) + '-' + pad(day) + 'T' + pad(hh) + ':' + mm : ''
  const keepTime = fields.due === undefined && !/截止|延期|提前|推迟/.test(text)
  return {
    title: fields.title ?? current.title ?? '',
    due: keepTime ? current.due || '' : (dueInstant(minute) ? minute : ''),
    submission: fields.submission ?? current.submission ?? '',
    requirements: fields.requirements ?? current.requirements ?? '',
  }
}
