<script setup>
import { ref, watch, nextTick } from 'vue'
import { itemQuantityError, parseItemQuantity } from '../utils/itemQuantity'

const props = defineProps({
  categories: { type: Array, required: true },
  canAddToCategory: { type: Function, required: true },
  isAddingItem: { type: Boolean, default: false },
  isCreatingCategory: { type: Boolean, default: false }
})

const emit = defineEmits(['add-item', 'create-category'])
const createdCategoryId = defineModel('createdCategoryId', { type: Number, default: null })


const newItemName = ref('')
const selectedCategoryId = ref('')
const newCategoryName = ref('')
const newItemQuantity = ref(1)
const newItemNote = ref('')
const newItemCritical = ref(false)
const showCategoryForm = ref(false)
const itemNameInput = ref(null)
const quantityError = ref('')


watch([() => props.categories, createdCategoryId], ([newCats, createdId]) => {
  if (createdId !== null && newCats.some(c => c.id === createdId)) {
    selectedCategoryId.value = createdId
    createdCategoryId.value = null
    nextTick(() => itemNameInput.value?.focus())
    return
  }

  if (!newCats.some(c => c.id === selectedCategoryId.value)) {
    selectedCategoryId.value = newCats[0]?.id ?? ''
  }
}, { immediate: true })

const submitItem = () => {
  if (props.isAddingItem || !newItemName.value.trim() || !props.canAddToCategory(selectedCategoryId.value)) return
  const quantity = parseItemQuantity(newItemQuantity.value)
  if (quantity === null) {
    quantityError.value = itemQuantityError
    return
  }

  const payload = {
    name: newItemName.value,
    categoryId: selectedCategoryId.value,
    quantity,
    note: newItemNote.value.trim(),
    is_critical: newItemCritical.value
  }
  emit('add-item', payload, () => {
    newItemName.value = ''
    newItemQuantity.value = 1
    newItemNote.value = ''
    newItemCritical.value = false
  })
}

const submitCategory = () => {
  if (props.isCreatingCategory) return
  const name = newCategoryName.value.trim()
  if (!name) return

  emit('create-category', name, () => {
    newCategoryName.value = ''
    showCategoryForm.value = false
  })
}
</script>

<template>
  <div class="add-item-card">
    <h3>Додати річ у список</h3>

    <form novalidate @submit.prevent="submitItem" class="item-form">
      <input ref="itemNameInput" type="text" v-model="newItemName" :disabled="isAddingItem" placeholder="Назва речі (напр., Намет)" required />
      <select v-model="selectedCategoryId" :disabled="isAddingItem">
        <option v-for="cat in categories" :key="cat.id" :value="cat.id">
          {{ cat.name }}
        </option>
      </select>

      <div class="item-form-extra">
        <input
          type="number"
          v-model.number="newItemQuantity"
          min="1"
          max="1000"
          :disabled="isAddingItem"
          :aria-invalid="!!quantityError"
          @input="quantityError = ''"
          class="qty-input"
          title="Кількість"
          placeholder="1"
        />
        <input
          type="text"
          v-model="newItemNote"
          :disabled="isAddingItem"
          class="note-input"
          placeholder="Примітка (необов'язково)"
        />
        <label class="critical-label" title="Позначити як важливу">
          <input type="checkbox" v-model="newItemCritical" :disabled="isAddingItem" />
          Важлива
        </label>
        <button type="submit" :disabled="isAddingItem || !canAddToCategory(selectedCategoryId)">
          {{ isAddingItem ? 'Додавання...' : 'Додати' }}
        </button>
      </div>
      <p v-if="quantityError" role="alert">{{ quantityError }}</p>
    </form>

    <div class="category-toggle">
      <a href="#" @click.prevent="showCategoryForm = !showCategoryForm">
        {{ showCategoryForm ? 'Сховати' : '+ Створити нову категорію' }}
      </a>
    </div>

    <form v-if="showCategoryForm" @submit.prevent="submitCategory" class="category-form">
      <input type="text" v-model="newCategoryName" :disabled="isCreatingCategory" placeholder="Назва нової категорії (напр., Їжа)" required />
      <button type="submit" class="btn-secondary" :disabled="isCreatingCategory">
        {{ isCreatingCategory ? 'Створення...' : 'Створити' }}
      </button>
    </form>
  </div>
</template>

<style scoped>
.add-item-card {
  background: white;
  padding: 20px;
  border-radius: 10px;
  box-shadow: 0 2px 5px rgba(0,0,0,0.05);
  margin-bottom: 20px;
}
.item-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.item-form-extra {
  display: flex;
  gap: 10px;
  align-items: center;
}
.item-form-extra .qty-input {
  width: 70px;
  flex: none;
}
.note-input {
  flex: 1;
}
.critical-label {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 14px;
  white-space: nowrap;
  color: #34495e;
}
.item-form input, .item-form select {
  padding: 8px;
  border: 1px solid #ccc;
  border-radius: 5px;
  font-size: 14px;
}
.item-form input {
  flex: 1;
}
.item-form button {
  background-color: #42b883;
  color: white;
  border: none;
  padding: 8px 15px;
  border-radius: 5px;
  font-weight: bold;
  cursor: pointer;
}
.category-toggle {
  margin-top: 10px;
  font-size: 13px;
}
.category-toggle a {
  color: #3498db;
  text-decoration: none;
}
.category-form {
  display: flex;
  gap: 10px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed #eee;
}
.category-form input {
  flex: 1;
  padding: 8px;
  border: 1px solid #ccc;
  border-radius: 5px;
}
.btn-secondary {
  background-color: #95a5a6;
  color: white;
  border: none;
  padding: 8px 15px;
  border-radius: 5px;
  cursor: pointer;
}
</style>