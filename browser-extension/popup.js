const portInput = document.getElementById('port');
portInput.addEventListener('input', () => {
  const port = Number(portInput.value);
  document.getElementById('materials').href = Number.isInteger(port) && port >= 1024 && port <= 65535
    ? 'http://127.0.0.1:' + port + '/materials' : '#';
});
let bundle = null, sourceTabId = null;
const collect=document.getElementById('collect'),send=document.getElementById('send'),status=document.getElementById('status'),error=document.getElementById('error');
collect.addEventListener('click',async()=>{
  bundle=null;send.disabled=true;collect.disabled=true;error.textContent='';status.textContent='正在读取当前课程…请保持弹窗打开';
  try {
    const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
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
    send.disabled=false;
  }catch(e){status.textContent='采集未完成，本次未导入';error.textContent=e.message;}
  finally{collect.disabled=false;}
});
send.addEventListener('click',async()=>{
  if(!bundle)return;
  collect.disabled=true;send.disabled=true;error.textContent='';
  try {
    const key=document.getElementById('key').value.trim();
    if(!key)throw new Error('请填写本地课迹资料页显示的连接码');
    const port=Number(document.getElementById('port').value || 8765);
    if(!Number.isInteger(port)||port<1024||port>65535)throw new Error('本机端口无效');
    const response=await fetch('http://127.0.0.1:'+port+'/api/blackboard/imports',{method:'POST',headers:{'Content-Type':'application/json','X-Keji-Key':key},body:JSON.stringify(bundle),signal:AbortSignal.timeout(15000)});
    const body=await response.json();if(!response.ok)throw new Error(body.error||'导入失败');
    const jobs=[];
    for(const material of bundle.materials||[]){
      const saved=(body.materials||[]).find(row=>row.source?.url===material.source?.url&&(row.source?.locator||'')===(material.source?.locator||''));
      if(!saved)continue;
      for(const file of material.attachments||[])jobs.push({recordId:saved.id,url:file.url,title:file.title});
    }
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
      status.textContent=`目录已导入。正在保存第 ${index+1}/${jobs.length} 个：${job.title||'课件'}\n分段传输，请保持弹窗和课程页打开。`;
      try{
        const payload=await saveCourseFile(sourceTabId,job,key,port);
        if(payload?.ok)savedCount++;
        else note(payload?.reason||'没有保存');
      }catch{note('下载中断');}
    }
    const reasonLine=Object.entries(reasons).map(([reason,count])=>`${count} 个${reason}`).join('；');
    status.textContent=`已导入：新增 ${body.inserted}，更新 ${body.updated}，未变化 ${body.unchanged}。\n已写入资料 ${savedCount} 个，跳过 ${skipped} 个。${reasonLine?`\n${reasonLine}`:''}\n回到课迹资料页即可查看。`;
  }catch(e){error.textContent=e.message==='Failed to fetch'?'无法连接本机课迹，请先启动本地服务。':e.message;}
  finally{collect.disabled=false;send.disabled=false;}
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
    method: 'POST', headers, body: buffer, signal: AbortSignal.timeout(180000),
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
    document.querySelectorAll('body > label').forEach(label => { label.hidden = true })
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
if (globalThis.chrome?.tabs?.get) offerRecording().catch(() => {})
