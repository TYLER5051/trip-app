<script setup>
import { computed, ref } from 'vue'
import { formatMoney } from '../utils/money'

const props = defineProps({
  transactions: { type: Array, required: true },
  transactionNumbers: { type: Map, required: true },
  userLabel: { type: Function, required: true },
  currentUserId: { type: Number, required: true },
  ownerId: { type: Number, default: null },
  loading: Boolean,
  loaded: Boolean,
  unavailable: Boolean,
  readError: { type: String, default: '' },
  refreshDisabled: Boolean,
  disabled: Boolean,
})

const emit = defineEmits(['reverse', 'refresh'])
const PAGE_SIZE = 8
const visibleLimit = ref(PAGE_SIZE)
const visibleTransactions = computed(() => props.transactions.slice(0, visibleLimit.value))
const hiddenCount = computed(() => props.transactions.length - visibleTransactions.value.length)
const byId = computed(() => new Map(props.transactions.map(tx => [tx.id, tx])))
const dateFormat = new Intl.DateTimeFormat('uk-UA', { dateStyle: 'short', timeStyle: 'short' })
const types = { bank_payout: 'Виплата з банку', repayment: 'Переказ', reversal: 'Скасування' }

function routeLabel(tx) {
  const original = tx.type === 'reversal' ? byId.value.get(tx.reversal_of_id) : tx
  if (!original) return 'Оригінальний розрахунок недоступний'
  const sender = original.type === 'bank_payout' ? 'Спільний банк' : props.userLabel(original.from_user)
  return `${sender} → ${props.userLabel(original.to_user)}`
}

function canReverse(tx) {
  return tx.type !== 'reversal' && !tx.is_reversed &&
    (props.ownerId === props.currentUserId || tx.created_by?.id === props.currentUserId)
}
</script>

<template>
  <section class="transactions">
    <h4>Фінансова історія</h4>
    <p v-if="loading && !loaded" class="meta">Завантаження історії…</p>
    <div v-else-if="readError" class="meta" role="status">
      <p>{{ loaded ? 'Показано останню завантажену фінансову історію.' : 'Фінансова історія недоступна.' }} {{ readError }}</p>
      <button type="button" :disabled="refreshDisabled" @click="emit('refresh')">Повторити читання</button>
    </div>
    <p v-else-if="unavailable && loaded" class="meta">Показано останню завантажену фінансову історію.</p>
    <p v-else-if="loaded && !transactions.length" class="meta">Поки що немає розрахунків.</p>
    <ul v-if="transactions.length" class="transaction-list">
      <li v-for="tx in visibleTransactions" :key="tx.id" class="transaction-row">
        <div class="transaction-main">
          <div class="transaction-title">
            <strong>{{ types[tx.type] }} №{{ transactionNumbers.get(tx.id) }}</strong>
            <strong class="amount">{{ formatMoney(tx.amount) }}</strong>
            <span v-if="tx.is_reversed" class="reversed">Скасовано</span>
          </div>
          <div>{{ routeLabel(tx) }}</div>
          <div class="meta">
            <span v-if="tx.type === 'reversal' && transactionNumbers.has(tx.reversal_of_id)">
              Розрахунок №{{ transactionNumbers.get(tx.reversal_of_id) }} ·
            </span>
            {{ userLabel(tx.created_by) }} · {{ dateFormat.format(new Date(tx.created_at)) }}
          </div>
        </div>
        <button v-if="canReverse(tx)" type="button" :disabled="disabled || loading || unavailable" @click="emit('reverse', tx)">
          Скасувати розрахунок
        </button>
      </li>
    </ul>
    <button v-if="hiddenCount" type="button" class="transactions-more" @click="visibleLimit += PAGE_SIZE">
      Показати ще ({{ hiddenCount }})
    </button>
  </section>
</template>

<style scoped>
.transactions {
  border: 1px solid #e1e8ed;
  border-radius: 8px;
  padding: 12px 16px;
  margin-bottom: 20px;
  color: #34495e;
  font-size: 13px;
}
.transactions h4 {
  margin: 0 0 8px;
  font-size: 14px;
}
.transactions .transactions-more {
  display: block;
  margin: 12px auto 0;
  background-color: #42b883;
  color: white;
  border: none;
  padding: 7px 18px;
  border-radius: 16px;
  font-weight: bold;
  font-size: 12px;
  cursor: pointer;
}
.transactions .transactions-more:hover {
  background-color: #35495e;
}
.transaction-list {
  list-style: none;
  padding: 0;
  margin: 0;
}
.transaction-row,
.transaction-title {
  display: flex;
  align-items: baseline;
  gap: 6px 12px;
  flex-wrap: wrap;
}
.transaction-row {
  align-items: center;
  border-bottom: 1px solid #f2f4f6;
  padding: 8px 0;
}
.transaction-row:last-child {
  border-bottom: 0;
}
.transaction-main {
  flex: 1 1 210px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.meta {
  color: #657483;
  font-size: 12px;
}
.amount {
  white-space: nowrap;
}
.reversed,
button {
  background: #f1f2f6;
  color: #34495e;
  border: 0;
  border-radius: 8px;
  padding: 4px 8px;
  font-size: 12px;
}
button {
  cursor: pointer;
  padding: 8px 12px;
  font-weight: bold;
}
button:hover:not(:disabled) {
  background: #dde3e7;
}
button:disabled {
  opacity: 0.6;
  cursor: default;
}
</style>