import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { nextTick } from 'vue'
import { toast } from 'vue3-toastify'
import { createMemoryHistory, createRouter } from 'vue-router'
import api from '@/services/api'
import auth from '@/stores/auth'
import TripDetailView from '@/views/TripDetailView.vue'
import TripHeader from '@/views/TripHeader.vue'
import TripItemList from '@/views/TripItemList.vue'

vi.mock('vue3-toastify', () => ({ toast: { error: vi.fn(), success: vi.fn() } }))
enableAutoUnmount(afterEach)

afterEach(() => {
  vi.clearAllMocks()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  auth.clearSession()
})

function deferred() {
  let resolve, reject
  const promise = new Promise((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}

const owner = { id: 1, username: 'olena' }
const trip = (id = 1, is_archived = false) => ({ id, title: 'Похід', owner, participants: [], is_archived })
const categories = [{ id: 1, name: 'Одяг' }, { id: 2, name: 'Їжа' }]
const items = [
  { id: 11, name: 'Куртка', category_id: 1, quantity: 1, assignments: [] },
  { id: 12, name: 'Хліб', category_id: 2, quantity: 1, assignments: [] },
]
const snapshot = { items, total: items.length }

async function mountTrip() {
  auth.setSession('token', owner.username)
  vi.stubGlobal('confirm', vi.fn(() => true))
  const readItems = vi.fn(async () => structuredClone(snapshot))
  const readTrip = vi.fn(async id => trip(id))
  const readCategories = vi.fn(async () => categories)
  vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === '/users/me') return owner
    if (url.endsWith('/categories/')) return readCategories()
    if (url.includes('/items/?')) return readItems(new URLSearchParams(url.split('?')[1]).get('q') ?? '')
    const match = url.match(/^\/trips\/(\d+)$/)
    if (match) return readTrip(Number(match[1]))
    throw new Error(`Unexpected GET ${url}`)
  })
  const patch = vi.spyOn(api, 'patch').mockResolvedValue(undefined)
  const post = vi.spyOn(api, 'post').mockResolvedValue(undefined)
  const remove = vi.spyOn(api, 'delete').mockResolvedValue(undefined)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/trips/:id', name: 'TripDetail', component: TripDetailView }],
  })
  await router.push('/trips/1')
  const mountView = () => mount(TripDetailView, { global: { plugins: [router] } })
  const wrapper = mountView()
  await flushPromises()
  const list = (...args) => wrapper.getComponent(TripItemList).vm.$emit(...args)
  const header = (...args) => wrapper.getComponent(TripHeader).vm.$emit(...args)
  return { wrapper, mountView, router, list, header, patch, post, remove, readItems, readTrip, readCategories }
}

const rejected = () => Object.assign(new Error('Сервер відхилив зміни'), { status: 422 })
const networkFailure = () => Object.assign(new Error('network failure'), { kind: 'network', outcomeUnknown: true })
const unknownCreateMessage = 'Результат створення невідомий. Перевірте список перед повторною спробою.'

test('item creation preserves all drafts after rejection and clears them after confirmed success', async () => {
  const { wrapper, post, readItems } = await mountTrip()
  post.mockRejectedValueOnce(networkFailure()).mockRejectedValueOnce(rejected()).mockResolvedValueOnce({ ...items[0], id: 13 })
  const form = wrapper.get('form.item-form')
  const name = form.get('input[type="text"]')
  const qty = form.get('.qty-input')
  const note = form.get('.note-input')
  const critical = form.get('input[type="checkbox"]')
  const category = form.get('select')
  await name.setValue('Новий намет')
  await qty.setValue('3')
  await note.setValue('Чернетка')
  await critical.setValue(true)
  await category.setValue('2')
  await form.trigger('submit')
  await flushPromises()
  expect([name.element.value, qty.element.value, note.element.value, critical.element.checked, category.element.value])
    .toEqual(['Новий намет', '3', 'Чернетка', true, '2'])
  expect(toast.error).toHaveBeenLastCalledWith(unknownCreateMessage)
  expect(form.get('button').attributes('disabled')).toBeUndefined()
  expect(post).toHaveBeenCalledTimes(1)
  expect(readItems).toHaveBeenCalledTimes(1)

  await form.trigger('submit')
  await flushPromises()
  expect([name.element.value, qty.element.value, note.element.value, critical.element.checked, category.element.value])
    .toEqual(['Новий намет', '3', 'Чернетка', true, '2'])
  expect(toast.error).toHaveBeenCalledWith('Сервер відхилив зміни')
  expect(wrapper.find('.form-write-review').exists()).toBe(false)
  expect(readItems).toHaveBeenCalledTimes(1)

  readItems.mockRejectedValueOnce(new Error('GET failed'))
  await form.trigger('submit')
  await flushPromises()
  expect([name.element.value, qty.element.value, note.element.value, critical.element.checked]).toEqual(['', '1', '', false])
  expect(wrapper.find('.items-stale-notice').exists()).toBe(true)
  expect(post).toHaveBeenCalledTimes(3)
})

test('category creation keeps the rejected draft and selects the returned id even if GET fails', async () => {
  const { wrapper, post, readCategories } = await mountTrip()
  const created = { id: 9, name: categories[0].name }
  post.mockRejectedValueOnce(networkFailure()).mockRejectedValueOnce(rejected()).mockResolvedValueOnce(created)
  await wrapper.get('.category-toggle a').trigger('click')
  const form = wrapper.get('form.category-form')
  await form.get('input').setValue(created.name)
  await form.trigger('submit')
  await flushPromises()
  expect(form.get('input').element.value).toBe(created.name)
  expect(toast.error).toHaveBeenLastCalledWith(unknownCreateMessage)
  expect(form.get('button').attributes('disabled')).toBeUndefined()
  expect(post).toHaveBeenCalledTimes(1)
  expect(readCategories).toHaveBeenCalledTimes(1)

  await form.trigger('submit')
  await flushPromises()
  expect(form.get('input').element.value).toBe(created.name)
  expect(wrapper.get('.item-form select').element.value).toBe('1')

  readCategories.mockRejectedValueOnce(new Error('GET failed'))
  await form.trigger('submit')
  await flushPromises()
  expect(wrapper.find('form.category-form').exists()).toBe(false)
  expect(wrapper.get('.item-form select').element.value).toBe('9')
  expect(toast.success).toHaveBeenCalledWith('Категорію успішно створено.')
})

test('rejected item, category, trip title and date edits remain open with their drafts', async () => {
  const { wrapper, patch } = await mountTrip()
  patch.mockRejectedValue(rejected())
  for (const [start, input, save, value] of [
    ['.rename-action[title="Перейменувати"]', '.rename-editor input', '.rename-editor .save', 'Плащ'],
    ['.cat-action[title="Перейменувати категорію"]', '.category-actions input', '.category-actions .save', 'Вбрання'],
    ['.rename-trip-btn', '.rename-form input', '.rename-save-btn', 'Нова назва'],
    ['.edit-dates-btn', '.dates-form input', '.dates-save-btn', '2027-01-02'],
  ]) {
    await wrapper.get(start).trigger('click')
    await wrapper.get(input).setValue(value)
    await wrapper.get(save).trigger('click')
    await flushPromises()
    expect(wrapper.get(input).element.value).toBe(value)
    expect(wrapper.get(save).attributes('disabled')).toBeUndefined()
  }
  expect(patch).toHaveBeenCalledTimes(4)
})

test.each(['success', 'rejection'])('late category %s does not change the remounted draft', async outcome => {
  const { wrapper, mountView, post } = await mountTrip()
  const pending = deferred()
  post.mockReturnValueOnce(pending.promise)
  await wrapper.get('.category-toggle a').trigger('click')
  const form = wrapper.get('.category-form')
  await form.get('input').setValue('Аптечка')
  await form.trigger('submit')
  wrapper.unmount()
  const restored = mountView()
  await flushPromises()
  await restored.get('.category-toggle a').trigger('click')
  const restoredForm = restored.get('.category-form')
  await restoredForm.get('input').setValue('Аптечка')

  toast.error.mockClear()
  if (outcome === 'success') pending.resolve({ id: 9, name: 'Аптечка' })
  else pending.reject(rejected())
  await flushPromises()
  expect(restoredForm.get('input').element.value).toBe('Аптечка')
  expect(restoredForm.get('button').attributes('disabled')).toBeUndefined()
  expect(restored.get('.item-form select').element.value).toBe('1')
  expect(toast.success).not.toHaveBeenCalled()
  expect(toast.error).not.toHaveBeenCalled()
})

test('quantity validation keeps invalid drafts without PATCH and respects already assigned units', async () => {
  const { wrapper, list, patch, post, readItems } = await mountTrip()
  readItems.mockResolvedValue({ items: [{ ...items[0], quantity: 3, assignments: [{ user: owner, quantity: 2 }] }, items[1]], total: 2 })
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  const qty = wrapper.get('.qty-edit')
  for (const value of ['', '1.5', '0', '-1', '1001']) {
    await qty.setValue(value)
    expect(qty.element.value).toBe(value)
    expect(toast.error).toHaveBeenLastCalledWith('Кількість має бути цілим числом від 1 до 1000.')
  }
  await qty.setValue('1')
  expect(toast.error).toHaveBeenLastCalledWith('Кількість не може бути меншою за кількість уже розібраних одиниць.')
  expect(patch).not.toHaveBeenCalled()

  const form = wrapper.get('form.item-form')
  await form.get('input[type="text"]').setValue('Новий намет')
  await form.get('.qty-input').setValue('')
  await form.trigger('submit')
  expect(form.get('[role="alert"]').text()).toBe('Кількість має бути цілим числом від 1 до 1000.')
  expect(post).not.toHaveBeenCalled()

  patch.mockRejectedValueOnce(rejected())
  await qty.setValue('1000')
  expect(patch).toHaveBeenCalledWith('/items/11', { quantity: 1000 }, expect.any(Object))
  await flushPromises()
  expect(qty.element.value).toBe('1000')
  expect(toast.error).toHaveBeenLastCalledWith('Сервер відхилив зміни')
  list('update-quantity', { id: 12, quantity: 2.5 })
  expect(patch).toHaveBeenCalledTimes(1)
})

test('quantity writes exclude duplicate and incompatible writes through refresh without blocking another item', async () => {
  const { list, patch, post, remove, readItems, wrapper } = await mountTrip()
  const quantity = deferred()
  const refreshed = deferred()
  const otherAssignment = deferred()
  patch.mockReturnValueOnce(quantity.promise)
  readItems.mockReturnValueOnce(refreshed.promise)
  post.mockReturnValueOnce(otherAssignment.promise)

  const update = { id: 11, quantity: 2 }
  list('update-quantity', update)
  list('update-quantity', update)
  list('rename', { id: 11, name: 'Плащ' })
  list('toggle', items[0])
  list('delete', 11)
  list('move-item', { itemId: 11, categoryId: 2 })
  expect(patch).toHaveBeenCalledTimes(1)
  expect(post).not.toHaveBeenCalled()
  expect(remove).not.toHaveBeenCalled()
  list('toggle', items[1])
  expect(post).toHaveBeenCalledWith('/items/12/assign', { quantity: 1 }, expect.any(Object))

  quantity.resolve()
  await flushPromises()
  expect(readItems).toHaveBeenCalledTimes(2)
  expect(wrapper.get('.qty-edit').attributes('disabled')).toBeDefined()
  list('toggle', items[0])
  expect(post).toHaveBeenCalledTimes(1)

  refreshed.resolve({ items: [{ ...items[0], quantity: 2 }, structuredClone(items[1])], total: 2 })
  await flushPromises()
  list('rename', { id: 11, name: 'Плащ' })
  expect(patch).toHaveBeenNthCalledWith(2, '/items/11', { name: 'Плащ' }, expect.any(Object))
  otherAssignment.resolve({ ...items[1], assignments: [] })
  await flushPromises()
})

test('category delete and rename exclude each other and a drop into the deleted category', async () => {
  const { list, patch, remove, wrapper } = await mountTrip()
  const rename = deferred()
  const deletion = deferred()
  patch.mockReturnValueOnce(rename.promise)
  remove.mockReturnValueOnce(deletion.promise)
  const edit = { id: 1, name: 'Спорядження' }

  list('delete-category', categories[0])
  await nextTick()
  const confirmDelete = wrapper.get('.delete-cat-modal .btn-danger')
  list('rename-category', edit)
  list('rename-category', edit)
  await confirmDelete.trigger('click')
  expect(patch).toHaveBeenCalledTimes(1)
  expect(remove).not.toHaveBeenCalled()

  rename.reject(new Error('rename failed'))
  await flushPromises()
  void confirmDelete.trigger('click')
  void confirmDelete.trigger('click')
  list('rename-category', edit)
  list('move-item', { itemId: 12, categoryId: 1 })
  expect(remove).toHaveBeenCalledTimes(1)
  expect(patch).toHaveBeenCalledTimes(1)
  list('rename-category', { id: 2, name: 'Продукти' })
  expect(patch).toHaveBeenCalledTimes(2)

  deletion.reject(new Error('delete failed'))
  await flushPromises()
  list('move-item', { itemId: 12, categoryId: 1 })
  expect(patch).toHaveBeenNthCalledWith(3, '/items/12', { category_id: 1 }, expect.any(Object))
  await flushPromises()
})

test('dates, archive and unarchive serialize, including on rejection', async () => {
  const { header, list, patch, post, wrapper } = await mountTrip()
  const dates = deferred()
  const archive = deferred()
  const unarchive = deferred()
  patch.mockReturnValueOnce(dates.promise)
  post.mockReturnValueOnce(archive.promise).mockReturnValueOnce(unarchive.promise)
  const change = { start_date: '2027-01-02', end_date: '2027-01-03' }
  header('change-dates', change)
  header('change-dates', change)
  header('archive')
  expect(patch).toHaveBeenCalledTimes(1)
  expect(post).not.toHaveBeenCalled()

  dates.reject(new Error('date change failed'))
  await flushPromises()
  header('archive')
  header('archive')
  header('change-dates', change)
  list('toggle', items[0])
  expect(post).toHaveBeenCalledTimes(1)
  expect(post).toHaveBeenLastCalledWith('/trips/1/archive', undefined, expect.any(Object))
  expect(patch).toHaveBeenCalledTimes(1)

  archive.resolve(trip(1, true))
  await flushPromises()
  expect(wrapper.find('.archive-banner').exists()).toBe(true)
  header('unarchive')
  header('unarchive')
  expect(post).toHaveBeenCalledTimes(2)
  expect(post).toHaveBeenLastCalledWith('/trips/1/unarchive', undefined, expect.any(Object))
  unarchive.resolve(trip())
  await flushPromises()
  expect(wrapper.find('.archive-banner').exists()).toBe(false)
})

test('an old trip finally cannot unlock the same item id in the current context', async () => {
  const { router, list, patch } = await mountTrip()
  const old = deferred()
  const current = deferred()
  patch.mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise)
  const update = { id: 11, quantity: 2 }
  list('update-quantity', update)
  await router.push('/trips/2')
  await flushPromises()
  list('update-quantity', update)

  old.reject(new Error('old request failed'))
  await flushPromises()
  list('update-quantity', update)
  expect(patch).toHaveBeenCalledTimes(2)

  current.reject(new Error('current request failed'))
  await flushPromises()
  list('update-quantity', update)
  expect(patch).toHaveBeenCalledTimes(3)
  await flushPromises()
})

test('changing search during a write refresh waits for the current list, not the superseded GET', async () => {
  const { wrapper, list, patch, readItems } = await mountTrip()
  const oldRead = deferred()
  const searchedRead = deferred()
  const currentRead = deferred()
  readItems.mockReturnValueOnce(oldRead.promise).mockReturnValueOnce(searchedRead.promise).mockReturnValueOnce(currentRead.promise)

  list('update-quantity', { id: 11, quantity: 2 })
  await flushPromises()
  const search = wrapper.get('input[type="search"]')
  await search.setValue('Куртка')
  await flushPromises()
  expect(readItems).toHaveBeenLastCalledWith('Куртка')

  await search.setValue('')
  await flushPromises()
  expect(readItems).toHaveBeenCalledTimes(4)
  expect(readItems).toHaveBeenLastCalledWith('')
  oldRead.resolve(structuredClone(snapshot))
  searchedRead.resolve({ items: [], total: 0 })
  await flushPromises()
  list('rename', { id: 11, name: 'Плащ' })
  expect(patch).toHaveBeenCalledTimes(1)
  expect(wrapper.get('.qty-edit').attributes('disabled')).toBeDefined()

  currentRead.resolve({ items: [{ ...items[0], quantity: 2 }, items[1]], total: 2 })
  await flushPromises()
  expect(wrapper.get('.qty-edit').attributes('disabled')).toBeUndefined()
})

test('a failed refresh after confirmed delete preserves the deletion and retry only reads', async () => {
  const { wrapper, list, remove, patch, post, readItems } = await mountTrip()
  const refresh = deferred()
  readItems.mockReturnValueOnce(refresh.promise)
  list('delete', 11)
  await flushPromises()
  refresh.reject(new Error('list read failed'))
  await flushPromises()

  expect(toast.success).toHaveBeenCalledWith('Річ видалено.')
  expect(toast.error).not.toHaveBeenCalled()
  expect(wrapper.find('.items-stale-notice').exists()).toBe(true)
  expect(wrapper.text()).not.toContain('Куртка')
  expect(wrapper.get('.qty-edit').attributes('disabled')).toBeUndefined()
  list('delete', 11)
  expect(remove).toHaveBeenCalledTimes(1)

  readItems.mockResolvedValueOnce({ items: [items[1]], total: 1 })
  await wrapper.get('.items-stale-notice button').trigger('click')
  await flushPromises()
  expect(readItems).toHaveBeenCalledTimes(3)
  expect(wrapper.find('.items-stale-notice').exists()).toBe(false)
  expect(remove).toHaveBeenCalledTimes(1)
  expect(patch).not.toHaveBeenCalled()
  expect(post).not.toHaveBeenCalled()
})

test('parallel assignments keep their own locks and follow the newer overlapping list read', async () => {
  const { wrapper, list, post, patch, readItems } = await mountTrip()
  const firstAssign = deferred()
  const secondAssign = deferred()
  const older = deferred()
  const newer = deferred()
  post.mockReturnValueOnce(firstAssign.promise).mockReturnValueOnce(secondAssign.promise)
  readItems.mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
  const assigned = items.map(item => ({ ...item, assignments: [{ user: owner, quantity: 1 }] }))

  list('toggle', items[0])
  list('toggle', items[1])
  list('toggle', items[0])
  expect(post.mock.calls.map(([url]) => url)).toEqual(['/items/11/assign', '/items/12/assign'])
  firstAssign.resolve(assigned[0])
  await flushPromises()
  secondAssign.resolve(assigned[1])
  await flushPromises()
  expect(readItems).toHaveBeenCalledTimes(3)
  list('update-quantity', { id: 11, quantity: 2 })
  list('update-quantity', { id: 12, quantity: 2 })
  expect(patch).not.toHaveBeenCalled()

  newer.resolve({ items: assigned, total: 2 })
  await flushPromises()
  expect(wrapper.findAll('.qty-edit').every(input => input.attributes('disabled') === undefined)).toBe(true)
  older.resolve({ items: [assigned[0], items[1]], total: 2 })
  await flushPromises()
  expect(wrapper.findAll('input[title="Зняти свою позначку"]')).toHaveLength(2)
})