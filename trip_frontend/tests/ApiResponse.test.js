import { afterEach, expect, test, vi } from 'vitest'
import api from '@/services/api'
import auth from '@/stores/auth'

afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  auth.clearSession()
})

test('API URL joining preserves the prefix, trailing path slash and encoded queries', async () => {
  vi.stubEnv('VITE_API_URL', '/api///?locale=uk')
  const fetch = vi.fn(async () => Response.json([]))
  vi.stubGlobal('fetch', fetch)
  await expect(api.get('/trips/?q=a%2Bb&tag=x&tag=y')).resolves.toEqual([])
  await api.get('users/me')
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([
    `${window.location.origin}/api/trips/?locale=uk&q=a%2Bb&tag=x&tag=y`,
    `${window.location.origin}/api/users/me?locale=uk`,
  ])
})

test('only explicitly allowed empty responses resolve, while invalid successful writes have unknown outcomes', async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
    .mockResolvedValueOnce(new Response('', { status: 201 }))
    .mockResolvedValueOnce(new Response('not JSON', { status: 201, headers: { 'X-Request-Id': 'request-1' } }))
    .mockResolvedValueOnce(Response.json(null))
    .mockResolvedValueOnce(Response.json({ access_token: 'new-token' }))
  vi.stubGlobal('fetch', fetch)
  await expect(api.get('/trips/')).rejects.toMatchObject({ status: 204, kind: 'empty-body', outcomeUnknown: false })
  await expect(api.post('/logout', undefined, { allowEmpty: true })).resolves.toBeNull()
  await expect(api.post('/trips/', {})).rejects.toMatchObject({ status: 201, kind: 'empty-body', outcomeUnknown: true })
  await expect(api.post('/trips/', {}, { allowEmpty: true })).rejects.toMatchObject({
    status: 201, kind: 'invalid-json', outcomeUnknown: true, requestId: 'request-1',
  })
  await expect(api.get('/trips/')).rejects.toMatchObject({ status: 200, kind: 'invalid-data' })
  await expect(api.login('alice', 'password')).rejects.toMatchObject({ status: 200, kind: 'invalid-data' })
})

test('HTTP and network errors stay distinct from aborts and never trigger retries', async () => {
  auth.setSession('active-token', 'alice')
  const offline = new TypeError('Failed to fetch')
  const aborted = new DOMException('Request aborted', 'AbortError')
  const message = "Не вдалося з'єднатися із сервером. Перевірте підключення та спробуйте ще раз."
  const fetch = vi.fn()
    .mockResolvedValueOnce(new Response('<html>unexpected rate limit page</html>', {
      status: 429, headers: { 'Retry-After': '30', 'X-Request-Id': 'request-2' },
    }))
    .mockResolvedValueOnce(new Response('not JSON', { status: 503, headers: { 'X-Request-Id': 'invalid id' } }))
    .mockRejectedValueOnce(offline)
    .mockRejectedValueOnce(offline)
    .mockRejectedValueOnce(aborted)
    .mockResolvedValueOnce(new Response(new ReadableStream({ start: stream => stream.error(offline) }), { status: 201 }))
    .mockResolvedValueOnce(new Response(new ReadableStream({ start: stream => stream.error(aborted) })))
  vi.stubGlobal('fetch', fetch)
  const limited = await api.get('/trips/').catch(error => error)
  expect(limited).toMatchObject({ status: 429, kind: 'http', retryAfter: '30', requestId: 'request-2', outcomeUnknown: false })
  expect(limited.message).toContain('Забагато запитів')
  expect(limited).not.toHaveProperty('response')
  expect(limited).not.toHaveProperty('body')
  expect(fetch).toHaveBeenCalledTimes(1)
  const unavailable = await api.get('/trips/').catch(error => error)
  expect(unavailable).toMatchObject({ status: 503, kind: 'http' })
  expect(unavailable).not.toHaveProperty('requestId')
  expect(unavailable.message).not.toContain('not JSON')

  const disconnected = await api.get('/trips/').catch(error => error)
  expect(disconnected).toMatchObject({ kind: 'network', message, outcomeUnknown: false })
  expect(disconnected).not.toHaveProperty('status')
  await expect(api.post('/trips/', {})).rejects.toMatchObject({ kind: 'network', message, outcomeUnknown: true })
  await expect(api.get('/trips/')).rejects.toBe(aborted)
  await expect(api.post('/trips/', {})).rejects.toMatchObject({ status: 201, kind: 'network', message, outcomeUnknown: true })
  await expect(api.get('/trips/')).rejects.toBe(aborted)
  expect(fetch).toHaveBeenCalledTimes(7)
  expect(auth.accessToken.value).toBe('active-token')
})