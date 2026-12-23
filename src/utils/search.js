export function searchTerms(input) {
  return [...new Set(input.toLowerCase().trim().split(/\s+/).filter(Boolean))]
}

export function matchesTerms(terms, fields) {
  if (!terms.length) return true
  const text = fields.filter(Boolean).join('\n').toLowerCase()
  return terms.every(term => text.includes(term))
}

// Literal matches only. Each piece is rendered as text, including imported HTML.
export function highlightParts(text, terms, preview = false) {
  const words = terms.filter(Boolean).sort((a, b) => b.length - a.length)
  const unchanged = preview ? [] : [{ text }]
  if (!words.length) return unchanged
  const pattern = words.map(word => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')
  const matches = text.matchAll(new RegExp(pattern, 'giu'))
  const parts = []
  let offset = 0
  let end = text.length
  for (const match of matches) {
    const at = match.index
    if (at >= end) break
    if (preview && !parts.length) {
      offset = Math.max(0, at - 36)
      end = Math.min(text.length, at + Math.max(84, match[0].length))
      if (offset) parts.push({ text:'…' })
    }
    if (offset < at) parts.push({ text:text.slice(offset, at) })
    parts.push({ text:match[0], hit:true })
    offset = at + match[0].length
  }
  if (!parts.length) return unchanged
  if (offset < end) parts.push({ text:text.slice(offset, end) })
  if (Math.max(end, offset) < text.length) parts.push({ text:'…' })
  return parts
}
