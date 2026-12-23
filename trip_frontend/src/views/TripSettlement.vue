<script setup>
import { computed, ref, watch } from 'vue'
import { formatMoney, MAX_RECORD_AMOUNT, settlementAmount } from '../utils/money'
import UserAvatar from '../components/UserAvatar.vue'
import { deletedAccountLabel, isDeletedUsername } from '../utils/userDisplay'

const props = defineProps({
  settlement: { type: Object, default: null },
  currentUserId: { type: Number, required: true },
  ownerId: { type: Number, default: null },
  loading: Boolean,
  unavailable: Boolean,
  readErrors: { type: Array, default: () => [] },
  disabled: Boolean,
  blocked: Boolean,
  retryUnavailable: Boolean,
  pending: { type: Object, default: null },
  message: { type: String, default: '' },
})
const emit = defineEmits(['close', 'confirm', 'retry', 'dismiss-retry', 'refresh'])

const selected = ref(null)
const amount = ref('')
const validAmount = computed(() => selected.value && settlementAmount(amount.value, selected.value.amount))
const person = (user, former, deleted) => ({ user, former, deleted: deleted || isDeletedUsername(user.username) })
const groups = computed(() => {
  const rows = [
    ...(props.settlement?.bank_payouts || []).map(p => ({
      key: `bank-${p.user.id}`, type: 'bank_payout', from: null,
      to: person(p.user, p.is_former, p.is_deleted), amount: p.amount,
    })),
    ...(props.settlement?.transfers || []).map(t => ({
      key: `transfer-${t.from_user.id}-${t.to_user.id}`, type: 'repayment',
      from: person(t.from_user, t.from_is_former, t.from_is_deleted),
      to: person(t.to_user, t.to_is_former, t.to_is_deleted), amount: t.amount,
    })),
  ]
  const inactive = row => [row.from, row.to].some(p => p?.former || p?.deleted)
  return [
    { title: 'Розрахунки з колишніми учасниками або видаленими акаунтами', rows: rows.filter(inactive) },
    { title: 'Виплати зі спільного банку', rows: rows.filter(row => !inactive(row) && row.type === 'bank_payout') },
    { title: 'Перекази між учасниками', rows: rows.filter(row => !inactive(row) && row.type === 'repayment') },
  ].filter(group => group.rows.length)
})

watch(() => props.settlement, () => { selected.value = null })

function select(row) {
  selected.value = row
  amount.value = row.amount
}

function submit() {
  if (!validAmount.value || props.disabled || props.blocked) return
  const row = selected.value
  emit('confirm', {
    type: row.type,
    from_user_id: row.from?.user.id ?? null,
    to_user_id: row.to.user.id,
    amount: validAmount.value,
    expected_finance_version: props.settlement.finance_version,
  })
}
</script>

<template>
  <div class="modal-overlay" @click.self="emit('close')">
    <div class="settlement-modal" role="dialog" aria-modal="true" aria-labelledby="settlement-title">
      <h3 id="settlement-title">🧮 Взаєморозрахунки</h3>

      <div v-if="settlement" class="bank-balance">
        Залишок у банку: <strong>{{ formatMoney(settlement.bank_balance) }}</strong>
      </div>

      <div v-if="pending" class="notice" role="status">
        <p>Результат запиту невідомий: {{ pending.label }}.</p>
        <template v-if="retryUnavailable">
          <p>Повтор недоступний із поточними правами або розрахунок не знайдено. Перевірте фінансову історію.</p>
          <button type="button" class="btn-cancel" :disabled="disabled" @click="emit('dismiss-retry')">Закрити запит без повтору</button>
        </template>
        <template v-else>
          <p>Повтор надішле той самий запит без створення дубліката.</p>
          <button type="button" class="btn-save" :disabled="disabled" @click="emit('retry')">Повторити запит</button>
        </template>
      </div>
      <p v-if="message" class="notice" role="status">{{ message }}</p>
      <ul v-if="readErrors.length" class="notice" role="alert"><li v-for="error in readErrors" :key="error">{{ error }}</li></ul>
      <p v-if="loading" class="settlement-empty" role="status">{{ settlement ? 'Оновлення розрахунків…' : 'Завантаження розрахунків…' }}</p>
      <p v-else-if="unavailable" class="settlement-empty">{{ settlement ? 'Показано останні завантажені взаєморозрахунки.' : 'Взаєморозрахунки недоступні.' }}</p>
      <p v-else-if="settlement && !groups.length" class="settlement-empty">Немає рекомендованих розрахунків.</p>

      <section v-for="group in groups" :key="group.title" class="settlement-section">
        <h4>{{ group.title }}</h4>
        <ul class="settlement-list">
          <li v-for="row in group.rows" :key="row.key" class="settlement-row">
            <div class="route">
              <span v-if="!row.from" class="who">Спільний банк</span>
              <template v-for="(p, index) in [row.from, row.to]" :key="index">
                <span v-if="index === 1" class="arrow">→</span>
                <span v-if="p" class="person">
                  <UserAvatar :username="p.user.username" :user-id="p.user.id" :color="p.user.avatar_color" :size="26" :is-deleted="p.deleted" />
                  <span class="who">{{ p.deleted ? deletedAccountLabel(p.user.id) : p.user.username }}</span>
                  <span v-if="p.former && !p.deleted" class="badge">Колишній учасник</span>
                </span>
              </template>
            </div>
            <strong class="amount">{{ formatMoney(row.amount) }}</strong>
            <button
              v-if="(currentUserId === ownerId || currentUserId === row.to.user.id) && selected?.key !== row.key"
              type="button" class="btn-cancel" :disabled="disabled || blocked" @click="select(row)"
            >Підтвердити…</button>

            <form v-if="selected?.key === row.key && !blocked" class="amount-form" @submit.prevent="submit">
              <label>
                Сума, ₴
                <input v-model="amount" type="text" inputmode="decimal" autocomplete="off" :disabled="disabled" />
              </label>
              <span v-if="!validAmount" class="hint">Введіть суму від 0,01 до {{ formatMoney(Math.min(row.amount, MAX_RECORD_AMOUNT)) }} без дробових копійок.</span>
              <button type="submit" class="btn-save" :disabled="disabled || !validAmount">Підтвердити розрахунок</button>
              <button type="button" class="btn-cancel" :disabled="disabled" @click="selected = null">Назад</button>
            </form>
          </li>
        </ul>
      </section>

      <div class="modal-actions">
        <button type="button" class="btn-cancel" :disabled="disabled" @click="emit('refresh')">Оновити дані</button>
        <button type="button" class="btn-cancel" @click="emit('close')">Закрити</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.45);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
}
.settlement-modal {
  background: white;
  border-radius: 12px;
  padding: 25px;
  box-sizing: border-box;
  width: min(620px, 94vw);
  max-height: 88vh;
  overflow-y: auto;
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.2);
}
.settlement-modal h3 {
  margin: 0 0 10px;
  color: #2c3e50;
}
.bank-balance {
  background: #eafaf1;
  border: 1px solid #d5f5e3;
  border-radius: 8px;
  padding: 10px 14px;
  font-size: 14px;
  color: #1e8449;
  margin-bottom: 14px;
}
.settlement-empty {
  color: #7f8c8d;
  text-align: center;
  padding: 18px 0;
}
.settlement-section {
  margin-bottom: 14px;
}
.settlement-section h4 {
  margin: 0 0 8px;
  color: #34495e;
  font-size: 14px;
}
.settlement-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.settlement-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 7px 0;
  border-bottom: 1px solid #f2f4f6;
  font-size: 14px;
}
.settlement-row:last-child {
  border-bottom: none;
}
.who {
  font-weight: bold;
  color: #2c3e50;
  overflow-wrap: anywhere;
}
.route, .person {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  min-width: 0;
}
.badge {
  background: #f1f2f6;
  border-radius: 8px;
  padding: 2px 6px;
  font-size: 11px;
}
.arrow {
  color: #95a5a6;
}
.amount {
  margin-left: auto;
  font-weight: bold;
  color: #2c3e50;
  white-space: nowrap;
}
.notice {
  background: #fff8e1;
  border: 1px solid #f1c40f;
  color: #7d6608;
  border-radius: 8px;
  padding: 9px 12px;
  font-size: 12px;
}
.notice p { margin: 0 0 8px; }
.amount-form {
  flex: 1 1 100%;
  display: flex;
  flex-wrap: wrap;
  align-items: end;
  gap: 8px;
  background: #f5f7fa;
  border-radius: 8px;
  padding: 8px;
}
.amount-form label {
  display: grid;
  gap: 4px;
  font-size: 12px;
}
.amount-form input {
  width: 8rem;
  max-width: 100%;
  padding: 8px;
  border: 1px solid #ccc;
  border-radius: 5px;
}
.hint { flex-basis: 100%; color: #7d6608; font-size: 12px; }
.modal-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 16px;
}
.btn-cancel, .btn-save {
  background: #ecf0f1;
  color: #34495e;
  border: none;
  padding: 9px 18px;
  border-radius: 6px;
  cursor: pointer;
  font-weight: bold;
}
.btn-save { background: #42b883; color: white; }
.btn-save:hover:not(:disabled) { background: #35495e; }
.btn-cancel:disabled, .btn-save:disabled { opacity: 0.6; cursor: default; }
.btn-cancel:hover:not(:disabled) {
  background: #dde3e7;
}
</style>
