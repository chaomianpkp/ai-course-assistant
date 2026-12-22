import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { parseHTML, DOMParser } from 'linkedom';

const load = name => readFileSync(new URL('../browser-extension/' + name, import.meta.url), 'utf8');
const url = 'https://course.pku.edu.cn/courseMain?course_id=_1_1';
const course = `<div id="breadcrumbs"><a href="${url}">示例课程</a></div>
  <div id="courseMenuPalette_contents">
    <a href="/notices?course_id=_1_1">课程通知</a>
    <a href="/assignments?course_id=_1_1">课程作业</a>
    <a href="/content?course_id=_1_1">教学内容</a>
  </div><div id="content"></div>`;

function popup({ html = course, tabUrl = url, response = {}, folders = 0 } = {}) {
  const { document } = parseHTML(load('popup.html'));
  const element = id => document.getElementById(id);
  const actions = {}, imports = [], reads = [];
  for (const id of ['collect', 'send']) {
    element(id).addEventListener = (_, handler) => { actions[id] = handler; };
  }
  const page = vm.createContext({
    document: parseHTML(html).document, location: { href: tabUrl }, URL, DOMParser, AbortSignal,
    fetch: async (url, options) => {
      reads.push(options.method ?? 'GET');
      if (response instanceof Error) throw response;
      const links = Array.from({ length: folders }, (_, i) =>
        `<li><h3><a href="/listContent.jsp?course_id=_1_1&n=${i}">目录</a></h3></li>`).join('');
      const content = url.includes('/notices?')
        ? '<ul id="announcementList"><li id="_3_1"><h3>开课通知</h3></li></ul>'
        : `<ul id="content_listContainer">${url.includes('/content?') ? links : ''}</ul>`;
      return { url, ok: true, text: async () => course + content, ...response };
    }
  });
  const chrome = {
    tabs: { query: async () => [{ id: 1, url: tabUrl }] },
    scripting: { executeScript: async ({ files }) => {
      // Model Chromium returning no result for an uncaught injected exception.
      try { return [{ result: await vm.runInContext(load(files[0]), page) }]; }
      catch { return [{}]; }
    } }
  };
  vm.runInNewContext(load('popup.js'), { document, chrome, AbortSignal, fetch: async (url, options) => {
    imports.push({ url, body: JSON.parse(options.body) });
    return { ok: true, json: async () => ({ inserted: 1, updated: 0, unchanged: 0 }) };
  } });
  return { actions, element, imports, reads, page };
}

for (const [name, options, message] of [
  ['缺少作业入口', { html: course.replace('课程作业', '') }, /缺少「课程作业」/],
  ['登录失效', { html: '<input type="password">' }, /登录已失效/],
  ['未打开教学网', { tabUrl: 'https://example.org/' }, /请先打开已登录/],
  ['跨课程', { html: course.replace('notices?course_id=_1', 'notices?course_id=_2') }, /跨课程/],
  ['HTTP 错误', { response: { ok: false, status: 403 } }, /HTTP 403/],
  ['断网', { response: new TypeError('Failed to fetch') }, /检查网络/],
  ['超时', { response: new DOMException('Timeout', 'TimeoutError') }, /读取超时/],
  ['根目录加 30 个子目录', { folders: 30 }, /超过30页/]
]) {
  test('采集失败显示具体原因并禁止导入：' + name, async () => {
    const { actions, element, imports, reads } = popup(options);
    await actions.collect();
    assert.match(element('error').textContent, message);
    assert.equal(element('send').disabled, true);
    assert.equal(imports.length, 0);
    assert.ok(reads.every(method => method === 'GET'));
  });
}

test('30 页以内先预览再确认，重新采集失败后不能复用旧结果', async () => {
  const { actions, element, imports, reads, page } = popup({ folders: 29 });
  await actions.collect();
  assert.match(element('status').textContent, /通知 1 条\n作业 0 项\n课件目录 0 项/);
  assert.equal(element('send').disabled, false);
  assert.equal(imports.length, 0);
  element('key').value = 'example';
  await actions.send();
  assert.equal(imports[0].url, 'http://127.0.0.1:8765/api/blackboard/imports');
  assert.equal(imports[0].body.materials[0].title, '开课通知');
  assert.equal(imports[0].body.collection.sections.notices.count, 1);
  assert.ok(reads.every(method => method === 'GET'));
  page.document.querySelector('#courseMenuPalette_contents a').remove();
  await actions.collect();
  assert.equal(element('send').disabled, true);
  await actions.send();
  assert.equal(imports.length, 1);
});

test('only the popup posts file bytes and receives the pairing code', async () => {
  const {document}=parseHTML(load('popup.html'));
  const calls=[], uploads=[];
  const chrome={scripting:{executeScript:async ({func,args})=>{
    calls.push([func.name,args]);
    const result=func.name==='readCourseFile' ? {ok:true,filename:'test.pdf',typed:'application/pdf',size:3}
      : args[2] ? 'YWJj' : null;
    return [{result}];
  }}};
  const context=vm.createContext({document,chrome,Blob,AbortSignal,atob,crypto:{randomUUID:()=> 'sample'},
    fetch:async (url,options)=>{uploads.push({url,options});return {ok:true}}});
  vm.runInContext(load('popup.js'),context);
  const file={url:'https://course.pku.edu.cn/bbcswebdav/file',recordId:'r',title:'附件'};
  assert.ok((await context.saveCourseFile(1,file,'test-key',8775)).ok);
  assert.equal(JSON.stringify(calls).includes('test-key'),false);
  assert.equal(calls.at(-1)[1][2],0);
  assert.equal(uploads[0].url,'http://127.0.0.1:8775/api/records/r/files');
  assert.equal(uploads[0].options.headers['X-Keji-Key'],'test-key');
  assert.equal(await uploads[0].options.body.text(),'abc');
});
