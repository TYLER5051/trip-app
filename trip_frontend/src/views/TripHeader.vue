<script setup>
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { toast } from 'vue3-toastify'
import api from '../services/api'
import { displayUsername } from '../utils/userDisplay'

const props = defineProps({
  trip: { type: Object, required: true },
  currentUserId: { type: Number, required: true },
  isParticipant: { type: Boolean, required: true },
  isArchived: { type: Boolean, required: false, default: false },
  tripBusy: { type: Boolean, default: false },
  titleSaveBlocked: { type: Boolean, default: false },
  datesSaveBlocked: { type: Boolean, default: false },
  canChangeArchive: { type: Boolean, default: true },
  captureTrip: { type: Function, required: true },
})

const emit = defineEmits(['leave', 'delete', 'rename', 'archive', 'unarchive', 'change-dates'])

const isEditingTitle = ref(false)
const newTitle = ref('')

const submitRename = () => {
  if (props.tripBusy || props.titleSaveBlocked || !isEditingTitle.value || !newTitle.value.trim()) return
  const title = newTitle.value.trim()
  if (title === props.trip.title) {
    isEditingTitle.value = false
    return
  }
  emit('rename', title, () => { isEditingTitle.value = false })
}

const buildInviteUrl = (token) => `${window.location.origin}/invite/${token}`

const writeToClipboard = async (text) => {
  // localhost HTTPS
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text)
    return true
  }

  // HTTP
  const textArea = document.createElement('textarea')
  textArea.value = text
  textArea.style.position = 'absolute'
  textArea.style.opacity = '0'

  document.body.appendChild(textArea)
  textArea.select()

  const successful = document.execCommand('copy')
  textArea.remove()
  return successful
}

const inviteResponse = { validate: data => typeof data.invite_token === 'string' && !!data.invite_token }

let inviteSeq = 0
onBeforeUnmount(() => { inviteSeq += 1 })

const copyInvite = async (rotate = false) => {
  const id = props.trip.id
  const inTrip = props.captureTrip(id)
  const seq = ++inviteSeq
  const isCurrent = () => inTrip() && seq === inviteSeq && props.trip.id === id && isOwner.value && !props.isArchived
  if (!isCurrent()) return
  try {
    const url = `/trips/${id}/invite`
    const { invite_token } = rotate ? await api.post(url, undefined, inviteResponse) : await api.get(url, inviteResponse)
    if (!isCurrent()) return
    const copied = await writeToClipboard(buildInviteUrl(invite_token))
    if (!isCurrent()) return
    if (!copied) throw new Error('Копіювання заблоковано браузером')
    toast.success(rotate ? 'Нове інвайт-посилання створено та скопійовано. Старе більше не діє!'
      : 'Інвайт-посилання скопійовано! Відправте його друзям.')
  } catch (error) {
    if (isCurrent()) toast.error(error.message || (rotate ? 'Не вдалося змінити інвайт-посилання' : 'Не вдалося отримати інвайт-посилання'))
  }
}

const copyInviteLink = () => copyInvite()
const rotateInviteLink = () => copyInvite(true)

const formatDate = (d) => {
  if (!d) return null
  return new Date(d + 'T00:00:00').toLocaleDateString('uk-UA')
}

// Дата поїздки для шапки (початок – кінець, або те, що вказано)
const tripDates = computed(() => {
  const s = formatDate(props.trip.start_date)
  const e = formatDate(props.trip.end_date)
  if (s && e) return `${s} – ${e}`
  return s || e || ''
})

const isOwner = computed(() => !!props.trip.owner && props.trip.owner.id === props.currentUserId)

// Редагування дат поїздки (тільки організатор)
const isEditingDates = ref(false)
const dateStart = ref('')
const dateEnd = ref('')

const startEditDates = () => {
  dateStart.value = props.trip.start_date || ''
  dateEnd.value = props.trip.end_date || ''
  isEditingDates.value = true
}

const cancelEditDates = () => {
  isEditingDates.value = false
}

watch([isOwner, () => props.isArchived], ([owner, archived]) => {
  if (!owner || archived) {
    isEditingTitle.value = false
    cancelEditDates()
  }
})

const saveDates = () => {
  if (props.tripBusy || props.datesSaveBlocked || !isEditingDates.value) return
  const dates = {
    start_date: dateStart.value || null,
    end_date: dateEnd.value || null
  }
  if (dates.start_date === (props.trip.start_date ?? null) && dates.end_date === (props.trip.end_date ?? null)) {
    cancelEditDates()
    return
  }
  emit('change-dates', dates, cancelEditDates)
}
</script>

<template>
  <div class="trip-header">
    <h1>
      {{ trip.title }}
      <span v-if="trip.is_archived" class="archived-badge">Архівовано</span>
    </h1>
    <div class="trip-dates-row">
      <p v-if="tripDates" class="trip-dates">📅 {{ tripDates }}</p>
      <button v-if="isOwner && !isEditingDates && !isArchived" class="edit-dates-btn" :disabled="tripBusy" @click="startEditDates">Змінити дати</button>

      <div v-if="isEditingDates" class="dates-form">
        <label class="dates-field">
          Початок
          <input type="date" v-model="dateStart" :disabled="tripBusy" />
        </label>
        <label class="dates-field">
          Кінець
          <input type="date" v-model="dateEnd" :disabled="tripBusy" />
        </label>
        <button class="dates-save-btn" :disabled="tripBusy || datesSaveBlocked" @click="saveDates">Зберегти</button>
        <button class="dates-cancel-btn" :disabled="tripBusy" @click="cancelEditDates">Скасувати</button>
      </div>
    </div>
    <p class="owner">Організатор: <strong>{{ displayUsername(trip.owner?.username) }}</strong></p>
    
    <div class="actions-bar">
      <!-- Якщо ми НЕ організатор і ЩЕ НЕ учасник: вступити можна лише за інвайт-посиланням -->
      <div v-if="!isOwner && !isParticipant" class="join-hint">
        🔗 Щоб приєднатися, попросіть організатора надіслати інвайт-посилання
      </div>
      
      <!-- Якщо ми ВЖЕ приєдналися -->
      <div v-if="!isOwner && isParticipant" class="joined-status">
        <span class="joined-badge">Ти є учасником</span>
        <button @click="emit('leave')" class="leave-btn" :disabled="tripBusy">Вийти з поїздки</button>
      </div>
      
      <!-- Кнопка видалення поїздки для організатора -->
      <button 
        v-if="isOwner"
        :disabled="tripBusy"
        @click="emit('delete')" 
        class="delete-trip-btn"
      >
        Видалити поїздку
      </button>

      <button v-if="isOwner && !isArchived" @click="copyInviteLink" class="copy-link-btn">
        Скопіювати інвайт-посилання
      </button>
      <button v-if="isOwner && !isArchived" @click="rotateInviteLink" class="rotate-invite-btn">
        Нове інвайт-посилання
      </button>

      <!-- Архівація поїздки (тільки організатор) -->
      <button
        v-if="isOwner && trip.is_archived"
        :disabled="!canChangeArchive"
        @click="emit('unarchive')"
        class="unarchive-btn"
      >Повернути з архіву</button>
      <button
        v-else-if="isOwner"
        :disabled="!canChangeArchive"
        @click="emit('archive')"
        class="archive-btn"
      >Архівувати</button>

      <!-- Перейменування поїздки (тільки організатор) -->
      <button 
        v-if="isOwner && !isArchived && !isEditingTitle"
        :disabled="tripBusy"
        @click="isEditingTitle = true; newTitle = trip.title" 
        class="rename-trip-btn"
      >
        Перейменувати
      </button>

      <div v-if="isEditingTitle" class="rename-form">
        <input v-model="newTitle" class="rename-input" :disabled="tripBusy" placeholder="Нова назва поїздки" />
        <button @click="submitRename" class="rename-save-btn" :disabled="tripBusy || titleSaveBlocked || !newTitle.trim()">Зберегти</button>
        <button @click="isEditingTitle = false" class="rename-cancel-btn" :disabled="tripBusy">Скасувати</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.trip-header {
  background: white;
  padding: 20px;
  border-radius: 10px;
  box-shadow: 0 2px 5px rgba(0,0,0,0.05);
  margin-bottom: 20px;
}
.trip-header h1 {
  margin: 0 0 10px 0;
  color: #2c3e50;
}
.owner {
  color: #7f8c8d;
  margin-bottom: 15px;
}
.actions-bar { 
  display: flex; 
  gap: 10px; 
}
.join-hint {
  background-color: #eaf6ff;
  color: #0277bd;
  padding: 8px 15px;
  border-radius: 5px;
  font-size: 14px;
  font-weight: bold;
  align-self: center;
}
.rotate-invite-btn {
  background-color: #8e44ad;
  color: white;
  border: none;
  padding: 8px 16px;
  border-radius: 5px;
  cursor: pointer;
  font-weight: bold;
  transition: background-color 0.3s;
}
.rotate-invite-btn:hover {
  background-color: #732d91;
}
.joined-status {
  display: flex;
  align-items: center;
  gap: 15px;
}
.joined-badge { 
  background-color: #27ae60; 
  color: white; 
  padding: 8px 15px; 
  border-radius: 5px; 
  font-weight: bold; 
}
.leave-btn {
  background-color: #f39c12; 
  color: white;
  border: none;
  padding: 8px 15px;
  border-radius: 5px;
  cursor: pointer;
  font-weight: bold;
}
.leave-btn:hover {
  background-color: #d68910;
}
.delete-trip-btn { 
  background-color: #e74c3c; 
  color: white; 
  border: none; 
  padding: 8px 15px; 
  border-radius: 5px; 
  cursor: pointer; 
  font-weight: bold; 
}
.delete-trip-btn:hover { 
  background-color: #c0392b; 
}
.copy-link-btn {
  background-color: #4CAF50; 
  color: white;
  border: none;
  padding: 8px 16px;
  border-radius: 4px;
  cursor: pointer;
  font-weight: bold;
  margin-left: 10px;
  transition: background-color 0.3s;
}
.copy-link-btn:hover {
  background-color: #45a049;
}
.rename-trip-btn { 
  background-color: #8e44ad; 
  color: white; 
  border: none; 
  padding: 8px 15px; 
  border-radius: 5px; 
  cursor: pointer; 
  font-weight: bold; 
}
.rename-trip-btn:hover { 
  background-color: #732d91; 
}
.rename-form {
  display: flex;
  align-items: center;
  gap: 10px;
}
.rename-input {
  flex: 1;
  min-width: 200px;
  padding: 8px 10px;
  border: 1px solid #ddd;
  border-radius: 5px;
}
.rename-save-btn {
  background-color: #27ae60;
  color: white;
  border: none;
  padding: 8px 15px;
  border-radius: 5px;
  cursor: pointer;
  font-weight: bold;
}
.rename-save-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.rename-cancel-btn {
  background-color: #95a5a6;
  color: white;
  border: none;
  padding: 8px 15px;
  border-radius: 5px;
  cursor: pointer;
  font-weight: bold;
}
.rename-cancel-btn:hover {
  background-color: #7f8c8d;
}
.trip-dates {
  color: #7f8c8d;
  font-size: 14px;
  margin: 0 0 8px 0;
}
.archived-badge {
  background-color: #f1c40f;
  color: #7d6608;
  font-size: 12px;
  font-weight: bold;
  padding: 3px 10px;
  border-radius: 12px;
  margin-left: 10px;
  vertical-align: middle;
}
.archive-btn {
  background-color: #607d8b;
  color: white;
  border: none;
  padding: 8px 15px;
  border-radius: 5px;
  cursor: pointer;
  font-weight: bold;
}
.archive-btn:hover {
  background-color: #455a64;
}
.unarchive-btn {
  background-color: #f1c40f;
  color: #7d6608;
  border: none;
  padding: 8px 15px;
  border-radius: 5px;
  cursor: pointer;
  font-weight: bold;
}
.unarchive-btn:hover {
  background-color: #f39c12;
  color: white;
}
.trip-dates-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.edit-dates-btn {
  background: none;
  border: none;
  color: #42b883;
  font-size: 13px;
  font-weight: bold;
  cursor: pointer;
  padding: 0;
}
.edit-dates-btn:hover {
  text-decoration: underline;
}
.dates-form {
  display: flex;
  align-items: flex-end;
  gap: 10px;
  flex-wrap: wrap;
  background: #f8f9fa;
  padding: 10px 12px;
  border-radius: 8px;
}
.dates-field {
  display: flex;
  flex-direction: column;
  font-size: 12px;
  color: #7f8c8d;
  gap: 2px;
}
.dates-field input[type="date"] {
  padding: 6px 8px;
  border: 1px solid #ddd;
  border-radius: 5px;
}
.dates-save-btn {
  background-color: #27ae60;
  color: white;
  border: none;
  padding: 7px 14px;
  border-radius: 5px;
  cursor: pointer;
  font-weight: bold;
}
.dates-cancel-btn {
  background-color: #95a5a6;
  color: white;
  border: none;
  padding: 7px 14px;
  border-radius: 5px;
  cursor: pointer;
  font-weight: bold;
}
</style>