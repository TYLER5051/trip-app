import { shallowRef } from 'vue'
import auth from '../stores/auth'

const slots = new Map()
const resolved = new Map()
let slotsVersion
const positiveId = value => Number.isSafeInteger(value) && value > 0
const hasFields = (value, keys) => value !== null && typeof value === 'object' &&
  Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key))
const uuid = /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i

function parsePending(raw) {
  try {
    const record = JSON.parse(raw)
    const operation = record?.recoverAfter401 === true ? record.operation : record
    const payload = operation?.payload
    if (!positiveId(payload?.expected_finance_version)) return null
    if (operation.kind === 'reversal') {
      return hasFields(operation, ['kind', 'id', 'payload']) && positiveId(operation.id) &&
        hasFields(payload, ['expected_finance_version']) ? operation : null
    }
    if (operation.kind !== 'settlement' || !hasFields(operation, ['kind', 'payload']) ||
      !hasFields(payload, ['type', 'from_user_id', 'to_user_id', 'amount', 'expected_finance_version', 'idempotency_key']) ||
      !positiveId(payload.to_user_id) || typeof payload.idempotency_key !== 'string' || !uuid.test(payload.idempotency_key) ||
      typeof payload.amount !== 'string' || !/^\d{1,10}(?:\.\d{1,2})?$/.test(payload.amount) || Number(payload.amount) <= 0) return null
    if (payload.type === 'bank_payout' && payload.from_user_id === null) return operation
    if (payload.type === 'repayment' && positiveId(payload.from_user_id) && payload.from_user_id !== payload.to_user_id) return operation
    return null
  } catch {
    return null
  }
}

export function financePendingSlot(tripId, userId) {
  const version = auth.sessionVersion.value
  if (slotsVersion !== version) {
    slots.clear()
    slotsVersion = version
  }
  const key = `trip-finance:${tripId}:${userId}`
  if (slots.has(key)) return slots.get(key)

  const pending = shallowRef(null)
  const retried = new WeakSet()
  let raw
  function read() {
    if (auth.sessionVersion.value !== version) return
    try {
      const stored = sessionStorage.getItem(key)
      if (stored !== raw) {
        raw = stored
        const operation = parsePending(raw)
        pending.value = operation && resolved.get(key)?.has(JSON.stringify(operation)) ? null : operation
      }
      return pending.value
    } catch {
      return undefined
    }
  }
  function claim(operation) {
    const current = read()
    if (current === undefined) return undefined
    if (current !== null) return false
    const serialized = JSON.stringify(operation)
    if (!parsePending(serialized)) return false
    try {
      sessionStorage.setItem(key, serialized)
    } catch {
      return undefined
    }
    raw = serialized
    pending.value = operation
    return true
  }
  function clear(operation) {
    if (!operation || read() !== operation) return false
    try {
      sessionStorage.removeItem(key)
    } catch {
      return false
    }
    raw = null
    pending.value = null
    return true
  }
  function resolve(operation) {
    const current = read()
    if (current !== operation && (current !== undefined || auth.sessionVersion.value !== version || pending.value !== operation)) return
    if (current === operation && clear(operation)) return { cleanupFailed: false }
    if (!resolved.has(key)) resolved.set(key, new Set())
    resolved.get(key).add(JSON.stringify(operation))
    pending.value = null
    return { cleanupFailed: true }
  }
  function preserve(operation) {
    const current = read()
    if (current === operation || (current === undefined && auth.sessionVersion.value === version && pending.value === operation)) {
      auth.preserveFinancePending(key, raw)
    }
  }
  const slot = { pending, read, claim, clear, resolve, preserve, retried }
  slots.set(key, slot)
  read()
  return slot
}