<script setup>
import { computed, reactive, ref } from 'vue'
import { useCourseStore } from '../composables/useCourseStore'
import { parseGrid, makeSlot, periods } from '../utils/timetable'

const {data, importBundle}=useCourseStore()
const rows=ref([]), message=ref(''), busy=ref(false)
const form=reactive({id:'',day:1,start:1,end:2,location:''})
const preview=computed(()=>parseGrid(rows.value,data.courses))
function paste(event) {
  // Only extract cell text from an inert template. Never mount clipboard HTML.
  const template=document.createElement('template')
  template.innerHTML=event.clipboardData.getData('text/html')
  const grid=[...template.content.querySelectorAll('tr')].map(tr=>[...tr.cells].map(td=>td.textContent.trim()))
  rows.value=grid.some(row=>row.length===8)?grid:event.clipboardData.getData('text/plain').split(/\r?\n/).map(s=>s.split('\t'))
  message.value=preview.value.items.length?'':'未匹配到课程，请复制含节次和周一至周日的完整课表，或手动补充。'
}
async function save(manual) {
  if (busy.value) return
  busy.value=true
  message.value=''
  try {
    let items=preview.value.items
    if (manual) {
      const course=data.courses.find(c=>c.id===form.id)
      items=[{course,slot:makeSlot(course,form.day,form.start,form.end,form.location,'',true)}]
    }
    for (const course of data.courses) {
      const schedules=items.filter(x=>x.course.id===course.id).map(x=>x.slot)
      if (schedules.length) await importBundle({course:{id:course.id,name:course.name},schedules})
    }
    message.value='已核对并保存 '+items.length+' 个时段。'
    rows.value=[]
  } catch(e) { message.value=e.message }
  finally { busy.value=false }
}
</script>
<template>
  <details class="material schedule-input">
    <summary>导入门户课表或手动补充</summary>
    <p>在<a class="cite" href="https://portal.pku.edu.cn/" target="_blank" rel="noopener">北大门户 ↗</a>打开「我的课表」，选当前学期，复制整张表格。请核对预览中的学期和地点。相同课程同星期同起始节次会更新，手动补充优先。</p>
    <textarea aria-label="粘贴门户课表" placeholder="在此粘贴整张课表，自动匹配已导入课程" @paste.prevent="paste" :disabled="busy" />
    <p v-for="item in preview.items" :key="item.course.id+item.slot.source.locator">{{ item.slot.rawText }}</p>
    <p v-if="preview.unmatched.length">未匹配或有重名：{{ preview.unmatched.join('、') }}</p>
    <button v-if="preview.items.length" class="primary" :disabled="busy" @click="save(false)">确认导入 {{ preview.items.length }} 个时段</button>
    <form class="actions" @submit.prevent="save(true)">
      <select required v-model="form.id" aria-label="补充课表的课程"><option value="">选择课程</option><option v-for="c in data.courses" :key="c.id" :value="c.id">{{c.name}}</option></select>
      <select v-model="form.day" aria-label="星期"><option v-for="(d,i) in '一二三四五六日'" :key="d" :value="i+1">周{{d}}</option></select>
      <select v-for="k in ['start','end']" :key="k" v-model="form[k]" :aria-label="k==='start'?'起始节次':'结束节次'"><option v-for="(_,i) in periods" :key="i" :value="i+1">{{k==='start'?'从':'至'}}第{{i+1}}节</option></select>
      <input class="search" v-model="form.location" required placeholder="上课地点" aria-label="上课地点" maxlength="200">
      <button class="ghost" :disabled="busy">保存手动时段</button>
    </form>
    <p role="status">{{message}}</p>
  </details>
</template>
<style scoped>
summary {cursor:pointer;font-weight:600}
textarea,select,input {max-width:100%;padding:.6rem;border:1px solid var(--color-line);border-radius:8px;background:white;color:inherit}
textarea {width:100%}
form {flex-wrap:wrap}
</style>
