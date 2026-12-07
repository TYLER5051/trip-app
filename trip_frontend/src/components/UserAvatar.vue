<script setup>
import { computed } from 'vue'
import { avatarBackground } from '../utils/avatar'
import { isDeletedUsername } from '../utils/userDisplay'

const props = defineProps({
  username: { type: String, required: false, default: '' },
  userId: { type: Number, default: null },
  color: { type: String, required: false, default: null },
  size: { type: Number, required: false, default: 40 },
  isDeleted: Boolean
})

const deleted = computed(() => props.isDeleted || isDeletedUsername(props.username))
const letter = computed(() => (deleted.value ? '?' : (props.username?.[0] || '?').toUpperCase()))
const background = computed(() => deleted.value ? '#7f8c8d' : avatarBackground(props.color, props.username, props.userId))
</script>

<template>
  <div
    class="user-avatar"
    :style="{
      width: size + 'px',
      height: size + 'px',
      fontSize: Math.round(size * 0.42) + 'px',
      background
    }"
  >
    {{ letter }}
  </div>
</template>

<style scoped>
.user-avatar {
  border-radius: 50%;
  color: white;
  font-weight: bold;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  user-select: none;
}
</style>