import { reactive } from 'vue'

const slots = new Map()

export function financeReviewSlot(tripId, userId, kind) {
  const key = `trip-finance-review:${tripId}:${userId}:${kind}`
  if (slots.has(key)) return slots.get(key)

  const state = reactive({ id: null, inFlight: false, error: false })
  let activeId
  function read() {
    try {
      state.id = sessionStorage.getItem(key)
      state.error = false
      return state.id
    } catch {
      state.error = true
    }
  }
  function claim(id) {
    if (state.inFlight || read() !== null) return false
    try {
      sessionStorage.setItem(key, id)
      state.id = id
      activeId = id
      state.inFlight = true
      return true
    } catch {
      state.error = true
      return false
    }
  }
  function clear(id) {
    if (!id || read() !== id) return false
    try {
      sessionStorage.removeItem(key)
      state.id = null
      return true
    } catch {
      state.error = true
      return false
    }
  }
  function finish(id, confirmed) {
    if (activeId !== id) return
    if (confirmed) clear(id)
    activeId = undefined
    state.inFlight = false
  }
  const slot = { state, read, claim, clear, finish }
  slots.set(key, slot)
  read()
  return slot
}