import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { toast } from 'vue3-toastify'
import { createMemoryHistory, createRouter } from 'vue-router'
import auth from '@/stores/auth'
import TripBudget from '@/views/TripBudget.vue'
import TripDetailView from '@/views/TripDetailView.vue'
import TripSettlement from '@/views/TripSettlement.vue'

vi.mock('vue3-toastify', () => ({ toast: { error: vi.fn(), success: vi.fn() } }))
enableAutoUnmount(afterEach)
const pendingKey = 'trip-finance:1:1'

afterEach(() => {
  auth.clearSession()
  sessionStorage.removeItem(pendingKey)
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

async function mountBudget(...responses) {
  const user = { id: 1, username: 'alice' }
  const writes = vi.fn()
  responses.forEach(response => {
    if (response instanceof Error) writes.mockRejectedValueOnce(response)
    else writes.mockResolvedValueOnce(response)
  })
  auth.setSession('token', 'alice')
  vi.stubGlobal('fetch', vi.fn(async (url, options) => {
    const { pathname } = new URL(url)
    if (options.method === 'POST' && pathname.endsWith('/settlements')) return writes(JSON.parse(options.body))
    if (pathname.endsWith('/trips/1')) return Response.json({ owner: user })
    if (pathname.endsWith('/overview')) return Response.json({ participants: [{ user }], bank_balance: '10' })
    if (pathname.endsWith('/transactions')) return Response.json([])
    if (pathname.endsWith('/settlement')) {
      return Response.json({ finance_version: 7, bank_balance: '10', bank_payouts: [{ user, amount: '10' }] })
    }
    if (pathname.endsWith('/budget')) return Response.json({ total: 0, contributions: [], expenses: [] })
    throw new Error(`Unexpected request: ${pathname}`)
  }))
  const wrapper = mount(TripBudget, { props: {
    tripId: 1, currentUserId: 1, ownerId: 1, members: [user], refreshMembership: async () => true,
  } })
  await flushPromises()
  await wrapper.get('.budget-actions button:last-child').trigger('click')
  await flushPromises()
  const modal = wrapper.getComponent(TripSettlement)
  const submit = async () => {
    await modal.get('.settlement-row button').trigger('click')
    await modal.get('form').trigger('submit')
    await flushPromises()
  }
  return { modal, submit, writes }
}

test('trip budget waits for a successful current-user retry and ignores a response from an old token', async () => {
  const user = { id: 1, username: 'alice' }
  auth.setSession('token', user.username)
  sessionStorage.setItem(pendingKey, 'stored pending operation')
  let finishStale
  const readUser = vi.fn()
    .mockRejectedValueOnce(new TypeError('Failed to fetch'))
    .mockResolvedValueOnce(Response.json({}, { status: 503 }))
    .mockImplementationOnce(() => new Promise(resolve => { finishStale = resolve }))
    .mockResolvedValueOnce(Response.json(user))
  const fetch = vi.fn(async url => {
    const { pathname } = new URL(url)
    if (pathname.endsWith('/users/me')) return readUser()
    if (pathname.endsWith('/trips/1')) return Response.json({ id: 1, owner: user, participants: [user] })
    if (pathname.endsWith('/categories/')) return Response.json([])
    if (pathname.endsWith('/items/')) return Response.json({ items: [], total: 0 })
    throw new Error(`Unexpected request: ${pathname}`)
  })
  vi.stubGlobal('fetch', fetch)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/trips/:id', name: 'TripDetail', component: TripDetailView }],
  })
  await router.push('/trips/1?tab=budget')
  const wrapper = mount(TripDetailView, { global: { plugins: [router], stubs: { TripBudget: true } } })
  await flushPromises()

  expect(wrapper.get('[role="alert"]').text()).toContain('Перевірте підключення')
  expect(wrapper.findComponent(TripBudget).exists()).toBe(false)
  expect(wrapper.find('.loading').exists()).toBe(false)
  expect(fetch).toHaveBeenCalledTimes(1)

  const retry = () => wrapper.get('.error button').trigger('click')
  await retry()
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('Не вдалося завантажити дані поточного користувача')
  expect(auth.accessToken.value).toBe('token')
  expect(fetch).toHaveBeenCalledTimes(2)

  await retry()
  auth.setSession('rotated-token', user.username, { rotate: true })
  finishStale(Response.json({ id: 99, username: 'stale' }))
  await flushPromises()
  expect(wrapper.findComponent(TripBudget).exists()).toBe(false)
  expect(wrapper.find('.loading').exists()).toBe(false)
  expect(fetch).toHaveBeenCalledTimes(3)

  await retry()
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.getComponent(TripBudget).props('currentUserId')).toBe(user.id)
  expect(auth.accessToken.value).toBe('rotated-token')
  expect(sessionStorage.getItem(pendingKey)).toBe('stored pending operation')
})

test('a first settlement rejected with 429 clears only that pending attempt and releases the controls', async () => {
  const { modal, submit, writes } = await mountBudget(new Response(null, { status: 429 }))
  await submit()
  expect(writes).toHaveBeenCalledTimes(1)
  expect(sessionStorage.getItem(pendingKey)).toBeNull()
  expect(modal.props('pending')).toBeNull()
  expect(modal.props('disabled')).toBe(false)
  expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('Забагато запитів'))
  expect(auth.accessToken.value).toBe('token')
})

test.each([
  ['an invalid settlement confirmation', () => new Response('not JSON', { status: 200 })],
  ['a network failure', () => new TypeError('Failed to fetch')],
])('%s followed by a manual 429 keeps the pending payload and key', async (_, firstResponse) => {
  const { modal, submit, writes } = await mountBudget(
    firstResponse(),
    new Response(null, { status: 429 }),
    Response.json({ id: 23 }),
  )
  await submit()
  expect(writes).toHaveBeenCalledTimes(1)
  const saved = sessionStorage.getItem(pendingKey)
  const { payload } = JSON.parse(saved)
  expect(payload.idempotency_key).toEqual(expect.any(String))
  expect(modal.text()).toContain('Результат запиту невідомий')

  const retry = () => modal.get('.notice button.btn-save').trigger('click')
  await retry()
  await flushPromises()
  expect(writes.mock.calls).toEqual([[payload], [payload]])
  expect(sessionStorage.getItem(pendingKey)).toBe(saved)
  expect(modal.get('.notice button.btn-save').element.disabled).toBe(false)
  expect(toast.error).toHaveBeenLastCalledWith(expect.stringMatching(/Забагато запитів.*попередньої спроби/))

  await retry()
  await flushPromises()
  expect(writes.mock.calls).toEqual([[payload], [payload], [payload]])
  expect(sessionStorage.getItem(pendingKey)).toBeNull()
  expect(toast.success).toHaveBeenCalledTimes(1)
})