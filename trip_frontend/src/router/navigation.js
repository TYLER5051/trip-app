import { computed, shallowRef } from 'vue'
import { isNavigationFailure, NavigationFailureType } from 'vue-router'
import auth from '../stores/auth'

const states = new WeakMap()

export function useNavigation(router) {
  if (states.has(router)) return states.get(router)

  const pending = shallowRef(null)
  const failed = shallowRef(null)
  const isCurrent = job => job.sessionVersion === auth.sessionVersion.value
  const isAtOrigin = job => isCurrent(job) && router.currentRoute.value === job.from
  const failure = computed(() => failed.value && isAtOrigin(failed.value) ? failed.value : null)
  const blocked = computed(() => Boolean(failure.value?.block ||
    (pending.value?.block && isAtOrigin(pending.value))))

  async function run(job) {
    if (!isAtOrigin(job)) return
    pending.value = job
    failed.value = null
    let removeGuard
    try {
      const path = router.resolve(job.target).fullPath
      removeGuard = router.beforeResolve((to, from) => {
        if (pending.value === job && from === job.from &&
          (to.fullPath === path || to.redirectedFrom?.fullPath === path) && !isCurrent(job)) return false
      })
      const result = await router[job.method](job.target)
      if (isNavigationFailure(result, NavigationFailureType.aborted) && pending.value === job && isAtOrigin(job)) {
        failed.value = job
      }
    } catch {
      if (pending.value === job && isAtOrigin(job)) failed.value = job
    } finally {
      removeGuard?.()
      if (pending.value === job) pending.value = null
    }
  }

  const state = {
    navigate: (target, { method = 'replace', block = false } = {}) => run({
      target, method, block, from: router.currentRoute.value, sessionVersion: auth.sessionVersion.value,
    }),
    retry: () => failure.value && run(failure.value),
    failure,
    blocked,
  }
  states.set(router, state)
  return state
}