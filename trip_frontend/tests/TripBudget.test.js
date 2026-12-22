import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { toast } from 'vue3-toastify'
import { createMemoryHistory, createRouter } from 'vue-router'
import { useNavigation } from '@/router/navigation'
import auth from '@/stores/auth'
import TripBudget from '@/views/TripBudget.vue'
import TripDetailView from '@/views/TripDetailView.vue'
import TripHeader from '@/views/TripHeader.vue'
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
    if (pathname.endsWith('/trips/1')) return Response.json({ id: 1, owner: user })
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

async function mountWithPendingTripLoads() {
  const user = { id: 1, username: 'alice' }
  auth.setSession('token', user.username)
  const finishTrip = new Map()
  const fetch = vi.fn(async url => {
    const { pathname } = new URL(url)
    if (pathname.endsWith('/users/me')) return Response.json(user)
    if (pathname.endsWith('/categories/')) return Response.json([])
    if (pathname.endsWith('/trips/2/items/')) return Response.json({ items: [], total: 0 })
    const trip = pathname.match(/\/trips\/(1|2)$/)
    if (trip) return new Promise(resolve => { finishTrip.set(Number(trip[1]), resolve) })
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
  expect(finishTrip.has(1)).toBe(true)
  expect(wrapper.find('.loading').exists()).toBe(true)

  await router.push('/trips/2?tab=budget')
  await flushPromises()
  expect(finishTrip.has(2)).toBe(true)
  expect(wrapper.find('.loading').exists()).toBe(true)
  const tripB = { id: 2, title: 'Поїздка Б', owner: user, participants: [], total_items: 5, packed_items: 2 }
  return { wrapper, finishTrip, fetch, tripB, user }
}

test('a completed trip load cannot overwrite the trip opened while it was pending', async () => {
  const { wrapper, finishTrip, fetch, tripB, user } = await mountWithPendingTripLoads()
  finishTrip.get(2)(Response.json(tripB))
  await flushPromises()

  const expectTripB = () => {
    expect(wrapper.getComponent(TripHeader).props('trip')).toEqual(tripB)
    expect(wrapper.getComponent(TripBudget).props()).toMatchObject({ tripId: 2, ownerId: 1, currentUserId: 1, membershipVersion: 0 })
    expect(wrapper.get('.packing-progress-card').text()).toContain('2 із 5 речей (40%)')
    expect(wrapper.find('.loading, .error, .access-denied-card, .archive-banner').exists()).toBe(false)
  }
  expectTripB()
  const requestCount = fetch.mock.calls.length
  finishTrip.get(1)(Response.json({ id: 1, title: 'Поїздка А', owner: { id: 99 }, participants: [user], is_archived: true }))
  await flushPromises()

  expectTripB()
  expect(fetch).toHaveBeenCalledTimes(requestCount)
  expect(toast.success).not.toHaveBeenCalled()
  expect(toast.error).not.toHaveBeenCalled()
})

test('an old trip load error cannot interrupt the current trip loading state', async () => {
  const { wrapper, finishTrip, tripB } = await mountWithPendingTripLoads()
  const errorState = '.error, .access-denied-card, [role="alert"]'

  finishTrip.get(1)(new Response(null, { status: 429 }))
  await flushPromises()

  expect(wrapper.find('.loading').exists()).toBe(true)
  expect(wrapper.find(errorState).exists()).toBe(false)
  expect(toast.error).not.toHaveBeenCalled()

  finishTrip.get(2)(Response.json(tripB))
  await flushPromises()

  expect(wrapper.getComponent(TripHeader).props('trip')).toEqual(tripB)
  expect(wrapper.find('.loading').exists()).toBe(false)
  expect(wrapper.find(errorState).exists()).toBe(false)
  expect(toast.error).not.toHaveBeenCalled()
})

async function mountTripForRefresh() {
  const user = { id: 1, username: 'alice' }
  const trip = { id: 1, title: 'Початкова назва', owner: user, participants: [] }
  const readTrip = vi.fn().mockImplementationOnce(() => Response.json(trip))
  const readCategories = vi.fn().mockImplementation(() => Response.json([{ id: 1, name: 'Спорядження' }]))
  const writeTrip = vi.fn().mockImplementation(() => new Response(null, { status: 204 }))
  const readUser = vi.fn().mockImplementation(() => Response.json(user))
  auth.setSession('token', user.username)
  vi.stubGlobal('fetch', vi.fn(async (url, { method }) => {
    const { pathname } = new URL(url)
    if (pathname.endsWith('/users/me')) return readUser()
    if (pathname.endsWith('/trips/1')) return method === 'GET' ? readTrip() : writeTrip(method)
    if (pathname.endsWith('/categories/')) return readCategories()
    if (pathname.endsWith('/items/')) return Response.json({ items: [], total: 0 })
    throw new Error(`Unexpected request: ${pathname}`)
  }))
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/trips/:id', name: 'TripDetail', component: TripDetailView }],
  })
  router.addRoute({ path: '/', name: 'Home', component: { render: () => null } })
  await router.push('/trips/1')
  const wrapper = mount(TripDetailView, { global: { plugins: [router] } })
  await flushPromises()
  expect(wrapper.getComponent(TripHeader).props('trip')).toEqual(trip)
  return { wrapper, router, trip, readTrip, readCategories, readUser, writeTrip }
}

test('a temporary refresh error preserves the trip and a read-only retry clears the error', async () => {
  const { wrapper, trip, readTrip, readUser } = await mountTripForRefresh()
  readTrip.mockResolvedValueOnce(Response.json({ detail: 'Тимчасова помилка' }, { status: 503 }))
  window.dispatchEvent(new Event('focus'))
  await flushPromises()

  expect(wrapper.getComponent(TripHeader).props('trip')).toEqual(trip)
  expect(wrapper.get('.error').text()).toContain('Тимчасова помилка')
  expect(wrapper.get('.error button').text()).toBe('Спробувати ще раз')

  let finishRetry
  readTrip.mockImplementationOnce(() => new Promise(resolve => { finishRetry = resolve }))
  await wrapper.get('.error button').trigger('click')
  expect(wrapper.getComponent(TripHeader).props('trip')).toEqual(trip)
  expect(wrapper.find('.loading').exists()).toBe(false)
  expect(wrapper.get('.error button').element.disabled).toBe(true)
  const updated = { ...trip, title: 'Оновлена назва' }
  finishRetry(Response.json(updated))
  await flushPromises()

  expect(wrapper.getComponent(TripHeader).props('trip')).toEqual(updated)
  expect(wrapper.find('.error').exists()).toBe(false)
  expect(readUser).toHaveBeenCalledTimes(1)
  expect(readTrip).toHaveBeenCalledTimes(3)
})

test.each([
  [403, 'У вас немає доступу до цієї поїздки'],
  [404, 'Поїздку не знайдено'],
])('a confirmed trip GET %s clears the protected trip view and offers a return to the trip list', async (status, message) => {
  const { wrapper, router, readTrip } = await mountTripForRefresh()
  sessionStorage.setItem(pendingKey, 'stored pending operation')
  readTrip.mockResolvedValueOnce(Response.json({}, { status }))
  window.dispatchEvent(new Event('focus'))
  await flushPromises()

  const card = wrapper.get('.access-denied-card')
  expect(card.text()).toContain(message)
  expect(card.text().includes('Запитайте інвайт-посилання в організатора.')).toBe(status === 403)
  expect(wrapper.findComponent(TripHeader).exists()).toBe(false)
  expect(wrapper.text()).not.toContain('Спорядження')
  expect(sessionStorage.getItem(pendingKey)).toBe('stored pending operation')

  expect(card.get('button').text()).toBe('До списку поїздок')
  await card.get('button').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('Home')
  expect(readTrip).toHaveBeenCalledTimes(2)
})

test('a successful rename with a failed category refresh retries reads without repeating the rename', async () => {
  const { wrapper, trip, readTrip, readCategories, writeTrip } = await mountTripForRefresh()
  const renamed = { ...trip, title: 'Нова назва' }
  readTrip.mockImplementation(() => Response.json(renamed))
  readCategories.mockResolvedValueOnce(Response.json({ detail: 'Категорії недоступні' }, { status: 404 }))

  await wrapper.get('.rename-trip-btn').trigger('click')
  await wrapper.get('.rename-input').setValue(renamed.title)
  await wrapper.get('.rename-save-btn').trigger('click')
  await flushPromises()

  expect(toast.success).toHaveBeenCalledWith('Поїздку перейменовано.')
  expect(toast.error).not.toHaveBeenCalled()
  expect(wrapper.getComponent(TripHeader).props('trip')).toEqual(renamed)
  expect(wrapper.text()).toContain('Спорядження')
  expect(wrapper.get('.error').text()).toContain('Категорії недоступні')

  await wrapper.get('.error button').trigger('click')
  await flushPromises()
  expect(wrapper.find('.error').exists()).toBe(false)
  expect(readCategories).toHaveBeenCalledTimes(3)
  expect(writeTrip).toHaveBeenCalledTimes(1)
})

test('a blocked redirect after deleting a trip clears its context and retries only navigation', async () => {
  const { wrapper, router, readTrip, readUser, writeTrip } = await mountTripForRefresh()
  sessionStorage.setItem(pendingKey, 'stored pending operation')
  const { failure, blocked, retry } = useNavigation(router)
  const enterHome = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true)
  router.beforeEach(to => to.name === 'Home' ? enterHome() : true)

  await wrapper.get('.delete-trip-btn').trigger('click')
  await wrapper.get('.trip-action-modal .btn-danger').trigger('click')
  await flushPromises()

  expect(writeTrip).toHaveBeenCalledExactlyOnceWith('DELETE')
  expect(toast.success).toHaveBeenCalledTimes(1)
  expect(toast.error).not.toHaveBeenCalled()
  expect(router.currentRoute.value.name).toBe('TripDetail')
  expect(failure.value?.target).toEqual({ name: 'Home' })
  expect(blocked.value).toBe(true)
  expect(wrapper.findComponent(TripHeader).exists()).toBe(false)
  expect(wrapper.find('.trip-action-modal, .error').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('Спорядження')
  expect(sessionStorage.getItem(pendingKey)).toBe('stored pending operation')

  window.dispatchEvent(new Event('focus'))
  await retry()
  await flushPromises()

  expect(router.currentRoute.value.name).toBe('Home')
  expect(failure.value).toBeNull()
  expect(enterHome).toHaveBeenCalledTimes(2)
  expect(writeTrip).toHaveBeenCalledTimes(1)
  expect(readUser).toHaveBeenCalledTimes(1)
  expect(readTrip).toHaveBeenCalledTimes(1)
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