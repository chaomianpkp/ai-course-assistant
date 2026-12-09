const weekdayNames = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

export function formatToday(now = new Date()) {
  return `${now.getFullYear()}年${now.getMonth() + 1}月${now.getDate()}日 · ${weekdayNames[now.getDay()]}`
}
