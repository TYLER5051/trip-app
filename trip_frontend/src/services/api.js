import auth from '../stores/auth'
import router from '../router'
import { useNavigation } from '../router/navigation'

function buildApiUrl(endpoint) {
  const url = new URL(import.meta.env.VITE_API_URL || 'http://localhost:8000', window.location.origin)
  const [path, query = ''] = endpoint.split('#', 1)[0].split(/\?(.*)/s)
  url.pathname = `${url.pathname.replace(/\/+$/, '')}/${path.replace(/^\/+/, '')}`
  url.search = [url.search.slice(1), query].filter(Boolean).join('&')
  url.hash = ''
  return url.href
}

// Коли бекенд відповідає 401 — токен протух або невалідний.
// Чистимо сесію (localStorage + реактивний стан) і повертаємо користувача на логін,
// зберігаючи поточний шлях у ?redirect=..., щоб після входу повернутися назад.
function handleUnauthorized() {
  auth.clearSession()

  if (router.currentRoute.value.name === 'Login') return

  // fullPath вже містить query, якщо вони були — не втрачаємо контекст
  const redirect = router.currentRoute.value.fullPath
  void useNavigation(router).navigate({ name: 'Login', query: { redirect } }, { block: true })
}

const FIELD_LABELS = {
  title: 'Назва поїздки',
  name: 'Назва',
  username: 'Логін',
  password: 'Пароль',
  old_password: 'Поточний пароль',
  new_password: 'Новий пароль',
  current_password: 'Поточний пароль',
  quantity: 'Кількість',
  note: 'Примітка',
  trip_id: 'Поїздка',
  category_id: 'Категорія',
}

// Якщо поля немає в словнику — беремо останній сегмент loc і робимо першу літеру великою.
function fieldLabel(loc) {
  const raw = Array.isArray(loc) ? loc[loc.length - 1] : loc
  if (FIELD_LABELS[raw]) return FIELD_LABELS[raw]
  const s = String(raw)
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : 'поле'
}

function cleanMsg(msg) {
  if (typeof msg !== 'string') return ''
  return msg.replace(/^Value error,\s*/i, '').replace(/^Assertion failed,\s*/i, '')
}

// Перетворює один обʼєкт помилки валідації Pydantic v2 у зрозумілий український текст.
function validationMessage(err) {
  const field = fieldLabel(err && err.loc)
  const ctx = (err && err.ctx) || {}
  if (err && err.type === 'value_error') {
    return cleanMsg(err.msg) || 'Невірне значення'
  }
  switch (err && err.type) {
    case 'missing':
      return `Поле «${field}» обов'язкове`
    case 'string_too_short':
      return `«${field}» має містити щонайменше ${ctx.min_length} символів`
    case 'string_too_long':
      return `«${field}» має містити не більше ніж ${ctx.max_length} символів`
    case 'string_pattern_mismatch':
      return `«${field}» містить недопустимі символи`
    case 'int_type':
    case 'int_parsing':
      return `«${field}» має бути цілим числом`
    case 'greater_than_equal':
      return `«${field}» має бути не менше ${ctx.ge}`
    case 'less_than_equal':
      return `«${field}» має бути не більше ${ctx.le}`
    default:
      return err && err.msg ? `«${field}»: ${cleanMsg(err.msg)}` : `Помилка валідації поля «${field}»`
  }
}

function formatApiError(status, data) {
  const detail = data && data.detail

  if (typeof detail === 'string' && detail) return detail

  if (Array.isArray(detail) && detail.length > 0) {
    if (status === 422) {
      return detail.slice(0, 2).map(validationMessage).join(', ')
    }
    return detail.map(e => cleanMsg(e?.msg)).filter(Boolean).join(', ') || 'Щось пішло не так'
  }

  return 'Щось пішло не так'
}

function responseError(res, message, kind = 'http', outcomeUnknown = false) {
  const error = Object.assign(new Error(message), { status: res.status, kind, outcomeUnknown })
  const requestId = res.headers.get('X-Request-Id')
  if (requestId && /^[\w.-]{1,128}$/.test(requestId)) error.requestId = requestId
  const retryAfter = res.headers.get('Retry-After')
  if (retryAfter && (/^\d{1,10}$/.test(retryAfter) ||
    (retryAfter.length === 29 && new Date(retryAfter).toUTCString() === retryAfter))) error.retryAfter = retryAfter
  return error
}

const NETWORK_MESSAGE = "Не вдалося з'єднатися із сервером. Перевірте підключення та спробуйте ще раз."

function isAbort(error, signal) {
  return error?.name === 'AbortError' || (signal?.aborted && error === signal.reason)
}

function parseJson(body) {
  if (!body.trim()) return { kind: 'empty-body' }
  try {
    const data = JSON.parse(body)
    if (data && typeof data === 'object') return { data }
    return { kind: 'invalid-data' }
  } catch {
    return { kind: 'invalid-json' }
  }
}

// Універсальна обгортка над fetch. Всі запити застосунку йдуть через неї:
//  - сама підставляє Authorization: Bearer <token>;
//  - сама ставить Content-Type: application/json (окрім form-запитів);
//  - на 401 автоматично розлогінює і перекидає на /login (окрім "public" ендпоінтів,
//    де 401 означає просто невірні дані, напр. на /login);
//  - помилки бекенду перетворює в зручний Error з текстом з detail.
async function request(endpoint, {
  method = 'GET', body, headers = {}, form = false, public: isPublic = false, signal, allowEmpty = false, validate, onUnauthorized,
} = {}) {
  const session = auth.captureSession()
  const token = isPublic ? '' : session.token

  const finalHeaders = { ...headers }
  if (!form) finalHeaders['Content-Type'] = 'application/json'
  if (token) finalHeaders['Authorization'] = `Bearer ${token}`

  const options = { method, headers: finalHeaders, signal }
  if (token) options.cache = 'no-store'
  if (body !== undefined) {
    options.body = form ? body : JSON.stringify(body)
  }

  const url = buildApiUrl(endpoint)
  const outcomeUnknown = method !== 'GET'
  let res
  try {
    res = await fetch(url, options)
  } catch (error) {
    if (isAbort(error, signal)) throw error
    throw Object.assign(new Error(NETWORK_MESSAGE), { kind: 'network', outcomeUnknown })
  }

  if (res.status === 429) {
    throw responseError(res, 'Забагато запитів. Зачекайте трохи й спробуйте ще раз.')
  }

  let responseBody = ''
  try {
    responseBody = await res.text()
  } catch (error) {
    if (isAbort(error, signal)) throw error
    if (res.ok) throw responseError(res, NETWORK_MESSAGE, 'network', outcomeUnknown)
  }
  const { data, kind } = parseJson(responseBody)
  if (res.status === 401 && !isPublic) {
    if (token && session.isCurrent()) {
      try {
        onUnauthorized?.()
      } finally {
        handleUnauthorized()
      }
    }
    throw responseError(res, 'Сесія закінчилась. Будь ласка, увійдіть знову.')
  }

  if (!res.ok) throw responseError(res, formatApiError(res.status, data))
  if (kind === 'empty-body' && allowEmpty) return null
  if (kind || (validate && !validate(data))) {
    const message = outcomeUnknown
      ? 'Сервер не підтвердив результат операції. Перевірте, чи застосовано зміни, перш ніж повторювати дію.'
      : 'Сервер повернув порожню або некоректну відповідь. Спробуйте оновити дані.'
    throw responseError(res, message, kind || 'invalid-data', outcomeUnknown)
  }

  return data
}

export const hasSessionData = data => typeof data.access_token === 'string' && !!data.access_token.trim() &&
  typeof data.username === 'string' && !!data.username.trim()

export const hasCurrentUserData = data => Number.isSafeInteger(data.id) && data.id > 0 &&
  typeof data.username === 'string' && !!data.username.trim()

export default {
  get: (endpoint, options) => request(endpoint, options),
  post: (endpoint, body, options) => request(endpoint, { ...options, method: 'POST', body }),
  patch: (endpoint, body, options) => request(endpoint, { ...options, method: 'PATCH', body }),
  delete: (endpoint, body, options) => request(endpoint, { ...options, method: 'DELETE', body }),
  // /login приймає дані у форматі x-www-form-urlencoded (OAuth2), тому form: true.
  // public: true — щоб 401 тут означав «невірний пароль», а не «вийди з сесії».
  login: (username, password) => request('/login', {
    method: 'POST',
    form: true,
    public: true,
    validate: hasSessionData,
    body: new URLSearchParams({ username, password })
  })
}
