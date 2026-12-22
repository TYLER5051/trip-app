<script setup>
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { toast } from 'vue3-toastify'
import api from '../services/api'
import auth from '../stores/auth'
import { useNavigation } from '../router/navigation'

const route = useRoute()
const router = useRouter()
const { navigate } = useNavigation(router)

const errorMessage = ref('')
const outcomeUnknown = ref(false)

watch(() => route.params.token, async (token, _, onCleanup) => {
  if (!token) return
  const sessionVersion = auth.sessionVersion.value
  const isCurrent = () => active && sessionVersion === auth.sessionVersion.value
  let active = true
  onCleanup(() => { active = false })
  errorMessage.value = ''
  outcomeUnknown.value = false
  try {
    const data = await api.post(`/trips/invite/${token}`, undefined, {
      validate: data => Number.isSafeInteger(data.trip_id) && data.trip_id > 0 && typeof data.title === 'string',
    })
    if (!isCurrent()) return
    toast.success(`Ви приєдналися до поїздки «${data.title}»!`)
    await navigate({ name: 'TripDetail', params: { id: data.trip_id } })
  } catch (error) {
    if (isCurrent()) {
      outcomeUnknown.value = !!error.outcomeUnknown
      errorMessage.value = error.message
    }
  }
}, { immediate: true })
</script>

<template>
  <div class="invite-container">
    <div v-if="!errorMessage" class="invite-loading">
      Приєднуємось до поїздки...
    </div>
    <div v-else class="invite-error">
      <h2>{{ outcomeUnknown ? 'Результат приєднання невідомий' : 'Не вдалося приєднатися' }}</h2>
      <p>{{ errorMessage }}</p>
      <button @click="navigate({ name: 'Home' })" class="back-btn">На головну</button>
    </div>
  </div>
</template>

<style scoped>
.invite-container {
  max-width: 500px;
  margin: 60px auto;
  text-align: center;
  background: white;
  padding: 30px;
  border-radius: 10px;
  box-shadow: 0 2px 5px rgba(0,0,0,0.05);
}
.invite-loading {
  color: #666;
  font-size: 16px;
}
.invite-error h2 {
  color: #e74c3c;
  margin-top: 0;
}
.invite-error p {
  color: #7f8c8d;
}
.back-btn {
  background-color: #42b883;
  color: white;
  border: none;
  padding: 10px 20px;
  border-radius: 5px;
  font-weight: bold;
  cursor: pointer;
}
.back-btn:hover {
  background-color: #35495e;
}
</style>