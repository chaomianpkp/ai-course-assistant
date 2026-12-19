let bundle = null, sourceTabId = null;
const collect=document.getElementById('collect'),send=document.getElementById('send'),status=document.getElementById('status'),error=document.getElementById('error');
collect.addEventListener('click',async()=>{
  bundle=null;send.disabled=true;collect.disabled=true;error.textContent='';status.textContent='正在读取当前课程…请保持弹窗打开';
  try {
    const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
    sourceTabId=tab?.id;
    if(!tab?.url?.startsWith('https://course.pku.edu.cn/'))throw new Error('请先打开已登录的北大教学网课程页面');
    await chrome.scripting.executeScript({target:{tabId:tab.id},files:['parser.js']});
    const results=await chrome.scripting.executeScript({target:{tabId:tab.id},files:['collector.js']});
    const result=results[0]?.result;
    if(result?.collectionError)throw new Error(result.collectionError);
    if(!result?.collection)throw new Error('采集脚本未返回完整结果，请刷新课程页后重试');
    bundle=result;
    const sections=bundle.collection.sections;
    const conflicts=bundle.materials.filter(x=>x.dueInfo?.conflict).length;
    const unknown=bundle.materials.filter(x=>x.category==='作业要求'&&!x.dueInfo?.due).length;
    status.textContent=`${bundle.course.name}\n通知 ${sections.notices.count} 条\n作业 ${sections.assignments.count} 项\n课件目录 ${sections.courseware.count} 项\n课表 ${bundle.schedules?.length || 0} 项${bundle.schedules?.length ? '' : '（未识别，待补充）'}\n截止冲突 ${conflicts} 项，截止待确认 ${unknown} 项\n来源：course.pku.edu.cn\n采集完成，尚未导入。`;
    send.disabled=false;
  }catch(e){status.textContent='采集未完成，本次未导入';error.textContent=e.message;}
  finally{collect.disabled=false;}
});
send.addEventListener('click',async()=>{
  if(!bundle)return;
  send.disabled=true;error.textContent='';
  try {
    const key=document.getElementById('key').value.trim();
    if(!key)throw new Error('请填写本地课迹资料页显示的连接码');
    const response=await fetch('http://127.0.0.1:8765/api/blackboard/imports',{method:'POST',headers:{'Content-Type':'application/json','X-Keji-Key':key},body:JSON.stringify(bundle),signal:AbortSignal.timeout(15000)});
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
      status.textContent=`已导入：新增 ${body.inserted}，更新 ${body.updated}，未变化 ${body.unchanged}。\n这条资料没有附件。回到课迹刷新即可查看。`;
      return;
    }
    if(!sourceTabId){
      status.textContent=`已导入：新增 ${body.inserted}，更新 ${body.updated}，未变化 ${body.unchanged}。\n${jobs.length} 个附件仍只是链接：找不到刚才的课程页，请重新采集后再确认导入。`;
      return;
    }
    for(let index=0;index<jobs.length;index++){
      const job=jobs[index];
      if(isMp4Name(job.title)||isMp4Name(job.url)){note('视频已跳过');continue;}
      status.textContent=`目录已导入。正在保存第 ${index+1}/${jobs.length} 个：${job.title||'课件'}\n请保持弹窗和课程页打开。`;
      try{
        const [result]=await chrome.scripting.executeScript({target:{tabId:sourceTabId},world:'ISOLATED',func:saveCourseFile,args:[job.url,job.title||'',job.recordId,key]});
        const payload=result?.result;
        if(payload?.ok)savedCount++;
        else note(payload?.reason||'没有保存');
      }catch{note('下载中断');}
    }
    const reasonLine=Object.entries(reasons).map(([reason,count])=>`${count} 个${reason}`).join('；');
    status.textContent=`已导入：新增 ${body.inserted}，更新 ${body.updated}，未变化 ${body.unchanged}。\n已写入资料 ${savedCount} 个，跳过 ${skipped} 个。${reasonLine?`\n${reasonLine}`:''}\n回到课迹资料页即可查看。`;
  }catch(e){error.textContent=e.message==='Failed to fetch'?'无法连接本机课迹，请先启动本地服务。':e.message;}
  finally{send.disabled=false;}
});

function isMp4Name(value) {
  const path = (value || '').split(/[?#]/)[0];
  return /\.mp4$/i.test(path);
}

async function saveCourseFile(url, title, recordId, key) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 120000);
  try {
    const response = await fetch(url, {credentials: 'same-origin', signal: controller.signal});
    if (!response.ok) return {ok: false, reason: '教学网没有返回文件'};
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
    if (buffer.byteLength > 200 * 1024 * 1024) return {ok: false, reason: '超过 200MB'};
    if (buffer.byteLength > 11 && String.fromCharCode(...new Uint8Array(buffer.slice(4, 8))) === 'ftyp') {
      return {ok: false, reason: '视频已跳过'};
    }
    const headers = {
      'Content-Type': 'application/octet-stream',
      'X-Keji-Key': key,
      'X-Keji-Filename': encodeURIComponent(filename),
      'X-Keji-Type': typed,
    };
    if (url.length <= 1800 && !/[\r\n]/.test(url)) headers['X-Keji-Source'] = url;
    const saved = await fetch('http://127.0.0.1:8765/api/records/' + recordId + '/files', {
      method: 'POST', headers, body: buffer, signal: AbortSignal.timeout(180000),
    });
    if (!saved.ok) {
      let reason = '课迹没有收下这个文件';
      try { reason = (await saved.json()).error || reason; } catch { /* 保留上面的原因 */ }
      return {ok: false, reason};
    }
    return {ok: true};
  } catch {
    return {ok: false, reason: '下载中断'};
  } finally {
    clearTimeout(timer);
  }
}
