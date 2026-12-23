const byId = id => document.getElementById(id);
const portInput = byId('port'), manual = byId('manual'), keyInput = byId('key');
const collect = byId('collect'), send = byId('send'), status = byId('status'), error = byId('error');
const destination = byId('destination'), retry = byId('retry');
let bundle = null, sourceTabId = null, connected = null;
function materialsLink(port) {
  byId('materials').href = Number.isInteger(port) && port >= 1024 && port <= 65535
    ? 'http://127.0.0.1:' + port + '/materials' : '#';
}
portInput.addEventListener('input', () => materialsLink(Number(portInput.value)));

// Runs only in the isolated world of an open local 课迹 tab. No connector
// is requested during discovery. Recheck the student around the key request.
async function readStudent(origin, expected) {
  if (location.origin !== origin || location.hostname !== '127.0.0.1') return null;
  const account = document.querySelector('[data-keji-import]');
  const id = account?.dataset.kejiImport, email = account?.textContent.trim();
  if (!id || !email) return null;
  if (!expected) return {id, email};
  if (expected.id !== id || expected.email !== email) return null;
  const get = async path => {
    const response = await fetch(path, {redirect:'error', cache:'no-store', signal:AbortSignal.timeout(5000)});
    return response.ok ? response.json() : null;
  };
  const matches = async () => {
    const user = (await get('/api/auth/me'))?.user;
    return user && !user.isAdmin && String(user.id) === id && user.email === email;
  };
  if (!await matches()) return null;
  const key = (await get('/api/connector'))?.pairingCode;
  return key && await matches() ? key : null;
}

async function localStudent(tab, expected = null) {
  const [frame] = await chrome.scripting.executeScript({
    target:{tabId:tab.id}, world:'ISOLATED', func:readStudent, args:[tab.origin, expected],
  });
  return frame?.result;
}

async function connect() {
  connected = null;
  retry.disabled = true;
  send.disabled = true;
  destination.textContent = '正在查找已登录的课迹…';
  const matches = new Map();
  try {
    const tabs = await chrome.tabs.query({url:'http://127.0.0.1/*', title:'* · 课迹'});
    for (const tab of tabs) {
      const {origin, port, hostname, protocol} = new URL(tab.url);
      if (hostname !== '127.0.0.1' || protocol !== 'http:' || Number(port) < 1024 || matches.has(origin)) continue;
      const target = {id:tab.id, origin, port:Number(port)};
      const student = await localStudent(target).catch(() => null);
      if (student) matches.set(origin, {...target, student});
    }
  } catch { /* Manual pairing stays available when site access is blocked. */ }
  if (matches.size === 1) {
    connected = matches.values().next().value;
    destination.textContent = '导入到 ' + connected.student.email + ' · 本机 ' + connected.port;
    portInput.value = String(connected.port);
    materialsLink(connected.port);
    manual.open = false;
    keyInput.value = '';
  } else {
    destination.textContent = matches.size ? '检测到多个课迹服务，请手动选择目标端口和连接码。'
      : '请在同一浏览器用 127.0.0.1 打开课迹，登录后点「重新连接课迹」，或手动连接。';
  }
  retry.hidden = !!connected;
  retry.disabled = false;
  send.disabled = !bundle;
}

async function credentials() {
  if (connected && !manual.open) {
    const key = await localStudent(connected, connected.student).catch(() => null);
    if (!key) {
      retry.hidden = false;
      throw new Error('课迹页面已关闭或账号发生变化，请重新连接并核对账号。');
    }
    return {key, port:connected.port};
  }
  const key = keyInput.value.trim();
  if (!key) {
    manual.open = true;
    throw new Error('请先连接课迹，或粘贴资料页的连接码。');
  }
  const port = Number(portInput.value);
  if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error('本机端口无效');
  return {key, port};
}
retry.addEventListener('click', async () => {
  error.textContent = '';
  await connect();
});
manual.addEventListener('toggle', () => {
  destination.hidden = manual.open && !!connected;
  materialsLink(!manual.open && connected ? connected.port : Number(portInput.value));
});

collect.addEventListener('click',collectCourse);
async function collectCourse() {
  bundle=null;send.disabled=true;collect.disabled=true;error.textContent='';status.textContent='正在读取当前课程…';
  try {
    const tab = sourceTabId == null ? (await chrome.tabs.query({active:true,currentWindow:true}))[0] : await chrome.tabs.get(sourceTabId);
    sourceTabId=tab?.id;
    if(!tab?.url?.startsWith('https://course.pku.edu.cn/'))throw new Error('请先打开已登录的北大教学网课程页面');
    await chrome.scripting.executeScript({target:{tabId:tab.id},files:['parser.js']});
    await chrome.scripting.executeScript({target:{tabId:tab.id},files:['recordings.js']});
    const results=await chrome.scripting.executeScript({target:{tabId:tab.id},files:['collector.js']});
    const result=results[0]?.result;
    if(result?.collectionError)throw new Error(result.collectionError);
    if(!result?.collection)throw new Error('采集脚本未返回完整结果，请刷新课程页后重试');
    bundle=result;
    const sections=bundle.collection.sections;
    const recordings=bundle.collection.recordings;
    const conflicts=bundle.materials.filter(x=>x.dueInfo?.conflict).length;
    const unknown=bundle.materials.filter(x=>x.category==='作业要求'&&!x.dueInfo?.due).length;
    status.textContent=`${bundle.course.name}\n通知 ${sections.notices.count} 条\n作业 ${sections.assignments.count} 项\n课件目录 ${sections.courseware.count} 项\n课表 ${bundle.schedules?.length || 0} 项${bundle.schedules?.length ? '' : '（未识别，待补充）'}\n截止冲突 ${conflicts} 项，截止待确认 ${unknown} 项\n已提交或已评分 ${bundle.materials.filter(x=>['submitted','graded'].includes(x.submissionStatus)).length} 项\n${bundle.warning||''}来源：course.pku.edu.cn\n采集完成，尚未导入。`;
    if(recordings) status.textContent += `\n课堂实录 ${recordings.length} 讲（仅同步目录）`;
    send.disabled=retry.disabled;
  }catch(e){status.textContent='采集未完成，本次未导入';error.textContent=e.message;}
  finally{collect.disabled=false;}
}
send.addEventListener('click',async()=>{
  if(!bundle)return;
  collect.disabled = send.disabled = retry.disabled = true;
  byId('connection').hidden = true;
  error.textContent='';
  try {
    const {key,port}=await credentials();
    materialsLink(port);
    const response=await fetch('http://127.0.0.1:'+port+'/api/blackboard/imports',{method:'POST',redirect:'error',headers:{'Content-Type':'application/json','X-Keji-Key':key},body:JSON.stringify(bundle),signal:AbortSignal.timeout(15000)});
    const body=await response.json();if(!response.ok)throw new Error(body.error||'导入失败');
    const jobs=[];
    for(const material of bundle.materials||[]){
      const saved=(body.materials||[]).find(row=>row.source?.url===material.source?.url&&(row.source?.locator||'')===(material.source?.locator||''));
      if(!saved)continue;
      for(const file of material.attachments||[])jobs.push({recordId:saved.id,url:file.url,title:file.title});
    }
    bundle = null;
    keyInput.value = '';
    let savedCount=0,skipped=0;
    const reasons={};
    const note=(reason)=>{skipped++;reasons[reason]=(reasons[reason]||0)+1;};
    if(!jobs.length){
      status.textContent=`已导入：新增 ${body.inserted}，更新 ${body.updated}，未变化 ${body.unchanged}。\n本次采集没有附件。回到课迹即可查看。`;
      return;
    }
    if(!sourceTabId){
      status.textContent=`已导入：新增 ${body.inserted}，更新 ${body.updated}，未变化 ${body.unchanged}。\n${jobs.length} 个附件仍只是链接：找不到刚才的课程页，请重新采集后再确认导入。`;
      return;
    }
    for(let index=0;index<jobs.length;index++){
      const job=jobs[index];
      if(isMp4Name(job.title)||isMp4Name(job.url)){note('视频已跳过');continue;}
      status.textContent=`目录已导入。正在保存第 ${index+1}/${jobs.length} 个：${job.title||'课件'}\n可切换标签，请保留导入页和课程页。`;
      try{
        const payload=await saveCourseFile(sourceTabId,job,key,port);
        if(payload?.ok)savedCount++;
        else note(payload?.reason||'没有保存');
      }catch{note('下载中断');}
    }
    const reasonLine=Object.entries(reasons).map(([reason,count])=>`${count} 个${reason}`).join('；');
    status.textContent=`已导入：新增 ${body.inserted}，更新 ${body.updated}，未变化 ${body.unchanged}。\n已写入资料 ${savedCount} 个，跳过 ${skipped} 个。${reasonLine?`\n${reasonLine}`:''}\n回到课迹资料页即可查看。`;
  } catch(e) {
    error.textContent=e.message==='Failed to fetch'?'无法连接本机课迹，请先启动本地服务。':e.message;
    byId('connection').hidden=false;
    retry.hidden=false;
  } finally {
    collect.disabled = send.disabled = retry.disabled = false;
    if (!bundle) {
      send.hidden = collect.hidden = true;
      byId('hint').textContent='导入结束，可以关闭此标签页。';
    }
  }
});

function isMp4Name(value) {
  const path = (value || '').split(/[?#]/)[0];
  return /\.mp4$/i.test(path);
}

// Runs in the isolated world. Only this part needs the teaching site's session.
async function readCourseFile(url, title, token) {
  const source = new URL(url);
  if (location.origin !== 'https://course.pku.edu.cn' || source.origin !== location.origin ||
      !/^\/(?:bbcswebdav|courses)\//.test(source.pathname)) return {ok:false, reason:'非教学网附件'};
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 120000);
  try {
    const response = await fetch(url, {credentials: 'same-origin', signal: controller.signal});
    if (!response.ok) return {ok: false, reason: '教学网没有返回文件'};
    if (response.url && new URL(response.url).origin !== 'https://course.pku.edu.cn') return {ok:false,reason:'附件跳转到其他站点'};
    if (/text\/html/i.test(response.headers.get('content-type') || '')) return {ok:false,reason:'返回登录页或网页'};
    if (Number(response.headers.get('content-length')) > 256*1024*1024) return {ok:false,reason:'超过 256 MiB'};
    const disposition = response.headers.get('content-disposition') || '';
    const typed = (response.headers.get('content-type') || '').split(';')[0].trim();
    let named = '';
    const star = /filename\*=(?:UTF-8'')?([^;]+)/i.exec(disposition);
    if (star) {
      try { named = decodeURIComponent(star[1].trim().replace(/^"|"$/g, '')); } catch { named = ''; }
    }
    if (!named) {
      const plain = /filename="?([^";]+)"?/i.exec(disposition);
      if (plain) named = plain[1];
    }
    let filename = (named || title || '课件').replace(/[\\/:*?"<>|\r\n]/g, '_').trim().slice(0, 170);
    if (!filename) filename = '课件';
    const looksLikeMp4 = (value) => /\.mp4$/i.test((value || '').split(/[?#]/)[0]);
    if (typed === 'video/mp4' || looksLikeMp4(filename) || looksLikeMp4(url)) {
      return {ok: false, reason: '视频已跳过'};
    }
    const buffer = await response.arrayBuffer();
    if (!buffer.byteLength) return {ok: false, reason: '文件是空的'};
    if (buffer.byteLength > 256 * 1024 * 1024) return {ok: false, reason: '超过 256 MiB'};
    if (buffer.byteLength > 11 && String.fromCharCode(...new Uint8Array(buffer.slice(4, 8))) === 'ftyp') {
      return {ok: false, reason: '视频已跳过'};
    }
    globalThis.__kejiFile = {token, blob: new Blob([buffer])};
    setTimeout(() => {
      if (globalThis.__kejiFile?.token === token) delete globalThis.__kejiFile;
    }, 180000);
    return {ok:true, filename, typed, size:buffer.byteLength};
  } catch {
    return {ok: false, reason: '下载中断'};
  } finally {
    clearTimeout(timer);
  }
}

async function fileChunk(token, offset, length) {
  const pending = globalThis.__kejiFile;
  if (pending?.token !== token) return null;
  if (!length) {
    delete globalThis.__kejiFile;
    return null;
  }
  return new Promise(resolve => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.onerror = () => resolve(null);
    reader.readAsDataURL(pending.blob.slice(offset, offset + length));
  });
}

// The popup alone knows the connector key and talks to the loopback server.
async function saveCourseFile(tabId, {url, title, recordId}, key, port) {
  const token = crypto.randomUUID();
  const run = async (func, ...args) => {
    const [result] = await chrome.scripting.executeScript({target:{tabId}, world:'ISOLATED', func, args});
    return result?.result;
  };
  const info = await run(readCourseFile, url, title, token);
  if (!info?.ok) return info;
  const {filename, typed, size} = info;
  const parts = [];
  const step = 3 * 1024 * 1024;
  try {
    for (let offset = 0; offset < size; offset += step) {
      const data = await run(fileChunk, token, offset, step);
      if (!data) return {ok:false, reason:'附件传输中断'};
      parts.push(Uint8Array.fromBase64 ? Uint8Array.fromBase64(data) : Uint8Array.from(atob(data), c => c.charCodeAt(0)));
    }
  } finally {
    await run(fileChunk, token, 0, 0).catch(() => {});
  }
  const buffer = new Blob(parts);
  if (buffer.size !== size) return {ok:false, reason:'附件长度不符'};
  const headers = {
    'Content-Type': 'application/octet-stream',
    'X-Keji-Key': key,
    'X-Keji-Filename': encodeURIComponent(filename),
    'X-Keji-Type': typed,
  };
  if (url.length <= 1800 && !/[\r\n]/.test(url)) headers['X-Keji-Source'] = url;
  const saved = await fetch('http://127.0.0.1:'+port+'/api/records/' + recordId + '/files', {
    method: 'POST', redirect:'error', headers, body: buffer, signal: AbortSignal.timeout(180000),
  });
  if (!saved.ok) {
    let reason = '课迹没有收下这个文件';
    try { reason = (await saved.json()).error || reason; } catch { /* 保留上面的原因 */ }
    return {ok: false, reason};
  }
  return {ok: true};
}

// Only offer the transfer for a page just opened from the local replay view.
// activeTab is renewed by the student when the player changes origin.
async function offerRecording() {
  const [tab] = await chrome.tabs.query({ active:true, currentWindow:true })
  if (!tab?.url) return
  const here = new URL(tab.url)
  const course = here.origin === 'https://course.pku.edu.cn' &&
    here.pathname === '/webapps/bb-streammedia-hqy-BBLEARN/videoList.action' && here.hash === '#keji-recording'
  const player = here.origin === 'https://onlineroomse.pku.edu.cn' && here.pathname === '/player'
  const viewer = here.origin === 'https://course.pku.edu.cn' &&
    here.pathname === '/webapps/bb-streammedia-hqy-BBLEARN/playVideo.action'
  const target = {tabId:tab.id}
  let available = false
  if (player || viewer) {
    collect.hidden = true
    send.hidden = true
    document.getElementById('intro').hidden = true
    byId('connection').hidden = byId('hint').hidden = true
    byId('heading').textContent = '课堂实录'
    status.textContent = '正在检查当前播放页…'
    await chrome.scripting.executeScript({target,files:['vendor/pku-art/hls.js','transfer.js']})
    const [check] = await chrome.scripting.executeScript({target, func: () => globalThis.KejiPlayerCheck()})
    if (check.result.busy) {
      status.textContent = check.result.text
      watchDownload(target)
      return
    }
    status.textContent = '回放检查（未下载）\n' + check.result.text
    available = check.result.hls || check.result.direct
    const save = document.getElementById('save')
    save.hidden = !check.result.hls
    save.onclick = async () => {
      save.disabled = true
      document.getElementById('acquire').disabled = true
      const timer = watchDownload(target)
      const [result] = await chrome.scripting.executeScript({target, func: () => globalThis.KejiSaveReplay()}).catch(() => [])
      clearInterval(timer)
      status.textContent = result?.result || '下载中断，请重新打开本讲。'
      save.disabled = document.getElementById('acquire').disabled = false
    }
    if (viewer && check.result.open) {
      const open = document.createElement('button')
      open.textContent = '单独打开北大播放器'
      open.onclick = async () => {
        open.disabled = true
        const [result] = await chrome.scripting.executeScript({target, func: () => globalThis.KejiOpenPlayer()}).catch(() => [])
        if (!result?.result) {
          status.textContent = '未能打开播放器，请从课堂实录列表重新进入。'
          open.disabled = false
        } else window.close()
      }
      status.after(open)
    }
  }
  if ((!course && !player) || tab.openerTabId == null) return
  const opener = await chrome.tabs.get(tab.openerTabId)
  if (!opener.url) return
  const local = new URL(opener.url)
  if (local.protocol !== 'http:' || local.hostname !== '127.0.0.1' || local.pathname !== '/replay') return
  const button = document.getElementById('acquire')
  const info = document.getElementById('transfer')
  document.getElementById('recording').hidden = false
  document.getElementById('lesson').textContent = '仅向 ' + local.origin + ' 传送所选一讲。' +
    (course ? '若转到北大播放器，请在那里再次点击插件授权。' : '下载时请保持播放器和课迹两个标签打开。')
  if (player) {
    button.textContent = '下载并交给课迹转写'
    button.disabled = !available
  }
  button.onclick = async () => {
    const save = document.getElementById('save')
    button.disabled = save.disabled = true
    info.textContent = '正在获取本讲。可关闭此弹窗，在课迹查看进度或取消。'
    try {
      await chrome.scripting.executeScript({target, files:['recordings.js','vendor/pku-art/hls.js','transfer.js']})
      const [result] = await chrome.scripting.executeScript({target,
        func: origin => globalThis.KejiTransfer(origin), args:[local.origin]})
      info.textContent = result?.result || '请返回课迹查看状态。'
    } catch {
      info.textContent = '无法连接回放，请回到课迹重新选讲。'
    } finally { button.disabled = save.disabled = false }
  }
}

// The download runs in the player tab, so reopening the popup can still show its progress.
function watchDownload(target) {
  const timer = setInterval(async () => {
    const [check] = await chrome.scripting.executeScript({target, func: () => globalThis.KejiPlayerCheck()}).catch(() => [])
    if (check?.result?.busy) status.textContent = check.result.text
    else clearInterval(timer)
  }, 1000)
  return timer
}
// The action popup is short-lived. Keep the preview and transfers in an
// extension tab, linked to the original course through Chrome's opener ID.
async function start() {
  if (location.search === '?import') {
    document.body.classList.add('import-page');
    byId('intro').textContent = '核对课程和课迹账号后再确认。课件和附件将保存到本机，回放只同步目录。';
    collect.textContent = '重新采集';
    sourceTabId = (await chrome.tabs.getCurrent())?.openerTabId;
    if (sourceTabId == null) throw new Error('找不到课程页，请回到教学网课程页重新点击助手。');
    await Promise.all([connect(), collectCourse()]);
    return;
  }
  const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
  if (tab?.url?.startsWith('https://course.pku.edu.cn/')) {
    const here = new URL(tab.url);
    if (!here.pathname.endsWith('/playVideo.action') && here.hash !== '#keji-recording') {
      await chrome.tabs.create({openerTabId:tab.id, url:chrome.runtime.getURL('popup.html?import')});
      return;
    }
  }
  byId('connection').hidden = byId('hint').hidden = true;
  collect.hidden = send.hidden = true;
  status.textContent = '进入要导入的课程，再点一次助手。';
  await offerRecording();
}
if (globalThis.chrome?.runtime?.getURL) start().catch(e => { error.textContent = e.message; });
