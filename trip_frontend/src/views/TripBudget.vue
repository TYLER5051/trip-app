<script setup>
import { ref, computed, onMounted, onBeforeUnmount, onUnmounted, watch, nextTick } from 'vue'
import { toast } from 'vue3-toastify'
import api from '../services/api'
import auth from '../stores/auth'
import { formatMoney, toDecimalString } from '../utils/money'
import { deletedAccountLabel, isDeletedUsername } from '../utils/userDisplay'
import TripExpenseForm from './TripExpenseForm.vue'
import TripSettlement from './TripSettlement.vue'
import TripTransactions from './TripTransactions.vue'
import UserAvatar from '../components/UserAvatar.vue'

const props = defineProps({
  tripId: { type: Number, required: true },
  members: { type: Array, required: true },
  currentUserId: { type: Number, required: true },
  ownerId: { type: Number, required: false, default: null },
  isArchived: { type: Boolean, default: false },
  membershipVersion: { type: Number, default: 0 },
  refreshMembership: { type: Function, required: true },
  captureTrip: { type: Function, default: null },
})

const emit = defineEmits(['changed', 'access-changed'])

const LIMIT = 100
const isLoading = ref(true)
const isLoadingMore = ref(false)
const isSavingContribution = ref(false)
const isSavingExpense = ref(false)
const isDeleting = ref(false)

const overview = ref(null)
const contributions = ref([])
const expenses = ref([])
const total = ref(0)
const offset = ref(0)

const hasMore = computed(() => contributions.value.length + expenses.value.length < total.value)

const contributionModal = ref(null)
const showExpenseForm = ref(false)
const editingExpense = ref(null)
const editingExpenseMissing = ref(false)
const expenseMembers = ref([])
const isSyncingMembers = ref(false)
const memberSyncError = ref(null)
const expandedBalances = ref(new Set())
const balanceDetails = [
  ['contributed', 'Внески'], ['paid_by_self', 'Особисті оплати'], ['share_costs', 'Частки'],
  ['bank_payouts', 'Виплати з банку'], ['repayments_sent', 'Надіслано'], ['repayments_received', 'Отримано'],
]
const toggleBalance = id => {
  if (expandedBalances.value.has(id)) expandedBalances.value.delete(id)
  else expandedBalances.value.add(id)
}
const showSettlementModal = ref(false)
const settlement = ref(null)
const transactions = ref([])
const transactionNumbers = computed(() => new Map(
  transactions.value.map((tx, index, history) => [tx.id, history.length - index]),
))
const isRefreshingFinance = ref(false)
const isWritingSettlement = ref(false)
const financeNotice = ref('')
const financeReadErrors = ref({})
const updateError = computed(() => {
  const errors = { ...financeReadErrors.value }
  if (memberSyncError.value) errors[memberSyncError.value.source] ??= memberSyncError.value.message
  return [...new Set(Object.values(errors))].join(' ')
})
const historyUnavailable = ref(false)
const financeUnavailable = ref(true)

const contributionAmount = ref('')
const contributionNote = ref('')

const { tripId, currentUserId } = props
const budgetUrl = () => `/trips/${tripId}/budget`
const inTrip = props.captureTrip?.(tripId) ?? auth.captureSession().isCurrent
let disposed = false
const isCurrent = () => !disposed && inTrip() && props.tripId === tripId && props.currentUserId === currentUserId
onBeforeUnmount(() => { disposed = true })

const pendingKey = `trip-finance:${tripId}:${currentUserId}`
const sessionVersion = auth.sessionVersion.value
const pending = ref(null)
try {
  pending.value = JSON.parse(sessionStorage.getItem(pendingKey))
} catch {
  pending.value = null
}

function setPending(operation) {
  if (sessionVersion !== auth.sessionVersion.value) return
  const previous = pending.value
  pending.value = operation
  try {
    if (operation) sessionStorage.setItem(pendingKey, JSON.stringify(operation))
    else if (sessionStorage.getItem(pendingKey) === JSON.stringify(previous)) sessionStorage.removeItem(pendingKey)
  } catch {
    return
  }
}

const balancesByUser = computed(() => new Map((overview.value?.participants || []).map(p => [p.user.id, p])))
const balanceGroups = computed(() => {
  const balances = overview.value?.participants || []
  return [
    { title: 'Активні учасники', people: balances.filter(p => !p.is_former && !p.is_deleted) },
    { title: 'Колишні учасники', people: balances.filter(p => p.is_former && !p.is_deleted) },
    { title: 'Видалені акаунти', people: balances.filter(p => p.is_deleted) },
  ].filter(group => group.people.length)
})
const statusOf = (user) => {
  const balance = balancesByUser.value.get(user?.id)
  if (!user || balance?.is_deleted || isDeletedUsername(user.username)) return 'deleted'
  return balance?.is_former ? 'former' : 'active'
}
const activeMembers = computed(() => props.members.filter(user => statusOf(user) === 'active'))
const isActiveMember = (user) => activeMembers.value.some(member => member.id === user?.id)
const isCrudBusy = computed(() => isSavingContribution.value || isSavingExpense.value || isDeleting.value)
const financeBusy = computed(() => isRefreshingFinance.value || isWritingSettlement.value || isCrudBusy.value)
const syncedMembershipVersion = ref(props.membershipVersion)
const membershipChanged = computed(() => syncedMembershipVersion.value !== props.membershipVersion)
const actionsBusy = computed(() => financeBusy.value || isLoadingMore.value || membershipChanged.value || isSyncingMembers.value)
const crudDisabled = computed(() => props.isArchived || !overview.value || financeUnavailable.value || actionsBusy.value || !!pending.value)
const canManageContribution = (c) =>
  props.currentUserId === props.ownerId || props.currentUserId === c.user?.id

const canManageExpense = (e) =>
  props.currentUserId === props.ownerId || props.currentUserId === e.created_by?.id

const canChangeContribution = c => canManageContribution(c) && isActiveMember(c.user)
const canChangeExpense = e => canManageExpense(e) && (e.shares || []).every(s => isActiveMember(s.user)) &&
  (e.paid_from_pool || isActiveMember(e.paid_by_user))
const expenseEditBlocked = computed(() => !!editingExpense.value && (editingExpenseMissing.value || !canChangeExpense(editingExpense.value)))

function formatDate(iso) {
  return new Date(iso).toLocaleString('uk-UA', { dateStyle: 'short', timeStyle: 'short' })
}

function usernameOf(user) {
  return statusOf(user) === 'deleted' ? deletedAccountLabel(user?.id) : user.username
}

const userLabel = user => `${usernameOf(user)}${statusOf(user) === 'former' ? ' (колишній учасник)' : ''}`
const calculationLabel = id => {
  const number = transactionNumbers.value.get(id)
  return number == null ? 'розрахунку' : `розрахунку №${number}`
}
function canRetryWithOwner(operation, ownerId, records) {
  if (operation.kind === 'settlement') return ownerId === props.currentUserId || operation.payload.to_user_id === props.currentUserId
  const original = records.find(tx => tx.id === operation.id)
  return !!original && (ownerId === props.currentUserId || original.created_by?.id === props.currentUserId)
}

const retryUnavailable = computed(() => {
  if (!pending.value) return false
  if (pending.value.kind === 'reversal' && historyUnavailable.value) return false
  return !canRetryWithOwner(pending.value, props.ownerId, transactions.value)
})
const pendingDetails = computed(() => {
  if (!pending.value || isWritingSettlement.value) return null
  if (pending.value.kind === 'reversal') return { label: `скасування ${calculationLabel(pending.value.id)}` }
  const { from_user_id, to_user_id, amount, type } = pending.value.payload
  const labelForId = id => {
    const user = balancesByUser.value.get(id)?.user
    return user ? userLabel(user) : `учасник №${id}`
  }
  const sender = type === 'bank_payout' ? 'Спільний банк' : labelForId(from_user_id)
  return { label: `${sender} → ${labelForId(to_user_id)}, ${formatMoney(amount)}` }
})

const fetchOverview = async () => {
  const fresh = await api.get(`${budgetUrl()}/overview`)
  if (isCurrent()) overview.value = fresh
}

const fetchTransactions = async () => {
  try {
    const fresh = await api.get(`${budgetUrl()}/transactions`)
    if (!isCurrent()) return
    transactions.value = fresh
    historyUnavailable.value = false
  } catch (error) {
    if (!isCurrent()) return
    historyUnavailable.value = true
    throw error
  }
}

const fetchSettlement = async () => {
  settlement.value = null
  const fresh = await api.get(`${budgetUrl()}/settlement`)
  if (isCurrent()) settlement.value = fresh
}

const appendUnique = (list, newItems) => {
  const seen = new Set(list.value.map(x => x.id))
  newItems.forEach(x => {
    if (!seen.has(x.id)) {
      list.value.push(x)
      seen.add(x.id)
    }
  })
}

const fetchList = async (reset) => {
  const pageOffset = reset ? 0 : offset.value
  const params = new URLSearchParams({ limit: String(LIMIT), offset: String(pageOffset) })
  const data = await api.get(`${budgetUrl()}?${params.toString()}`)
  if (!isCurrent()) return
  if (reset) {
    contributions.value = data.contributions
    expenses.value = data.expenses
  } else {
    appendUnique(contributions, data.contributions)
    appendUnique(expenses, data.expenses)
  }
  total.value = data.total
  offset.value = pageOffset + LIMIT
}

let financeRefresh
function refreshFinance(options = {}) {
  if (!isCurrent()) return
  if (financeRefresh) return financeRefresh
  financeRefresh = loadFinance(options).finally(() => { financeRefresh = null })
  return financeRefresh
}

async function loadFinance({ records = false, notice = '' } = {}) {
  isRefreshingFinance.value = true
  financeNotice.value = notice
  try {
    const reads = [
      ['overview', fetchOverview(), 'Не вдалося оновити баланси.'],
      ['history', fetchTransactions(), 'Не вдалося оновити фінансову історію.'],
    ]
    if (showSettlementModal.value || financeReadErrors.value.settlement) {
      reads.push(['settlement', fetchSettlement(), 'Не вдалося оновити взаєморозрахунки.'])
    } else settlement.value = null
    if (records) reads.push(['records', fetchList(true), 'Не вдалося оновити внески та витрати.'])
    const results = await Promise.allSettled(reads.map(([, request]) => request))
    if (!isCurrent()) return
    const errors = { ...financeReadErrors.value }
    reads.forEach(([key, , message], index) => {
      const result = results[index]
      if (result.status === 'rejected') errors[key] = result.reason.status === 429 ? result.reason.message : message
      else delete errors[key]
    })
    financeReadErrors.value = errors
    financeUnavailable.value = !!errors.overview
  } finally {
    if (isCurrent()) isRefreshingFinance.value = false
  }
}

let memberRefresh
function syncExpenseMembers() {
  if (!isCurrent()) return
  if (memberRefresh) return memberRefresh
  isSyncingMembers.value = true
  syncedMembershipVersion.value = props.membershipVersion
  const sync = async () => {
    try {
      const [tripResult] = await Promise.allSettled([
        props.refreshMembership(), refreshFinance({ records: true, notice: financeNotice.value }),
      ])
      if (!isCurrent()) return false
      if (tripResult.status === 'rejected') throw tripResult.reason
      if (!tripResult.value) throw new Error('Не вдалося підтвердити актуальний склад поїздки.')
      await nextTick()
      if (!isCurrent()) return false
      if (financeUnavailable.value) {
        memberSyncError.value = { source: 'overview', message: 'Не вдалося підтвердити актуальні баланси учасників.' }
        return false
      }
      const ids = new Set(props.members.filter(user => !isDeletedUsername(user.username)).map(user => user.id))
      const balances = overview.value.participants.filter(p => !p.is_former && !p.is_deleted)
      if (ids.size !== balances.length || balances.some(p => !ids.has(p.user.id))) {
        throw new Error('Склад учасників змінився під час оновлення.')
      }
      expenseMembers.value = activeMembers.value
      memberSyncError.value = null
      return true
    } catch (error) {
      if (!isCurrent()) return false
      memberSyncError.value = { source: 'members', message: `Не вдалося оновити учасників: ${error.message}` }
      return false
    }
  }
  memberRefresh = sync().finally(() => {
    memberRefresh = null
    if (isCurrent()) isSyncingMembers.value = false
  })
  return memberRefresh
}

function retryBudgetUpdate() {
  if (actionsBusy.value) return
  if (memberSyncError.value || showExpenseForm.value) return syncExpenseMembers()
  return refreshFinance({ records: true })
}

watch([membershipChanged, financeBusy, isLoadingMore, isSyncingMembers], ([changed, busy, loadingMore, syncing]) => {
  if (!isCurrent() || !changed || busy || loadingMore || syncing) return
  contributionModal.value = null
  void syncExpenseMembers()
})

async function loadBudget() {
  await syncExpenseMembers()
  if (isCurrent()) isLoading.value = false
}

function onBudgetFocus() {
  if (financeBusy.value || isLoadingMore.value) return
  void syncExpenseMembers()
}

const loadMore = async () => {
  if (!isCurrent() || actionsBusy.value) return
  isLoadingMore.value = true
  try {
    await fetchList(false)
  } catch (error) {
    if (isCurrent()) toast.error(error.message)
  } finally {
    if (isCurrent()) isLoadingMore.value = false
  }
}

const refresh = async () => {
  await refreshFinance({ records: true })
  if (isCurrent()) emit('changed')
}

async function handleRecordError(error, closeForm = () => {}) {
  if (!isCurrent()) return
  toast.error(error.message)
  if (error.outcomeUnknown || error.status === 409 || !error.status || error.status >= 500) {
    if (error.status !== 409) closeForm()
    const notice = error.status === 409
      ? 'Дані змінилися. Перевірте оновлені записи перед повторною дією.'
      : 'Результат запису невідомий. Перевірте список, перш ніж повторювати дію.'
    await refreshFinance({ records: true, notice })
  }
}

const openAddContribution = () => {
  contributionModal.value = { mode: 'create', record: null }
}

const openEditContribution = (record) => {
  contributionModal.value = { mode: 'edit', record }
}

const closeContributionModal = () => {
  if (!isSavingContribution.value) contributionModal.value = null
}

watch(contributionModal, (modal) => {
  if (!modal) return
  contributionAmount.value = modal.record ? String(modal.record.amount ?? '') : ''
  contributionNote.value = modal.record?.note || ''
})

const contributionAmountNum = computed(() => {
  const n = Number(contributionAmount.value)
  return Number.isFinite(n) && n > 0 ? n : 0
})

const canSubmitContribution = computed(() => contributionAmountNum.value > 0)

const submitContribution = () => {
  if (!canSubmitContribution.value || crudDisabled.value || isLoadingMore.value) return
  saveContribution({ amount: contributionAmountNum.value, note: contributionNote.value })
}

const saveContribution = async ({ amount, note }) => {
  if (!isCurrent()) return
  const isEdit = contributionModal.value?.mode === 'edit'
  if (isEdit && !canChangeContribution(contributionModal.value.record)) return
  isSavingContribution.value = true
  try {
    const body = { amount: toDecimalString(amount), note: note.trim() || null }
    if (isEdit) {
      await api.patch(`${budgetUrl()}/contributions/${contributionModal.value.record.id}`, body)
    } else {
      await api.post(`${budgetUrl()}/contributions`, body)
    }
    if (!isCurrent()) return
    toast.success(isEdit ? 'Внесок оновлено.' : 'Внесок додано до банку.')
    contributionModal.value = null
    await refresh()
  } catch (error) {
    await handleRecordError(error, () => { contributionModal.value = null })
  } finally {
    if (isCurrent()) isSavingContribution.value = false
  }
}

const deleteContribution = async (record) => {
  if (!isCurrent() || crudDisabled.value || isLoadingMore.value || !canChangeContribution(record)) return
  if (!confirm(`Видалити внесок ${formatMoney(record.amount)}? Банк зменшиться на цю суму.`)) return
  isDeleting.value = true
  try {
    await api.delete(`${budgetUrl()}/contributions/${record.id}`, undefined, { allowEmpty: true })
    if (!isCurrent()) return
    toast.success('Внесок видалено.')
    await refresh()
  } catch (error) {
    await handleRecordError(error)
  } finally {
    if (isCurrent()) isDeleting.value = false
  }
}

const openAddExpense = async () => {
  if (showExpenseForm.value) return
  if (!(await syncExpenseMembers()) || !isCurrent() || crudDisabled.value) return
  editingExpenseMissing.value = false
  editingExpense.value = null
  showExpenseForm.value = true
}

const openEditExpense = async record => {
  if (showExpenseForm.value) return
  if (!(await syncExpenseMembers()) || !isCurrent() || crudDisabled.value) return
  if (!canChangeExpense(record)) {
    toast.error('Ця витрата більше недоступна для редагування.')
    return
  }
  editingExpense.value = record
  editingExpenseMissing.value = false
  showExpenseForm.value = true
}

const closeExpenseForm = () => {
  if (isSavingExpense.value) return
  showExpenseForm.value = false
  editingExpense.value = null
}

const saveExpense = async (payload) => {
  const isEdit = !!editingExpense.value
  if (!isCurrent() || crudDisabled.value || memberSyncError.value || expenseEditBlocked.value) return
  isSavingExpense.value = true
  try {
    if (isEdit) {
      await api.patch(`${budgetUrl()}/expenses/${editingExpense.value.id}`, payload)
    } else {
      await api.post(`${budgetUrl()}/expenses`, payload)
    }
    if (!isCurrent()) return
    toast.success(isEdit ? 'Витрату оновлено.' : 'Витрату додано.')
    showExpenseForm.value = false
    editingExpense.value = null
    await refresh()
  } catch (error) {
    if (!isCurrent()) return
    const membershipErrors = [
      'Усі учасники часток мають бути учасниками поїздки',
      'Платник має бути учасником поїздки',
      'Платником має бути активний учасник поїздки',
      'Не можна змінювати витрату за участю колишніх або видалених користувачів',
      'Не можна змінювати внесок колишнього або видаленого учасника',
      'Поїздку архівовано — зміни недоступні',
    ]
    if ((error.status === 400 && membershipErrors.includes(error.message)) || [403, 404].includes(error.status)) {
      toast.error(error.message)
      if (isEdit && error.status === 404) editingExpenseMissing.value = true
      await syncExpenseMembers()
    } else {
      await handleRecordError(error, () => {
        showExpenseForm.value = false
        editingExpense.value = null
      })
    }
  } finally {
    if (isCurrent()) isSavingExpense.value = false
  }
}

const deleteExpense = async (record) => {
  if (!isCurrent() || crudDisabled.value || memberSyncError.value || !canChangeExpense(record)) return
  if (!confirm(`Видалити витрату «${record.name}» на ${formatMoney(record.amount)}?`)) return
  isDeleting.value = true
  try {
    await api.delete(`${budgetUrl()}/expenses/${record.id}`, undefined, { allowEmpty: true })
    if (!isCurrent()) return
    toast.success('Витрату видалено.')
    await refresh()
  } catch (error) {
    await handleRecordError(error)
  } finally {
    if (isCurrent()) isDeleting.value = false
  }
}

const openSettlement = async () => {
  if (!isCurrent() || actionsBusy.value) return
  showSettlementModal.value = true
  await refreshFinance()
}

function newIdempotencyKey() {
  if (crypto.randomUUID) return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

async function sendFinanceOperation(operation, { retry = false } = {}) {
  if (!isCurrent()) return
  const endpoint = operation.kind === 'settlement' ? '/settlements' : `/transactions/${operation.id}/reversal`
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 20000)
  let result
  try {
    result = await api.post(`${budgetUrl()}${endpoint}`, operation.payload, {
      signal: controller.signal,
      validate: data => Number.isSafeInteger(data.id) && data.id > 0,
    })
  } catch (error) {
    if (!isCurrent()) return
    if (error.status === 429) {
      if (!retry) setPending(null)
      toast.error(retry ? `${error.message} Результат попередньої спроби досі невідомий.` : error.message)
      return
    }
    if (error.outcomeUnknown || !error.status || error.status >= 500) {
      toast.error('Немає підтвердження результату. Повторіть той самий запит із бюджету.')
      return
    }
    setPending(null)
    if (error.status === 409) {
      toast.error(error.message)
      await refreshFinance({ records: true, notice: 'Фінансові дані змінилися. Перевірте оновлені дані перед новим підтвердженням.' })
    } else {
      toast.error(error.message)
      if (error.status === 403 || error.status === 404) emit('access-changed')
      if ([400, 403, 404].includes(error.status)) await refreshFinance({ records: true })
    }
    return
  } finally {
    clearTimeout(timeout)
  }
  if (!isCurrent()) return
  setPending(null)
  const message = operation.kind === 'reversal' ? 'Розрахунок скасовано.' : result.is_reversed
    ? 'Запит уже був виконаний, але цей розрахунок згодом скасували.' : 'Розрахунок підтверджено.'
  toast.success(message)
  await refreshFinance()
}

async function runFinanceOperation(operation) {
  if (!isCurrent() || actionsBusy.value || (pending.value && pending.value !== operation)) return
  isWritingSettlement.value = true
  setPending(operation)
  try {
    await sendFinanceOperation(operation)
  } finally {
    if (isCurrent()) isWritingSettlement.value = false
  }
}

function confirmSettlement(payload) {
  if (pending.value || !settlement.value || payload.expected_finance_version !== settlement.value.finance_version ||
    (props.currentUserId !== props.ownerId && props.currentUserId !== payload.to_user_id)) return
  return runFinanceOperation({ kind: 'settlement', payload: { ...payload, idempotency_key: newIdempotencyKey() } })
}

async function retryFinanceOperation() {
  const operation = pending.value
  if (!isCurrent() || !operation || actionsBusy.value || retryUnavailable.value) return
  isWritingSettlement.value = true
  try {
    const trip = await api.get(`/trips/${tripId}`, { validate: data => data.id === tripId })
    if (!isCurrent()) return
    const records = operation.kind === 'reversal' ? await api.get(`${budgetUrl()}/transactions`) : []
    if (!isCurrent()) return
    const ownerId = trip.owner?.id
    if (ownerId !== props.ownerId) emit('access-changed')
    if (!canRetryWithOwner(operation, ownerId, records)) {
      toast.error('Повтор цього запиту недоступний із поточними правами або розрахунок не знайдено.')
      await refreshFinance({ records: true })
      return
    }
    await sendFinanceOperation(operation, { retry: true })
  } catch (error) {
    if (!isCurrent()) return
    toast.error(error.message)
    if (error.status === 403 || error.status === 404) emit('access-changed')
  } finally {
    if (isCurrent()) isWritingSettlement.value = false
  }
}

function dismissUnavailableRetry() {
  if (!isCurrent() || !pending.value || actionsBusy.value || !retryUnavailable.value) return
  setPending(null)
}

async function reverseTransaction(tx) {
  if (!isCurrent() || actionsBusy.value || pending.value || tx.is_reversed || tx.type === 'reversal' ||
    (props.currentUserId !== props.ownerId && props.currentUserId !== tx.created_by?.id)) return
  isWritingSettlement.value = true
  try {
    const snapshot = await api.get(`${budgetUrl()}/settlement`)
    if (!isCurrent()) return
    const number = transactionNumbers.value.get(tx.id)
    if (!confirm(`Скасувати розрахунок${number == null ? '' : ` №${number}`} на ${formatMoney(tx.amount)}?`)) return
    const operation = { kind: 'reversal', id: tx.id, payload: { expected_finance_version: snapshot.finance_version } }
    setPending(operation)
    await sendFinanceOperation(operation)
  } catch (error) {
    if (isCurrent()) toast.error(error.message)
  } finally {
    if (isCurrent()) isWritingSettlement.value = false
  }
}

onMounted(loadBudget)
onMounted(() => window.addEventListener('focus', onBudgetFocus))
onUnmounted(() => window.removeEventListener('focus', onBudgetFocus))
</script>

<template>
  <div class="budget-card">
    <div v-if="isLoading && !overview" class="budget-loading">Завантаження бюджету...</div>

    <template v-else>
      <div v-if="(financeNotice || updateError) && !showExpenseForm && !showSettlementModal" class="finance-notice" role="status">
        <span v-if="financeNotice">{{ financeNotice }}</span>
        <span v-if="updateError">{{ updateError }}</span>
        <button type="button" class="btn-cancel" :disabled="actionsBusy" @click="retryBudgetUpdate">Оновити дані</button>
      </div>
      <div v-if="pending && !showSettlementModal" class="finance-notice" role="status">
        <span>{{ isWritingSettlement ? 'Надсилаємо запит…' : `Результат запиту невідомий: ${pendingDetails?.label}.` }}</span>
        <template v-if="retryUnavailable">
          <span>Повтор недоступний із поточними правами або розрахунок не знайдено. Перевірте фінансову історію.</span>
          <button type="button" class="btn-cancel" :disabled="actionsBusy" @click="dismissUnavailableRetry">Закрити запит без повтору</button>
        </template>
        <button v-else-if="pending.kind === 'settlement'" type="button" class="btn-cancel" :disabled="actionsBusy" @click="openSettlement">Переглянути запит</button>
        <button v-else type="button" class="btn-cancel" :disabled="actionsBusy" @click="retryFinanceOperation">Повторити скасування {{ calculationLabel(pending.id) }}</button>
      </div>
      <div v-if="overview" class="overview-grid">
        <div class="overview-item">
          <span class="ov-label">Внесено в банк</span>
          <span class="ov-value">{{ formatMoney(overview.total_contributions) }}</span>
        </div>
        <div class="overview-item">
          <span class="ov-label">Витрачено</span>
          <span class="ov-value">{{ formatMoney(overview.total_expenses) }}</span>
        </div>
        <div class="overview-item">
          <span class="ov-label">Виплачено з банку</span>
          <span class="ov-value">{{ formatMoney(overview.total_bank_payouts) }}</span>
        </div>
        <div class="overview-item bank">
          <span class="ov-label">Залишок у банку</span>
          <span class="ov-value" :class="{ negative: Number(overview.bank_balance) < 0 }">
            {{ formatMoney(overview.bank_balance) }}
          </span>
        </div>
      </div>

      <div class="budget-actions">
        <button v-if="!isArchived" class="budget-action-btn" :disabled="crudDisabled || actionsBusy" @click="openAddContribution">➕ Внести кошти</button>
        <button v-if="!isArchived" class="budget-action-btn" :disabled="crudDisabled || actionsBusy" @click="openAddExpense">🧾 Додати витрату</button>
        <button class="budget-action-btn" :disabled="actionsBusy" @click="openSettlement">🧮 Розрахунки</button>
      </div>

      <div v-if="overview?.participants?.length" class="balances-card">
        <h4>Баланси учасників</h4>
        <section v-for="group in balanceGroups" :key="group.title" class="balance-group">
          <h5>{{ group.title }}</h5>
          <ul class="balances-list">
            <li v-for="p in group.people" :key="p.user.id" class="balance-row">
              <UserAvatar :username="p.user.username" :user-id="p.user.id" :color="p.user.avatar_color" :size="24" :is-deleted="p.is_deleted" />
              <span class="balance-name">{{ usernameOf(p.user) }}</span>
              <span class="balance-net" :class="{ positive: Number(p.net) > 0, negative: Number(p.net) < 0 }">
                {{ Number(p.net) > 0 ? '+' : '' }}{{ formatMoney(Number(p.net) === 0 ? 0 : p.net) }}
              </span>
              <button type="button" class="btn-cancel balance-toggle" :aria-expanded="expandedBalances.has(p.user.id)"
                :aria-controls="`balance-details-${p.user.id}`" @click="toggleBalance(p.user.id)">
                {{ expandedBalances.has(p.user.id) ? 'Згорнути' : 'Деталі' }}
              </button>
              <dl v-show="expandedBalances.has(p.user.id)" :id="`balance-details-${p.user.id}`" class="balance-details">
                <div v-for="[field, label] in balanceDetails" :key="field">
                  <dt>{{ label }}</dt>
                  <dd>{{ formatMoney(p[field]) }}</dd>
                </div>
              </dl>
            </li>
          </ul>
        </section>
      </div>

      <div class="entries">
        <section class="entries-section">
          <h4>Внески в банк</h4>
          <p v-if="contributions.length === 0" class="entries-empty">Поки що немає внесків.</p>
          <ul v-else class="entry-list">
            <li v-for="c in contributions" :key="'c' + c.id" class="entry-row">
              <UserAvatar :username="c.user?.username" :user-id="c.user?.id" :color="c.user?.avatar_color" :size="28" :is-deleted="statusOf(c.user) === 'deleted'" />
              <div class="entry-main">
                <div class="entry-title">
                  <strong>{{ userLabel(c.user) }}</strong>
                  <span class="entry-amount plus">+ {{ formatMoney(c.amount) }}</span>
                </div>
                <div class="entry-meta">
                  <span v-if="c.note">{{ c.note }}</span>
                  <span class="entry-date">{{ formatDate(c.created_at) }}</span>
                </div>
              </div>
              <div v-if="!isArchived && canChangeContribution(c)" class="entry-actions">
                <button class="icon-btn" title="Редагувати" :disabled="crudDisabled || actionsBusy" @click="openEditContribution(c)">✏️</button>
                <button class="icon-btn" title="Видалити" :disabled="crudDisabled || actionsBusy" @click="deleteContribution(c)">🗑️</button>
              </div>
            </li>
          </ul>
        </section>

        <section class="entries-section">
          <h4>Витрати</h4>
          <p v-if="expenses.length === 0" class="entries-empty">Поки що немає витрат.</p>
          <ul v-else class="entry-list">
            <li v-for="e in expenses" :key="'e' + e.id" class="entry-row">
              <UserAvatar :username="e.created_by?.username" :user-id="e.created_by?.id" :color="e.created_by?.avatar_color" :size="28" :is-deleted="statusOf(e.created_by) === 'deleted'" />
              <div class="entry-main">
                <div class="entry-title">
                  <strong>{{ e.name }}</strong>
                  <span class="entry-amount">{{ formatMoney(e.amount) }}</span>
                </div>
                <div class="entry-meta">
                  <span class="entry-badge" :class="e.paid_from_pool ? 'pool' : 'personal'">
                    {{ e.paid_from_pool ? 'з банку' : `оплатив ${userLabel(e.paid_by_user)}` }}
                  </span>
                  <span v-if="e.created_by && statusOf(e.created_by) === 'deleted'">Автор: {{ usernameOf(e.created_by) }}</span>
                  <span v-if="e.note">{{ e.note }}</span>
                  <span class="entry-date">{{ formatDate(e.created_at) }}</span>
                </div>
                <div v-if="e.shares?.length" class="entry-shares">
                  <span v-for="(s, i) in e.shares" :key="'s' + i" class="share-chip">
                    {{ userLabel(s.user) }}: {{ formatMoney(s.amount) }}
                  </span>
                </div>
              </div>
              <div v-if="!isArchived && canChangeExpense(e)" class="entry-actions">
                <button class="icon-btn" title="Редагувати" :disabled="crudDisabled || actionsBusy" @click="openEditExpense(e)">✏️</button>
                <button class="icon-btn" title="Видалити" :disabled="crudDisabled || !!memberSyncError" @click="deleteExpense(e)">🗑️</button>
              </div>
            </li>
          </ul>
        </section>

        <button v-if="hasMore" class="load-more" :disabled="actionsBusy" @click="loadMore">
          {{ isLoadingMore ? 'Завантаження...' : `Показати ще (${total - contributions.length - expenses.length})` }}
        </button>
      </div>

      <TripTransactions
        :transactions="transactions"
        :transaction-numbers="transactionNumbers"
        :user-label="userLabel"
        :owner-id="ownerId"
        :current-user-id="currentUserId"
        :loading="isRefreshingFinance"
        :unavailable="historyUnavailable"
        :disabled="actionsBusy || !!pending"
        @reverse="reverseTransaction"
      />

      <!-- модалка внеску -->
      <div v-if="contributionModal" class="modal-overlay" @click.self="closeContributionModal">
        <div class="contribution-modal">
          <h3>{{ contributionModal.mode === 'edit' ? 'Редагувати внесок' : 'Внести кошти в банк' }}</h3>
          <form @submit.prevent="submitContribution">
            <label class="field">
              <span>Сума, ₴</span>
              <input v-model="contributionAmount" type="number" step="0.01" min="0.01" placeholder="0.00" required />
            </label>
            <label class="field">
              <span>Примітка (необов'язково)</span>
              <input v-model="contributionNote" type="text" maxlength="200" placeholder="напр., за пальне" />
            </label>
            <div class="modal-actions">
              <button type="button" class="btn-cancel" :disabled="isSavingContribution" @click="closeContributionModal">
                Скасувати
              </button>
              <button type="submit" class="btn-save" :disabled="!canSubmitContribution || crudDisabled || actionsBusy || (contributionModal.record && !canChangeContribution(contributionModal.record))">
                {{ isSavingContribution ? 'Збереження...' : 'Зберегти' }}
              </button>
            </div>
          </form>
        </div>
      </div>

      <!-- модалка витрати -->
      <TripExpenseForm
        v-if="showExpenseForm"
        :members="expenseMembers"
        :current-user-id="currentUserId"
        :expense="editingExpense"
        :is-saving="isSavingExpense"
        :is-syncing="isSyncingMembers"
        :update-error="updateError"
        :notice="financeNotice"
        :sync-blocked="!!memberSyncError || financeUnavailable"
        :update-busy="actionsBusy"
        :save-blocked="crudDisabled || expenseEditBlocked"
        :edit-blocked="expenseEditBlocked || isArchived"
        @save="saveExpense"
        @close="closeExpenseForm"
        @refresh-data="retryBudgetUpdate"
      />

      <!-- модалка розрахунків -->
      <TripSettlement
        v-if="showSettlementModal"
        :settlement="settlement"
        :current-user-id="currentUserId"
        :owner-id="ownerId"
        :loading="isRefreshingFinance"
        :disabled="actionsBusy"
        :message="[financeNotice, updateError].filter(Boolean).join(' ')"
        :pending="pendingDetails"
        :blocked="!!pending"
        :retry-unavailable="retryUnavailable"
        @close="showSettlementModal = false"
        @confirm="confirmSettlement"
        @retry="retryFinanceOperation"
        @dismiss-retry="dismissUnavailableRetry"
        @refresh="retryBudgetUpdate"
      />
    </template>
  </div>
</template>

<style scoped>
.budget-card {
  background: white;
  border-radius: 10px;
  padding: 20px 24px;
  box-shadow: 0 2px 5px rgba(0, 0, 0, 0.05);
  margin-top: 20px;
}
.budget-loading {
  color: #7f8c8d;
  text-align: center;
  padding: 20px;
}
.overview-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}
.overview-item {
  background: #f1f2f6;
  border-radius: 8px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.overview-item.bank {
  background: #eafaf1;
}
.ov-label {
  font-size: 12px;
  color: #7f8c8d;
  font-weight: bold;
}
.ov-value {
  font-size: 20px;
  font-weight: bold;
  color: #2c3e50;
}
.ov-value.negative {
  color: #e74c3c;
}
.budget-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 18px;
}
.budget-action-btn {
  background: #42b883;
  color: white;
  border: none;
  padding: 9px 16px;
  border-radius: 8px;
  font-weight: bold;
  cursor: pointer;
  font-size: 13px;
}
.budget-action-btn:hover:not(:disabled) {
  background: #35495e;
}
.balances-card {
  border: 1px solid #e1e8ed;
  border-radius: 8px;
  padding: 12px 16px;
  margin-bottom: 20px;
}
.balances-card h4,
.entries-section h4 {
  margin: 0 0 8px;
  color: #34495e;
  font-size: 14px;
}
.balances-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.balance-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 6px 0;
  border-bottom: 1px solid #f2f4f6;
  font-size: 13px;
}
.balance-row:last-child {
  border-bottom: none;
}
.balance-name {
  flex: 1;
  min-width: 0;
  font-weight: bold;
  color: #2c3e50;
  overflow-wrap: anywhere;
}
.balance-toggle {
  padding: 6px 10px;
}
.balance-details {
  flex: 1 0 100%;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 16px;
  margin: 0;
  padding: 8px;
  box-sizing: border-box;
  background: #f8fafb;
  border-radius: 6px;
}
.balance-details div {
  display: flex;
  justify-content: space-between;
  gap: 6px;
}
.balance-details dd {
  margin: 0;
  white-space: nowrap;
}
.balance-net {
  font-weight: bold;
  white-space: nowrap;
}
.balance-net.positive {
  color: #27ae60;
}
.balance-net.negative {
  color: #e74c3c;
}
.balance-group h5 {
  margin: 12px 0 2px;
  color: #34495e;
  font-size: 12px;
}
.finance-notice {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  background: #fff8e1;
  border: 1px solid #f1c40f;
  color: #7d6608;
  border-radius: 8px;
  padding: 8px 12px;
  font-size: 12px;
  margin: 0 0 12px;
}
.entries-section {
  margin-bottom: 24px;
}
.entries-empty {
  color: #7f8c8d;
  font-size: 13px;
}
.entry-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.entry-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px solid #f2f4f6;
}
.entry-row:last-child {
  border-bottom: none;
}
.entry-main {
  flex: 1;
  min-width: 0;
}
.entry-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.entry-title strong {
  color: #2c3e50;
}
.entry-amount {
  font-weight: bold;
  color: #2c3e50;
}
.entry-amount.plus {
  color: #27ae60;
}
.entry-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  align-items: center;
  font-size: 12px;
  color: #7f8c8d;
  margin-top: 2px;
}
.entry-badge {
  padding: 2px 8px;
  border-radius: 10px;
  font-weight: bold;
  font-size: 11px;
}
.entry-badge.pool {
  background: #eafaf1;
  color: #1e8449;
}
.entry-badge.personal {
  background: #eaf2fd;
  color: #2471a3;
}
.entry-date {
  white-space: nowrap;
}
.entry-shares {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 5px;
}
.share-chip {
  background: #f1f2f6;
  border-radius: 10px;
  padding: 2px 8px;
  font-size: 11px;
  color: #34495e;
}
.entry-actions {
  display: flex;
  gap: 4px;
  flex-shrink: 0;
}
.icon-btn {
  background: none;
  border: none;
  cursor: pointer;
  font-size: 15px;
  opacity: 0.6;
  padding: 2px 4px;
}
.icon-btn:hover:not(:disabled) {
  opacity: 1;
}
.icon-btn:disabled {
  opacity: 0.35;
  cursor: default;
}
.load-more {
  display: block;
  margin: 10px auto 0;
  background-color: #42b883;
  color: white;
  border: none;
  padding: 8px 20px;
  border-radius: 16px;
  font-weight: bold;
  cursor: pointer;
  font-size: 13px;
}
.load-more:hover:not(:disabled) {
  background-color: #35495e;
}
.load-more:disabled {
  opacity: 0.6;
  cursor: default;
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
.contribution-modal {
  background: white;
  border-radius: 12px;
  padding: 25px;
  width: min(400px, 92vw);
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.2);
}
.contribution-modal h3 {
  margin: 0 0 14px;
  color: #2c3e50;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-bottom: 14px;
  font-size: 13px;
  color: #34495e;
}
.field > span {
  font-weight: bold;
}
.field input[type="text"],
.field input[type="number"] {
  padding: 8px;
  border: 1px solid #ccc;
  border-radius: 5px;
  font-size: 14px;
}
.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 16px;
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
.btn-save {
  background-color: #42b883;
  color: white;
  border: none;
  padding: 9px 18px;
  border-radius: 6px;
  cursor: pointer;
  font-weight: bold;
}
.btn-save:hover:not(:disabled) {
  background-color: #35495e;
}
.modal-actions button:disabled,
.finance-notice button:disabled,
.budget-action-btn:disabled {
  opacity: 0.6;
  cursor: default;
}
@media (max-width: 560px) {
  .budget-card { padding: 14px; }
  .overview-grid { grid-template-columns: repeat(auto-fit, minmax(min(120px, 100%), 1fr)); }
  .balance-details { grid-template-columns: 1fr; }
  .entry-title, .entry-meta, .entry-shares { overflow-wrap: anywhere; }
  .contribution-modal { box-sizing: border-box; }
}
</style>
