<script setup>
import { ref, onMounted, onBeforeUnmount, onUnmounted, computed, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { toast } from 'vue3-toastify'
import api, { hasCurrentUserData } from '../services/api'
import auth from '../stores/auth'
import { useNavigation } from '../router/navigation'
import { formatMoney } from '../utils/money'
import { itemQuantityError, parseItemQuantity } from '../utils/itemQuantity'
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
const itemsReadError = ref(null)
const readError = computed(() => tripReadError.value || categoriesReadError.value)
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
const pendingItems = ref(new Map())
const pendingCategories = ref(new Set())
const addingItemCategoryId = ref(null)
const isAddingItem = computed(() => addingItemCategoryId.value !== null)
const isCreatingCategory = ref(false)
const createdCategoryId = ref(null)
const isCopyingTrip = ref(false)
const unknownFormWrites = ref(new Set())
const checkingFormWrites = ref(false)
const formWritesChecked = ref(false)
const isFormWriteBlocked = key => unknownFormWrites.value.has(key)
const needsChecklistReview = computed(() => [...unknownFormWrites.value].some(key => !key.startsWith('trip:')))
const canCheckFormWrites = computed(() => !needsChecklistReview.value || (activeTab.value === 'items' && !itemQ.value))

const itemSearchInput = ref('')
const itemQ = computed(() => itemSearchInput.value.trim())
const itemSnapshot = ref(null)
const hasItemsSnapshot = computed(() => itemSnapshot.value?.q === itemQ.value)
const items = computed(() => hasItemsSnapshot.value ? itemSnapshot.value.items : [])
const itemsLoading = ref(false)

let itemSearchTimer = null
let itemsSeq = 0
let itemsRead

const invalidateItemsRead = () => {
  itemsSeq += 1
  itemsRead?.supersede()
  itemsRead = null
  itemsLoading.value = false
}

watch(itemQ, () => {
  clearTimeout(itemSearchTimer)
  const context = captureTrip()
  if (!context.isCurrent()) return
  invalidateItemsRead()
  itemsReadError.value = null
  itemSearchTimer = setTimeout(() => void fetchItems(context), 300)
}, { flush: 'sync' })

onUnmounted(() => {
  clearTimeout(itemSearchTimer)
})

const fetchItems = (context = captureTrip()) => {
  if (!context.isCurrent() || currentUserId.value === null || activeTab.value !== 'items') return
  clearTimeout(itemSearchTimer)
  const q = itemQ.value
  if (itemsLoading.value && itemsRead?.tripSeq === context.seq && itemsRead.q === q) return itemsRead.promise
  const seq = ++itemsSeq
  const isCurrent = () => seq === itemsSeq && q === itemQ.value && context.isCurrent()
  itemsLoading.value = true

  const limit = 100
  const pageUrl = (offset) => {
    const p = new URLSearchParams({ limit: String(limit), offset: String(offset) })
    if (q) p.set('q', q)
    return `/trips/${context.id}/items/?${p.toString()}`
  }

  const readPage = offset => api.get(pageUrl(offset), {
    validate: data => Array.isArray(data.items) && Number.isSafeInteger(data.total) && data.total >= 0,
  })
  let supersede
  const superseded = new Promise(resolve => { supersede = resolve })
  const read = (async () => {
    try {
      const first = await readPage(0)
      if (!isCurrent()) return
      const pageCount = Math.max(1, Math.ceil(first.total / limit))
      const rest = await Promise.allSettled(Array.from({ length: pageCount - 1 }, (_, i) => readPage((i + 1) * limit)))
      if (!isCurrent()) return

      const pages = [first]
      for (const page of rest) {
        if (page.status === 'rejected') throw page.reason
        pages.push(page.value)
      }
      const all = pages.flatMap(page => page.items)
      if (pages.some((page, i) => page.total !== first.total ||
        page.items.length !== Math.min(limit, first.total - i * limit)) ||
        new Set(all.map(item => item?.id)).size !== first.total) {
        throw new Error('Список змінився під час завантаження або отримано не всі речі.')
      }
      itemSnapshot.value = { q, items: all }
      itemsReadError.value = null
    } catch (error) {
      if (isCurrent()) itemsReadError.value = { isNetwork: error.kind === 'network' }
    } finally {
      if (isCurrent()) itemsLoading.value = false
    }
  })()
  const promise = Promise.race([read, superseded])
  itemsRead = { tripSeq: context.seq, q, promise, supersede }
  return promise
}

const retryItemsRead = () => fetchItems()

// Завантаження даних поїздки, категорій та речей
let tripRead
let tripReadVersion = 0
let latestWriteRefresh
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

const updateItemSnapshot = (id, fields) => {
  const snapshot = itemSnapshot.value
  const item = snapshot?.items.find(item => sameTrip(item.id, id))
  if (!item) return
  if (fields) Object.assign(item, fields)
  else snapshot.items = snapshot.items.filter(item => !sameTrip(item.id, id))
}

const itemResponse = id => ({ validate: data => Number.isSafeInteger(data.id) && sameTrip(data.id, id) && Array.isArray(data.assignments) })
const tripResponse = id => ({ validate: data => Number.isSafeInteger(data.id) && sameTrip(data.id, id) && Array.isArray(data.participants) })
const categoryResponse = id => ({
  validate: data => Number.isSafeInteger(data.id) && data.id > 0 && (id == null || sameTrip(data.id, id)) && typeof data.name === 'string',
})

const refreshTripStats = async (context, reloadItems = false) => {
  if (!context.isCurrent()) return
  const isCurrent = captureTripRead(context)
  await Promise.allSettled([readTrip(context), reloadItems && fetchItems(context)])
  if (isCurrent()) historyVersion.value += 1
}

const refreshAfterWrite = async (context, refresh = fetchTripData) => {
  if (!context.isCurrent()) return
  invalidateTripRead()
  invalidateItemsRead()
  latestWriteRefresh = refresh(context)
  while (context.isCurrent()) {
    const pending = latestWriteRefresh
    await pending
    if (!context.isCurrent()) return
    if (latestWriteRefresh !== pending) continue
    if (activeTab.value !== 'items') return
    await (itemsRead?.promise ?? fetchItems(context))
    if (context.isCurrent() && latestWriteRefresh === pending && itemsRead?.q === itemQ.value && !itemsLoading.value) return
  }
}

const refreshItemsAfterWrite = (context, updated) => {
  if (updated) updateItemSnapshot(updated.id, { assignments: updated.assignments })
  return refreshAfterWrite(context, fullTripRead.value ? fetchTripData : ctx => refreshTripStats(ctx, true))
}

const reportFormWriteError = (error, formKey) => {
  if (formKey && (error.outcomeUnknown || error.status >= 500)) {
    unknownFormWrites.value.add(formKey)
    formWritesChecked.value = false
    toast.error('Результат збереження невідомий. Оновіть дані й перевірте зміни, перш ніж зберігати знову.')
  } else {
    toast.error(error.message)
  }
}

const checkFormWrites = async () => {
  const context = captureTrip()
  if (!context.isCurrent() || !canCheckFormWrites.value || checkingFormWrites.value) return
  const count = unknownFormWrites.value.size
  checkingFormWrites.value = true
  try {
    await refreshAfterWrite(context)
    if (context.isCurrent() && unknownFormWrites.value.size === count && !readError.value &&
      canCheckFormWrites.value && (!needsChecklistReview.value || (hasItemsSnapshot.value && !itemsReadError.value))) {
      formWritesChecked.value = true
    }
  } finally {
    if (context.isCurrent()) checkingFormWrites.value = false
  }
}

const acknowledgeFormWrites = () => {
  if (!captureTrip().isCurrent() || !formWritesChecked.value) return
  unknownFormWrites.value.clear()
  formWritesChecked.value = false
}

const reportCreateError = error => {
  const rejected = !error.outcomeUnknown && error.status >= 400 && error.status < 500 && error.status !== 408
  toast.error(rejected ? error.message : 'Результат створення невідомий. Перевірте список перед повторною спробою.')
}

const writeAndRefresh = async (context, write, message, busy, apply, formKey, onSuccess, reportError = error => reportFormWriteError(error, formKey)) => {
  if (!context.isCurrent() || busy?.value) return
  if (busy) busy.value = true
  try {
    let result
    try {
      result = await write()
    } catch (error) {
      if (context.isCurrent()) reportError(error)
      return
    }
    if (!context.isCurrent()) return
    apply?.(result)
    onSuccess?.()
    toast.success(message)
    await refreshAfterWrite(context)
  } finally {
    if (context.isCurrent() && busy) busy.value = false
  }
}

const findItem = id => items.value.find(item => sameTrip(item.id, id))
const hasCategory = id => categories.value.some(category => sameTrip(category.id, id))

const isCategoryBeingRemoved = id => sameTrip(id, deletingCategory.value?.id)
const isCategoryBusy = id => isManagingTrip.value || pendingCategories.value.has(String(id)) ||
  isCategoryBeingRemoved(id) || sameTrip(id, deletingCategory.value?.moveTo)
const isItemBusy = item => isManagingTrip.value || pendingItems.value.has(String(item.id)) ||
  isCategoryBeingRemoved(item.category_id)

const claimItem = (context, id, destination) => {
  const item = findItem(id)
  if (!context.isCurrent() || isArchived.value || !item || isItemBusy(item) || isCategoryBeingRemoved(destination)) return
  const key = String(id)
  pendingItems.value.set(key, [item.category_id, destination])
  return () => { if (context.isCurrent()) pendingItems.value.delete(key) }
}

const writeItem = async (context, id, fields, message, formKey, onSuccess) => {
  if (isFormWriteBlocked(formKey)) return
  const release = claimItem(context, id, fields?.category_id)
  if (!release) return
  try {
    const url = `/items/${id}`
    const write = fields ? () => api.patch(url, fields, itemResponse(id))
      : () => api.delete(url, undefined, { allowEmpty: true })
    await writeAndRefresh(context, write, message, undefined, () => {
      const category = categories.value.find(cat => sameTrip(cat.id, fields?.category_id)) ?? null
      updateItemSnapshot(id, fields && Object.hasOwn(fields, 'category_id') ? { ...fields, category } : fields)
    }, formKey, onSuccess)
  } finally {
    release()
  }
}

// Групування речей за категоріями
const groupedItems = computed(() => {
  const groups = new Map()
  // Спочатку кладемо всі категорії, щоб навіть порожні були видимі
  // (інакше порожню категорію неможливо було б видалити з інтерфейсу)
  categories.value.forEach(cat => {
    groups.set(cat.id, { categoryId: cat.id, category: cat, name: cat.name, items: [] })
  })

  items.value.forEach(item => {
    const id = item.category_id
    if (!groups.has(id)) {
      const name = id === null ? 'Без категорії'
        : (item.category?.id === id ? item.category.name : `Категорія #${id}`)
      groups.set(id, { categoryId: id, category: null, name, items: [] })
    }
    groups.get(id).items.push(item)
  })

  // Важливі речі — першими в своїй категорії, далі за порядком створення
  groups.forEach(group => {
    group.items.sort((a, b) => (b.is_critical === true) - (a.is_critical === true) || a.id - b.id)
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
  if (!context.isCurrent() || isArchived.value || isManagingTrip.value || isCopyingTrip.value || isDeletingCategory.value) return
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
  if (!context.isCurrent() || isArchived.value || isManagingTrip.value || isDeletingCategory.value ||
    !showCopyModal.value || isCopyingTrip.value ||
    !copySourceTrips.value.some(source => sameTrip(source.id, sourceTripId))) return
  isCopyingTrip.value = true
  try {
    const res = await api.post(`/trips/${context.id}/copy-items`, { source_trip_id: sourceTripId }, {
      validate: data => Number.isSafeInteger(data.copied_items) && Number.isSafeInteger(data.skipped_items) && typeof data.message === 'string',
    })
    if (!context.isCurrent()) return
    closeCopyModal()
    const extra = res.skipped_items
      ? ` Пропущено речей з однаковою назвою (без урахування регістру): ${res.skipped_items}.`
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
const isEditingTrip = ref(false)
const tripBusy = computed(() => isManagingTrip.value || isEditingTrip.value)
const checklistBusy = computed(() => pendingItems.value.size > 0 || pendingCategories.value.size > 0 ||
  isAddingItem.value || isCreatingCategory.value || isDeletingCategory.value || isCopyingTrip.value)
const canManageTripNow = computed(() => !tripBusy.value && !checklistBusy.value)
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
  if (!context.isCurrent() || tripAction.value || tripBusy.value || !canManageTrip(kind, userId)) return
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
  if (activeTab.value === 'items' && !fullTripRead.value) void fetchItems()
}

watch(activeTab, tab => {
  if (tab === 'items' && !isLoading.value && !fullTripRead.value) void fetchItems()
})

const confirmTripAction = async () => {
  const action = tripAction.value
  if (!action || action.loadingBalance || !canManageTripNow.value || !canManageTrip(action.kind, action.userId)) return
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


const createCategory = (categoryName, onSuccess) => {
  const context = captureTrip()
  const name = categoryName.trim()
  if (!context.isCurrent() || isArchived.value || isManagingTrip.value) return
  return writeAndRefresh(context,
    () => api.post(`/trips/${context.id}/categories/`, { name }, categoryResponse()),
    'Категорію успішно створено.', isCreatingCategory, created => {
      categories.value = [...categories.value.filter(cat => cat.id !== created.id), created]
      createdCategoryId.value = created.id
    }, undefined, onSuccess, reportCreateError)
}


// Перейменування категорії (тільки організатор або автор категорії)
const renameCategory = async ({ id, name }, onSuccess) => {
  const context = captureTrip()
  const formKey = `category:rename:${id}`
  if (!context.isCurrent() || isArchived.value || !hasCategory(id) || isCategoryBusy(id) || isFormWriteBlocked(formKey)) return
  if (!name || name.trim().length < 2) {
    toast.error('Назва категорії має містити щонайменше 2 символи')
    return
  }
  const title = name.trim()
  if (categories.value.find(category => sameTrip(category.id, id))?.name === title) return

  const key = String(id)
  pendingCategories.value.add(key)
  try {
    await writeAndRefresh(context,
      () => api.patch(`/trips/${context.id}/categories/${id}`, { name: title }, categoryResponse(id)),
      'Категорію перейменовано.', undefined, () => {
        categories.value = categories.value.map(category => sameTrip(category.id, id) ? { ...category, name: title } : category)
      }, formKey, onSuccess)
  } finally {
    if (context.isCurrent()) pendingCategories.value.delete(key)
  }
}

// Видалення категорії (тільки організатор або автор) — речі залишаються без категорії
// або у вибрану категорію через move_to
const categoryToDelete = ref(null)
const deleteTargetCategoryId = ref('')
const deletingCategory = ref(null)
const isDeletingCategory = computed(() => deletingCategory.value !== null)

const canDeleteCategory = computed(() => {
  const id = categoryToDelete.value?.id
  const moveTo = deleteTargetCategoryId.value
  return !isArchived.value && !isDeletingCategory.value && !isCopyingTrip.value && hasCategory(id) && !isCategoryBusy(id) &&
    !isFormWriteBlocked(`category:delete:${id}`) &&
    (!moveTo || (hasCategory(moveTo) && !sameTrip(id, moveTo) && !isCategoryBusy(moveTo))) &&
    !sameTrip(id, addingItemCategoryId.value) &&
    !Array.from(pendingItems.value.values()).some(ids => ids.some(categoryId => sameTrip(id, categoryId)))
})

const toDeleteItemCount = computed(() => {
  const cat = categoryToDelete.value
  if (!cat) return 0
  return items.value.filter(i => i.category_id === cat.id).length
})
const hasCategoryItemCount = computed(() => hasItemsSnapshot.value && !itemQ.value && !itemsReadError.value && !itemsLoading.value)

const otherCategories = computed(() =>
  (categories.value || []).filter(c => categoryToDelete.value && c.id !== categoryToDelete.value.id)
)

const askDeleteCategory = (category) => {
  if (!captureTrip().isCurrent() || isArchived.value || isDeletingCategory.value ||
    !hasCategory(category.id) || isCategoryBusy(category.id)) return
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
  if (!context.isCurrent() || !canDeleteCategory.value) return

  const moveTo = deleteTargetCategoryId.value || null
  deletingCategory.value = { id: category.id, moveTo }
  try {
    const query = moveTo ? `?move_to=${moveTo}` : ''
    const res = await api.delete(`/trips/${context.id}/categories/${category.id}${query}`, undefined, { allowEmpty: true })
    if (!context.isCurrent()) return
    categories.value = categories.value.filter(cat => cat.id !== category.id)
    categoryToDelete.value = null
    toast.success(res?.message || 'Категорію видалено.')
    await refreshAfterWrite(context)
    if (!context.isCurrent()) return
    const destination = categories.value.find(cat => sameTrip(cat.id, moveTo)) ?? null
    for (const item of itemSnapshot.value?.items ?? []) {
      if (sameTrip(item.category_id, category.id)) {
        Object.assign(item, { category_id: moveTo ? Number(moveTo) : null, category: destination })
      }
    }
  } catch (error) {
    if (context.isCurrent()) reportFormWriteError(error, `category:delete:${category.id}`)
  } finally {
    if (context.isCurrent()) deletingCategory.value = null
  }
}

const canAddToCategory = id => !isArchived.value && !isManagingTrip.value && !isCategoryBeingRemoved(id) && hasCategory(id)

const addItem = async (payload, onSuccess) => {
  const context = captureTrip()
  const name = payload.name.trim()
  if (!context.isCurrent() || isAddingItem.value || !canAddToCategory(payload.categoryId)) return
  const quantity = parseItemQuantity(payload.quantity)
  if (quantity === null) {
    toast.error(itemQuantityError)
    return
  }
  addingItemCategoryId.value = payload.categoryId
  try {
    await writeAndRefresh(context, () => api.post('/items/', {
      name,
      trip_id: Number(context.id),
      category_id: Number(payload.categoryId),
      quantity,
      note: payload.note || null,
      is_critical: payload.is_critical ?? false
    }, { validate: data => Number.isSafeInteger(data.id) && data.id > 0 && Array.isArray(data.assignments) }),
    'Річ додано до списку.', undefined, undefined, undefined, onSuccess, reportCreateError)
  } finally {
    if (context.isCurrent()) addingItemCategoryId.value = null
  }
}

// Взяти річ через чекбокс: кожен учасник «бере» свій слот (поки є місця = quantity)
const writeAssignment = async (id, write, { message, reloadOn429 = false } = {}) => {
  const context = captureTrip()
  const release = claimItem(context, id)
  if (!release) return
  try {
    let updated
    try {
      updated = await write()
    } catch (error) {
      if (!context.isCurrent()) return
      toast.error(error.message)
      // Навіть при помилці синхронізуємо список, щоб чекбокс повернувся
      // до фактичного стану на сервері.
      if (error.status !== 429 || reloadOn429) await refreshItemsAfterWrite(context)
      return
    }
    if (!context.isCurrent()) return
    if (message) toast.success(message)
    await refreshItemsAfterWrite(context, updated)
  } finally {
    release()
  }
}

const toggleItemAssignment = (item) => {
  const assignedByMe = findItem(item.id)?.assignments?.some(a => a.user.id === currentUserId.value)
  return writeAssignment(item.id, () => assignedByMe
    ? api.delete(`/items/${item.id}/assign`, undefined, itemResponse(item.id))
    : api.post(`/items/${item.id}/assign`, { quantity: 1 }, itemResponse(item.id)))
}

// Зміна своєї кількості через степер (лише для своєї позначки)
const changeMyQuantity = ({ itemId, quantity }) => {
  if (quantity === 0) return writeAssignment(itemId, () => api.delete(`/items/${itemId}/assign`, undefined, itemResponse(itemId)))
  const qty = parseItemQuantity(quantity)
  if (qty === null) {
    toast.error(itemQuantityError)
    return
  }
  return writeAssignment(itemId, () => api.post(`/items/${itemId}/assign`, { quantity: qty }, itemResponse(itemId)))
}

// Зняти річ, яку взяв інший учасник, — доступно тільки організатору поїздки
const unassignOther = ({ item, user }) => writeAssignment(item.id,
  () => api.delete(`/items/${item.id}/assign?user_id=${user.id}`, undefined, itemResponse(item.id)),
  { message: `Позначку ${displayUser(user)} знято. Річ знову вільна.`, reloadOn429: true })

// Зміна кількості після створення (тільки автор або організатор)
const updateItemQuantity = ({ id, quantity }, onSuccess) => {
  const context = captureTrip()
  if (!context.isCurrent()) return
  const qty = parseItemQuantity(quantity)
  if (qty === null) {
    toast.error(itemQuantityError)
    return
  }
  const item = findItem(id)
  if (!item || isItemBusy(item) || isFormWriteBlocked(`item:quantity:${id}`)) return
  if (qty < (item.assignments ?? []).reduce((sum, assignment) => sum + assignment.quantity, 0)) {
    toast.error('Кількість не може бути меншою за кількість уже розібраних одиниць.')
    return
  }
  if (item.quantity === qty) return
  return writeItem(context, id, { quantity: qty }, 'Кількість оновлено.', `item:quantity:${id}`, onSuccess)
}

// Зняти мітку «Важлива» (тільки автор або організатор) — після цього річ можна видалити
const unmarkCritical = (item) => {
  const context = captureTrip()
  const current = findItem(item.id)
  if (!context.isCurrent() || isArchived.value || !current?.is_critical || isItemBusy(current)) return
  if (!confirm(`Зняти мітку «Важлива» з речі "${item.name}"? Після цього її можна буде видалити.`)) return

  return writeItem(context, item.id, { is_critical: false }, 'Мітку «Важлива» знято.')
}

// Перенесення речі в іншу категорію через drag & drop (тільки організатор або автор речі)
const moveItem = ({ itemId, categoryId }) => {
  const context = captureTrip()
  const item = findItem(itemId)
  if (!item || String(item.category_id) === String(categoryId) || (categoryId !== null && !hasCategory(categoryId))) return
  return writeItem(context, itemId, { category_id: categoryId }, 'Річ переміщено.')
}

// Перейменування речі (тільки організатор або автор речі)
const renameItem = ({ id, name }, onSuccess) => {
  const context = captureTrip()
  if (!context.isCurrent()) return
  if (!name || name.trim().length < 2) {
    toast.error('Назва речі має містити щонайменше 2 символи')
    return
  }

  if (findItem(id)?.name === name.trim()) return
  return writeItem(context, id, { name: name.trim() }, 'Річ перейменовано.', `item:rename:${id}`, onSuccess)
}

// Видалення речі (тільки організатор або автор речі)
const deleteItem = (itemId) => {
  const context = captureTrip()
  const item = findItem(itemId)
  if (!context.isCurrent() || isArchived.value || !item || item.is_critical || isItemBusy(item)) return
  if (!confirm('Видалити цю річ зі списку?')) return

  return writeItem(context, itemId, null, 'Річ видалено.')
}

// Перейменування поїздки (тільки організатор)
const renameTrip = (newTitle, onSuccess) => {
  const context = captureTrip()
  if (!context.isCurrent() || isArchived.value || tripBusy.value || isFormWriteBlocked('trip:title')) return
  if (!newTitle || newTitle.trim().length < 3) {
    toast.error('Назва поїздки має містити щонайменше 3 символи')
    return
  }
  const title = newTitle.trim()
  if (trip.value.title === title) return
  return writeAndRefresh(context,
    () => api.patch(`/trips/${context.id}`, { title }, tripResponse(context.id)),
    'Поїздку перейменовано.', isEditingTrip, () => { trip.value = { ...trip.value, title } }, 'trip:title', onSuccess)
}

const writeTrip = async (context, write, message, busy, fields, formKey, onSuccess) => {
  if (!context.isCurrent() || tripBusy.value) return
  busy.value = true
  const isSameReadVersion = captureTripRead(context)
  try {
    let fresh
    try {
      fresh = await write(tripResponse(context.id))
    } catch (error) {
      if (context.isCurrent()) reportFormWriteError(error, formKey)
      return
    }
    if (!context.isCurrent()) return
    onSuccess?.()
    toast.success(message)
    if (!isSameReadVersion() || fullTripRead.value) {
      trip.value = { ...trip.value, ...Object.fromEntries(fields.map(field => [field, fresh[field]])) }
      await refreshAfterWrite(context)
    } else {
      invalidateTripRead()
      trip.value = fresh
    }
  } finally {
    if (context.isCurrent()) busy.value = false
  }
}

// Архівація / розархівація поїздки (тільки організатор)
const archiveTrip = () => {
  const context = captureTrip()
  if (!context.isCurrent() || isArchived.value || !canManageTripNow.value ||
    !confirm('Архівувати поїздку? Вона зникне зі списку активних, але всі дані збережуться.')) return
  return writeTrip(context, response => api.post(`/trips/${context.id}/archive`, undefined, response),
    'Поїздку заархівовано.', isManagingTrip, ['is_archived'])
}

const unarchiveTrip = () => {
  const context = captureTrip()
  if (!isArchived.value || !canManageTripNow.value) return
  return writeTrip(context, response => api.post(`/trips/${context.id}/unarchive`, undefined, response),
    'Поїздку повернуто з архіву.', isManagingTrip, ['is_archived'])
}

// Зміна дат поїздки (тільки організатор)
const changeTripDates = ({ start_date, end_date }, onSuccess) => {
  const context = captureTrip()
  if (!context.isCurrent() || isArchived.value || isFormWriteBlocked('trip:dates') ||
    ((trip.value.start_date ?? null) === start_date && (trip.value.end_date ?? null) === end_date)) return
  return writeTrip(context, response => api.patch(`/trips/${context.id}`, { start_date, end_date }, response),
    'Дати поїздки збережено.', isEditingTrip, ['start_date', 'end_date'], 'trip:dates', onSuccess)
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
  invalidateItemsRead()
  latestWriteRefresh = null
  fullTripRead.value = null
  clearTimeout(itemSearchTimer)
  trip.value = null
  currentUserId.value = null
  currentUserError.value = ''
  categories.value = []
  itemSnapshot.value = null
  itemSearchInput.value = ''
  tripReadError.value = ''
  categoriesReadError.value = ''
  itemsReadError.value = null
  accessError.value = null
  historyVersion.value = 0
  tripActionCompleted.value = false
  membershipVersion.value = 0
  tripAction.value = null
  isManagingTrip.value = false
  isEditingTrip.value = false
  closeCopyModal()
  copySourceTrips.value = []
  isCopyingTrip.value = false
  categoryToDelete.value = null
  deleteTargetCategoryId.value = ''
  deletingCategory.value = null
  pendingItems.value.clear()
  pendingCategories.value.clear()
  addingItemCategoryId.value = null
  isCreatingCategory.value = false
  createdCategoryId.value = null
  unknownFormWrites.value.clear()
  checkingFormWrites.value = false
  formWritesChecked.value = false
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
      <div v-if="unknownFormWrites.size" class="error form-write-review" role="alert">
        <p>Результат збереження невідомий. Перевірте, чи зміни вже застосовано. Якщо так, не надсилайте їх знову.</p>
        <p v-if="!canCheckFormWrites && !formWritesChecked">Відкрийте вкладку «Речі» та очистіть пошук, щоб перевірити повний список.</p>
        <button v-if="formWritesChecked" type="button" class="btn-cancel" @click="acknowledgeFormWrites">Я перевірив(-ла) зміни</button>
        <button v-else type="button" class="btn-cancel" :disabled="!canCheckFormWrites || checkingFormWrites" @click="checkFormWrites">Оновити дані для перевірки</button>
      </div>
      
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
        :trip-busy="tripBusy"
        :title-save-blocked="isFormWriteBlocked('trip:title')"
        :dates-save-blocked="isFormWriteBlocked('trip:dates')"
        :can-change-archive="canManageTripNow"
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
          :can-add-to-category="canAddToCategory"
          :is-adding-item="isAddingItem"
          :is-creating-category="isCreatingCategory || isManagingTrip"
          v-model:created-category-id="createdCategoryId"
          @add-item="addItem"
          @create-category="createCategory"
        />

        <!-- наслідування речей з минулої поїздки (приховано в архіві) -->
        <div v-if="!isArchived" class="copy-trip-section">
          <button class="copy-trip-btn" :disabled="isManagingTrip || isCopyingTrip || isDeletingCategory" @click="openCopyModal">
            ↩ Наслідувати речі з іншої поїздки
          </button>
        </div>

        <!-- список речей -->
        <label v-if="!itemsReadError || itemSnapshot || itemSearchInput" class="items-search">
          Пошук речей
          <input v-model="itemSearchInput" class="search-input" type="search" />
        </label>
        <div v-if="itemsReadError && hasItemsSnapshot" class="items-read-error items-stale-notice" role="status">
          <span>Дані списку речей можуть бути застарілими.{{ itemsReadError.isNetwork ? ' Перевірте підключення до інтернету.' : '' }}</span>
          <button type="button" class="btn-cancel" :disabled="itemsLoading" @click="retryItemsRead">Оновити дані</button>
        </div>
        <div v-else-if="itemsReadError" class="items-read-error error" role="alert">
          <p>{{ itemQ ? 'Не вдалося виконати пошук речей.' : 'Не вдалося завантажити список речей.' }}{{ itemsReadError.isNetwork ? ' Перевірте підключення до інтернету.' : '' }}</p>
          <button type="button" class="btn-cancel" :disabled="itemsLoading" @click="retryItemsRead">Спробувати ще раз</button>
        </div>
        <p v-else-if="itemsLoading || !hasItemsSnapshot" class="loading" role="status">
          {{ hasItemsSnapshot ? 'Оновлюємо список речей…' : 'Завантажуємо список речей…' }}
        </p>
        <p v-else-if="!items.length" class="items-empty">
          {{ itemQ ? 'За вашим запитом нічого не знайдено' : 'У цій поїздці поки немає жодної речі.' }}
        </p>
        <TripItemList
          v-show="hasItemsSnapshot && (!itemQ || items.length > 0)"
          :key="tripId"
          :groupedItems="groupedItems"
          :is-searching="!!itemQ"
          :categories="categories"
          :current-user-id="currentUserId"
          :owner-id="trip.owner?.id"
          :is-archived="isArchived"
          :is-item-busy="isItemBusy"
          :is-category-busy="isCategoryBusy"
          :is-category-being-removed="isCategoryBeingRemoved"
          :is-form-write-blocked="isFormWriteBlocked"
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
            <button v-if="tripAction.offerArchive && !isArchived" type="button" class="btn-cancel" :disabled="!canManageTripNow"
              @click="closeTripAction(); archiveTrip()">Архівувати натомість</button>
            <button type="button" class="btn-danger" :disabled="!canManageTripNow || tripAction.loadingBalance" @click="confirmTripAction">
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
            <template v-if="!hasCategoryItemCount">Повна кількість речей у категорії невідома. Оберіть, куди перенести її речі.</template>
            <template v-else-if="toDeleteItemCount > 0">
              Речей у категорії: {{ toDeleteItemCount }}. Оберіть, куди їх перенести.
            </template>
            <template v-else>У категорії немає речей.</template>
          </p>
          <label v-if="!hasCategoryItemCount || toDeleteItemCount > 0" class="move-select">
            <span>Перенести речі до:</span>
            <select v-model="deleteTargetCategoryId" :disabled="isDeletingCategory">
              <option value="">Без категорії</option>
              <option v-for="c in otherCategories" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select>
          </label>
          <div class="modal-actions">
            <button class="btn-cancel" :disabled="isDeletingCategory" @click="closeDeleteCategory">
              Скасувати
            </button>
            <button class="btn-danger" :disabled="!canDeleteCategory" @click="confirmDeleteCategory">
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
.archive-banner, .items-stale-notice {
  background: #fff8e1;
  border: 1px solid #f1c40f;
  color: #7d6608;
  border-radius: 8px;
}
.archive-banner {
  padding: 10px 16px;
  font-size: 14px;
  font-weight: bold;
  margin-bottom: 20px;
}
.loading, .error {
  text-align: center;
  color: #666;
  margin-top: 20px;
}
.items-search {
  display: grid;
  gap: 6px;
  margin-bottom: 12px;
  color: #34495e;
  font-size: 14px;
}
.search-input {
  width: 100%;
  padding: 12px 16px;
  border: 1px solid #ccc;
  border-radius: 8px;
  font-size: 15px;
  box-sizing: border-box;
}
.search-input:focus {
  outline: none;
  border-color: #42b883;
}
.items-stale-notice {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  padding: 8px 12px;
  font-size: 12px;
  margin-bottom: 12px;
}
.items-empty {
  color: #7f8c8d;
  font-size: 13px;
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