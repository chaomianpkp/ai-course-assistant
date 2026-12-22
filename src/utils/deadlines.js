export const statusLabels = {
  graded: '已评分', submitted: '已提交', inProgress: '作答中', pending: '未交', unknown: '提交状态待核实',
}
export function submitted(item) {
  return ['graded', 'submitted'].includes(item.submissionStatus)
}
export function finished(item) {
  return submitted(item) || item.done
}
export function deadlineLabel(item, now) {
  if (submitted(item)) return statusLabels[item.submissionStatus]
  if (item.done) return '已在本机标记完成'
  const left = Date.parse(item.due) - now
  const status = statusLabels[item.submissionStatus] || '未标记完成'
  const reminder = left < 0 ? '已过截止' : left <= 86400000 ? '24 小时内截止' : left <= 259200000 ? '3 天内截止' : ''
  return [status, reminder].filter(Boolean).join(' · ')
}
