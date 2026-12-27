import { createServer } from 'node:http'
import assert from 'node:assert/strict'
import { expect } from 'playwright/test'
import { loginStudent } from './e2e-support.mjs'

export async function checkStudy(browser, base, check) {
  const page = await browser.newPage({viewport:{width:1280,height:900}})
  page.setDefaultTimeout(8000)
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  const panel = page.getByRole('complementary',{name:'课程助手'})
  const click = name => page.getByRole('button',{name,exact:true}).click()
  const paper = {title:'单元测试自测',questions:[
    {prompt:'平方函数输入 -3 的期望值是多少？',options:['9','-9','3','-3'],answer:'A',explanation:'负数的平方为正数。[S1]'},
    {prompt:'哪个断言检查零输入？',options:['square(1) == 1','square(0) == 0','square(-2) == 4','square(3) == 9'],answer:'B',explanation:'零的平方应为零。[S1]'},
  ]}
  let mode = 'normal'
  let release
  const calls = []
  // Real HTTP, prompt handoff, course tools, grading and database. Only the model responses are fixtures.
  const model = createServer(async (req, res) => {
    const chunks = []
    for await (const chunk of req) chunks.push(chunk)
    const { messages } = JSON.parse(Buffer.concat(chunks))
    const task = JSON.parse(messages[1].content)
    const reply = result => res.end(JSON.stringify({choices:[{message:{content:JSON.stringify(result)}}]}))
    if (messages.length === 2) {
      calls.push(task)
      return reply({tool:task.product === 'draft' ? 'list_assignments' : 'search_materials',args:{}})
    }
    if (mode === 'pause') await new Promise(resolve => { release = resolve })
    if (mode === 'invalid') return reply({answer:'错误的来源 [S99]'})
    reply({answer:{draft:'用正数和负数检查结果。[S1]',outline:'测试正数、负数与零的输入。[S1]',quiz:paper}[task.product]})
  })
  await new Promise(resolve => model.listen(0, '127.0.0.1', resolve))
  try {
    await loginStudent(page,base,'study@example.edu')
    const source = {title:'课程网站',url:'https://example.org/assignments/1'}
    const imported = await page.request.post(base+'/api/imports',{data:{
      course:{id:'cs50p',name:'Python 程序设计'},
      materials:[{title:'单元测试实验',category:'作业要求',content:'用断言验证平方函数，并覆盖负数输入。',source}],
      deadlines:[{title:'单元测试实验',due:'2026-12-27T12:00:00+08:00',source}],
    }})
    assert.ok(imported.ok())
    await page.goto(base+'/homework')
    await check('未配置服务时不发送资料，配置后原页展示进度，刷新仍可取消', async () => {
      await expect(page.getByText('请先选择 AI 服务')).toBeVisible()
      await expect(page.getByRole('button',{name:'✦ 生成作业草稿'})).toBeDisabled()
      const settings = await (await page.request.get(base+'/api/settings/ai')).json()
      const response = await page.request.post(base+'/api/settings/ai',{data:{
        revision:settings.revision,baseUrl:'http://127.0.0.1:'+model.address().port+'/v1', model:'test', apiKey:'',
      }})
      assert.ok(response.ok(), await response.text())
      await page.reload()
      assert.equal(calls.length,0)
      mode = 'pause'
      await click('✦ 生成作业草稿')
      await expect(page.locator('.task')).toContainText('读取作业要求')
      await expect(panel).toHaveCount(0)
      await expect(page.getByRole('button',{name:'✦ 生成作业草稿'})).toBeDisabled()
      await page.screenshot({path:'test-results/study-progress.png'})
      await click('课程看板')
      await click('作业辅导')
      await expect(page.locator('.task')).toContainText('读取作业要求')
      await page.reload()
      await click('取消生成')
      await expect(page.getByText(/已取消生成/)).toBeVisible()
      assert.equal(calls.length,1)
      assert.ok(release)
      release()
      assert.equal((await (await page.request.get(base+'/api/study')).json()).items.length,0)
    })
    await check('按作业生成草稿，修订、确认、查看旧版，刷新后保留引用和确认状态', async () => {
      await page.getByText(/核对作业要求/).click()
      await expect(page.getByText(/用断言验证平方函数/)).toBeVisible()
      mode = 'invalid'
      await click('✦ 生成作业草稿')
      await expect(page.getByRole('alert')).toContainText('未返回有效')
      mode = 'normal'
      await click('重新生成')
      await expect(page.locator('.draft-text')).toContainText('用正数和负数')
      await expect(panel).toHaveCount(0)
      assert.ok(calls.at(-1).context.recordId)
      await click('编辑草稿')
      await expect(page.getByRole('button',{name:'✦ 生成作业草稿'})).toBeDisabled()
      await page.getByLabel('编辑作业草稿').fill('新的实现 [S7]')
      await click('保存新版本')
      await expect(page.getByRole('alert')).toContainText('来源编号')
      await page.getByLabel('编辑作业草稿').fill('补充零输入，验证平方函数的边界行为。[S1]')
      await click('保存新版本')
      await expect(page.getByText(/草稿 v2 · 本人修订/)).toBeVisible()
      await click('确认本版草稿')
      await expect(page.getByText(/草稿 v2 · 本人修订 · 已确认/)).toBeVisible()
      await page.reload()
      await expect(page.getByText(/草稿 v2 · 本人修订 · 已确认/)).toBeVisible()
      await page.getByText(/核对来源 ·/).click()
      await expect(page.locator('.sources')).toContainText('用断言验证')
      await page.screenshot({path:'test-results/draft-review.png'})
      const saved = page.waitForEvent('download')
      await click('导出 Markdown ↓')
      assert.match((await saved).suggestedFilename(),/-v2.md$/)
      await page.getByRole('button',{name:/草稿 v1/}).click()
      await expect(page.locator('.draft-text')).toContainText('正数和负数')
      assert.equal(await page.getByRole('button',{name:'确认本版草稿'}).count(),0)
      assert.equal((await (await page.request.get(base+'/api/catalog')).json()).deadlines[0].done,false)
    })
    await check('保存大纲，完成两次模拟练习并按历史答卷核对逐题解析', async () => {
      await click('备考练习')
      await page.getByPlaceholder(/第 3 章/).fill('单元测试')
      await click('生成大纲')
      await expect(panel).toHaveCount(0)
      await expect(page.locator('.detail-pane')).toContainText('正数、负数与零')
      await click('✦ 生成模拟卷')
      await expect(page.getByRole('heading',{name:paper.title})).toBeVisible()
      assert.match(calls.at(-1).question, /单元测试/)
      await expect(panel).toHaveCount(0)
      const submit = page.getByRole('button',{name:'交卷并查看解析'})
      await expect(submit).toBeDisabled()
      await expect(page.getByText(/零的平方应为零/)).toHaveCount(0)
      await page.getByRole('radio',{name:'A. 9',exact:true}).check()
      await expect(page.getByRole('button',{name:'生成大纲'})).toBeDisabled()
      await expect(page.getByRole('button',{name:/复习大纲/})).toBeDisabled()
      await page.getByRole('radio',{name:/A. square/}).check()
      await page.screenshot({path:'test-results/practice-paper.png'})
      await submit.click()
      await expect(page.locator('.score')).toContainText('50 分')
      await expect(page.getByText(/零的平方应为零/)).toBeVisible()
      await click('重新练习')
      await page.getByRole('radio',{name:'A. 9',exact:true}).check()
      await page.getByRole('radio',{name:/B. square/}).check()
      await submit.click()
      await expect(page.locator('.score')).toContainText('100 分')
      await page.reload()
      await page.getByLabel('历史答卷').selectOption({index:1})
      await expect(page.locator('.score')).toContainText('50 分')
      await page.setViewportSize({width:390,height:844})
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
      await page.locator('.detail-pane').evaluate(el => el.scrollIntoView())
      await page.screenshot({path:'test-results/practice-mobile.png'})
      await page.getByRole('button',{name:/复习大纲/}).click()
      await expect(page.locator('.detail-pane')).toContainText('正数、负数与零')
      await page.setViewportSize({width:1280,height:900})
      await click('课程看板')
      await expect(page.getByLabel('按课程筛选')).toHaveValue('all')
      assert.deepEqual(errors,[])
    })
  } catch (error) {
    await page.screenshot({path:'test-results/study-failure.png',fullPage:true})
    throw error
  } finally { release?.(); model.close(); await page.close() }
}
