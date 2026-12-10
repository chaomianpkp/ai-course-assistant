// The other browser flows only need a logged-in student, so they sign in through the API instead of the form.
// The session cookie is stored in the browser context, so the pages then behave as before.
export async function loginStudent(page, base, email = 'student@example.edu', password = 'keji-test-password') {
  await page.request.post(`${base}/api/auth/register`, { data: { email, password } })
  const response = await page.request.post(`${base}/api/auth/login`, { data: { email, password } })
  if (!response.ok()) throw new Error(`登录失败：HTTP ${response.status()}`)
}
