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
    tabs: { query: async () => [{ id: 1, url: tabUrl }], get: async id => ({id, url:tabUrl}) },
    scripting: { executeScript: async ({ files }) => {
      // Model Chromium returning no result for an uncaught injected exception.
      try { return [{ result: await vm.runInContext(load(files[0]), page) }]; }
      catch { return [{}]; }
    } }
  };
  const context = vm.createContext({ document, chrome, URL, AbortSignal, fetch: async (url, options) => {
    imports.push({ url, body: JSON.parse(options.body), headers:options.headers });
    return { ok: true, json: async () => ({ inserted: 1, updated: 0, unchanged: 0 }) };
  } });
  vm.runInContext(load('popup.js'), context);
  return { actions, element, imports, reads, page, context };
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

function pairedPopup(ports = [8788]) {
  const fixture = popup();
  const {context} = fixture;
  const calls = [], opened = [];
  const student = {id:'user1', email:'student@example.edu'};
  const local = vm.createContext({
    document:parseHTML('<strong data-keji-import="user1">student@example.edu</strong>').document,
    AbortSignal, fetch: async path => {
      calls.push(path);
      return {ok:true, json:async () => path === '/api/connector' ? {pairingCode:'local-test-key'} : {user:student}};
    },
  });
  const {tabs, scripting} = context.chrome;
  context.location = {search:''};
  context.chrome.runtime = {getURL:path => path};
  tabs.getCurrent = async () => ({openerTabId:1});
  tabs.create = async options => opened.push(options);
  tabs.query = async options => options.active ? [{id:1,url}]
    : ports.map((port,i) => ({id:i+2, url:'http://127.0.0.1:'+port+'/materials'}));
  const inject = scripting.executeScript;
  scripting.executeScript = async request => {
    if (request.target.tabId === 1) {
      assert.ok(request.files);
      return inject(request);
    }
    assert.equal(request.world,'ISOLATED');
    local.location = new URL('http://127.0.0.1:' + ports[request.target.tabId-2]);
    const read = vm.runInContext('(' + request.func.toString() + ')',local);
    return [{result:await read(...request.args)}];
  };
  return {...fixture,student,calls,opened};
}

test('点助手打开独立导入页，自动预览并去重本机标签，确认后才取码并导入', async () => {
  const {context, opened, actions, element, imports, calls} = pairedPopup([8788,8788]);
  await context.start();
  assert.equal(opened[0].url, 'popup.html?import');
  assert.equal(opened[0].openerTabId, 1);
  context.location.search = '?import';
  await context.start();
  assert.match(element('destination').textContent, /student@example.edu.*8788/);
  assert.match(element('status').textContent, /示例课程/);
  assert.equal(element('send').disabled, false);
  assert.equal(imports.length, 0);
  assert.deepEqual(calls, []);
  await actions.send();
  assert.deepEqual(calls, ['/api/auth/me','/api/connector','/api/auth/me']);
  assert.equal(imports[0].headers['X-Keji-Key'], 'local-test-key');
  assert.equal(imports[0].url, 'http://127.0.0.1:8788/api/blackboard/imports');
  assert.equal(element('key').value,'');
  assert.equal(element('send').hidden,true);
});

test('预览后登录账号改变，拒绝将课程提交给其他学生', async () => {
  const {context, student, actions, element, imports, calls} = pairedPopup();
  await context.connect();
  await actions.collect();
  student.id = 'other';
  await actions.send();
  assert.equal(imports.length,0);
  assert.deepEqual(calls,['/api/auth/me']);
  assert.match(element('error').textContent,/账号发生变化/);
  assert.equal(element('retry').hidden,false);
  student.id = 'user1';
  await context.connect();
  await actions.send();
  assert.equal(imports.length,1);
});

test('多个本机服务不猜目标，未连接时可手动指定端口和连接码', async () => {
  const {context, actions, element, imports, calls} = pairedPopup([8788,8789]);
  await context.connect();
  await actions.collect();
  assert.match(element('destination').textContent,/多个课迹服务/);
  await actions.send();
  assert.equal(imports.length,0);
  element('key').value = 'manual-test';
  element('port').value = '8789';
  await actions.send();
  assert.deepEqual(calls,[]);
  assert.equal(imports[0].url,'http://127.0.0.1:8789/api/blackboard/imports');
  assert.equal(imports[0].headers['X-Keji-Key'],'manual-test');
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

function recordingPage(from, to, total, key = '_1_1') {
  const rows = Array.from({ length: to - from + 1 }, (_, i) =>
    `<tr><th>第${i+from}讲</th><td>2026-11-11 13:00:00</td><td>教师</td>
    <td><a href="/webapps/bb-streammedia-hqy-BBLEARN/playVideo.action?token=temporary">观看</a></td></tr>`)
  return `<div id="breadcrumbs"><a href="/courseMain?course_id=${key}">测试课程</a></div>
    <div id="content"><table><tr><th>名称</th><th>时间</th><th>教师</th><th>操作</th></tr>
    ${rows.join('')}</table>显示 ${total} 项的 ${from} 到 ${to}</div>`
}

test('课堂实录分两页只读目录，选讲时重新匹配，链接不进入快照', async () => {
  const calls = []
  const context = vm.createContext({URL, DOMParser, AbortSignal, fetch: async url => {
    calls.push(url)
    // Without a start index the server can return the previously read last page.
    return {ok:true, url, text: async () => new URL(url).searchParams.get('startIndex') === '0'
      ? recordingPage(1,25,28) : recordingPage(26,28,28)}
  }})
  vm.runInContext(load('recordings.js'), context)
  const items = await context.KejiRecordings.catalog('_1_1')
  assert.equal(items.length, 28)
  assert.equal(calls.length, 2)
  assert.equal(items[27].title, '第28讲')
  assert.doesNotMatch(JSON.stringify(items), /token|教师|http/)
  assert.match((await context.KejiRecordings.catalog('_1_1',items[27])).pathname, /playVideo.action$/)
  assert.deepEqual(calls.map(url => new URL(url).searchParams.get('startIndex')), ['0','25','0','25'])
  assert.ok(calls.every(url => url.includes('/videoList.action?')))
  await assert.rejects(context.KejiRecordings.catalog('_1_1',{title:'第29讲'}), /不在当前目录/)
})

test('课堂实录分页尾号不与页码连读，分页实际缺行仍拒绝同步', () => {
  const context = vm.createContext({ URL })
  vm.runInContext(load('recordings.js'), context)
  const parse = html => context.KejiRecordings.parsePage(parseHTML(html).document, '_1_1', 0)
  const html = recordingPage(1,25,28).replace('到 25', '到 <b>25</b><a>1</a> <a>2</a>')
  assert.equal(parse(html).total, 28)
  assert.throws(() => parse(html.replace('<b>25</b>', '<b>26</b>')), /分页显示/)
})

test('课堂实录只采集可见名称和唯一时间，忽略隐藏菜单和脚本', () => {
  const context = vm.createContext({ URL })
  vm.runInContext(load('recordings.js'), context)
  const parse = html => context.KejiRecordings.parsePage(parseHTML(html).document, '_1_1', 0)
  const html = recordingPage(1,1,1)
    .replace('第1讲', '第1讲<span class="hideme">菜单</span><script>隐藏文本</script>')
    .replace('13:00:00', '13:00:00（北京时间）<span hidden>2026-01-01 01:01:01</span>')
  const [row] = parse(html).rows
  assert.equal(row.title, '第1讲')
  assert.equal(row.time, '2026-11-11 13:00:00')
  assert.throws(() => parse(html.replace('（北京时间）', ' 到 2026-11-11 15:00:00')), /时间不明确/)
})

test('单独打开只使用观看页新返回的唯一北大入口，检查不返回播放地址', async () => {
  const location = new URL('https://course.pku.edu.cn/webapps/bb-streammedia-hqy-BBLEARN/playVideo.action')
  const entry = 'https://yjapise.pku.edu.cn/casapi/index.php'
  const frame = url => `<iframe src="${url}"></iframe>`
  const {document} = parseHTML(frame(entry+'?test=old'))
  const visits = []
  location.assign = url => visits.push(url)
  let html = frame(entry+'?test=new')
  const context = vm.createContext({ location, document, URL, DOMParser, AbortSignal, fetch:async (url, options) => {
    assert.equal(url, location.href)
    assert.equal(options.redirect, 'error')
    return {ok:true, text:async () => html}
  }})
  vm.runInContext(load('transfer.js'), context)
  const check = context.KejiPlayerCheck()
  assert.equal(check.open, true)
  assert.doesNotMatch(JSON.stringify(check), /http|test=/)
  assert.equal(await context.KejiOpenPlayer(), true)
  for (html of [html + html, frame(entry+'x'), frame('https://example.org/player')]) {
    assert.equal(await context.KejiOpenPlayer(), false)
  }
  assert.deepEqual(visits, [entry+'?test=new'])
})

test('媒体检查只读页面，区分 blob、分段播放、跨站媒体和普通下载链接', () => {
  const location = new URL('https://onlineroomse.pku.edu.cn/player')
  const context = vm.createContext({ location, URL, CustomEvent: parseHTML('').CustomEvent })
  vm.runInContext(load('transfer.js'), context)
  const check = html => {
    context.document = parseHTML(html).document
    return context.KejiPlayerCheck().text
  }
  assert.match(check('<video src="blob:https://onlineroomse.pku.edu.cn/test"></video>'), /浏览器内媒体/)
  assert.match(check('<video src="/video.m3u8?test=1"></video>'), /分段播放列表/)
  assert.match(check('<video src="https://example.org/media.mp4"></video>'), /跨站媒体/)
  assert.match(check('<a href="/app">下载客户端</a>'), /刷新播放器页面/)
  assert.match(check('<a href="/media.mp4">下载视频</a>'), /同站媒体/)
})

test('课堂实录拒绝跨课、缺页、跨站播放和无法识别的空目录', async () => {
  const context = vm.createContext({ URL, DOMParser, AbortSignal })
  vm.runInContext(load('recordings.js'), context)
  const { parsePage } = context.KejiRecordings
  for (const html of [recordingPage(1,1,1,'_2_1'), recordingPage(26,28,28),
    recordingPage(1,1,1).replace('/webapps/', 'https://example.org/webapps/'),course]) {
    assert.throws(() => parsePage(parseHTML(html).document, '_1_1', 0))
  }
  const html = course.replace('课程通知</a>', '课程通知</a><a href="/link?course_id=_1_1">课堂实录</a>')
  const {actions,imports,element} = popup({html})
  await actions.collect()
  assert.match(element('status').textContent, /未能完整读取/)
  element('key').value='test'
  await actions.send()
  assert.equal(imports[0].body.collection.recordings,undefined)
})

test('按需获取按钮只在课迹打开的教学网实录或北大播放器标签展示', async () => {
  const {document} = parseHTML(load('popup.html'))
  let opener = 'https://example.org/replay'
  let current = 'https://course.pku.edu.cn/webapps/bb-streammedia-hqy-BBLEARN/videoList.action?course_id=_1_1#keji-recording'
  const chrome = { tabs:{query:async () => [{url:current,id:8,openerTabId:7}]},
    scripting:{executeScript:async () => [{result:{text:'浏览器内媒体（blob）'}}]} }
  const context=vm.createContext({ document, chrome, URL, setInterval:() => 1, clearInterval() {} })
  vm.runInContext(load('popup.js'), context)
  chrome.tabs.get = async () => ({url:opener})
  const section = document.getElementById('recording')
  await context.offerRecording()
  assert.ok(section.hidden)
  opener = 'http://127.0.0.1:8777/replay?id=demo'
  await context.offerRecording()
  assert.equal(section.hidden,false)
  section.hidden=true
  current='https://example.org/player'
  await context.offerRecording()
  assert.ok(section.hidden)
  current='https://onlineroomse.pku.edu.cn/player'
  await context.offerRecording()
  assert.equal(section.hidden,false)
  assert.match(document.getElementById('status').textContent,/未下载/)
  const acquire = document.getElementById('acquire')
  const save = document.getElementById('save')
  assert.equal(acquire.disabled, true)
  assert.ok(save.hidden)
  chrome.scripting.executeScript = async () => [{result:{text:'已识别',hls:true}}]
  await context.offerRecording()
  assert.equal(acquire.disabled, false)
  assert.equal(save.hidden, false)
  const calls = []
  chrome.scripting.executeScript = async options => { calls.push(options); return [{result:'OK'}] }
  await acquire.onclick()
  assert.ok(calls[0].files.includes('vendor/pku-art/hls.js'))
  assert.deepEqual([...calls[1].args], ['http://127.0.0.1:8777'])
  await save.onclick()
  assert.equal(document.getElementById('status').textContent, 'OK')
})

function player(response) {
  const { document, CustomEvent } = parseHTML('<title>播放器</title>')
  let loaded
  function XMLHttpRequest() {}
  XMLHttpRequest.prototype.send = () => {}
  const location = new URL('https://onlineroomse.pku.edu.cn/player?course_id=1')
  const context = vm.createContext({ document, CustomEvent, URL, location, XMLHttpRequest })
  vm.runInContext(load('playback.js'), context)
  vm.runInContext(load('vendor/pku-art/hls.js'), context)
  vm.runInContext(load('transfer.js'), context)
  const xhr = new XMLHttpRequest()
  Object.assign(xhr, { responseURL:'https://yjapise.pku.edu.cn/get-sub-info-by-auth-data', response,
    addEventListener: (_, handler) => { loaded = handler } })
  xhr.send()
  loaded()
  return context.KejiPlayerCheck()
}
const lessonInfo = preview => JSON.stringify({list:[{title:'课程',sub_title:'第1讲',lecturer_name:'教师',
  sub_content:JSON.stringify({save_playback:{is_m3u8:'yes',contents:[{preview}]}})}]})

test('播放信息只接受北大站点的 HTTPS 地址，检查结果不返回地址', () => {
  const good = player(lessonInfo('https://resourcese.pku.edu.cn/a/index.m3u8?sign=temporary'))
  assert.equal(good.hls, true)
  assert.match(good.text, /课程 - 第1讲 - 教师/)
  assert.doesNotMatch(JSON.stringify(good), /http|sign=/)
  for (const response of [lessonInfo('https://example.org/a.m3u8'), lessonInfo('https://pku.edu.cn.example.org/a.m3u8'),
    lessonInfo('http://resourcese.pku.edu.cn/a.m3u8'), lessonInfo(''), '{"list":[]}', '<html>登录</html>']) {
    const result = player(response)
    assert.ok(!result.hls)
    assert.match(result.text, /刷新播放器页面/)
  }
})

test('扩展常驻范围限定到实录、播放器和本机，统一认证权限可选', () => {
  const manifest = JSON.parse(load('manifest.json'))
  const pages = ['https://course.pku.edu.cn/webapps/bb-streammedia-hqy-BBLEARN/videoList.action*', 'https://onlineroomse.pku.edu.cn/player*']
  assert.deepEqual(manifest.content_scripts.map(s => s.matches), [[pages[1]], pages, ['http://127.0.0.1/*']])
  assert.deepEqual(manifest.host_permissions, ['http://127.0.0.1/*'])
  assert.deepEqual(manifest.optional_host_permissions, ['https://iaaa.pku.edu.cn/*'])
  assert.deepEqual(manifest.permissions, ['activeTab', 'scripting'])
  const pin = readFileSync(new URL('../tools/sync_pku_art.py', import.meta.url), 'utf8').match(/COMMIT = '([0-9a-f]{40})'/)[1]
  assert.ok(load('vendor/pku-art/hls.js').includes(pin))
  assert.match(load('vendor/pku-art/LICENSE'), /GNU GENERAL PUBLIC LICENSE\s+Version 3/)
})

test('自动获取只响应打开本页的本机课迹，且只启动一次', async () => {
  const opener = {}, runs = []
  let receive
  const window = { opener, addEventListener: (_, handler) => { receive = handler } }
  const context = vm.createContext({ window, location:{pathname:'/videoList.action'}, KejiTransfer: origin => runs.push(origin) })
  vm.runInContext(load('auto.js'), context)
  const good = { source:opener, origin:'http://127.0.0.1:8765', data:{type:'keji-start'} }
  for (const bad of [{source:{}}, {origin:'https://example.org'}, {origin:'http://127.0.0.1.example.org:80'},
    {origin:'null'}, {data:{type:'other'}}, {data:null}]) await receive({...good, ...bad})
  assert.deepEqual(runs, [])
  await receive(good)
  await receive(good)
  assert.deepEqual(runs, ['http://127.0.0.1:8765'])
  receive = null
  window.opener = null
  vm.runInContext(load('auto.js'), context)
  assert.equal(receive, null)
})
