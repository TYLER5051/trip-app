import { enableAutoUnmount, flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import TripCard from '@/components/TripCard.vue'
import UserAvatar from '@/components/UserAvatar.vue'
import api from '@/services/api'
import auth from '@/stores/auth'
import ProfileView from '@/views/ProfileView.vue'

enableAutoUnmount(afterEach)

afterEach(() => {
  vi.restoreAllMocks()
  auth.clearSession()
  sessionStorage.removeItem('trip-finance:1:1')
})

async function mountProfile(loadUser) {
  auth.setSession('original-token', 'olena')
  const user = { id: 1, username: 'olena', avatar_color: '#42b883' }
  vi.spyOn(api, 'get').mockImplementation(async (endpoint) => {
    if (endpoint === '/users/me') return loadUser ? loadUser() : { ...user, owned_trips_count: 1 }
    if (endpoint === '/users/me/assigned-items') return { items: [], total: 0 }
    if (endpoint.startsWith('/trips/?')) {
      return { items: [{ id: 2, title: 'Похід', owner: { ...user } }], total: 1 }
    }
    throw new Error(`Unexpected GET ${endpoint}`)
  })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/profile', component: ProfileView },
      { path: '/login', name: 'Login', component: { render: () => null } },
    ],
  })
  await router.push('/profile')
  const wrapper = mount(ProfileView, {
    global: { plugins: [router], stubs: { ActivityFeed: true, RouterLink: RouterLinkStub } },
  })
  await flushPromises()
  return wrapper
}

function expectToken(token) {
  expect(auth.accessToken.value).toBe(token)
  expect(localStorage.getItem('access_token')).toBe(token)
}

test('a failed current-user read hides profile controls and can be retried', async () => {
  const loadUser = vi.fn()
    .mockRejectedValueOnce(Object.assign(new Error('Забагато запитів.'), { status: 429 }))
    .mockResolvedValueOnce({ id: 1, username: 'olena' })
  const wrapper = await mountProfile(loadUser)

  expect(wrapper.get('[role="alert"]').text()).toContain('Забагато запитів.')
  expect(wrapper.find('.danger-btn').exists()).toBe(false)
  expect(wrapper.find('[role="status"]').exists()).toBe(false)
  expect(loadUser).toHaveBeenCalledTimes(1)
  expectToken('original-token')

  await wrapper.get('.error button').trigger('click')
  await flushPromises()
  expect(loadUser).toHaveBeenCalledTimes(2)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.get('.profile-header h1').text()).toBe('olena')
  expect(wrapper.find('.danger-btn').exists()).toBe(true)
})

test('renaming updates the profile and trip owner without replacing the JWT', async () => {
  const wrapper = await mountProfile()
  const patch = vi.spyOn(api, 'patch').mockResolvedValue({ username: 'marta', avatar_color: '#42b883' })
  const form = wrapper.get('form:has(input[type="text"])')
  await form.get('input[type="text"]').setValue('marta')
  await form.get('input[type="password"]').setValue('current-password')
  await form.trigger('submit')
  await flushPromises()

  expect(patch).toHaveBeenCalledWith('/users/me', { username: 'marta', current_password: 'current-password' }, expect.objectContaining({ validate: expect.any(Function) }))
  expect(wrapper.get('.profile-header h1').text()).toBe('marta')
  expect(wrapper.getComponent(TripCard).props('trip').owner.username).toBe('marta')
  expect(auth.username.value).toBe('marta')
  expect(localStorage.getItem('username')).toBe('marta')
  expectToken('original-token')
})

test('changing the avatar color updates both avatars without replacing the JWT', async () => {
  const wrapper = await mountProfile()
  const color = '#3498db'
  const patch = vi.spyOn(api, 'patch').mockResolvedValue({ username: 'olena', avatar_color: color })
  const swatch = wrapper.get(`button[title="${color}"]`)
  await swatch.trigger('click')
  await flushPromises()

  expect(patch).toHaveBeenCalledWith('/users/me', { avatar_color: color }, expect.objectContaining({ validate: expect.any(Function) }))
  expect(swatch.classes()).toContain('active')
  expect(wrapper.getComponent(UserAvatar).props('color')).toBe(color)
  expect(wrapper.getComponent(TripCard).props('trip').owner.avatar_color).toBe(color)
  expectToken('original-token')
})

test('changing the password stores the replacement JWT', async () => {
  const wrapper = await mountProfile()
  sessionStorage.setItem('trip-finance:1:1', 'pending operation')
  const patch = vi.spyOn(api, 'patch').mockResolvedValue({ username: 'olena', access_token: 'replacement-token', token_type: 'bearer' })
  const form = wrapper.get('form:has(input[placeholder="Повтори новий пароль"])')
  const [oldPassword, newPassword, confirmation] = form.findAll('input[type="password"]')
  await oldPassword.setValue('current-password')
  await newPassword.setValue('changed-password')
  await confirmation.setValue('changed-password')
  await form.trigger('submit')
  await flushPromises()

  expect(patch).toHaveBeenCalledWith('/users/me/password', { old_password: 'current-password', new_password: 'changed-password' }, expect.objectContaining({ validate: expect.any(Function) }))
  expectToken('replacement-token')
  expect(sessionStorage.getItem('trip-finance:1:1')).toBe('pending operation')
})

test('late profile, password and account deletion results cannot change a different session', async () => {
  const wrapper = await mountProfile()
  let finishUpdate
  let finishPassword
  const patch = vi.spyOn(api, 'patch')
    .mockReturnValueOnce(new Promise(resolve => { finishUpdate = resolve }))
    .mockReturnValueOnce(new Promise(resolve => { finishPassword = resolve }))
  await wrapper.get('button[title="#3498db"]').trigger('click')
  auth.setSession('rotated-token', 'olena', { rotate: true })
  finishUpdate({ username: 'stale-name', avatar_color: '#3498db' })
  await flushPromises()
  expect(wrapper.get('.profile-header h1').text()).toBe('olena')
  expect(wrapper.getComponent(UserAvatar).props('color')).toBe('#42b883')
  expect(auth.username.value).toBe('olena')

  const form = wrapper.get('form:has(input[placeholder="Повтори новий пароль"])')
  const [oldPassword, newPassword, confirmation] = form.findAll('input[type="password"]')
  await oldPassword.setValue('current-password')
  await newPassword.setValue('changed-password')
  await confirmation.setValue('changed-password')
  await form.trigger('submit')
  expect(patch).toHaveBeenCalledTimes(2)
  auth.clearSession()
  finishPassword({ access_token: 'stale-replacement', username: 'olena' })
  await flushPromises()
  expect(auth.accessToken.value).toBe('')
  expect(localStorage.getItem('access_token')).toBeNull()

  auth.setSession('delete-token', 'olena')
  api.get.mockResolvedValueOnce({ can_delete: true, trips_requiring_transfer: [], trips_to_delete: [], trips_to_archive: [], unsettled_balances: [] })
  await wrapper.get('.danger-btn').trigger('click')
  await flushPromises()
  let finishDelete
  const remove = vi.spyOn(api, 'delete').mockReturnValueOnce(new Promise(resolve => { finishDelete = resolve }))
  const password = wrapper.get('#delete-account-password')
  await password.setValue('current-password')
  await wrapper.get('form:has(#delete-account-password)').trigger('submit')
  expect(remove).toHaveBeenCalledExactlyOnceWith('/users/me', { current_password: 'current-password' }, { allowEmpty: true })
  auth.setSession('new-account-token', 'marta')
  finishDelete(null)
  await flushPromises()
  expectToken('new-account-token')
  expect(auth.username.value).toBe('marta')
})

test('confirmed account deletion removes only that account’s recoverable pending records', async () => {
  const wrapper = await mountProfile()
  const own = 'trip-finance:1:1'
  const other = 'trip-finance:1:2'
  const saved = JSON.stringify({ recoverAfter401: true, operation: {
    kind: 'reversal', id: 23, payload: { expected_finance_version: 7 },
  } })
  sessionStorage.setItem(own, saved)
  sessionStorage.setItem(other, saved)
  try {
    api.get.mockResolvedValueOnce({ can_delete: true, trips_requiring_transfer: [], trips_to_delete: [], trips_to_archive: [], unsettled_balances: [] })
    vi.spyOn(api, 'delete').mockResolvedValueOnce(null)
    await wrapper.get('.danger-btn').trigger('click')
    await flushPromises()
    await wrapper.get('#delete-account-password').setValue('current-password')
    await wrapper.get('form:has(#delete-account-password)').trigger('submit')
    await flushPromises()
    expect(auth.accessToken.value).toBe('')
    expect(sessionStorage.getItem(own)).toBeNull()
    expect(sessionStorage.getItem(other)).toBe(saved)
  } finally {
    sessionStorage.removeItem(other)
  }
})