<script setup>
import { ref, computed, watch } from 'vue'
import { decimalToCents, formatMoney, validateRecordAmount } from '../utils/money'
import UserAvatar from '../components/UserAvatar.vue'

const props = defineProps({
  members: { type: Array, required: true },
  currentUserId: { type: Number, required: true },
  expense: { type: Object, default: null },
  isSaving: { type: Boolean, default: false },
  isSyncing: Boolean,
  readErrors: { type: Array, default: () => [] },
  notice: { type: String, default: '' },
  syncBlocked: Boolean,
  updateBusy: Boolean,
  saveBlocked: Boolean,
  editBlocked: Boolean,
})

const emit = defineEmits(['save', 'close', 'refresh-data'])

const name = ref('')
const amount = ref('')
const paidFromPool = ref(true)
const paidByUserId = ref(null)
const note = ref('')
const rows = ref([])
const removedSelections = ref(false)

function buildRows(expense) {
  const preset = new Map()
  if (expense) {
    for (const s of expense.shares || []) {
      if (s.user) preset.set(s.user.id, String(s.amount))
    }
  }
  rows.value = props.members.map(m => ({
    user_id: m.id,
    username: m.username,
    avatar_color: m.avatar_color,
    checked: expense ? preset.has(m.id) : true,
    amount: preset.get(m.id) ?? '0.00'
  }))
}

watch(
  () => props.expense,
  (expense) => {
    if (!expense) {
      paidFromPool.value = true
      paidByUserId.value = props.currentUserId
      buildRows(null)
      return
    }
    name.value = expense.name || ''
    amount.value = String(expense.amount ?? '')
    paidFromPool.value = expense.paid_from_pool !== false
    paidByUserId.value = expense.paid_by_user?.id ?? props.currentUserId
    note.value = expense.note || ''
    buildRows(expense)
  },
  { immediate: true }
)

watch(() => props.members, (members) => {
  const byId = new Map(members.map(member => [member.id, member]))
  const previous = new Map(rows.value.map(row => [row.user_id, row]))
  const removed = rows.value.filter(row => !byId.has(row.user_id))
  const payerRemoved = paidByUserId.value != null && !byId.has(paidByUserId.value)
  if (removed.some(row => row.checked) || (payerRemoved && !paidFromPool.value)) removedSelections.value = true
  if (payerRemoved) paidByUserId.value = null
  for (const row of rows.value) {
    const member = byId.get(row.user_id)
    if (!member) continue
    row.username = member.username
    row.avatar_color = member.avatar_color
  }
  if (removed.length || members.some(member => !previous.has(member.id))) {
    rows.value = members.map(member => previous.get(member.id) ?? {
      user_id: member.id, username: member.username, avatar_color: member.avatar_color, checked: false, amount: '0.00',
    })
  }
})

const expenseMoney = computed(() => validateRecordAmount(amount.value))
const checkedRows = computed(() => rows.value.filter(r => r.checked))
const checkedShares = computed(() =>
  checkedRows.value.map(row => ({ row, money: validateRecordAmount(row.amount) }))
)
const shareError = computed(() => {
  if (!checkedShares.value.length) return 'Оберіть хоча б одного учасника розподілу.'
  const invalid = checkedShares.value.find(({ money }) => money.error)
  return invalid ? `Частка (${invalid.row.username}): ${invalid.money.error}` : ''
})
const payloadShares = computed(() => shareError.value ? [] : checkedShares.value.map(({ row, money }) => ({
  user_id: row.user_id, amount: money.amount,
})))
const sharesSum = computed(() => payloadShares.value.reduce((sum, share) => sum + decimalToCents(share.amount), 0n))
const remainder = computed(() => expenseMoney.value.amount && !shareError.value
  ? sharesSum.value - decimalToCents(expenseMoney.value.amount)
  : null)

const canSave = computed(() => {
  const validName = name.value.trim().length >= 2
  const validPayer = paidFromPool.value || props.members.some(member => member.id === paidByUserId.value)
  return validName && remainder.value === 0n && validPayer &&
    checkedRows.value.every(row => props.members.some(member => member.id === row.user_id))
})

// Порівну: залишок від ділення додаємо першим учасникам, щоб сума часток точно сходилася.
const splitEqually = () => {
  const checked = checkedRows.value
  if (!checked.length || !expenseMoney.value.amount) return
  const totalCents = Number(decimalToCents(expenseMoney.value.amount))
  const count = checked.length
  const base = Math.floor(totalCents / count)
  const extra = totalCents - base * count
  checked.forEach((row, i) => {
    row.amount = ((base + (i < extra ? 1 : 0)) / 100).toFixed(2)
  })
}

const submit = () => {
  if (!canSave.value || props.isSaving || props.isSyncing || props.syncBlocked || props.saveBlocked) return
  const payload = {
    name: name.value.trim(),
    amount: expenseMoney.value.amount,
    paid_from_pool: paidFromPool.value,
    shares: payloadShares.value
  }
  if (!paidFromPool.value) payload.paid_by_user_id = Number(paidByUserId.value)
  payload.note = note.value.trim() || null
  emit('save', payload)
}
</script>

<template>
  <div class="modal-overlay" @click.self="$emit('close')">
    <div class="expense-modal">
      <h3>{{ expense ? 'Редагувати витрату' : 'Додати витрату' }}</h3>
      <p v-if="isSyncing" role="status">Оновлюємо склад учасників…</p>
      <div v-if="readErrors.length || notice">
        <p v-if="notice" role="status">{{ notice }}</p>
        <ul v-if="readErrors.length" role="alert"><li v-for="message in readErrors" :key="message">{{ message }}</li></ul>
        <button type="button" class="btn-cancel" :disabled="updateBusy" @click="emit('refresh-data')">Оновити дані</button>
      </div>
      <p v-if="editBlocked" role="alert">Зберегти зміни цієї витрати більше не можна. Чернетку збережено до закриття форми.</p>
      <p v-else-if="removedSelections" role="status">Недоступного платника або учасників розподілу прибрано. Перевірте вибір і частки вручну.</p>

      <form @submit.prevent="submit">
        <fieldset class="expense-fields" :disabled="isSyncing || syncBlocked || editBlocked">
        <label class="field">
          <span>Назва</span>
          <input v-model="name" type="text" placeholder="напр., Продукти" required />
        </label>

        <label class="field">
          <span>Сума, ₴</span>
          <input v-model="amount" type="text" inputmode="decimal" placeholder="0.00" required
            :aria-invalid="!!expenseMoney.error" aria-describedby="expense-amount-error" />
          <span id="expense-amount-error" v-if="expenseMoney.error" role="status">{{ expenseMoney.error }}</span>
        </label>

        <div class="field">
          <span>Хто оплатив</span>
          <div class="radio-row">
            <label>
              <input v-model="paidFromPool" type="radio" :value="true" />
              Зі спільного банку
            </label>
            <label>
              <input v-model="paidFromPool" type="radio" :value="false" />
              Один учасник
            </label>
          </div>
          <select v-if="!paidFromPool" v-model="paidByUserId" class="payer-select">
            <option :value="null" disabled>Оберіть платника</option>
            <option v-for="m in members" :key="m.id" :value="m.id">{{ m.username }}</option>
          </select>
        </div>

        <div class="field">
          <span>Розподіл між учасниками</span>
          <div class="split-toolbar">
            <button type="button" class="split-btn" @click="splitEqually">⟳ Розділити порівну</button>
          </div>

          <ul class="share-list">
            <li v-for="row in rows" :key="row.user_id" class="share-row" :class="{ off: !row.checked }">
              <label class="share-check">
                <input v-model="row.checked" type="checkbox" />
                <UserAvatar :username="row.username" :user-id="row.user_id" :color="row.avatar_color" :size="22" />
                <span>{{ row.username }}</span>
              </label>
              <input
                v-model="row.amount"
                type="text"
                inputmode="decimal"
                :aria-label="`Частка: ${row.username}`"
                :disabled="!row.checked"
                class="share-amount"
              />
            </li>
          </ul>

          <p v-if="shareError" class="sum-diff" role="status">{{ shareError }}</p>
          <div v-else class="sum-row" :class="{ bad: remainder !== 0n }">
            <span>Сума часток: {{ formatMoney(Number(sharesSum) / 100) }}</span>
            <span v-if="remainder !== null && remainder !== 0n" class="sum-diff" role="status">
              <template v-if="remainder < 0n">не вистачає {{ formatMoney(Number(-remainder) / 100) }}</template>
              <template v-else>перевищує на {{ formatMoney(Number(remainder) / 100) }}</template>
            </span>
            <span v-else-if="remainder === 0n" class="sum-ok">✓ сходиться</span>
          </div>
        </div>

        <label class="field">
          <span>Примітка (необов'язково)</span>
          <input v-model="note" type="text" maxlength="200" placeholder="деталі витрати" />
        </label>
        </fieldset>

        <div class="modal-actions">
          <button type="button" class="btn-cancel" :disabled="isSaving" @click="$emit('close')">
            Скасувати
          </button>
          <button type="submit" class="btn-save" :disabled="!canSave || isSaving || isSyncing || syncBlocked || saveBlocked">
            {{ isSaving ? 'Збереження...' : 'Зберегти' }}
          </button>
        </div>
      </form>
    </div>
  </div>
</template>

<style scoped>
.expense-fields {
  border: 0;
  padding: 0;
  margin: 0;
  min-width: 0;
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
.expense-modal {
  background: white;
  border-radius: 12px;
  padding: 25px;
  width: min(480px, 92vw);
  max-height: 90vh;
  overflow-y: auto;
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.2);
}
.expense-modal h3 {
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
.field select {
  padding: 8px;
  border: 1px solid #ccc;
  border-radius: 5px;
  font-size: 14px;
}
.radio-row {
  display: flex;
  gap: 16px;
  font-size: 14px;
}
.radio-row label {
  display: flex;
  align-items: center;
  gap: 5px;
  font-weight: normal;
}
.payer-select {
  margin-top: 6px;
}
.split-toolbar {
  margin-bottom: 8px;
}
.split-btn {
  background: #eaf6ff;
  color: #3498db;
  border: 1px dashed #3498db;
  padding: 6px 12px;
  border-radius: 6px;
  font-weight: bold;
  cursor: pointer;
  font-size: 12px;
}
.split-btn:hover {
  background: #d4ecff;
}
.share-list {
  list-style: none;
  margin: 0 0 10px;
  padding: 0;
  max-height: 220px;
  overflow-y: auto;
  border: 1px solid #eee;
  border-radius: 8px;
}
.share-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 10px;
  border-bottom: 1px solid #f2f4f6;
}
.share-row:last-child {
  border-bottom: none;
}
.share-row.off {
  opacity: 0.55;
}
.share-check {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  cursor: pointer;
  min-width: 0;
}
.share-amount {
  width: 90px;
  padding: 6px;
  border: 1px solid #ccc;
  border-radius: 5px;
  font-size: 14px;
  text-align: right;
}
.share-amount:disabled {
  background: #f2f4f6;
}
.sum-row {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13px;
  color: #27ae60;
  font-weight: bold;
}
.sum-row.bad {
  color: #e74c3c;
}
.sum-diff {
  color: #e74c3c;
}
.sum-ok {
  color: #27ae60;
}
.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 18px;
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
.modal-actions button:disabled {
  opacity: 0.6;
  cursor: default;
}
</style>
