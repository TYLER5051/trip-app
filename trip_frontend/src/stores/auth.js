import { ref, computed } from 'vue'

const accessToken = ref('')
const username = ref('')
const sessionVersion = ref(0)
const externalSessionVersion = ref(0)
const revision = ref(0)
const isLoggedIn = computed(() => !!accessToken.value)
let canSyncStorage = true
let sessionId = ''
const pendingRecovery = new Map()

function withStorage(operation) {
  try {
    return operation(window.localStorage)
  } catch {
    canSyncStorage = false
  }
}

function preserveFinancePending(key, raw) {
  pendingRecovery.set(key, raw)
  try {
    if (sessionStorage.getItem(key) === raw) {
      const operation = JSON.parse(raw)
      if (!operation.recoverAfter401) sessionStorage.setItem(key, JSON.stringify({ recoverAfter401: true, operation }))
    }
    pendingRecovery.delete(key)
  } catch {
    return
  }
}

function clearSessionCache(deletedUserId) {
  try {
    const storage = window.sessionStorage
    for (let i = storage.length - 1; i >= 0; i--) {
      const key = storage.key(i)
      if (!key?.startsWith('trip-finance:')) continue
      const deleted = Number.isSafeInteger(deletedUserId) && key.endsWith(`:${deletedUserId}`)
      const stored = deleted ? null : storage.getItem(key)
      if (!deleted && (stored === pendingRecovery.get(key) || stored?.startsWith('{"recoverAfter401":true,"operation":'))) continue
      storage.removeItem(key)
      pendingRecovery.delete(key)
    }
  } catch {
    return
  }
}

function updateSession(token, name, { changed = token !== accessToken.value, initial = false, external = false } = {}) {
  if (changed || token !== accessToken.value) revision.value++
  if (changed && !initial) {
    clearSessionCache()
    sessionVersion.value++
    if (external) externalSessionVersion.value++
  }
  accessToken.value = token
  username.value = token ? name : ''
}

function syncFromStorage(initial = false) {
  if (!canSyncStorage) return
  const session = withStorage(storage => {
    const token = storage.getItem('access_token') || ''
    return [token, token ? storage.getItem('username') || '' : '',
      token ? storage.getItem('auth_session_id') || '' : '']
  })
  const [token, name, id] = session ?? ['', '', '']
  if (initial && !token) clearSessionCache()
  const changed = id && sessionId ? id !== sessionId : token !== accessToken.value
  sessionId = id
  updateSession(token, name, { initial, changed, external: !initial })
}

if (typeof window !== 'undefined') {
  syncFromStorage(true)
  window.addEventListener('storage', (event) => {
    if (!canSyncStorage) return
    if (event.storageArea && !withStorage(storage => event.storageArea === storage)) return
    if (event.key === null || event.key === 'access_token' || event.key === 'username') {
      syncFromStorage()
    }
  })
}

function setUsername(name) {
  if (!isLoggedIn.value) return
  username.value = name
  withStorage(storage => storage.setItem('username', name))
}

function setSession(token, name, { rotate = false } = {}) {
  if (!token) return
  if (!rotate) sessionId = crypto.getRandomValues(new Uint32Array(4)).join('-')
  updateSession(token, name, { changed: !rotate })
  if (withStorage(storage => {
    storage.setItem('auth_session_id', sessionId)
    storage.setItem('username', name)
    storage.setItem('access_token', token)
    return true
  })) canSyncStorage = true
}

function clearSession({ deletedUserId } = {}) {
  if (deletedUserId != null) clearSessionCache(deletedUserId)
  sessionId = ''
  if (!accessToken.value) revision.value++
  updateSession('', '')
  withStorage(storage => storage.removeItem('access_token'))
  withStorage(storage => storage.removeItem('username'))
  withStorage(storage => storage.removeItem('auth_session_id'))
}

function captureSession() {
  const version = revision.value
  return { token: accessToken.value, isCurrent: () => revision.value === version }
}

export default {
  accessToken,
  username,
  isLoggedIn,
  sessionVersion,
  externalSessionVersion,
  setSession,
  setUsername,
  clearSession,
  preserveFinancePending,
  captureSession,
}