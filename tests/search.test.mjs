import assert from 'node:assert/strict'
import { test } from 'node:test'
import { highlightParts, matchesTerms, searchTerms } from '../src/utils/search.js'

test('用空白分词，跨字段匹配全部关键词，忽略重复词和大小写', () => {
  const terms = searchTerms('  课程名　SQL  sql  ')
  assert.deepEqual(terms, ['课程名', 'sql'])
  assert.equal(matchesTerms(terms, [undefined, '课程名称', 'SQL.pdf']), true)
  assert.equal(matchesTerms(terms, ['SQL.pdf']), false)
  assert.equal(matchesTerms(searchTerms('  '), []), true)
})

test('按原文匹配特殊符号和重叠词，保留大小写和原始文字', () => {
  const text = 'İ <img> C++ C .* [ABC] (a) 😀'
  const parts = highlightParts(text, searchTerms('c c++ .* [abc] (a) 😀'))
  assert.equal(parts.map(p => p.text).join(''), text)
  assert.deepEqual(parts.filter(p => p.hit).map(p => p.text), ['C++', 'C', '.*', '[ABC]', '(a)', '😀'])
})

test('长正文片段只展示命中位置附近，未命中不展示多余文字', () => {
  const content = '前文'.repeat(100) + '验收要求' + '后文'.repeat(100)
  const parts = highlightParts(content, ['验收'], true)
  assert.deepEqual(parts.filter(p => p.hit).map(p => p.text), ['验收'])
  assert.equal(parts[0].text, '…')
  assert.equal(parts.at(-1).text, '…')
  assert.ok(parts.map(p => p.text).join('').length < 130)
  assert.deepEqual(highlightParts(content, ['找不到'], true), [])
  assert.deepEqual(highlightParts(content, []), [{text:content}])
})
