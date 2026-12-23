<script setup>
import { ref, onMounted, onBeforeUnmount, onUnmounted, computed, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { toast } from 'vue3-toastify'
import api, { hasCurrentUserData } from '../services/api'
import auth from '../stores/auth'
import { useNavigation } from '../router/navigation'
import { formatMoney } from '../utils/money'
import { displayUser, displayUsername, isDeletedUsername } from '../utils/userDisplay'
import TripHeader from './TripHeader.vue'
import TripParticipants from './TripParticipants.vue'
import TripItemForm from './TripItemForm.vue'
import TripItemList from './TripItemList.vue'
import TripCopyItems from './TripCopyItems.vue'
import ActivityFeed from '../components/ActivityFeed.vue'
import TripBudget from './TripBudget.vue'

const route = useRoute()
const router = useRouter()
const { navigate } = useNavigation(router)
const tripId = computed(() => route.params.id)
const historyVersion = ref(0)
const membershipVersion = ref(0)
const tabs = ['items', 'history', 'budget']
const activeTab = computed(() => tabs.includes(route.query.tab) ? route.query.tab : 'items')
watch(() => route.query.tab, tab => {
  if (route.name === 'TripDetail' && tab !== undefined && !tabs.includes(tab)) {
    void navigate({ query: { ...route.query, tab: 'items' }, hash: route.hash })
  }
}, { immediate: true })
const selectTab = tab => {
  if (tab !== activeTab.value) void navigate({ query: { ...route.query, tab }, hash: route.hash }, { method: 'push' })
}

const trip = ref(null)
const isArchived = computed(() => !!trip.value?.is_archived)
const categories = ref([])
const isLoading = ref(true)
const tripReadError = ref('')
const categoriesReadError = ref('')
const itemsReadError = ref('')
const readError = computed(() => tripReadError.value || categoriesReadError.value || itemsReadError.value)
const accessError = ref(null)
const tripActionCompleted = ref(false)

// Лічильник завантажень поїздки: старі відповіді (після швидкого перемикання
// між поїздками) ігноруємо
const tripSeq = ref(0)
let tripSession
let disposed = false
const sameTrip = (id, target) => id != null && target != null && String(id) === String(target)
const captureTrip = (id = tripId.value, requireDisplayed = true) => {
  const seq = tripSeq.value
  const session = tripSession
  const isCurrent = () => !disposed && seq === tripSeq.value && session?.isCurrent() === true &&
    isCurrentRoute() && sameTrip(tripId.value, id) &&
    (!requireDisplayed || sameTrip(trip.value?.id, id))
  return { id, seq, isCurrent }
}
const captureTripRead = (context) => {
  const version = tripReadVersion
  return () => context.isCurrent() && version === tripReadVersion
}
const captureChildTrip = id => captureTrip(id).isCurrent
const captureChildTripRead = id => captureTripRead(captureTrip(id))

// Поточного користувача беремо з /users/me як числовий id — усі перевірки прав
// робимо за id (не за username), щоб зміна логіна не ламала кнопки.
const currentUserId = ref(null)
const currentUserError = ref('')
const pendingItemId = ref(null)
const isAddingItem = ref(false)
const isCreatingCategory = ref(false)
const isCopyingTrip = ref(false)

// ---- Речі беремо з сервера: пошук (GET /trips/:id/items/), без пагінації ----
const items = ref([])
const itemSearchInput = ref('')
const itemQ = ref('')

let itemSearchTimer = null
let itemsSeq = 0

watch(itemSearchInput, () => {
  clearTimeout(itemSearchTimer)
  const context = captureTrip()
  if (!context.isCurrent()) return
  itemSearchTimer = setTimeout(() => {
    if (!context.isCurrent()) return
    itemQ.value = itemSearchInput.value.trim()
    void fetchItems(context)
  }, 300)
})

onUnmounted(() => {
  clearTimeout(itemSearchTimer)
})

// race-guard: якщо користувач швидко ввів новий пошук або змінив дані,
// відповідь старого запиту ігнорується.
// Бекенд віддає максимум 100 речей за запит. Куди більше 1 сторінки — решту
// качаємо паралельно (Promise.all), щоб не тягнути сторінки послідовно.
const fetchItems = async (context = captureTrip()) => {
  if (!context.isCurrent() || currentUserId.value === null) return
  const seq = ++itemsSeq
  const isCurrent = () => seq === itemsSeq && context.isCurrent()
  const params = new URLSearchParams()
  params.set('limit', '100')
  if (itemQ.value) params.set('q', itemQ.value)

  const pageUrl = (offset) => {
    const p = new URLSearchParams(params)
    p.set('offset', String(offset))
    return `/trips/${context.id}/items/?${p.toString()}`
  }

  try {
    const first = await api.get(pageUrl(0))
    if (!isCurrent()) return

    const total = first.total ?? first.items.length
    const pagesNeeded = Math.max(1, Math.ceil(total / 100))

    if (pagesNeeded <= 1) {
      items.value = first.items
      itemsReadError.value = ''
      return
    }

    const rest = await Promise.all(
      Array.from({ length: pagesNeeded - 1 }, (_, i) => api.get(pageUrl((i + 1) * 100)))
    )
    if (!isCurrent()) return

    items.value = [].concat(first.items, ...rest.map(r => r.items))
    itemsReadError.value = ''
  } catch (error) {
    if (isCurrent()) itemsReadError.value = error.message
  }
}

// Завантаження даних поїздки, категорій та речей
let tripRead
let tripReadVersion = 0
const fullTripRead = ref(null)
const invalidateTripRead = () => {
  tripReadVersion += 1
  tripRead = null
}
const readTrip = (context) => {
  const { id, seq } = context
  if (tripRead?.seq === seq) return tripRead.promise
  const isCurrent = captureTripRead(context)
  const promise = api.get(`/trips/${id}`, { validate: data => sameTrip(data.id, id) })
    .then(data => {
      if (!isCurrent()) return
      trip.value = data
      tripReadError.value = ''
    })
    .catch(error => {
      if (isCurrent()) {
        if (error.status === 403 || error.status === 404) {
          resetTrip()
          accessError.value = error.status
        } else {
          tripReadError.value = error.message
        }
      }
      throw error
    })
    .finally(() => {
      if (tripRead?.promise === promise) tripRead = null
    })
  tripRead = { seq, promise }
  return promise
}

const fetchTripData = async (context) => {
  if (!context.isCurrent()) return
  const isCurrent = captureTripRead(context)
  fullTripRead.value = isCurrent
  try {
    const [tripResult, catsResult] = await Promise.allSettled([
      readTrip(context),
      api.get(`/trips/${context.id}/categories/`)
    ])
    if (!isCurrent()) return
    if (catsResult.status === 'fulfilled') {
      categories.value = catsResult.value
      categoriesReadError.value = ''
    } else {
      categoriesReadError.value = catsResult.reason.message
    }
    if (tripResult.status === 'fulfilled' || sameTrip(trip.value?.id, context.id)) await fetchItems(context)
    if (!isCurrent()) return
    historyVersion.value += 1
  } finally {
    if (fullTripRead.value === isCurrent) fullTripRead.value = null
  }
}

//оновлюємо одну річ у локальному списку за id — без перезавантаження всього списку
const applyItemUpdate = (updated) => {
  if (!updated) return
  const idx = items.value.findIndex(i => i.id === updated.id)
  if (idx !== -1) items.value[idx] = updated
  else items.value.push(updated)
}

const itemResponse = id => ({ validate: data => Number.isSafeInteger(data.id) && sameTrip(data.id, id) && Array.isArray(data.assignments) })
const tripResponse = id => ({ validate: data => Number.isSafeInteger(data.id) && sameTrip(data.id, id) && Array.isArray(data.participants) })

// Оновлюємо лише статистику поїздки (список речей уже актуальний)
const refreshTripStats = async (context, reloadItems = false) => {
  if (!context.isCurrent()) return
  const isCurrent = captureTripRead(context)
  await Promise.allSettled([readTrip(context), reloadItems && fetchItems(context)])
  if (isCurrent()) historyVersion.value += 1
}

const refreshAfterWrite = context => {
  invalidateTripRead()
  itemsSeq += 1
  return fetchTripData(context)
}

const refreshItemsAfterWrite = (context, updated) => {
  if (fullTripRead.value) return refreshAfterWrite(context)
  invalidateTripRead()
  itemsSeq += 1
  applyItemUpdate(updated)
  return refreshTripStats(context)
}

const writeAndRefresh = async (context, write, message, busy) => {
  if (!context.isCurrent() || busy?.value) return
  if (busy) busy.value = true
  try {
    await write()
    if (!context.isCurrent()) return
    toast.success(message)
    await refreshAfterWrite(context)
  } catch (error) {
    if (context.isCurrent()) toast.error(error.message)
  } finally {
    if (context.isCurrent() && busy) busy.value = false
  }
}

const hasItem = id => items.value.some(item => sameTrip(item.id, id))
const hasCategory = id => categories.value.some(category => sameTrip(category.id, id))

// Групування речей за категоріями
const groupedItems = computed(() => {
  const groups = {}
  // Спочатку кладемо всі категорії, щоб навіть порожні були видимі
  // (інакше порожню категорію неможливо було б видалити з інтерфейсу)
  categories.value.forEach(cat => {
    groups[cat.name] = []
  })

  items.value.forEach(item => {
    const categoryObj = item.category || categories.value.find(c => c.id == item.category_id)
    const categoryName = categoryObj ? categoryObj.name : 'Інше'

    if (!groups[categoryName]) {
      groups[categoryName] = []
    }
    groups[categoryName].push(item)
  })

  // Важливі речі — першими в своїй категорії, далі за порядком створення
  Object.values(groups).forEach(list => {
    list.sort((a, b) => (b.is_critical === true) - (a.is_critical === true) || a.id - b.id)
  })

  return groups
})

const isParticipant = computed(() => {
  if (!trip.value || !trip.value.participants) return false
  return trip.value.participants.some(p => p.id === currentUserId.value)
})

const packingPercent = computed(() => {
  const total = trip.value?.total_items || 0
  if (!total) return 0
  return Math.round(((trip.value?.packed_items || 0) / total) * 100)
})

// Всі учасники бюджету: звичайні учасники + організатор (його у participants НЕМАЄ)
const members = computed(() => {
  const seen = new Map()
  ;[...(trip.value?.participants || []), trip.value?.owner].forEach(u => {
    if (u && !seen.has(u.id)) seen.set(u.id, u)
  })
  return [...seen.values()]
})

// Після змін у бюджеті оновлюємо стрічку дій (вкладка «Історія»)
const budgetChanged = () => {
  if (captureTrip().isCurrent()) historyVersion.value += 1
}

// ---- Наслідування речей з минулої поїздки ----
const showCopyModal = ref(false)
const copySourceTrips = ref([])
const isCopyModalLoading = ref(false)
let copySourcesSeq = 0

const openCopyModal = async () => {
  const context = captureTrip()
  if (!context.isCurrent() || isCopyingTrip.value) return
  const seq = ++copySourcesSeq
  const isCurrent = () => context.isCurrent() && seq === copySourcesSeq
  showCopyModal.value = true
  copySourceTrips.value = []
  isCopyModalLoading.value = true
  try {
    const [active, archived] = await Promise.all([
      api.get('/trips/?limit=100'),
      api.get('/trips/?role=archived&limit=100')
    ])
    if (!isCurrent()) return
    const byId = new Map()
    ;[...active.items, ...archived.items].forEach(t => {
      if (!sameTrip(t.id, context.id) && t.total_items > 0) byId.set(t.id, t)
    })
    copySourceTrips.value = [...byId.values()]
  } catch (error) {
    if (isCurrent()) toast.error(error.message)
  } finally {
    if (isCurrent()) isCopyModalLoading.value = false
  }
}

const closeCopyModal = () => {
  copySourcesSeq += 1
  showCopyModal.value = false
  isCopyModalLoading.value = false
}

const handleCopyItems = async (sourceTripId) => {
  const context = captureTrip()
  if (!context.isCurrent() || !showCopyModal.value || isCopyingTrip.value ||
    !copySourceTrips.value.some(source => sameTrip(source.id, sourceTripId))) return
  isCopyingTrip.value = true
  try {
    const res = await api.post(`/trips/${context.id}/copy-items`, { source_trip_id: sourceTripId }, {
      validate: data => Number.isSafeInteger(data.copied_items) && Number.isSafeInteger(data.skipped_items) && typeof data.message === 'string',
    })
    if (!context.isCurrent()) return
    closeCopyModal()
    const extra = res.skipped_items
      ? ` Пропущено дублікатів: ${res.skipped_items}.`
      : ''
    toast.success(`${res.message} Додано речей: ${res.copied_items}.${extra}`)
    await refreshAfterWrite(context)
  } catch (error) {
    if (context.isCurrent()) toast.error(error.message)
  } finally {
    if (context.isCurrent()) isCopyingTrip.value = false
  }
}

const tripAction = ref(null)
const isManagingTrip = ref(false)
const cancelTripActionButton = ref(null)
const isReviewingBalance = computed(() => ['leave', 'remove'].includes(tripAction.value?.kind))
const tripActionTitle = computed(() => {
  const action = tripAction.value
  if (!action) return ''
  if (action.kind === 'leave') return 'Вийти з поїздки?'
  if (action.kind === 'remove') return `Виключити учасника «${action.username}»?`
  if (action.kind === 'transfer') return `Передати права учаснику «${action.username}»?`
  return 'Видалити поїздку назавжди?'
})
const tripActionLabels = { leave: 'Вийти', remove: 'Виключити', transfer: 'Передати права', delete: 'Видалити' }

const canManageTrip = (kind, userId) => {
  if (currentUserId.value == null || !trip.value) return false
  const owner = trip.value.owner?.id === currentUserId.value
  if (kind === 'leave') return !owner && isParticipant.value
  if (kind === 'delete') return owner
  return owner && !isArchived.value && trip.value.participants.some(p => p.id === userId && !isDeletedUsername(p.username))
}

const askTripAction = async (kind, userId = currentUserId.value) => {
  const context = captureTrip()
  if (!context.isCurrent() || tripAction.value || isManagingTrip.value || !canManageTrip(kind, userId)) return
  const participant = trip.value.participants.find(p => p.id === userId)
  const action = {
    kind, userId, tripId: context.id, username: displayUsername(participant?.username),
    loadingBalance: kind === 'leave' || kind === 'remove', net: null, error: '', offerArchive: false,
  }
  tripAction.value = action
  const selected = tripAction.value
  const isCurrent = () => context.isCurrent() && tripAction.value === selected
  void nextTick(() => { if (isCurrent()) cancelTripActionButton.value?.focus() })
  if (!selected.loadingBalance) return
  try {
    const overview = await api.get(`/trips/${selected.tripId}/budget/overview`)
    if (!isCurrent()) return
    const net = overview.participants.find(p => p.user.id === selected.userId)?.net
    if (net != null && Number.isFinite(Number(net))) selected.net = Number(net)
  } catch (error) {
    if (!isCurrent()) return
    selected.net = null
    if (error.status === 429) toast.error(error.message)
  } finally {
    if (isCurrent()) selected.loadingBalance = false
  }
}

const closeTripAction = () => {
  if (!isManagingTrip.value) tripAction.value = null
}

const syncTripMembership = async (context = captureTrip()) => {
  if (!context.isCurrent()) return false
  const refreshed = refreshAfterWrite(context)
  const isCurrent = captureTripRead(context)
  await refreshed
  if (!isCurrent()) return false
  membershipVersion.value += 1
  return true
}

const refreshMembership = async () => {
  const context = captureTrip()
  if (!context.isCurrent()) return false
  const isCurrent = captureTripRead(context)
  try {
    await readTrip(context)
    return isCurrent()
  } catch (error) {
    if (isCurrent()) throw error
    return false
  }
}

const onTripFocus = () => {
  if (!trip.value || isLoading.value || activeTab.value === 'budget' || isManagingTrip.value) return
  void refreshMembership().catch(() => {})
}

const confirmTripAction = async () => {
  const action = tripAction.value
  if (!action || action.loadingBalance || isManagingTrip.value || !canManageTrip(action.kind, action.userId)) return
  const context = captureTrip(action.tripId)
  if (!context.isCurrent()) return
  const exitsTrip = action.kind === 'leave' || action.kind === 'delete'
  const url = `/trips/${action.tripId}`
  isManagingTrip.value = true
  action.error = ''
  action.offerArchive = false
  try {
    let result
    if (action.kind === 'transfer') result = await api.patch(`${url}/transfer-owner`, { new_owner_id: action.userId }, tripResponse(context.id))
    else if (action.kind === 'remove') result = await api.delete(`${url}/participants/${action.userId}`, undefined, { allowEmpty: true })
    else result = await api.delete(action.kind === 'leave' ? `${url}/leave` : url, undefined, { allowEmpty: true })
    if (!context.isCurrent()) return
    toast.success(action.kind === 'transfer' ? `Права організатора передано: ${action.username}` : result?.message || 'Зміни збережено.')
    if (!exitsTrip) {
      if (action.kind === 'transfer') {
        trip.value = { ...trip.value, owner: result.owner, participants: result.participants, is_archived: result.is_archived }
      }
      await syncTripMembership(context)
      if (context.isCurrent()) tripAction.value = null
      return
    }
  } catch (error) {
    if (!context.isCurrent()) return
    action.error = error.message
    action.offerArchive = action.kind === 'delete' && error.status === 409 && error.message.endsWith('Архівуйте поїздку')
    if (error.outcomeUnknown || [400, 403, 404, 409].includes(error.status) || !error.status || error.status >= 500) {
      if (!(await syncTripMembership(context)) || !context.isCurrent()) return
      if (!readError.value && !canManageTrip(action.kind, action.userId)) {
        tripAction.value = null
        toast.error(error.message)
      }
    }
    return
  } finally {
    if (context.isCurrent()) isManagingTrip.value = false
  }
  if (!context.isCurrent()) return
  resetTrip()
  tripActionCompleted.value = true
  await navigate({ name: 'Home' }, { block: true })
}


const createCategory = (categoryName) => {
  const context = captureTrip()
  return writeAndRefresh(context,
    () => api.post(`/trips/${context.id}/categories/`, { name: categoryName }, { allowEmpty: true }),
    'Категорію успішно створено.', isCreatingCategory)
}


// Перейменування категорії (тільки організатор або автор категорії)
const renameCategory = ({ id, name }) => {
  const context = captureTrip()
  if (!context.isCurrent() || !hasCategory(id)) return
  if (!name || name.trim().length < 2) {
    toast.error('Назва категорії має містити щонайменше 2 символи')
    return
  }

  return writeAndRefresh(context,
    () => api.patch(`/trips/${context.id}/categories/${id}`, { name: name.trim() }, { allowEmpty: true }),
    'Категорію перейменовано.')
}

// Видалення категорії (тільки організатор або автор) — речі переносяться в «Інше»
// або у вибрану категорію через move_to
const categoryToDelete = ref(null)
const deleteTargetCategoryId = ref('')
const isDeletingCategory = ref(false)

const toDeleteItemCount = computed(() => {
  const cat = categoryToDelete.value
  if (!cat) return 0
  return items.value.filter(i => i.category_id === cat.id).length
})

const otherCategories = computed(() =>
  (categories.value || []).filter(c => categoryToDelete.value && c.id !== categoryToDelete.value.id)
)

const askDeleteCategory = (category) => {
  if (!captureTrip().isCurrent() || !hasCategory(category.id)) return
  deleteTargetCategoryId.value = ''
  categoryToDelete.value = category
}

const closeDeleteCategory = () => {
  if (isDeletingCategory.value) return
  categoryToDelete.value = null
}

const confirmDeleteCategory = async () => {
  const category = categoryToDelete.value
  const context = captureTrip()
  if (!context.isCurrent() || !category || !hasCategory(category.id) || isDeletingCategory.value) return

  isDeletingCategory.value = true
  try {
    const moveTo = deleteTargetCategoryId.value || null
    const query = moveTo ? `?move_to=${moveTo}` : ''
    const res = await api.delete(`/trips/${context.id}/categories/${category.id}${query}`, undefined, { allowEmpty: true })
    if (!context.isCurrent()) return
    categoryToDelete.value = null
    toast.success(res?.message || 'Категорію видалено.')
    await refreshAfterWrite(context)
  } catch (error) {
    if (context.isCurrent()) toast.error(error.message)
  } finally {
    if (context.isCurrent()) isDeletingCategory.value = false
  }
}

const addItem = (payload) => {
  const context = captureTrip()
  if (!hasCategory(payload.categoryId)) return
  return writeAndRefresh(context, () => api.post('/items/', {
    name: payload.name,
    trip_id: Number(context.id),
    category_id: Number(payload.categoryId),
    quantity: payload.quantity ?? 1,
    note: payload.note || null,
    is_critical: payload.is_critical ?? false
  }, { allowEmpty: true }), 'Річ додано до списку.', isAddingItem)
}

// Взяти річ через чекбокс: кожен учасник «бере» свій слот (поки є місця = quantity)
const writeAssignment = async (id, write, { message, reloadOn429 = false } = {}) => {
  const context = captureTrip()
  if (!context.isCurrent() || pendingItemId.value !== null || !hasItem(id)) return
  pendingItemId.value = id
  try {
    const updated = await write()
    if (!context.isCurrent()) return
    if (message) toast.success(message)
    await refreshItemsAfterWrite(context, updated)
  } catch (error) {
    if (!context.isCurrent()) return
    toast.error(error.message)
    // Навіть при помилці синхронізуємо список, щоб чекбокс повернувся
    // до фактичного стану на сервері.
    if (error.status !== 429 || reloadOn429) {
      if (fullTripRead.value) await refreshAfterWrite(context)
      else {
        invalidateTripRead()
        await refreshTripStats(context, true)
      }
    }
  } finally {
    if (context.isCurrent()) pendingItemId.value = null
  }
}

const toggleItemAssignment = (item) => {
  const assignedByMe = (item.assignments || []).some(a => a.user.id === currentUserId.value)
  return writeAssignment(item.id, () => assignedByMe
    ? api.delete(`/items/${item.id}/assign`, undefined, itemResponse(item.id))
    : api.post(`/items/${item.id}/assign`, { quantity: 1 }, itemResponse(item.id)))
}

// Зміна своєї кількості через степер (лише для своєї позначки)
const changeMyQuantity = ({ itemId, quantity }) => writeAssignment(itemId, () => quantity <= 0
  ? api.delete(`/items/${itemId}/assign`, undefined, itemResponse(itemId))
  : api.post(`/items/${itemId}/assign`, { quantity }, itemResponse(itemId)))

// Зняти річ, яку взяв інший учасник, — доступно тільки організатору поїздки
const unassignOther = ({ item, user }) => writeAssignment(item.id,
  () => api.delete(`/items/${item.id}/assign?user_id=${user.id}`, undefined, itemResponse(item.id)),
  { message: `Позначку ${displayUser(user)} знято. Річ знову вільна.`, reloadOn429: true })

// Зміна кількості після створення (тільки автор або організатор)
const updateItemQuantity = ({ id, quantity }) => {
  const context = captureTrip()
  if (!context.isCurrent() || !hasItem(id)) return
  const qty = Number(quantity)
  if (!qty || qty < 1) {
    toast.error('Кількість має бути не менше 1')
    return
  }

  return writeAndRefresh(context, () => api.patch(`/items/${id}`, { quantity: qty }, { allowEmpty: true }),
    'Кількість оновлено.')
}

// Зняти мітку «Важлива» (тільки автор або організатор) — після цього річ можна видалити
const unmarkCritical = (item) => {
  const context = captureTrip()
  if (!context.isCurrent() || !hasItem(item.id)) return
  if (!confirm(`Зняти мітку «Важлива» з речі "${item.name}"? Після цього її можна буде видалити.`)) return

  return writeAndRefresh(context, () => api.patch(`/items/${item.id}`, { is_critical: false }, { allowEmpty: true }),
    'Мітку «Важлива» знято.')
}

// Перенесення речі в іншу категорію через drag & drop (тільки організатор або автор речі)
const moveItem = ({ itemId, categoryId }) => {
  const context = captureTrip()
  if (!hasItem(itemId) || (categoryId !== null && !hasCategory(categoryId))) return
  return writeAndRefresh(context, () => api.patch(`/items/${itemId}`, { category_id: categoryId }, { allowEmpty: true }),
    'Річ переміщено.')
}

// Перейменування речі (тільки організатор або автор речі)
const renameItem = ({ id, name }) => {
  const context = captureTrip()
  if (!context.isCurrent() || !hasItem(id)) return
  if (!name || name.trim().length < 2) {
    toast.error('Назва речі має містити щонайменше 2 символи')
    return
  }

  return writeAndRefresh(context, () => api.patch(`/items/${id}`, { name: name.trim() }, { allowEmpty: true }),
    'Річ перейменовано.')
}

// Видалення речі (тільки організатор або автор речі)
const deleteItem = (itemId) => {
  const context = captureTrip()
  if (!context.isCurrent() || !hasItem(itemId)) return
  if (!confirm('Видалити цю річ зі списку?')) return

  return writeAndRefresh(context, () => api.delete(`/items/${itemId}`, undefined, { allowEmpty: true }),
    'Річ видалено.')
}

// Перейменування поїздки (тільки організатор)
const renameTrip = (newTitle) => {
  const context = captureTrip()
  if (!context.isCurrent()) return
  if (!newTitle || newTitle.trim().length < 3) {
    toast.error('Назва поїздки має містити щонайменше 3 символи')
    return
  }
  return writeAndRefresh(context,
    () => api.patch(`/trips/${context.id}`, { title: newTitle.trim() }, { allowEmpty: true }),
    'Поїздку перейменовано.')
}

const writeTrip = async (context, write, message) => {
  if (!context.isCurrent()) return
  const isSameReadVersion = captureTripRead(context)
  try {
    const fresh = await write(tripResponse(context.id))
    if (!context.isCurrent()) return
    toast.success(message)
    if (!isSameReadVersion() || fullTripRead.value) await refreshAfterWrite(context)
    else {
      invalidateTripRead()
      trip.value = fresh
    }
  } catch (error) {
    if (context.isCurrent()) toast.error(error.message)
  }
}

// Архівація / розархівація поїздки (тільки організатор)
const archiveTrip = () => {
  const context = captureTrip()
  if (!context.isCurrent() || !confirm('Архівувати поїздку? Вона зникне зі списку активних, але всі дані збережуться.')) return
  return writeTrip(context, response => api.post(`/trips/${context.id}/archive`, undefined, response),
    'Поїздку заархівовано.')
}

const unarchiveTrip = () => {
  const context = captureTrip()
  return writeTrip(context, response => api.post(`/trips/${context.id}/unarchive`, undefined, response),
    'Поїздку повернуто з архіву.')
}

// Зміна дат поїздки (тільки організатор)
const changeTripDates = ({ start_date, end_date }) => {
  const context = captureTrip()
  return writeTrip(context, response => api.patch(`/trips/${context.id}`, { start_date, end_date }, response),
    'Дати поїздки збережено.')
}

const isCurrentRoute = () => route.name === 'TripDetail'
const loadTrip = async () => {
  if (disposed || !isCurrentRoute()) return
  tripSeq.value++
  tripSession = auth.captureSession()
  const context = captureTrip(tripId.value, false)
  isLoading.value = true
  accessError.value = null
  currentUserId.value = null
  currentUserError.value = ''
  try {
    const me = await api.get('/users/me', { validate: hasCurrentUserData })
    if (!context.isCurrent()) return
    currentUserId.value = me.id
    await fetchTripData(context)
  } catch (error) {
    if (context.isCurrent()) currentUserError.value = error.message
  } finally {
    if (context.isCurrent()) isLoading.value = false
  }
}

const retryTripRead = () => {
  if (fullTripRead.value) return
  return fetchTripData(captureTrip(tripId.value, false))
}

// переміщення між поїздками без розмонтування компонента (меню, посилання) —
// скидаємо старий стан (помилки, пошук, вкладку, вибір) і вантажимо нову поїздку.
// Фільтри списку скидаються перемонтуванням TripItemList через :key="tripId".
const resetTrip = () => {
  tripSeq.value++
  invalidateTripRead()
  fullTripRead.value = null
  clearTimeout(itemSearchTimer)
  trip.value = null
  currentUserId.value = null
  currentUserError.value = ''
  categories.value = []
  items.value = []
  itemSearchInput.value = ''
  itemQ.value = ''
  tripReadError.value = ''
  categoriesReadError.value = ''
  itemsReadError.value = ''
  accessError.value = null
  historyVersion.value = 0
  tripActionCompleted.value = false
  membershipVersion.value = 0
  tripAction.value = null
  isManagingTrip.value = false
  closeCopyModal()
  copySourceTrips.value = []
  isCopyingTrip.value = false
  categoryToDelete.value = null
  deleteTargetCategoryId.value = ''
  isDeletingCategory.value = false
  pendingItemId.value = null
  isAddingItem.value = false
  isCreatingCategory.value = false
  isLoading.value = false
}

watch([isCurrentRoute, tripId, auth.sessionVersion, auth.accessToken], ([onTrip, id, version, token], [wasOnTrip, previousId, previousVersion]) => {
  const shouldLoad = onTrip && token && (!wasOnTrip || id !== previousId || version !== previousVersion || trip.value)
  resetTrip()
  if (shouldLoad) void loadTrip()
})

onMounted(loadTrip)
onBeforeUnmount(() => {
  disposed = true
  tripSeq.value++
  invalidateTripRead()
})
onMounted(() => window.addEventListener('focus', onTripFocus))
onUnmounted(() => window.removeEventListener('focus', onTripFocus))

</script>

<template>
  <div class="trip-detail-container">
    <div v-if="isLoading" class="loading">Завантаження поїздки...</div>
    <p v-else-if="tripActionCompleted" role="status">Зміни збережено.</p>
    <div v-else-if="accessError" class="access-denied-card" role="alert">
      <div class="access-icon">🔒</div>
      <h2>{{ accessError === 404 ? 'Поїздку не знайдено' : 'У вас немає доступу до цієї поїздки' }}</h2>
      <p v-if="accessError === 403">Запитайте інвайт-посилання в організатора.</p>
      <button type="button" class="btn-cancel" @click="navigate({ name: 'Home' })">До списку поїздок</button>
    </div>
    <div v-else-if="currentUserId === null" class="error">
      <p role="alert">Не вдалося завантажити дані поточного користувача. {{ currentUserError }}</p>
      <button type="button" class="btn-cancel" @click="loadTrip">Спробувати ще раз</button>
    </div>
    <div v-else-if="readError" class="error" role="alert">
      <p>{{ trip ? 'Не вдалося оновити дані поїздки.' : 'Не вдалося завантажити поїздку.' }} {{ readError }}</p>
      <button type="button" class="btn-cancel" :disabled="!!fullTripRead" @click="retryTripRead">Спробувати ще раз</button>
    </div>

    <div v-if="!isLoading && !accessError && currentUserId !== null && trip">
      
      <!-- плашка архіву: режим перегляду -->
      <div v-if="isArchived" class="archive-banner">
        📦 Поїздка в архіві. Внески та витрати доступні лише для перегляду, але розрахунки можна підтверджувати й скасовувати за наявності прав.
      </div>

      <!-- header -->
      <TripHeader 
        :trip="trip" 
        :capture-trip="captureChildTrip"
        :currentUserId="currentUserId" 
        :isParticipant="isParticipant"
        :is-archived="isArchived"
        @leave="askTripAction('leave')"
        @delete="askTripAction('delete')"
        @rename="renameTrip"
        @archive="archiveTrip"
        @unarchive="unarchiveTrip"
        @change-dates="changeTripDates"
      />

      <div class="packing-progress-card">
        <div class="progress-label">
          Зібрано {{ trip.packed_items ?? 0 }} із {{ trip.total_items ?? 0 }} речей ({{ packingPercent }}%)
        </div>
        <div class="progress-track">
          <div class="progress-fill" :style="{ width: packingPercent + '%' }"></div>
        </div>
      </div>
      
      <!-- учасники -->
      <TripParticipants 
        :participants="trip.participants"
        :owner-id="trip.owner?.id"
        :current-user-id="currentUserId"
        :is-archived="isArchived"
        @remove="askTripAction('remove', $event)"
        @transfer="askTripAction('transfer', $event)"
      />
      
      <!-- вкладки: Речі / Історія -->
      <div class="trip-tabs">
        <button
          class="tab-btn"
          :class="{ active: activeTab === 'items' }"
          @click="selectTab('items')"
        >
          Речі
        </button>
        <button
          class="tab-btn"
          :class="{ active: activeTab === 'history' }"
          @click="selectTab('history')"
        >
          Історія
        </button>
        <button
          class="tab-btn"
          :class="{ active: activeTab === 'budget' }"
          @click="selectTab('budget')"
        >
          💰 Бюджет
        </button>
      </div>

      <div v-if="activeTab === 'items'">
        <!-- додавання речей (приховано в архіві) -->
        <TripItemForm
          v-if="!isArchived"
          :categories="categories"
          :is-adding-item="isAddingItem"
          :is-creating-category="isCreatingCategory"
          @add-item="addItem"
          @create-category="createCategory"
        />

        <!-- наслідування речей з минулої поїздки (приховано в архіві) -->
        <div v-if="!isArchived" class="copy-trip-section">
          <button class="copy-trip-btn" @click="openCopyModal">
            ↩ Наслідувати речі з іншої поїздки
          </button>
        </div>

        <!-- список речей -->
        <TripItemList
          :key="tripId"
          :groupedItems="groupedItems"
          :categories="categories"
          :current-user-id="currentUserId"
          :owner-id="trip.owner?.id"
          :is-archived="isArchived"
          :pending-item-id="pendingItemId"
          @toggle="toggleItemAssignment"
          @unassign-other="unassignOther"
          @update-my-quantity="changeMyQuantity"
          @delete="deleteItem"
          @rename="renameItem"
          @update-quantity="updateItemQuantity"
          @move-item="moveItem"
          @unmark-critical="unmarkCritical"
          @rename-category="renameCategory"
          @delete-category="askDeleteCategory"
        />
      </div>

      <div v-else-if="activeTab === 'history'" class="history-card">
        <ActivityFeed :trip-id="Number(tripId)" :refresh-key="historyVersion" :capture-trip="captureChildTrip" />
      </div>

      <div v-else-if="activeTab === 'budget'">
        <TripBudget
          :key="`${tripId}:${currentUserId}`"
          :trip-id="Number(tripId)"
          :capture-trip="captureChildTrip"
          :capture-trip-read="captureChildTripRead"
          :members="members"
          :current-user-id="currentUserId"
          :owner-id="trip.owner?.id"
          :is-archived="isArchived"
          :membership-version="membershipVersion"
          :refresh-membership="refreshMembership"
          @changed="budgetChanged"
          @access-changed="syncTripMembership()"
        />
      </div>

      <div v-if="tripAction" class="modal-overlay trip-action-overlay" @click.self="closeTripAction" @keydown.esc="closeTripAction">
        <div class="delete-cat-modal trip-action-modal" role="dialog" aria-modal="true" aria-labelledby="trip-action-title">
          <h3 id="trip-action-title">{{ tripActionTitle }}</h3>
          <template v-if="isReviewingBalance">
            <p v-if="tripAction.kind === 'leave'">Ви втратите доступ до поїздки, а ваші призначення речей буде знято.</p>
            <p v-else>Учасник втратить доступ до поїздки, а його призначення речей буде знято.</p>
            <p>Фінансова історія та незакриті зобов’язання збережуться. Баланс наведено для інформації: він може змінитися й не блокує дію.</p>
            <p class="balance-note" role="status">
              <template v-if="tripAction.loadingBalance">Перевіряємо баланс…</template>
              <template v-else-if="tripAction.net === null">Не вдалося перевірити баланс. Ви все одно можете продовжити.</template>
              <template v-else-if="tripAction.net === 0">Незакритих фінансових зобов’язань немає.</template>
              <template v-else-if="tripAction.net < 0">
                {{ tripAction.kind === 'leave' ? 'Ви винні' : 'Учасник винен' }}: <strong>{{ formatMoney(Math.abs(tripAction.net)) }}</strong>
              </template>
              <template v-else>
                {{ tripAction.kind === 'leave' ? 'Вам належить' : 'Учаснику належить' }}: <strong>{{ formatMoney(tripAction.net) }}</strong>
              </template>
            </p>
          </template>
          <p v-else-if="tripAction.kind === 'transfer'">Ви станете звичайним учасником і втратите дії, доступні лише організатору.</p>
          <p v-else>Ця дія незворотна. Поїздку та її дані буде видалено, якщо сервер дозволить видалення.</p>
          <p v-if="tripAction.error" class="trip-action-error" role="alert">{{ tripAction.error }}</p>
          <div class="modal-actions">
            <button ref="cancelTripActionButton" type="button" class="btn-cancel" :disabled="isManagingTrip" @click="closeTripAction">Скасувати</button>
            <button v-if="tripAction.offerArchive && !isArchived" type="button" class="btn-cancel" :disabled="isManagingTrip"
              @click="closeTripAction(); archiveTrip()">Архівувати натомість</button>
            <button type="button" class="btn-danger" :disabled="isManagingTrip || tripAction.loadingBalance" @click="confirmTripAction">
              {{ isManagingTrip ? 'Зачекайте…' : tripActionLabels[tripAction.kind] }}
            </button>
          </div>
        </div>
      </div>

      <!-- модалка видалення категорії -->
      <div v-if="categoryToDelete" class="modal-overlay" @click.self="closeDeleteCategory">
        <div class="delete-cat-modal">
          <h3>Видалити категорію «{{ categoryToDelete.name }}»?</h3>
          <p class="hint">
            <template v-if="toDeleteItemCount > 0">
              Речей у категорії: {{ toDeleteItemCount }}. Оберіть, куди їх перенести.
            </template>
            <template v-else>У категорії немає речей.</template>
          </p>
          <label v-if="toDeleteItemCount > 0" class="move-select">
            <span>Перенести речі до:</span>
            <select v-model="deleteTargetCategoryId">
              <option value="">«Інше» (без категорії)</option>
              <option v-for="c in otherCategories" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select>
          </label>
          <div class="modal-actions">
            <button class="btn-cancel" :disabled="isDeletingCategory" @click="closeDeleteCategory">
              Скасувати
            </button>
            <button class="btn-danger" :disabled="isDeletingCategory" @click="confirmDeleteCategory">
              {{ isDeletingCategory ? 'Видалення...' : 'Видалити' }}
            </button>
          </div>
        </div>
      </div>

      <!-- модалка наслідування -->
      <TripCopyItems
        v-if="showCopyModal"
        :trips="copySourceTrips"
        :is-loading="isCopyModalLoading"
        :is-copying="isCopyingTrip"
        @close="closeCopyModal"
        @copy="handleCopyItems"
      />
    </div>
    
  </div>
</template>

<style scoped>
.trip-detail-container {
  max-width: 800px;
  margin: 0 auto;
}
.archive-banner {
  background: #fff8e1;
  border: 1px solid #f1c40f;
  color: #7d6608;
  padding: 10px 16px;
  border-radius: 8px;
  font-size: 14px;
  font-weight: bold;
  margin-bottom: 20px;
}
.loading, .error {
  text-align: center;
  color: #666;
  margin-top: 20px;
}
.packing-progress-card {
  background: white;
  padding: 15px 20px;
  border-radius: 10px;
  box-shadow: 0 2px 5px rgba(0,0,0,0.05);
  margin-bottom: 20px;
}
.progress-label {
  font-size: 14px;
  color: #2980b9;
  font-weight: bold;
  margin-bottom: 8px;
}
.progress-track {
  background: #e1e8ed;
  border-radius: 8px;
  height: 10px;
  overflow: hidden;
}
.progress-fill {
  background: #27ae60;
  height: 100%;
  border-radius: 8px;
  transition: width 0.3s ease;
}
.trip-tabs {
  display: flex;
  gap: 10px;
  margin-bottom: 20px;
}
.tab-btn {
  background: white;
  border: 1px solid #e1e8ed;
  color: #34495e;
  padding: 9px 22px;
  border-radius: 20px;
  font-size: 14px;
  font-weight: bold;
  cursor: pointer;
}
.tab-btn.active {
  background: #42b883;
  border-color: #42b883;
  color: white;
}
.tab-btn:hover:not(.active) {
  border-color: #42b883;
}
.copy-trip-section {
  display: flex;
  margin-bottom: 20px;
}
.history-card {
  background: white;
  border-radius: 10px;
  padding: 20px 24px;
  box-shadow: 0 2px 5px rgba(0,0,0,0.05);
  margin-top: 20px;
}
.history-card h3 {
  margin: 0 0 8px;
  color: #34495e;
}
.copy-trip-btn {
  background: white;
  color: #3498db;
  border: 1px dashed #3498db;
  padding: 10px 18px;
  border-radius: 8px;
  font-weight: bold;
  cursor: pointer;
  font-size: 14px;
  transition: background-color 0.2s;
}
.copy-trip-btn:hover {
  background: #eaf6ff;
}
.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.45);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
}
.delete-cat-modal {
  background: white;
  border-radius: 12px;
  padding: 25px;
  width: min(440px, 92vw);
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.2);
}
.delete-cat-modal h3 {
  margin: 0 0 8px;
  color: #2c3e50;
}
.trip-action-overlay {
  padding: 12px;
}
.trip-action-modal {
  box-sizing: border-box;
  max-height: 90vh;
  max-height: 90dvh;
  overflow-y: auto;
  overflow-wrap: anywhere;
  padding: clamp(16px, 4vw, 25px);
}
.trip-action-modal .modal-actions {
  flex-wrap: wrap;
}
.balance-note {
  background: #f1f2f6;
  border-radius: 6px;
  padding: 10px;
}
.trip-action-error {
  color: #c0392b;
}
.delete-cat-modal .hint {
  margin: 0 0 14px;
  font-size: 14px;
  color: #7f8c8d;
}
.move-select {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 18px;
  font-size: 13px;
  color: #34495e;
}
.move-select select {
  padding: 8px;
  border: 1px solid #ccc;
  border-radius: 5px;
  font-size: 14px;
}
.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
.btn-cancel {
  background: #ecf0f1;
  color: #34495e;
  border: none;
  padding: 9px 18px;
  border-radius: 6px;
  cursor: pointer;
  font-weight: bold;
}
.btn-cancel:hover:not(:disabled) {
  background: #dde3e7;
}
.btn-danger {
  background-color: #e74c3c;
  color: white;
  border: none;
  padding: 9px 18px;
  border-radius: 6px;
  cursor: pointer;
  font-weight: bold;
}
.btn-danger:hover:not(:disabled) {
  background-color: #c0392b;
}
.modal-actions button:disabled {
  opacity: 0.6;
  cursor: default;
}
.access-denied-card {
  background: white;
  padding: 40px 30px;
  border-radius: 10px;
  box-shadow: 0 2px 5px rgba(0,0,0,0.05);
  text-align: center;
  margin-top: 30px;
}
.access-denied-card h2 {
  color: #2c3e50;
  margin: 10px 0;
}
.access-denied-card p {
  color: #7f8c8d;
}
.access-icon {
  font-size: 48px;
}
</style>