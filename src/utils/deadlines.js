export const statusLabels = {
  graded: '已评分', submitted: '已提交', inProgress: '作答中', pending: '未交', unknown: '提交状态待核实',
}
export function submitted(item) {
  return ['graded', 'submitted'].includes(item.submissionStatus)
}
export function finished(item) {
  return submitted(item) || Boolean(item.done)
}
