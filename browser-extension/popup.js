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
    bundle=results[0]?.result;
    if(!bundle?.collection)throw new Error('未取得完整采集结果，请检查登录或课程页面');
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
    const pending=jobs.slice(0,10);
    if(pending.length&&sourceTabId){
      status.textContent=`目录已导入。正在把附件保存到课迹资料目录…`;
      for(const job of pending){
        try{
          const [result]=await chrome.scripting.executeScript({target:{tabId:sourceTabId},func:fetchAttachment,args:[job.url,job.title||'']});
          const payload=result?.result;
          if(!payload){skipped++;continue;}
          const fileResponse=await fetch(`http://127.0.0.1:8765/api/records/${job.recordId}/files`,{method:'POST',headers:{'Content-Type':'application/json','X-Keji-Key':key},body:JSON.stringify({filename:payload.filename,contentBase64:payload.contentBase64,sourceUrl:job.url}),signal:AbortSignal.timeout(30000)});
          if(!fileResponse.ok){skipped++;continue;}
          savedCount++;
        }catch{skipped++;}
      }
    }
    skipped+=Math.max(0,jobs.length-pending.length);
    const fileLine=jobs.length?`\n附件已保存 ${savedCount} 个${skipped?`，未保存 ${skipped} 个。较大的文件可在资料页选择本机文件保存。`:'。'}`:'';
    status.textContent=`已导入：新增 ${body.inserted}，更新 ${body.updated}，未变化 ${body.unchanged}。${fileLine}\n回到课迹刷新，即可查看资料和截止。`;
  }catch(e){error.textContent=e.message==='Failed to fetch'?'无法连接本机课迹，请先启动本地服务。':e.message;}
  finally{send.disabled=false;}
});

async function fetchAttachment(url, title) {
  const response = await fetch(url, {credentials: 'same-origin', signal: AbortSignal.timeout(20000)});
  if (!response.ok) return null;
  const buffer = await response.arrayBuffer();
  if (!buffer.byteLength || buffer.byteLength > 12 * 1024 * 1024) return null;
  const bytes = new Uint8Array(buffer);
  let binary = '';
  for (let index = 0; index < bytes.length; index += 0x8000) binary += String.fromCharCode(...bytes.subarray(index, index + 0x8000));
  const fromUrl = decodeURIComponent(new URL(url).pathname.split('/').pop() || '');
  let name = (title || fromUrl || '附件').replace(/[\\/:*?"<>|\r\n]/g, '_').slice(0, 150);
  if (!/\.(pdf|pptx?|docx?|txt|md|png|jpe?g|zip)$/i.test(name)) {
    const ext = (fromUrl.match(/\.(pdf|pptx?|docx?|txt|md|png|jpe?g|zip)$/i) || [''])[0];
    name += ext;
  }
  if (!/\.(pdf|pptx?|docx?|txt|md|png|jpe?g|zip)$/i.test(name)) return null;
  return {filename: name, contentBase64: btoa(binary)};
}
