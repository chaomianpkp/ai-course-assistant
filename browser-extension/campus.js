const permission = {origins:['https://iaaa.pku.edu.cn/*']}
const entry = 'https://course.pku.edu.cn/webapps/bb-sso-BBLEARN/login.html'
const auth = 'https://iaaa.pku.edu.cn/iaaa/oauth.jsp'
const info = document.getElementById('status')
const allow = document.getElementById('allow')

// First inspect without credentials. Deliver to that exact document only,
// once, and leave challenges and other accounts to the student.
async function campusForm(credentials) {
  if (window !== top || location.href !== 'https://iaaa.pku.edu.cn/iaaa/oauth.jsp' ||
      document.getElementById('appid')?.value !== 'blackboard') return false
  const name = document.querySelector('input#user_name[name=userName]')
  const password = document.querySelector('input#password[type=password]')
  const submit = document.querySelector('input#logon_button[type=submit]')
  if (!name?.form || name.form !== password?.form || submit?.form !== name.form ||
      new URL(name.form.action).origin !== location.origin) return false
  const visible = input => input && !input.disabled && input.getClientRects().length > 0
  if (![name,password,submit].every(visible) || password.readOnly) return false
  // A password manager can fill both fields before this tab finishes loading.
  // Never submit the browser's password or overwrite an unidentified account.
  if (!name.value && (name.readOnly || password.value)) return false
  if (!credentials) return true
  if (name.value && name.value !== credentials.student) return false
  if (!name.value) {
    name.value = credentials.student
    name.dispatchEvent(new Event('input',{bubbles:true}))
    name.dispatchEvent(new Event('change',{bubbles:true}))
  }
  if (name.value !== credentials.student) return false
  password.value = credentials.password
  password.dispatchEvent(new Event('input',{bubbles:true}))
  await new Promise(resolve => setTimeout(resolve, 400))
  if (['sms_code','otp_code','valid_code'].some(id => visible(document.getElementById(id)))) return true
  if (visible(submit) && name.value === credentials.student && password.value === credentials.password &&
      document.getElementById('appid')?.value === 'blackboard' && new URL(name.form.action).origin === location.origin) {
    submit.click()
  }
  return true
}

async function launch() {
  allow.hidden = true
  const {openerTabId} = await chrome.tabs.getCurrent()
  const nonce = location.hash.slice(1)
  if (!openerTabId || !nonce) throw new Error()
  info.textContent = '请在新标签页完成登录。如需验证码或二次验证，请本人操作。'
  const tab = await chrome.tabs.create({url:entry})
  for (let i=0; i<60; i++) {
    await new Promise(resolve => setTimeout(resolve, 500))
    const current = await chrome.tabs.get(tab.id)
    if (current.status !== 'complete' || current.url !== auth) continue
    const [check] = await chrome.scripting.executeScript({target:{tabId:tab.id}, func:campusForm})
    if (!check?.result || !check.documentId) break
    const credentials = await chrome.tabs.sendMessage(openerTabId, {type:'unlock', nonce}, {frameId:0})
    if (!credentials?.student || !credentials.password) throw new Error()
    await chrome.scripting.executeScript({
      target:{tabId:tab.id, documentIds:[check.documentId]}, func:campusForm, args:[credentials],
    })
    break
  }
  window.close()
}

function failed() {
  info.textContent = '自动登录未完成。请保留课迹资料页，检查登录设置后重试，或在学校官网手动登录。'
}
allow.onclick = async () => {
  try {
    if (await chrome.permissions.request(permission)) await launch()
    else info.textContent = '未授权自动登录。可以直接在学校官网手动登录。'
  } catch { failed() }
}
chrome.permissions.contains(permission).then(granted => {
  if (granted) return launch()
  info.textContent = '课迹需要访问 iaaa.pku.edu.cn，才能在你打开的北大教学网统一认证页填写学号和密码并尝试登录。可在 Chrome 扩展设置中撤回权限。'
  allow.hidden = false
}).catch(failed)
