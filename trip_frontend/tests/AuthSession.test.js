import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import App from '@/App.vue'
import api from '@/services/api'
import auth from '@/stores/auth'
import InviteView from '@/views/InviteView.vue'
import LoginView from '@/views/LoginView.vue'

enableAutoUnmount(afterEach)

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  auth.clearSession()
  sessionStorage.removeItem('trip-finance:1:1')
})

const notifyStorage = key => window.dispatchEvent(new StorageEvent('storage', { key }))

async function mountApp(login = { template: '<p>Форма входу</p>' }) {
  const mountTrip = vi.fn()
  const PrivatePage = {
    setup: () => ({ draft: ref('') }),
    template: '<input v-model="draft" aria-label="Особиста нотатка">',
  }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'Home', component: PrivatePage },
      { path: '/profile', component: PrivatePage },
      { path: '/trips/:id', name: 'TripDetail', component: {
        setup: () => { mountTrip(auth.accessToken.value); return { draft: ref('') } },
        template: PrivatePage.template,
      } },
      { path: '/login', name: 'Login', meta: { public: true }, component: login },
      { path: '/invite/:token', name: 'InviteJoin', component: InviteView },
      { path: '/public', meta: { public: true }, component: { template: '<p>Публічна сторінка</p>' } },
    ],
  })
  await router.push('/login')
  const wrapper = mount(App, { global: { plugins: [router] } })
  return { wrapper, router, mountTrip }
}

test('the header and private page reset when A logs out and B logs in', async () => {
  const { wrapper, router } = await mountApp()
  expect(wrapper.get('nav').text()).toContain('Увійти')
  expect(wrapper.find('.logout-btn').exists()).toBe(false)

  auth.setSession('token-a', 'alice')
  await router.push('/')
  expect(wrapper.get('.user-link').text()).toContain('alice')
  await wrapper.get('input').setValue('Alice’s private note')
  sessionStorage.setItem('trip-finance:1:1', 'Alice’s pending operation')

  const logout = vi.spyOn(api, 'post').mockResolvedValue(null)
  await wrapper.get('.logout-btn').trigger('click')
  await flushPromises()
  expect(logout).toHaveBeenCalledWith('/logout', undefined, { allowEmpty: true })
  expect(wrapper.get('nav').text()).toContain('Увійти')
  expect(wrapper.find('input').exists()).toBe(false)
  expect(sessionStorage.getItem('trip-finance:1:1')).toBeNull()

  auth.setSession('token-b', 'bob')
  await router.push('/')
  expect(wrapper.get('.user-link').text()).toContain('bob')
  expect(wrapper.get('input').element.value).toBe('')
})

test('session changes in another tab clear private state and leave stale protected routes', async () => {
  const { wrapper, router, mountTrip } = await mountApp()
  auth.setSession('token-a', 'alice')
  await router.push('/trips/1')
  await wrapper.get('input').setValue('Alice’s private note')
  sessionStorage.setItem('trip-finance:1:1', 'Alice’s pending operation')

  localStorage.setItem('username', 'alice-renamed')
  notifyStorage('username')
  localStorage.setItem('access_token', 'token-a-rotated')
  notifyStorage('access_token')
  await nextTick()
  expect(wrapper.get('.user-link').text()).toContain('alice-renamed')
  expect(router.currentRoute.value.fullPath).toBe('/trips/1')
  expect(wrapper.get('input').element.value).toBe('Alice’s private note')

  localStorage.removeItem('access_token')
  notifyStorage('access_token')
  await flushPromises()
  expect(router.currentRoute.value.fullPath).toBe('/login')
  expect(wrapper.get('nav').text()).toContain('Увійти')
  expect(wrapper.find('input').exists()).toBe(false)
  expect(sessionStorage.getItem('trip-finance:1:1')).toBeNull()

  const externalLogin = (token, name) => {
    localStorage.setItem('auth_session_id', token)
    localStorage.setItem('username', name)
    localStorage.setItem('access_token', token)
    notifyStorage('access_token')
  }
  externalLogin('token-b', 'bob')
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('Home')
  expect(wrapper.get('.user-link').text()).toContain('bob')
  expect(mountTrip.mock.calls).toEqual([['token-a']])

  await router.push('/trips/1')
  externalLogin('token-a-new', 'alice')
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('Home')
  expect(wrapper.get('input').element.value).toBe('')
  expect(mountTrip.mock.calls).toEqual([['token-a'], ['token-b']])

  await router.push('/public')
  localStorage.removeItem('access_token')
  notifyStorage('access_token')
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/public')
  expect(wrapper.get('main').text()).toBe('Публічна сторінка')

  const post = vi.spyOn(api, 'post')
  let finishJoin
  post.mockReturnValueOnce(new Promise(resolve => { finishJoin = resolve }))
  await router.push({ name: 'Login', query: { redirect: '/invite/pending-token' } })
  externalLogin('token-b-invite', 'bob')
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('InviteJoin')
  expect(post).toHaveBeenCalledExactlyOnceWith('/trips/invite/pending-token', undefined, expect.objectContaining({ validate: expect.any(Function) }))

  notifyStorage('username')
  notifyStorage('access_token')
  const failNavigation = router.beforeEach(to => {
    if (to.name === 'TripDetail') return false
  })
  finishJoin({ trip_id: 42, title: 'Похід' })
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('InviteJoin')
  expect(wrapper.get('[role="alert"]').text()).toContain('Спробувати ще раз')
  failNavigation()
  const rejectNavigation = router.beforeEach(to => {
    if (to.name === 'TripDetail') throw new Error('Navigation rejected')
  })
  await wrapper.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('InviteJoin')
  expect(post).toHaveBeenCalledTimes(1)
  rejectNavigation()
  await wrapper.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.fullPath).toBe('/trips/42')
  expect(post).toHaveBeenCalledTimes(1)

  for (const [token, message] of [
    ['invalid-token', 'Запрошення не знайдено'],
    ['expired-token', 'Термін дії запрошення минув'],
    ['archived-token', 'Поїздку архівовано'],
  ]) {
    localStorage.removeItem('access_token')
    notifyStorage('access_token')
    await flushPromises()
    post.mockClear().mockRejectedValueOnce(new Error(message))
    await router.replace({ name: 'Login', query: { redirect: `/invite/${token}` } })
    externalLogin(`session-${token}`, 'bob')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe(`/invite/${token}`)
    expect(wrapper.get('.invite-error').text()).toContain(message)
    expect(post).toHaveBeenCalledExactlyOnceWith(`/trips/invite/${token}`, undefined, expect.objectContaining({ validate: expect.any(Function) }))
  }
})

test('401 responses cannot clear a newer token or invalidate a session from a public request', async () => {
  auth.setSession('token-a', 'alice')
  let finishRequest
  const unauthorized = Response.json({ detail: 'Unauthorized' }, { status: 401 })
  const fetch = vi.fn().mockReturnValueOnce(new Promise(resolve => { finishRequest = resolve }))
    .mockImplementation(() => Promise.resolve(unauthorized.clone()))
  vi.stubGlobal('fetch', fetch)
  const request = expect(api.get('/users/me')).rejects.toThrow()
  auth.setSession('rotated-token', 'alice', { rotate: true })
  finishRequest(unauthorized.clone())
  await request
  expect(auth.accessToken.value).toBe('rotated-token')
  await expect(api.login('alice', 'incorrect')).rejects.toMatchObject({ status: 401, message: 'Unauthorized' })
  expect(fetch.mock.calls[1][1].headers).not.toHaveProperty('Authorization')
  expect(auth.accessToken.value).toBe('rotated-token')
  await expect(api.get('/users/me')).rejects.toMatchObject({ status: 401 })
  expect(auth.accessToken.value).toBe('')
})

test('429 on logout or login shows feedback without clearing the session or repeating the request', async () => {
  const { wrapper, router } = await mountApp(LoginView)
  auth.setSession('active-token', 'alice')
  await router.push('/')
  const fetch = vi.fn(async () => new Response(null, { status: 429 }))
  vi.stubGlobal('fetch', fetch)
  await wrapper.get('.logout-btn').trigger('click')
  await flushPromises()
  expect(auth.accessToken.value).toBe('active-token')
  expect(router.currentRoute.value.name).toBe('Home')
  expect(fetch).toHaveBeenCalledTimes(1)

  auth.clearSession()
  await router.push('/login')
  const form = wrapper.get('form')
  await form.get('input[type="text"]').setValue('alice')
  await form.get('input[type="password"]').setValue('password123')
  await form.trigger('submit')
  await flushPromises()
  expect(form.text()).toContain('Забагато запитів')
  expect(form.get('button[type="submit"]').element.disabled).toBe(false)
  expect(fetch).toHaveBeenCalledTimes(2)
})

test('the latest login wins and a late logout cannot close another tab’s new session', async () => {
  const { wrapper, router } = await mountApp(LoginView)
  let finishFirst
  let finishSecond
  vi.spyOn(api, 'login')
    .mockReturnValueOnce(new Promise(resolve => { finishFirst = resolve }))
    .mockReturnValueOnce(new Promise(resolve => { finishSecond = resolve }))
  const form = wrapper.get('form')
  await form.get('input[type="text"]').setValue('alice')
  await form.get('input[type="password"]').setValue('password123')
  await form.trigger('submit')
  await form.get('input[type="text"]').setValue('bob')
  await form.trigger('submit')
  finishSecond({ access_token: 'token-b', username: 'bob' })
  await flushPromises()
  finishFirst({ access_token: 'token-a', username: 'alice' })
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('Home')
  expect(auth.accessToken.value).toBe('token-b')

  let finishLogout
  vi.spyOn(api, 'post').mockReturnValueOnce(new Promise(resolve => { finishLogout = resolve }))
  await wrapper.get('.logout-btn').trigger('click')
  localStorage.setItem('auth_session_id', 'new-session')
  localStorage.setItem('username', 'carol')
  localStorage.setItem('access_token', 'token-c')
  notifyStorage('access_token')
  finishLogout(null)
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('Home')
  expect(wrapper.get('.user-link').text()).toContain('carol')
  expect(auth.accessToken.value).toBe('token-c')
})

test('a storage read error clears the active session and blocks rehydration', () => {
  auth.setSession('token-a', 'alice')
  const read = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
    throw new Error('Storage read blocked')
  })
  expect(() => notifyStorage('access_token')).not.toThrow()
  read.mockRestore()
  notifyStorage('access_token')
  expect(auth.isLoggedIn.value).toBe(false)
  expect(auth.username.value).toBe('')
})

test('a storage write error keeps the new session in memory and out of the HTTP cache', async () => {
  auth.setSession('token-a', 'alice')
  const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('Storage write blocked')
  })
  expect(() => auth.setSession('token-b', 'bob')).not.toThrow()
  write.mockRestore()
  notifyStorage('access_token')
  expect(auth.username.value).toBe('bob')

  const fetch = vi.fn().mockResolvedValue(Response.json({}))
  vi.stubGlobal('fetch', fetch)
  await api.get('/users/me')
  expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/users/me'), expect.objectContaining({
    cache: 'no-store',
    headers: expect.objectContaining({ Authorization: 'Bearer token-b' }),
  }))
})

test('a storage removal error cannot restore the logged-out session', () => {
  auth.setSession('token-a', 'alice')
  const remove = vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
    throw new Error('Storage removal blocked')
  })
  expect(() => auth.clearSession()).not.toThrow()
  remove.mockRestore()
  expect(localStorage.getItem('access_token')).toBe('token-a')
  notifyStorage('access_token')
  expect(auth.accessToken.value).toBe('')
  expect(auth.username.value).toBe('')
})