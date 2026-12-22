import assert from 'node:assert/strict'
import { loginStudent } from './e2e-support.mjs'

export async function checkAgent(browser, base, check) {
  await check('原生助手配对、实时进度、引用与草稿导出，关闭后撤销授权', async () => {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } })
    page.setDefaultTimeout(9000)
    try {
      await loginStudent(page, base, 'agent@example.edu')
      const imported = await page.request.post(base + '/api/imports', { data: {
        course: { id: 'sample', name: '测试课' },
        materials: [{ title:'章节', category:'讲义', content:'测试原文', source:{ title:'站点', url:'https://example.org' } }]
      } })
      assert.ok(imported.ok())
      await page.goto(base)
      const click = name => page.getByRole('button', { name, exact:true }).click()
      await page.getByRole('button', { name:/课程助手/ }).click()
      await page.getByLabel('授权课程').selectOption('sample')
      await page.getByLabel('原生客户端').selectOption('claude-cogai')
      await click('生成一次性配对码')
      const panel = page.getByRole('complementary', { name:'课程助手' })
      await panel.getByText(/server:keji/).waitFor()
      const code = await panel.locator('.code').textContent()
      const native = async (key, name, args={}) => {
        const res = await fetch(base+'/api/agent/native',{method:'POST',
          headers:{'Content-Type':'application/json', 'X-Keji-Agent':key},
          body:JSON.stringify({name,args,provider:'claude-cogai'})})
        return res.json()
      }
      const { key } = await native(code, 'connect')
      await page.getByLabel('提问', { exact:true }).fill('有哪些资料？')
      await click('发送')
      await panel.getByText('有哪些资料？').waitFor()
      await panel.getByText(/等待 Claude Code 自动接收/).waitFor()
      const {turn} = await native(key,'get_request')
      await native(key,'search_materials',{turn})
      await panel.getByText('检索资料').waitFor()
      await native(key,'publish_answer',{turn,answer:'章节 [S1]'})
      await panel.getByText('查看来源', {exact:false}).click()
      await panel.getByText('测试原文').waitFor()
      await click('核对与导出')
      const download = page.waitForEvent('download')
      await click('保存 Markdown')
      assert.match((await download).suggestedFilename(), /\.md$/)
      assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth+1))
      await click('结束会话')
      await click('确认清空')
      await panel.getByText('连接 AI 服务').waitFor()
      assert.ok((await native(key,'poll')).error)
      // Simulate the locally installed CLI without using a developer's account in CI.
      await click('收起')
      let connected = false
      await page.route('**/api/agent', route => {
        const body = route.request().postDataJSON()
        if (body.action === 'launch' && body.provider === 'claude-cogai') connected = true
        return route.fulfill({ json: { selected:'claude-cogai', available:['claude-cogai'], ...(connected ? {
          local:true, connected:true, provider:'claude-cogai', turns:[], course:{id:'sample',name:'测试课'}
        } : {}) } })
      })
      await page.getByRole('button', { name:/课程助手/ }).click()
      await page.getByLabel('授权课程').selectOption('sample')
      await click('一键连接 Claude Code · cogai')
      await panel.getByText(/本机自动运行/).waitFor()
      assert.equal(await panel.locator('.code').count(), 0)
      assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth+1))
    } finally { await page.close() }
  })
}
