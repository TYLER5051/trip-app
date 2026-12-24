import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { toast } from 'vue3-toastify'
import { createMemoryHistory, createRouter } from 'vue-router'
import { useNavigation } from '@/router/navigation'
import auth from '@/stores/auth'
import { financePendingSlot } from '@/utils/financePending'
import TripBudget from '@/views/TripBudget.vue'
import TripExpenseForm from '@/views/TripExpenseForm.vue'
import TripDetailView from '@/views/TripDetailView.vue'
import TripHeader from '@/views/TripHeader.vue'
import TripSettlement from '@/views/TripSettlement.vue'
import TripTransactions from '@/views/TripTransactions.vue'

vi.mock('vue3-toastify', () => ({ toast: { error: vi.fn(), success: vi.fn() } }))
enableAutoUnmount(afterEach)
const pendingKey = 'trip-finance:1:1'
const settlementPending = (toUserId = 2) => ({ kind: 'settlement', payload: {
  type: 'bank_payout', from_user_id: null, to_user_id: toUserId, amount: '10.00',
  expected_finance_version: 7, idempotency_key: `00000000-0000-4000-8000-${String(toUserId).padStart(12, '0')}`,
} })
const reversalPending = { kind: 'reversal', id: 23, payload: { expected_finance_version: 7 } }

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

async function mountTripForRefresh({ categories = [{ id: 1, name: 'Спорядження' }], items = [], route = '/trips/1' } = {}) {
  const user = { id: 1, username: 'alice' }
  const trip = { id: 1, title: 'Початкова назва', owner: user, participants: [], total_items: items.length, packed_items: 1 }
  const readTrip = vi.fn(() => Response.json(trip))
  const readCategories = vi.fn(() => Response.json(categories))
  const readItems = vi.fn(({ q, offset }) => {
    const matches = items.filter(item => !q || item.name.includes(q))
    return Response.json({ items: matches.slice(offset, offset + 100), total: matches.length })
  })
  const writeTrip = vi.fn().mockImplementation(() => new Response(null, { status: 204 }))
  const writeChecklist = vi.fn(() => new Response(null, { status: 204 }))
  const readUser = vi.fn().mockImplementation(() => Response.json(user))
  auth.setSession('token', user.username)
  vi.stubGlobal('fetch', vi.fn(async (url, { method, body }) => {
    const { pathname, searchParams } = new URL(url)
    if (pathname.endsWith('/users/me')) return readUser()
    if (pathname.endsWith('/trips/1')) return method === 'GET' ? readTrip() : writeTrip(method)
    if (pathname.endsWith('/categories/') && method === 'GET') return readCategories()
    if (pathname.endsWith('/items/') && method === 'GET') {
      return readItems({ q: searchParams.get('q'), offset: Number(searchParams.get('offset')) })
    }
    if (method !== 'GET' && /\/(categories|items)\/(\d+)?(?:\/assign)?$/.test(pathname)) {
      return writeChecklist(method, pathname, body && JSON.parse(body))
    }
    throw new Error(`Unexpected request: ${pathname}`)
  }))
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/trips/:id', name: 'TripDetail', component: TripDetailView }],
  })
  router.addRoute({ path: '/', name: 'Home', component: { render: () => null } })
  await router.push(route)
  const wrapper = mount(TripDetailView, { global: { plugins: [router], stubs: { TripBudget: true } } })
  await flushPromises()
  expect(wrapper.getComponent(TripHeader).props('trip')).toEqual(trip)
  return { wrapper, router, trip, readTrip, readCategories, readItems, readUser, writeTrip, writeChecklist }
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
  writeTrip.mockImplementationOnce(() => Response.json(renamed))
  readTrip.mockImplementation(() => Response.json(renamed))
  readCategories.mockResolvedValueOnce(Response.json({ detail: 'Категорії недоступні' }, { status: 404 }))

  await wrapper.get('.rename-trip-btn').trigger('click')
  await wrapper.get('.rename-input').setValue(renamed.title)
  await wrapper.get('.rename-save-btn').trigger('click')
  await flushPromises()

  expect(toast.success).toHaveBeenCalledWith('Поїздку перейменовано.')
  expect(toast.error).not.toHaveBeenCalled()
  expect(wrapper.find('.rename-form').exists()).toBe(false)
  expect(wrapper.getComponent(TripHeader).props('trip')).toEqual(renamed)
  expect(wrapper.text()).toContain('Спорядження')
  expect(wrapper.get('.error').text()).toContain('Категорії недоступні')

  await wrapper.get('.error button').trigger('click')
  await flushPromises()
  expect(wrapper.find('.error').exists()).toBe(false)
  expect(readCategories).toHaveBeenCalledTimes(3)
  expect(writeTrip).toHaveBeenCalledTimes(1)
})

const checklistCategories = [
  { id: 11, name: 'Інше' }, { id: 12, name: '__proto__' },
  { id: 13, name: 'constructor' }, { id: 14, name: 'Порожня' },
]
const checklistItems = [
  { id: 21, category_id: 11, name: 'Намет', quantity: 1, assignments: [] },
  { id: 22, category_id: null, name: 'Карта', quantity: 1, assignments: [] },
  { id: 23, category_id: 12, name: 'Ліхтар', quantity: 1, assignments: [] },
  { id: 24, category_id: 13, name: 'Термос', quantity: 1, assignments: [] },
  { id: 25, category_id: 11, name: 'Рюкзак', quantity: 1, assignments: [{ quantity: 1, user: { id: 1, username: 'alice' } }] },
]
const mountChecklist = () => mountTripForRefresh({ categories: checklistCategories, items: checklistItems })
const checklistFilter = wrapper => wrapper.findAll('.item-filters select')[1]
const checklistGroups = wrapper => wrapper.findAll('.category-group').map(group => [
  group.get('.category-title').text(), group.findAll('.item-name').map(item => item.text()),
])
const focusTrip = () => window.dispatchEvent(new Event('focus'))

test('checklist focus refreshes assignments with unchanged progress and shares the in-flight GET', async () => {
  const { wrapper, trip, readItems, readTrip } = await mountChecklist()
  await wrapper.get('input[type="search"]').setValue('Рюкзак')
  focusTrip()
  await flushPromises()
  expect(checklistGroups(wrapper)).toEqual([['Інше: 1/1', ['Рюкзак']]])
  await checklistFilter(wrapper).setValue('11')
  expect(wrapper.get('.assignee-badge').text()).toContain('alice')
  const progress = wrapper.get('.progress-label').text()
  const updated = { ...checklistItems[4], assignments: [{ quantity: 1, user: { id: 2, username: 'bob' } }] }
  const response = Promise.withResolvers()
  const tripResponse = Promise.withResolvers()
  readItems.mockReturnValueOnce(response.promise)
  readTrip.mockReturnValueOnce(tripResponse.promise)
  readItems.mockClear()
  readTrip.mockClear()

  focusTrip()
  focusTrip()
  expect(readItems).toHaveBeenCalledExactlyOnceWith({ q: 'Рюкзак', offset: 0 })
  expect(readTrip).toHaveBeenCalledTimes(1)
  response.resolve(Response.json({ items: [updated], total: 1 }))
  tripResponse.resolve(Response.json(trip))
  await flushPromises()

  expect(wrapper.get('.progress-label').text()).toBe(progress)
  expect(checklistFilter(wrapper).element.value).toBe('11')
  expect(wrapper.get('input[type="search"]').element.value).toBe('Рюкзак')
  expect(wrapper.get('.assignee-badge').text()).toContain('bob')

  await checklistFilter(wrapper).setValue('')
  await wrapper.get('input[type="search"]').setValue('')
  focusTrip()
  await flushPromises()
  expect(checklistGroups(wrapper).map(([title]) => title)).toEqual([
    'Інше: 1/2', '__proto__: 0/1', 'constructor: 0/1', 'Порожня: 0/0', 'Без категорії: 0/1',
  ])
})

test('a failed later page preserves the last complete checklist; retry reads all pages without writing', async () => {
  const items = Array.from({ length: 101 }, (_, id) => ({ ...checklistItems[0], id: id + 1, name: `Річ ${id + 1}` }))
  const { wrapper, readItems, readTrip, readCategories, writeChecklist } = await mountTripForRefresh({ categories: checklistCategories, items })
  expect(wrapper.findAll('.item-row')).toHaveLength(101)
  readItems.mockImplementationOnce(() => Response.json({ items: items.slice(0, 100), total: 102 }))
  readItems.mockImplementationOnce(() => Response.json({ detail: 'Тимчасова помилка' }, { status: 503 }))
  focusTrip()
  await flushPromises()

  expect(wrapper.get('.items-read-error').text()).toContain('можуть бути застарілими')
  expect(wrapper.get('.items-read-error').text()).not.toContain('Перевірте підключення')
  expect(wrapper.get('.items-read-error button').text()).toBe('Оновити дані')
  expect(wrapper.get('input[type="search"]').isVisible()).toBe(true)
  expect(wrapper.findAll('.item-row')).toHaveLength(101)
  expect(wrapper.find('.items-empty').exists()).toBe(false)
  readItems.mockClear()
  readTrip.mockClear()
  readCategories.mockClear()
  await wrapper.get('.items-read-error button').trigger('click')
  await flushPromises()

  expect(readItems.mock.calls).toEqual([[{ q: null, offset: 0 }], [{ q: null, offset: 100 }]])
  expect(readTrip).not.toHaveBeenCalled()
  expect(readCategories).not.toHaveBeenCalled()
  expect(writeChecklist).not.toHaveBeenCalled()
  expect(toast.error).not.toHaveBeenCalled()
  expect(wrapper.find('.items-read-error').exists()).toBe(false)
  expect(wrapper.findAll('.item-row')).toHaveLength(101)
})

test('an old focus GET cannot undo a successful assignment or clear the new read status', async () => {
  const { wrapper, readItems, writeChecklist } = await mountChecklist()
  const stale = Promise.withResolvers()
  const fresh = Promise.withResolvers()
  readItems.mockReturnValueOnce(stale.promise).mockReturnValueOnce(fresh.promise)
  const updated = { ...checklistItems[0], assignments: checklistItems[4].assignments }
  writeChecklist.mockImplementationOnce(() => Response.json(updated))

  focusTrip()
  await wrapper.get('input[title="Взяти річ"]').trigger('click')
  await flushPromises()
  expect(writeChecklist).toHaveBeenCalledExactlyOnceWith('POST', expect.stringMatching(/\/items\/21\/assign$/), { quantity: 1 })
  expect(wrapper.findAll('.assignee-badge')).toHaveLength(2)
  expect(wrapper.get('[role="status"]').text()).toContain('Оновлюємо список')

  stale.resolve(Response.json({ items: checklistItems, total: checklistItems.length }))
  await flushPromises()
  expect(wrapper.findAll('.assignee-badge')).toHaveLength(2)
  expect(wrapper.get('[role="status"]').text()).toContain('Оновлюємо список')

  fresh.resolve(Response.json({ detail: 'Тимчасова помилка' }, { status: 503 }))
  await flushPromises()
  expect(wrapper.findAll('.assignee-badge')).toHaveLength(2)
  expect(wrapper.get('.items-read-error').text()).toContain('можуть бути застарілими')
  expect(toast.error).not.toHaveBeenCalled()
})

test('budget focus skips checklist reads; a first checklist error is not shown as an empty list', async () => {
  const { wrapper, router, readItems } = await mountTripForRefresh({ route: '/trips/1?tab=budget' })
  focusTrip()
  await flushPromises()
  expect(readItems).not.toHaveBeenCalled()

  const initial = Promise.withResolvers()
  readItems.mockReturnValueOnce(initial.promise)
  await router.push('/trips/1?tab=items')
  expect(wrapper.get('[role="status"]').text()).toContain('Завантажуємо список')
  initial.resolve(Response.json({ detail: 'Тимчасова помилка' }, { status: 503 }))
  await flushPromises()
  expect(wrapper.get('.items-read-error').text()).not.toContain('застарілими')
  expect(wrapper.get('.items-read-error button').text()).toBe('Спробувати ще раз')
  expect(wrapper.find('input[type="search"]').exists()).toBe(false)
  expect(wrapper.find('.items-empty').exists()).toBe(false)

  await wrapper.get('.items-read-error button').trigger('click')
  await flushPromises()
  expect(wrapper.get('.items-empty').text()).toContain('немає жодної речі')

  readItems.mockRejectedValueOnce(new TypeError('Failed to fetch'))
  await wrapper.get('input[type="search"]').setValue('Невідома річ')
  focusTrip()
  await flushPromises()
  expect(wrapper.get('.items-read-error').text()).toContain('Перевірте підключення')
  expect(wrapper.find('.items-empty').exists()).toBe(false)
  expect(wrapper.get('input[type="search"]').isVisible()).toBe(true)
  await wrapper.get('.items-read-error button').trigger('click')
  await flushPromises()
  expect(wrapper.get('.items-empty').text()).toBe('За вашим запитом нічого не знайдено')
  expect(checklistGroups(wrapper)).toEqual([])
  expect(wrapper.get('input[type="search"]').element.value).toBe('Невідома річ')
})

test('a late read error from the previous search cannot replace the current checklist status', async () => {
  const { wrapper, readItems } = await mountChecklist()
  await checklistFilter(wrapper).setValue('11')
  const stale = Promise.withResolvers()
  const current = Promise.withResolvers()
  readItems.mockReturnValueOnce(stale.promise).mockReturnValueOnce(current.promise)
  focusTrip()
  await wrapper.get('input[type="search"]').setValue('Намет')
  focusTrip()
  expect(readItems.mock.calls.slice(-2)).toEqual([[{ q: null, offset: 0 }], [{ q: 'Намет', offset: 0 }]])

  stale.resolve(Response.json({ detail: 'Помилка старого запиту' }, { status: 503 }))
  await flushPromises()
  expect(wrapper.find('.items-read-error').exists()).toBe(false)
  expect(wrapper.get('[role="status"]').text()).toContain('Завантажуємо список')

  current.resolve(Response.json({ items: [checklistItems[0]], total: 1 }))
  await flushPromises()
  expect(checklistFilter(wrapper).element.value).toBe('11')
  expect(checklistGroups(wrapper)).toEqual([['Інше: 0/1', ['Намет']]])
  expect(wrapper.find('[role="status"]').exists()).toBe(false)
})

test('checklist groups every item by ID, preserving special names, the empty category and separate null', async () => {
  const { wrapper } = await mountChecklist()
  expect(checklistGroups(wrapper)).toEqual([
    ['Інше: 1/2', ['Намет', 'Рюкзак']],
    ['__proto__: 0/1', ['Ліхтар']],
    ['constructor: 0/1', ['Термос']],
    ['Порожня: 0/0', []],
    ['Без категорії: 0/1', ['Карта']],
  ])
  expect(wrapper.findAll('.category-group')[4].find('.category-actions').exists()).toBe(false)
  await checklistFilter(wrapper).setValue('11')
  await wrapper.get('.item-filters input').setValue(true)
  expect(checklistGroups(wrapper)).toEqual([['Інше: 1/2', ['Намет']]])
  await checklistFilter(wrapper).findAll('option').at(-1).setValue()
  expect(checklistGroups(wrapper)).toEqual([['Без категорії: 0/1', ['Карта']]])
})

test('category rename preserves the filter and group DOM identity; deletion resets the filter', async () => {
  const { wrapper, readTrip, trip, readCategories, readItems, writeChecklist } = await mountChecklist()
  readTrip.mockImplementation(() => Response.json(trip))
  await checklistFilter(wrapper).setValue('11')
  const group = wrapper.get('.category-group')
  const element = group.element
  const renamed = { id: 11, name: 'Оновлена' }
  writeChecklist.mockImplementationOnce(() => Response.json(renamed))
  readCategories.mockImplementationOnce(() => Response.json([renamed, ...checklistCategories.slice(1)]))
  readItems.mockImplementationOnce(() => Response.json({ total: checklistItems.length, items: checklistItems.map(item => item.category_id === 11
    ? { ...item, category: checklistCategories[0] } : item) }))
  await group.get('[title="Перейменувати категорію"]').trigger('click')
  await group.get('.rename-input').setValue(renamed.name)
  await group.get('.cat-action.save').trigger('click')
  await flushPromises()

  expect(writeChecklist).toHaveBeenLastCalledWith('PATCH', expect.stringMatching(/\/categories\/11$/), { name: renamed.name })
  expect(group.find('.rename-input').exists()).toBe(false)
  expect(checklistFilter(wrapper).element.value).toBe('11')
  expect(wrapper.get('.category-group').element).toBe(element)
  expect(checklistGroups(wrapper)).toEqual([['Оновлена: 1/2', ['Намет', 'Рюкзак']]])

  readCategories.mockImplementationOnce(() => Response.json(checklistCategories.slice(1)))
  readItems.mockImplementationOnce(() => Response.json({ total: checklistItems.length, items: checklistItems.map(item => item.category_id === 11
    ? { ...item, category_id: null } : item) }))
  await group.get('[title="Видалити категорію"]').trigger('click')
  expect(wrapper.get('.delete-cat-modal .hint').text()).toContain('Речей у категорії: 2')
  await wrapper.get('.delete-cat-modal .btn-danger').trigger('click')
  await flushPromises()

  expect(checklistFilter(wrapper).element.value).toBe('')
  expect(checklistGroups(wrapper)).toEqual([
    ['__proto__: 0/1', ['Ліхтар']], ['constructor: 0/1', ['Термос']], ['Порожня: 0/0', []],
    ['Без категорії: 1/3', ['Намет', 'Карта', 'Рюкзак']],
  ])
})

test('drag and drop distinguishes a real category, null and a drop in the same group', async () => {
  const { wrapper, trip, readTrip, writeChecklist } = await mountChecklist()
  readTrip.mockImplementation(() => Response.json(trip))
  const drag = async (from, to) => {
    const groups = wrapper.findAll('.category-group')
    const dataTransfer = { setData: vi.fn() }
    await groups[from].get('.item-row').trigger('dragstart', { dataTransfer })
    await groups[to].trigger('dragover')
    expect(groups[to].classes()).toContain('drag-over')
    await groups[to].trigger('drop')
    await flushPromises()
    expect(wrapper.find('.drag-over').exists()).toBe(false)
  }

  await drag(0, 0)
  expect(writeChecklist).not.toHaveBeenCalled()
  await drag(0, 4)
  expect(writeChecklist).toHaveBeenLastCalledWith('PATCH', expect.stringMatching(/\/items\/21$/), { category_id: null })
  await drag(4, 0)
  expect(writeChecklist).toHaveBeenLastCalledWith('PATCH', expect.stringMatching(/\/items\/22$/), { category_id: 11 })
  expect(writeChecklist).toHaveBeenCalledTimes(2)
})

test('the add-item form selects a newly created category by the ID returned by the API', async () => {
  const { wrapper, trip, readTrip, readCategories, writeChecklist } = await mountChecklist()
  readTrip.mockImplementation(() => Response.json(trip))
  writeChecklist.mockImplementationOnce(() => Response.json({ id: 15, name: 'Нова категорія' }))
  readCategories.mockImplementationOnce(() => Response.json([...checklistCategories, { id: 15, name: 'Інша назва' }]))

  await wrapper.get('.category-toggle a').trigger('click')
  const form = wrapper.findAll('.add-item-card form')[1]
  await form.get('input').setValue('Нова категорія')
  await form.trigger('submit')
  await flushPromises()

  expect(writeChecklist).toHaveBeenCalledExactlyOnceWith('POST', expect.stringMatching(/\/categories\/$/), { name: 'Нова категорія' })
  expect(wrapper.get('.item-form select').element.value).toBe('15')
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

async function mountPendingSettlement(post = () => Response.json({ id: 23 })) {
  const alice = { id: 1, username: 'alice' }
  const bob = { id: 2, username: 'bob' }
  const trip = { id: 1, owner: alice, participants: [bob] }
  const transferred = { ...trip, owner: bob, participants: [alice] }
  const operation = toUserId => JSON.stringify(settlementPending(toUserId))
  const pendingAlice = operation(bob.id)
  auth.setSession('alice-token', alice.username)
  sessionStorage.setItem(pendingKey, pendingAlice)

  let currentTrip = trip
  let finishCheck
  let delayCheck = false
  const fetch = vi.fn(async (url, { headers, method }) => {
    const { pathname } = new URL(url)
    if (method === 'POST') return post()
    if (pathname.endsWith('/transfer-owner')) {
      currentTrip = transferred
      return Response.json(transferred)
    }
    if (pathname.endsWith('/users/me')) return Response.json(headers.Authorization === 'Bearer alice-token' ? alice : bob)
    if (pathname.endsWith('/trips/1')) {
      if (delayCheck) {
        delayCheck = false
        return new Promise(resolve => { finishCheck = resolve })
      }
      return Response.json(currentTrip)
    }
    if (pathname.endsWith('/categories/') || pathname.endsWith('/transactions')) return Response.json([])
    if (pathname.endsWith('/items/')) return Response.json({ items: [], total: 0 })
    if (pathname.endsWith('/overview')) return Response.json({ participants: [{ user: alice }, { user: bob }] })
    if (pathname.endsWith('/settlement')) return Response.json({ finance_version: 7 })
    if (pathname.endsWith('/budget')) return Response.json({ total: 0, contributions: [], expenses: [] })
    throw new Error(`Unexpected request: ${pathname}`)
  })
  vi.stubGlobal('fetch', fetch)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/trips/:id', name: 'TripDetail', component: TripDetailView },
      { path: '/login', name: 'Login', component: { render: () => null } },
    ],
  })
  await router.push('/trips/1?tab=budget')
  const wrapper = mount(TripDetailView, { global: { plugins: [router] } })
  await flushPromises()
  await wrapper.get('.finance-notice button').trigger('click')
  await flushPromises()

  const modal = wrapper.getComponent(TripSettlement)
  delayCheck = true
  await modal.get('.notice button.btn-save').trigger('click')
  expect(finishCheck).toBeTypeOf('function')
  expect(fetch).toHaveBeenLastCalledWith(expect.stringMatching(/\/trips\/1$/), expect.objectContaining({
    method: 'GET', headers: expect.objectContaining({ Authorization: 'Bearer alice-token' }),
  }))

  return {
    wrapper, modal, bob, pendingAlice, operation, router,
    posts: () => fetch.mock.calls.filter(([, options]) => options.method === 'POST'),
    finishCheck: () => finishCheck(Response.json(trip)),
  }
}

test('FE-TEST-011: a delayed retry cannot POST Alice’s pending payload under Bob’s session', async () => {
  const { wrapper, bob, pendingAlice, operation, posts, finishCheck } = await mountPendingSettlement()
  const bobKey = `trip-finance:1:${bob.id}`
  const pendingBob = operation(1)
  expect(posts()).toEqual([])
  expect(sessionStorage.getItem(pendingKey)).toBe(pendingAlice)

  auth.setSession('bob-token', bob.username)
  sessionStorage.setItem(pendingKey, pendingAlice)
  sessionStorage.setItem(bobKey, pendingBob)
  try {
    await flushPromises()
    const budget = wrapper.getComponent(TripBudget)
    expect(budget.props('currentUserId')).toBe(bob.id)
    const review = budget.get('.finance-notice button')
    expect(review.element.disabled).toBe(false)

    finishCheck()
    await flushPromises()
    expect(posts()).toEqual([])
    expect(sessionStorage.getItem(pendingKey)).toBe(pendingAlice)
    expect(sessionStorage.getItem(bobKey)).toBe(pendingBob)
    expect(review.element.disabled).toBe(false)
    expect(toast.success).not.toHaveBeenCalled()
    expect(toast.error).not.toHaveBeenCalled()
  } finally {
    sessionStorage.removeItem(bobKey)
  }
})

test('a delayed retry cannot use an owner response superseded by an ownership transfer', async () => {
  const { wrapper, modal, bob, pendingAlice, posts, finishCheck } = await mountPendingSettlement()
  await wrapper.get('.transfer-participant-btn').trigger('click')
  await wrapper.get('.trip-action-modal .btn-danger').trigger('click')
  await flushPromises()
  expect(wrapper.getComponent(TripBudget).props('ownerId')).toBe(bob.id)

  finishCheck()
  await flushPromises()
  expect(posts()).toEqual([])
  expect(sessionStorage.getItem(pendingKey)).toBe(pendingAlice)
  expect(modal.props('disabled')).toBe(false)
  expect(modal.props('retryUnavailable')).toBe(true)
  expect(toast.error).not.toHaveBeenCalled()
})

test('FE-TEST-004: restore only valid settlement and reversal records', () => {
  const settlement = settlementPending()
  const cases = [
    [JSON.stringify(settlement), settlement],
    [JSON.stringify(reversalPending), reversalPending],
    ['{', null],
    ...[
      null, [], {}, { kind: 'unknown', payload: settlement.payload },
      { ...settlement, payload: { ...settlement.payload, amount: '0.00' } },
      { ...settlement, payload: { ...settlement.payload, idempotency_key: 'invalid' } },
      { ...settlement, payload: { ...settlement.payload, type: 'repayment' } },
      { ...reversalPending, id: '23' },
      { ...reversalPending, payload: { expected_finance_version: 0 } },
      { ...reversalPending, payload: { ...reversalPending.payload, idempotency_key: settlement.payload.idempotency_key } },
    ].map(operation => [JSON.stringify(operation), null]),
  ]
  auth.setSession('token', 'alice')
  const slot = financePendingSlot(1, 1)
  for (const [raw, expected] of cases) {
    sessionStorage.setItem(pendingKey, raw)
    expect(slot.read()).toEqual(expected)
  }
})

function pendingBudgetHarness(write, read = () => undefined) {
  const user = { id: 1, username: 'alice' }
  const tx = {
    id: reversalPending.id, type: 'bank_payout', to_user: user, created_by: user, amount: '10.00',
    created_at: '2026-01-01T00:00:00Z',
  }
  let version = 7
  let snapshot
  auth.setSession('token', user.username)
  vi.stubGlobal('confirm', vi.fn(() => true))
  vi.stubGlobal('fetch', vi.fn(async (url, options) => {
    const { pathname, searchParams } = new URL(url)
    if (options.method !== 'GET') return write(pathname, options.body)
    const response = read(pathname, searchParams)
    if (response) return response
    if (pathname.endsWith('/trips/1')) return Response.json({ id: 1, owner: user })
    if (pathname.endsWith('/overview')) return Response.json({ participants: [{ user }] })
    if (pathname.endsWith('/transactions')) return Response.json([tx])
    if (pathname.endsWith('/settlement')) {
      if (snapshot) {
        const delayed = snapshot
        snapshot = null
        return delayed
      }
      return Response.json({ finance_version: version, bank_balance: '10', bank_payouts: [{ user, amount: '10' }] })
    }
    if (pathname.endsWith('/budget')) return Response.json({ total: 0, contributions: [], expenses: [] })
    throw new Error(`Unexpected request: ${pathname}`)
  }))
  const mountBudget = async (tripId = 1, members = [user]) => {
    const budget = mount(TripBudget, { props: {
      tripId, currentUserId: 1, ownerId: 1, members, refreshMembership: async () => true,
    } })
    await flushPromises()
    return budget
  }
  const openSettlement = async (budget, pending = false) => {
    const button = pending ? budget.findAll('.finance-notice button').find(item => item.text() === 'Переглянути запит')
      : budget.get('.budget-actions button:last-child')
    await button.trigger('click')
    await flushPromises()
    return budget.getComponent(TripSettlement)
  }
  const submit = async modal => {
    await modal.get('.settlement-row button').trigger('click')
    await modal.get('form').trigger('submit')
    await flushPromises()
  }
  const retry = async (budget, kind) => {
    const button = kind === 'reversal' ? budget.findAll('.finance-notice button').find(button => button.text().startsWith('Повторити скасування'))
      : (await openSettlement(budget, true)).get('.notice button.btn-save')
    await button.trigger('click')
    await flushPromises()
  }
  const reverse = budget => budget.getComponent(TripTransactions).vm.$emit('reverse', tx)
  return { mountBudget, openSettlement, submit, retry, reverse,
    setVersion: value => { version = value }, delaySnapshot: promise => { snapshot = promise },
  }
}

test('finance read failures are grouped, preserve successful sections and retry only failed GETs', async () => {
  const write = vi.fn()
  let fail = new Set(['overview', 'budget'])
  const read = vi.fn(path => fail.has(path.split('/').at(-1)) ? new Response(null, { status: 503 }) : undefined)
  const { mountBudget, openSettlement } = pendingBudgetHarness(write, read)
  const budget = await mountBudget()
  expect(budget.get('.finance-notice span').text()).toBe('Сервер не зміг завантажити дані.')
  expect(budget.text()).not.toContain('Перевірте підключення')
  expect(budget.text()).not.toContain('Поки що немає внесків.')
  expect(budget.get('.transaction-row').exists()).toBe(true)
  expect(budget.findAll('.finance-notice')).toHaveLength(1)

  fail = new Set()
  read.mockClear()
  await budget.get('.finance-notice button').trigger('click')
  await flushPromises()
  expect(read.mock.calls.map(([path]) => path.split('/').at(-1)).sort()).toEqual(['budget', 'overview'])
  expect(budget.text()).toContain('Поки що немає внесків.')

  fail = new Set(['transactions'])
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(budget.text()).toContain('Показано останню завантажену фінансову історію.')
  expect(budget.get('.transactions [role="status"] button').text()).toBe('Повторити читання')
  expect(budget.get('.transaction-row button').element.disabled).toBe(true)
  expect(budget.get('.budget-actions button').element.disabled).toBe(false)
  const modal = await openSettlement(budget)
  expect(modal.text()).not.toContain('Сервер не зміг завантажити дані.')
  expect(write).not.toHaveBeenCalled()
  expect(toast.error).not.toHaveBeenCalled()
})

test('an unknown create result requires successful read-only reconciliation and manual review', async () => {
  const write = vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch'))
  let failRecords = false
  const { mountBudget } = pendingBudgetHarness(write, path =>
    failRecords && path.endsWith('/budget') ? new Response(null, { status: 503 }) : undefined)
  const budget = await mountBudget()
  const add = budget.get('.budget-actions button')
  await add.trigger('click')
  await budget.get('.contribution-modal input[inputmode="decimal"]').setValue('10')
  await budget.get('.contribution-modal form').trigger('submit')
  await flushPromises()
  expect(write).toHaveBeenCalledTimes(1)
  expect(add.element.disabled).toBe(true)
  expect(budget.text()).toContain('Результат створення внеску невідомий')

  const reconcile = () => budget.get('.review-notice button').trigger('click')
  expect(budget.get('.review-notice button').text()).toBe('Оновити список')
  failRecords = true
  await reconcile()
  await flushPromises()
  expect(budget.get('.review-notice button').text()).toBe('Оновити список')
  expect(add.element.disabled).toBe(true)

  failRecords = false
  await reconcile()
  await flushPromises()
  expect(add.element.disabled).toBe(true)
  expect(budget.findAll('.review-notice button')).toHaveLength(1)
  expect(budget.get('.review-notice button').text()).toBe('Завершити звірку')
  await budget.get('.review-notice button').trigger('click')
  expect(add.element.disabled).toBe(false)
  expect(write).toHaveBeenCalledTimes(1)
  expect(toast.error).not.toHaveBeenCalled()
})

test('an expense sent before unmount requires review only on its trip, including remaining pages', async () => {
  let finishWrite
  const write = vi.fn(() => new Promise(resolve => { finishWrite = resolve }))
  const key = 'trip-finance-review:1:1:expenses'
  const { mountBudget } = pendingBudgetHarness(write, (path, params) => {
    if (!path.endsWith('/trips/1/budget')) return
    const id = Number(params.get('offset')) ? 2 : 1
    return Response.json({ total: 2, contributions: [], expenses: [{ id, name: `Витрата ${id}`, amount: '10.00',
      paid_from_pool: true, created_at: '2026-01-01T00:00:00Z' }] })
  })
  const first = await mountBudget()
  await first.findAll('.budget-action-btn')[1].trigger('click')
  await flushPromises()
  const form = first.getComponent(TripExpenseForm)
  await form.get('input[required]:not([inputmode])').setValue('Витрата')
  await form.get('input[required][inputmode="decimal"]').setValue('10')
  await form.get('.split-btn').trigger('click')
  await form.get('form').trigger('submit')
  expect(write).toHaveBeenCalledTimes(1)
  const id = sessionStorage.getItem(key)
  expect(id).toBeTruthy()
  first.unmount()

  const other = await mountBudget(2)
  expect(other.findAll('.budget-action-btn')[1].element.disabled).toBe(false)
  finishWrite(new Response(null, { status: 503 }))
  await flushPromises()
  expect(other.find('.review-notice').exists()).toBe(false)
  expect(sessionStorage.getItem(key)).toBe(id)
  const sameTrip = await mountBudget()
  expect(sameTrip.findAll('.budget-action-btn').map(button => button.element.disabled)).toEqual([false, true, false])
  await sameTrip.get('.review-notice button').trigger('click')
  await flushPromises()
  expect(sameTrip.get('.review-notice button').element.disabled).toBe(true)
  await sameTrip.get('.load-more').trigger('click')
  await flushPromises()
  expect(sameTrip.text()).toContain('Витрата 2')
  await sameTrip.get('.review-notice button').trigger('click')
  expect(sessionStorage.getItem(key)).toBeNull()
  expect(write).toHaveBeenCalledTimes(1)
  expect(toast.error).not.toHaveBeenCalled()
  expect(toast.success).not.toHaveBeenCalled()
})

const invalidAmounts = [
  ['10000000000.000', 'не може перевищувати'],
  ['0.000', 'більшою за нуль'],
  ['-1,000', 'більшою за нуль'],
  ['1,001', 'без дробових копійок'],
  ['1.23100', 'без дробових копійок'],
  ['1e2', 'Введіть число'],
]

async function expectBlockedAmount(form, input, value, message, write) {
  await input.setValue(value)
  expect(form.get('button[type="submit"]').element.disabled).toBe(true)
  expect(form.text()).toContain(message)
  await form.trigger('submit')
  expect(write).not.toHaveBeenCalled()
}

test.each(['create', 'edit'])('FE-TEST-001: contribution %s validates and sends a decimal string', async mode => {
  const user = { id: 1, username: 'alice' }
  const date = '2026-01-01T00:00:00Z'
  const write = vi.fn(() => Response.json({ id: 4 }))
  const { mountBudget } = pendingBudgetHarness(write, path => path.endsWith('/budget') ? Response.json({
    total: 1, contributions: [{ id: 4, user, amount: '1.00', created_at: date }], expenses: [],
  }) : undefined)
  const budget = await mountBudget()
  await budget.get(mode === 'create' ? '.budget-action-btn' : '.entry-actions [title="Редагувати"]').trigger('click')
  const form = budget.get('.contribution-modal form')
  const input = form.get('input[inputmode="decimal"]')
  for (const [value, message] of invalidAmounts) await expectBlockedAmount(form, input, value, message, write)

  const [value, expected] = mode === 'create' ? [' 09999999999,990 ', '9999999999.99'] : ['0.0100', '0.01']
  await input.setValue(value)
  expect(form.get('button[type="submit"]').element.disabled).toBe(false)
  await form.trigger('submit')
  await flushPromises()
  const path = `/trips/1/budget/contributions${mode === 'edit' ? '/4' : ''}`
  expect(write.mock.calls).toEqual([[path, JSON.stringify({ amount: expected, note: null })]])
})

test.each(['create', 'edit'])('FE-TEST-001: expense %s validates the exact share payload', async mode => {
  const user = { id: 1, username: 'alice' }
  const bob = { id: 2, username: 'bob' }
  const write = vi.fn(() => Response.json({ id: 5 }))
  const { mountBudget } = pendingBudgetHarness(write, path => {
    if (path.endsWith('/overview')) return Response.json({ participants: [{ user }, { user: bob }] })
    if (path.endsWith('/budget')) return Response.json({ total: 1, contributions: [], expenses: [{
      id: 5, name: 'Витрата', amount: '0.30', created_by: user, paid_from_pool: true,
      created_at: '2026-01-01T00:00:00Z', shares: [{ user, amount: '0.10' }, { user: bob, amount: '0.20' }],
    }] })
  })
  const budget = await mountBudget(1, [user, bob])
  const open = mode === 'create' ? budget.findAll('.budget-action-btn')[1] : budget.get('.entry-actions [title="Редагувати"]')
  await open.trigger('click')
  await flushPromises()
  const form = budget.getComponent(TripExpenseForm).get('form')
  await form.get('input[required]:not([inputmode])').setValue('Витрата')
  const amount = form.get('input[required][inputmode="decimal"]')
  const [firstShare, secondShare] = form.findAll('.share-amount')
  for (const [value, message] of invalidAmounts) await expectBlockedAmount(form, amount, value, message, write)

  await amount.setValue('0,300')
  await secondShare.setValue('0.200')
  for (const [value, message] of invalidAmounts) {
    await expectBlockedAmount(form, firstShare, value, message, write)
    expect(form.get('.sum-diff').text()).toContain('Частка (alice):')
  }
  await expectBlockedAmount(form, firstShare, '0.104', 'без дробових копійок', write)
  await expectBlockedAmount(form, firstShare, '0.11', 'перевищує на', write)
  await firstShare.setValue(' 00,100 ')
  expect(form.text()).toContain('✓ сходиться')

  await amount.setValue('9999999999,990')
  await form.get('.split-btn').trigger('click')
  expect([firstShare.element.value, secondShare.element.value]).toEqual(['5000000000.00', '4999999999.99'])
  await expectBlockedAmount(form, secondShare, '5000000000.00', 'перевищує на', write)
  if (mode === 'create') {
    await amount.setValue('0,300')
    await firstShare.setValue(' 00,100 ')
    await secondShare.setValue('0.2')
  } else {
    await secondShare.setValue('4999999999.9900')
  }
  expect(form.get('button[type="submit"]').element.disabled).toBe(false)
  await form.trigger('submit')
  await flushPromises()
  expect(write).toHaveBeenCalledTimes(1)
  const [path, raw] = write.mock.calls[0]
  expect(path).toBe(`/trips/1/budget/expenses${mode === 'edit' ? '/5' : ''}`)
  const [total, first, second] = mode === 'create'
    ? ['0.30', '0.10', '0.20']
    : ['9999999999.99', '5000000000.00', '4999999999.99']
  expect(JSON.parse(raw)).toEqual({ name: 'Витрата', amount: total, paid_from_pool: true, note: null,
    shares: [{ user_id: 1, amount: first }, { user_id: 2, amount: second }],
  })
})

test('FE-TEST-001: a settlement caps only the submitted amount, not the balance or suggested total', async () => {
  const user = { id: 1, username: 'alice' }
  const write = vi.fn(() => Response.json({ id: 23 }))
  const { mountBudget, openSettlement } = pendingBudgetHarness(write, path => path.endsWith('/settlement')
    ? Response.json({ finance_version: 7, bank_balance: '20000000000.00', bank_payouts: [{ user, amount: '20000000000.00' }] })
    : undefined)
  const modal = await openSettlement(await mountBudget())
  const shownTotal = /20\s000\s000\s000,00/
  expect(modal.get('.bank-balance').text()).toMatch(shownTotal)
  expect(modal.get('.settlement-row .amount').text()).toMatch(shownTotal)
  await modal.get('.settlement-row button').trigger('click')
  const form = modal.get('form')
  const input = form.get('input')
  await expectBlockedAmount(form, input, '10000000000.000', 'без дробових копійок', write)
  await expectBlockedAmount(form, input, '1,23100', 'без дробових копійок', write)
  await input.setValue('9999999999,990')
  await form.trigger('submit')
  await flushPromises()
  expect(write).toHaveBeenCalledTimes(1)
  expect(JSON.parse(write.mock.calls[0][1]).amount).toBe('9999999999.99')
})

test.each([['settlement', 403], ['settlement', 409], ['reversal', 409]])('FE-TEST-012: %s survives remount and retry rejection %s', async (kind, status) => {
  let finishFirst
  const write = vi.fn()
    .mockImplementationOnce(() => new Promise(resolve => { finishFirst = resolve }))
    .mockResolvedValueOnce(Response.json({ detail: 'Повтор відхилено' }, { status }))
    .mockResolvedValueOnce(Response.json({ id: 31 }))
  const { mountBudget, openSettlement, submit, retry, reverse, setVersion } = pendingBudgetHarness(write)
  const first = await mountBudget()
  if (kind === 'settlement') await submit(await openSettlement(first))
  else {
    reverse(first)
    await flushPromises()
  }
  expect(write).toHaveBeenCalledTimes(1)
  const saved = sessionStorage.getItem(pendingKey)
  const operation = JSON.parse(saved)
  expect(operation.kind).toBe(kind)
  expect(operation.payload.expected_finance_version).toBe(7)
  if (kind === 'reversal') expect(operation).toEqual(reversalPending)
  first.unmount()
  finishFirst(new Response('invalid JSON', { status: 200 }))
  await flushPromises()
  expect(sessionStorage.getItem(pendingKey)).toBe(saved)
  expect(toast.error).not.toHaveBeenCalled()

  setVersion(12)
  const second = await mountBudget()
  await retry(second, kind)
  expect(sessionStorage.getItem(pendingKey)).toBe(saved)
  if (status === 409) {
    expect(second.text()).toContain('Результат попередньої спроби досі невідомий')
    expect(toast.error).not.toHaveBeenCalled()
  } else {
    expect(toast.error).toHaveBeenLastCalledWith(expect.stringContaining('Результат попередньої спроби досі невідомий'))
  }
  if (kind === 'settlement') await second.getComponent(TripSettlement).get('.modal-actions button:last-child').trigger('click')
  await retry(second, kind)
  expect(write.mock.calls).toEqual([write.mock.calls[0], write.mock.calls[0], write.mock.calls[0]])
  expect(sessionStorage.getItem(pendingKey)).toBeNull()
  expect(toast.success).toHaveBeenCalledTimes(1)
})

test('401 on retry ends the session and restores the unchanged operation only to its owner', async () => {
  const post = vi.fn().mockResolvedValueOnce(Response.json({}, { status: 401 })).mockResolvedValueOnce(Response.json({ id: 31 }))
  const { wrapper, router, pendingAlice, finishCheck, posts } = await mountPendingSettlement(post)
  finishCheck()
  await flushPromises()
  expect(auth.accessToken.value).toBe('')
  expect(JSON.parse(sessionStorage.getItem(pendingKey)).operation).toEqual(JSON.parse(pendingAlice))

  auth.setSession('bob-token', 'bob')
  await router.push('/trips/1?tab=budget')
  await flushPromises()
  expect(wrapper.getComponent(TripBudget).props('currentUserId')).toBe(2)
  expect(wrapper.find('.finance-notice').exists()).toBe(false)
  expect(posts()).toHaveLength(1)

  auth.setSession('alice-token', 'alice')
  await flushPromises()
  await wrapper.get('.finance-notice button').trigger('click')
  await flushPromises()
  await wrapper.getComponent(TripSettlement).get('.notice button.btn-save').trigger('click')
  await flushPromises()
  expect(posts()).toHaveLength(2)
  expect(posts()[1][1].body).toBe(posts()[0][1].body)
  expect(sessionStorage.getItem(pendingKey)).toBeNull()
})

test('pending storage failures block unsafe POSTs without hiding confirmed success', async () => {
  const write = vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValueOnce(Response.json({ id: 31 }))
  const { mountBudget, openSettlement, submit } = pendingBudgetHarness(write)
  const budget = await mountBudget()
  const modal = await openSettlement(budget)
  const fail = () => { throw new Error('Storage unavailable') }
  const writeStorage = vi.spyOn(Storage.prototype, 'setItem').mockImplementationOnce(fail)
  try {
    await submit(modal)
    expect(write).not.toHaveBeenCalled()
    expect(toast.error).toHaveBeenLastCalledWith(expect.stringContaining('не надіслано'))
  } finally {
    writeStorage.mockRestore()
  }
  await modal.get('form').trigger('submit')
  await flushPromises()
  const retry = () => modal.get('.notice button.btn-save').trigger('click')
  const readStorage = vi.spyOn(Storage.prototype, 'getItem').mockImplementationOnce(fail)
  try {
    await retry()
    await flushPromises()
    expect(write).toHaveBeenCalledTimes(1)
    expect(toast.error).toHaveBeenLastCalledWith(expect.stringContaining('Не вдалося прочитати'))
  } finally {
    readStorage.mockRestore()
  }
  const clearStorage = vi.spyOn(Storage.prototype, 'removeItem').mockImplementationOnce(fail)
  try {
    await retry()
    await flushPromises()
    expect(write).toHaveBeenCalledTimes(2)
    expect(toast.success).toHaveBeenCalledTimes(1)
    expect(toast.error).toHaveBeenLastCalledWith(expect.stringContaining('не вдалося видалити'))
    expect(modal.props('pending')).toBeNull()
    expect(sessionStorage.getItem(pendingKey)).not.toBeNull()
    const remounted = await mountBudget()
    expect(remounted.find('.finance-notice').exists()).toBe(false)
  } finally {
    clearStorage.mockRestore()
  }
})

test('FE-TEST-013: an old budget cannot replace or clear a newer pending operation', async () => {
  let finishOld
  const write = vi.fn()
    .mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
    .mockResolvedValueOnce(Response.json({ id: 31 }))
    .mockRejectedValueOnce(new TypeError('Failed to fetch'))
  const { mountBudget, openSettlement, submit, retry, reverse, delaySnapshot } = pendingBudgetHarness(write)
  const older = await mountBudget()
  const newer = await mountBudget()
  const newModal = await openSettlement(newer)
  let finishSnapshot
  delaySnapshot(new Promise(resolve => { finishSnapshot = resolve }))
  reverse(older)
  await submit(newModal)
  const original = sessionStorage.getItem(pendingKey)
  expect(original).not.toBeNull()
  finishSnapshot(Response.json({ finance_version: 7 }))
  await flushPromises()
  expect(write).toHaveBeenCalledTimes(1)
  expect(sessionStorage.getItem(pendingKey)).toBe(original)

  await retry(older, 'settlement')
  expect(write.mock.calls[1]).toEqual(write.mock.calls[0])
  expect(sessionStorage.getItem(pendingKey)).toBeNull()

  await submit(older.getComponent(TripSettlement))
  const replacement = sessionStorage.getItem(pendingKey)
  expect(replacement).not.toBeNull()
  expect(replacement).not.toBe(original)
  expect(write).toHaveBeenCalledTimes(3)
  expect(sessionStorage.getItem(pendingKey)).toBe(replacement)

  finishOld(Response.json({ id: 31 }))
  await flushPromises()
  expect(sessionStorage.getItem(pendingKey)).toBe(replacement)
  expect(toast.success).toHaveBeenCalledTimes(1)
})