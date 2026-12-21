import assert from 'node:assert/strict'
import { test } from 'node:test'
import { beijingMinute, deadlineStatus, dueInstant, parseNotice } from '../src/utils/homework.js'

test('通知只取明确标注的截止，忽略开放时间，不读取下一行填空', () => {
  const text = '作业名称：阶段报告\r\n开放时间：2026-10-10 23:59\n截止时间: 2026年10月12日 9：00\n提交方式：上传 PDF\n具体要求：附上用例'
  assert.deepEqual(parseNotice(text), { title: '阶段报告', due: '2026-10-12T09:00', submission: '上传 PDF', requirements: '附上用例' })
  assert.equal(parseNotice('作业名称：\n截止日期：2026-10-01 20:00').title, '')
})

test('模糊、重复、缺失与无效的日期留空，要求人工核对', () => {
  for (const text of ['开放时间：2026-10-01 10:00', '截止时间：下周一', '截止时间：10月1日 12:00',
    '截止日期：2027-02-29 18:00', '截止日期：2026-12-01 24:00',
    '截止时间：2026-10-12 09:00\n截止日期：2026-10-13 09:00']) {
    assert.equal(parseNotice(text).due, '', text)
  }
})

test('部分更新保留未提及的原值，含糊的延期不得沿用旧时间', () => {
  const old = { title: '周报', due: '2026-10-13T09:00', submission: '线上', requirements: '附图' }
  assert.deepEqual(parseNotice('截止时间：2026-10-15 11:00', old), { ...old, due: '2026-10-15T11:00' })
  assert.equal(parseNotice('延期到下周五', old).due, '')
  assert.equal(parseNotice('提交方式：线下', old).due, old.due)
})

test('北京时间与有时区的瞬时值往返，包括跨日和闰日', () => {
  assert.equal(dueInstant('2028-02-29T00:15'), '2028-02-29T00:15:00+08:00')
  assert.equal(beijingMinute('2028-02-28T16:15Z'), '2028-02-29T00:15')
  for (const input of ['0000-01-01T12:00', '2028-02-30T00:00', '2028-02-29T24:00', '2028-02-29']) {
    assert.equal(dueInstant(input), '')
  }
})

test('到期、24/72 小时分界包含等号，完成优先于到期状态', () => {
  const due = '2026-12-31T16:00:00Z'
  const label = (ms, done = false) => deadlineStatus({ due, done }, Date.parse(due) - ms).label
  const h = 3600000
  assert.equal(label(72 * h + 1), '待完成')
  assert.equal(label(72 * h), '3 天内截止')
  assert.equal(label(24 * h + 1), '3 天内截止')
  assert.equal(label(24 * h), '24 小时内截止')
  assert.equal(label(1), '24 小时内截止')
  assert.equal(label(0), '已逾期')
  assert.equal(label(-1, true), '已标记完成')
  assert.equal(label(-1), '已逾期')
})
