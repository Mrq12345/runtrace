let sessionState = null

export function setSession(s) {
  sessionState = s
}

export async function apiRequest(path, method = 'GET', payload) {
  const isForm = payload instanceof FormData
  const headers = payload === undefined || isForm ? {} : { 'Content-Type': 'application/json' }
  if (method !== 'GET' && sessionState?.csrfHeader && sessionState?.csrfToken) {
    headers[sessionState.csrfHeader] = sessionState.csrfToken
  }
  const resp = await fetch('/api' + path, {
    method,
    headers,
    body: payload === undefined || isForm ? payload : JSON.stringify(payload),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) {
    const err = new Error(data.detail || `请求失败（${resp.status}）`)
    err.status = resp.status
    err.code = data.code
    err.runId = data.runId
    throw err
  }
  return data
}

export async function loginGroup(username, password) {
  const body = new URLSearchParams({ username, password })
  const headers = { 'Content-Type': 'application/x-www-form-urlencoded' }
  if (sessionState?.csrfHeader && sessionState?.csrfToken) {
    headers[sessionState.csrfHeader] = sessionState.csrfToken
  }
  const resp = await fetch('/login', { method: 'POST', headers, body })
  if (!resp.ok) {
    throw new Error(resp.status === 401 ? '账号或密码不正确' : `登录失败（${resp.status}）`)
  }
}

export async function logoutGroup() {
  const headers = {}
  if (sessionState?.csrfHeader && sessionState?.csrfToken) {
    headers[sessionState.csrfHeader] = sessionState.csrfToken
  }
  await fetch('/logout', { method: 'POST', headers })
}
