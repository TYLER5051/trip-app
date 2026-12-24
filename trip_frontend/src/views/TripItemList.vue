<script setup>
import { ref, nextTick, computed, watch } from 'vue'
import UserAvatar from '../components/UserAvatar.vue'
import { parseItemQuantity } from '../utils/itemQuantity'
import { displayUser } from '../utils/userDisplay'

const props = defineProps({
  groupedItems: { type: Map, required: true },
  isSearching: { type: Boolean, default: false },
  categories: { type: Array, required: true },
  currentUserId: { type: Number, required: true },
  ownerId: { type: Number, required: false, default: null },
  isArchived: { type: Boolean, required: false, default: false },
  isItemBusy: { type: Function, required: true },
  isCategoryBusy: { type: Function, required: true },
  isCategoryBeingRemoved: { type: Function, required: true },
  isFormWriteBlocked: { type: Function, required: true },
})

const emit = defineEmits(['toggle', 'delete', 'rename', 'update-quantity', 'unmark-critical', 'rename-category', 'delete-category', 'unassign-other', 'update-my-quantity', 'move-item'])

const handleToggle = (item) => {
  if (!props.isItemBusy(item)) emit('toggle', item)
}

const handleChangeMyQuantity = (item, delta) => {
  if (props.isItemBusy(item)) return
  const next = (myAssignment(item)?.quantity || 0) + delta
  emit('update-my-quantity', { itemId: item.id, quantity: next })
}

const handleUnassignOther = (item, user) => {
  if (props.isItemBusy(item)) return
  emit('unassign-other', { item, user })
}

// Стан редагування назви речі
const editingId = ref(null)
const draftName = ref('')
const renameInput = ref(null)
const quantityDrafts = ref(new Map())

// Стан редагування назви категорії
const editingCategoryId = ref(null)
const categoryDraftName = ref('')
const categoryRenameInput = ref(null)

// Право на перейменування/видалення має організатор або автор речі (не той, хто взяв)
const canModifyItem = (item) => {
  if (props.isArchived) return false
  const isOwner = props.ownerId === props.currentUserId
  const isCreator = item.created_by && item.created_by.id === props.currentUserId
  return isOwner || isCreator
}

// Чи поточний користувач — організатор поїздки
const isOwner = computed(() => !!props.ownerId && props.ownerId === props.currentUserId)

// Чи «взяв» річ поточний користувач (його призначення з кількістю)
const myAssignment = (item) => (item.assignments || []).find(a => a.user.id === props.currentUserId)
const assignedByMe = (item) => !!myAssignment(item)

// Призначення інших учасників (крім поточного користувача)
const otherAssignments = (item) => (item.assignments || []).filter(a => a.user.id !== props.currentUserId)

// Сумарно розібраних одиниць
const totalAssigned = (item) => (item.assignments || []).reduce((s, a) => s + (a.quantity || 0), 0)

// Всі місця (quantity) уже розібрані
const itemFull = (item) => totalAssigned(item) >= item.quantity

// Фільтри списку речей
const showOnlyFree = ref(false)
const showMyItems = ref(false)
const sortByStatus = ref('free-first')
const showOnlyCritical = ref(false)
const selectedCategoryId = ref('')

watch(() => props.categories, categories => {
  const id = selectedCategoryId.value
  if (id !== '' && id !== null && !categories.some(cat => cat.id === id)) {
    selectedCategoryId.value = ''
  }
})

// Відфільтровані/відсортовані речі (в межах кожної категорії) — лише клієнтська фільтрація, без запитів до API.
const filteredGroups = computed(() => {
  const result = []
  const filtersActive = props.isSearching || showOnlyFree.value || showMyItems.value || showOnlyCritical.value || selectedCategoryId.value !== ''

  props.groupedItems.forEach(group => {
    if (selectedCategoryId.value !== '' && selectedCategoryId.value !== group.categoryId) return
    let list = group.items

    if (showOnlyFree.value) {
      list = list.filter(item => !itemFull(item))
    }

    if (showMyItems.value) {
      list = list.filter(item =>
        (item.created_by && item.created_by.id === props.currentUserId) ||
        assignedByMe(item)
      )
    }

    if (showOnlyCritical.value) {
      list = list.filter(item => item.is_critical)
    }

    if (sortByStatus.value !== 'none') {
      const freeFirst = sortByStatus.value === 'free-first'
      list = [...list].sort((a, b) => {
        const aFree = !itemFull(a) ? 1 : 0
        const bFree = !itemFull(b) ? 1 : 0
        return freeFirst ? bFree - aFree : aFree - bFree
      })
    }

    // Без фільтрів показуємо навіть порожні категорії (формат "0/0", їх можна видалити);
    // з фільтрами — лише категорії, в яких щось залишилось.
    if ((filtersActive && list.length) || !filtersActive) {
      result.push({ ...group, visibleItems: list })
    }
  })

  return result
})

// Категорію (як і річ) може змінювати/видаляти лише її автор або організатор
const canModifyCategory = (cat) => {
  if (!cat || props.isArchived) return false
  const isOwner = props.ownerId === props.currentUserId
  const isCreator = cat.created_by && cat.created_by.id === props.currentUserId
  return isOwner || isCreator
}

const isEditing = (item) => editingId.value === item.id

const startRename = async (item) => {
  draftName.value = item.name
  editingId.value = item.id
  await nextTick()
  renameInput.value?.[0]?.focus()
}

const cancelRename = () => {
  editingId.value = null
  draftName.value = ''
}

const saveRename = (item) => {
  if (!isEditing(item) || props.isItemBusy(item) || props.isFormWriteBlocked(`item:rename:${item.id}`)) return
  const trimmed = draftName.value.trim()
  if (trimmed === item.name) {
    cancelRename()
    return
  }
  emit('rename', { id: item.id, name: trimmed }, () => {
    if (isEditing(item)) cancelRename()
  })
}

const saveQuantity = (item, quantity) => {
  if (props.isItemBusy(item) || props.isFormWriteBlocked(`item:quantity:${item.id}`)) return
  if (parseItemQuantity(quantity) === item.quantity) {
    quantityDrafts.value.delete(item.id)
    return
  }
  quantityDrafts.value.set(item.id, quantity)
  emit('update-quantity', { id: item.id, quantity }, () => quantityDrafts.value.delete(item.id))
}

const isCategoryEditing = (cat) => editingCategoryId.value === cat.id

const startCategoryRename = async (cat) => {
  categoryDraftName.value = cat.name
  editingCategoryId.value = cat.id
  await nextTick()
  categoryRenameInput.value?.[0]?.focus()
}

const cancelCategoryRename = () => {
  editingCategoryId.value = null
  categoryDraftName.value = ''
}

const saveCategoryRename = (cat) => {
  if (!isCategoryEditing(cat) || props.isCategoryBusy(cat.id) || props.isFormWriteBlocked(`category:rename:${cat.id}`)) return
  const trimmed = categoryDraftName.value.trim()
  if (trimmed === cat.name) {
    cancelCategoryRename()
    return
  }
  emit('rename-category', { id: cat.id, name: trimmed }, () => {
    if (isCategoryEditing(cat)) cancelCategoryRename()
  })
}

const getCategoryProgress = (items = []) => {
  const packed = items.reduce((s, item) => s + totalAssigned(item), 0)
  const total = items.reduce((s, item) => s + (item.quantity || 0), 0)
  return `${packed}/${total}`
}

// ---- Drag & drop: перенесення речей між категоріями ----
// Переміщати річ може лише організатор або її автор (як і зміна категорії на бекенді)
const draggingId = ref(null)
const dragOverGroup = ref('')

const canDragItem = (item) => canModifyItem(item) && !isEditing(item) && !props.isItemBusy(item)

const onDragStart = (item, event) => {
  if (!canDragItem(item)) {
    event.preventDefault()
    return
  }
  draggingId.value = item.id
  event.dataTransfer.effectAllowed = 'move'
  event.dataTransfer.setData('text/plain', String(item.id))
}

const onDragEnd = () => {
  draggingId.value = null
  dragOverGroup.value = ''
}

const isDropTargetActive = (categoryId) =>
  dragOverGroup.value === categoryId && draggingId.value !== null

const onDropOnCategory = (categoryId) => {
  if (draggingId.value !== null) {
    for (const { items } of props.groupedItems.values()) {
      const item = items.find(i => i.id === draggingId.value)
      if (!item) continue
      if (canDragItem(item) && !props.isCategoryBeingRemoved(categoryId) && categoryId !== item.category_id &&
        (categoryId === null || props.groupedItems.get(categoryId)?.category)) {
        emit('move-item', { itemId: item.id, categoryId })
      }
      break
    }
  }
  onDragEnd()
}
</script>

<template>
  <div class="items-section">
    <h3>Список речей</h3>
    <div v-if="!isArchived" class="drag-hint">💡 Перетягніть річ у іншу категорію, щоб перемістити її (може організатор або автор речі).</div>

    <div v-if="groupedItems.size > 0">
      <div class="item-filters">
        <label class="filter-check">
          <input type="checkbox" v-model="showOnlyFree" />
          Показати тільки невзяті
        </label>
        <label class="filter-check">
          <input type="checkbox" v-model="showOnlyCritical">
          Показати тільки важливі
        </label>
        <label class="filter-check">
          <input type="checkbox" v-model="showMyItems" />
          Мої речі
        </label>
        <label class="filter-sort">
          <select v-model="sortByStatus" class="filter-select">
            <option value="free-first">Невзяті зверху</option>
            <option value="packed-first">Взяті зверху</option>
            <option value="none">Сортування: за замовчуванням</option>
          </select>
        </label>
        <label class="filter-sort">
          <select v-model="selectedCategoryId" class="filter-select">
            <option value="">Всі категорії</option>
            <option v-for="cat in categories" :key="cat.id" :value="cat.id">{{ cat.name }}</option>
            <option v-if="groupedItems.has(null) || selectedCategoryId === null" :value="null">Без категорії</option>
          </select>
        </label>
      </div>

      <div v-if="filteredGroups.length === 0" class="empty">
        За вашими фільтрами нічого не знайдено.
      </div>

      <div
        v-for="{ categoryId, category, name, items, visibleItems } in filteredGroups"
        :key="categoryId ?? 'uncategorized'"
        class="category-group"
        :class="{ 'drag-over': isDropTargetActive(categoryId) }"
        @dragover.prevent="dragOverGroup = categoryId"
        @dragleave="dragOverGroup === categoryId && (dragOverGroup = '')"
        @drop.prevent="onDropOnCategory(categoryId)"
      >
        <div class="category-header">
          <h3 class="category-title">{{ name }}: {{ getCategoryProgress(items) }}</h3>
          <div v-if="category" class="category-actions">
            <template v-if="isCategoryEditing(category)">
              <input
                ref="categoryRenameInput"
                v-model="categoryDraftName"
                type="text"
                class="rename-input"
                :disabled="isCategoryBusy(category.id)"
                placeholder="Нова назва..."
                @keyup.enter="saveCategoryRename(category)"
                @keyup.esc="cancelCategoryRename"
              />
              <button
                class="cat-action save"
                title="Зберегти"
                :disabled="isCategoryBusy(category.id) || isFormWriteBlocked(`category:rename:${category.id}`)"
                @click="saveCategoryRename(category)"
              >✓</button>
              <button
                class="cat-action cancel"
                title="Скасувати"
                :disabled="isCategoryBusy(category.id)"
                @click="cancelCategoryRename"
              >✕</button>
            </template>
            <template v-else>
              <button
                v-if="canModifyCategory(category)"
                class="cat-action"
                title="Перейменувати категорію"
                :disabled="isCategoryBusy(category.id)"
                @click="startCategoryRename(category)"
              >✏️</button>
              <button
                v-if="canModifyCategory(category)"
                class="cat-action"
                title="Видалити категорію"
                :disabled="isCategoryBusy(category.id)"
                @click="emit('delete-category', category)"
              >❌</button>
            </template>
          </div>
        </div>
        <ul class="items-list">
          <li
            v-for="item in visibleItems"
            :key="item.id"
            class="item-row"
            :class="{ draggable: canDragItem(item), dragging: draggingId === item.id }"
            :draggable="canDragItem(item)"
            @dragstart="onDragStart(item, $event)"
            @dragend="onDragEnd"
          >

            <!-- Ліва частина речі (чекбокс і ім'я) -->
            <div class="item-content">
              <label class="item-label">
                <!-- Я взяв річ: чекбокс, щоб зняти -->
                <input
                  v-if="!isArchived && assignedByMe(item)"
                  type="checkbox"
                  checked
                  :disabled="isItemBusy(item)"
                  @click.prevent="handleToggle(item)"
                  title="Зняти свою позначку"
                />
                <!-- Вільне місце: чекбокс, щоб взяти річ -->
                <input
                  v-else-if="!isArchived && !itemFull(item)"
                  type="checkbox"
                  :disabled="isItemBusy(item)"
                  @click.prevent="handleToggle(item)"
                  title="Взяти річ"
                />
                <!-- Степер своєї кількості (поруч із чекбоксом) -->
                <span v-if="!isArchived && assignedByMe(item)" class="qty-stepper" title="Моя кількість">
                  <button
                    class="stepper-btn"
                    :disabled="isItemBusy(item)"
                    @click="handleChangeMyQuantity(item, -1)"
                  >−</button>
                  <span class="stepper-value">{{ myAssignment(item).quantity }}</span>
                  <button
                    class="stepper-btn"
                    :disabled="itemFull(item) || isItemBusy(item)"
                    @click="handleChangeMyQuantity(item, +1)"
                  >+</button>
                </span>
                <span class="item-info">
                  <span class="item-name" :class="{ assigned: assignedByMe(item) }">
                    {{ item.name }}
                    <span v-if="item.quantity && item.quantity > 1" class="qty-badge" title="Кількість">×{{ item.quantity }}</span>
                  </span>
                  <span v-if="item.note" class="item-note">{{ item.note }}</span>
                </span>
                <button
                  v-if="item.is_critical && canModifyItem(item)"
                  class="critical-badge clickable"
                  title="Зняти мітку «Важлива» (після цього можна видалити)"
                  :disabled="isItemBusy(item)"
                  @click="emit('unmark-critical', item)"
                >⭐</button>
                <span v-else-if="item.is_critical" class="critical-badge" title="Важлива річ">⭐</span>
              </label>

              <span
                v-if="!isArchived && isOwner && otherAssignments(item).length"
                class="owner-unassign"
              >
                <button
                  v-for="a in otherAssignments(item)"
                  :key="a.user.id"
                  class="unassign-inline-btn"
                  :disabled="isItemBusy(item)"
                  :title="`Зняти річ із ${displayUser(a.user)}`"
                  @click="handleUnassignOther(item, a.user)"
                >Зняти: {{ displayUser(a.user) }}</button>
              </span>

              <span v-if="item.created_by" class="creator-badge">
                <UserAvatar
                  :username="item.created_by.username"
                  :user-id="item.created_by.id"
                  :color="item.created_by.avatar_color"
                  :size="18"
                />
                Автор: {{ displayUser(item.created_by) }}
              </span>
              <span
                v-for="a in item.assignments"
                :key="a.user.id"
                class="assignee-badge"
                :title="a.user.id === currentUserId ? 'Ви взяли цю річ' : `Цю річ взяв ${displayUser(a.user)}`"
              >
                <UserAvatar :username="a.user.username" :user-id="a.user.id" :color="a.user.avatar_color" :size="18" />
                ✓ {{ displayUser(a.user) }}<span v-if="a.quantity > 1" class="assignee-qty">×{{ a.quantity }}</span>
              </span>
              <span v-if="item.quantity > 1" class="taken-count" :class="{ full: itemFull(item) }">
                {{ totalAssigned(item) }}/{{ item.quantity }}
              </span>
            </div>

            <!-- Блок перейменування: для організатора або автора речі -->
            <div v-if="canModifyItem(item)" class="rename-section">
              <div v-if="isEditing(item)" class="rename-editor">
                <input
                  ref="renameInput"
                  v-model="draftName"
                  type="text"
                  class="rename-input"
                  :disabled="isItemBusy(item)"
                  placeholder="Нова назва..."
                  @keyup.enter="saveRename(item)"
                  @keyup.esc="cancelRename"
                />
                <button
                  class="rename-action save"
                  title="Зберегти"
                  :disabled="isItemBusy(item) || isFormWriteBlocked(`item:rename:${item.id}`)"
                  @click="saveRename(item)"
                >✓</button>
                <button
                  class="rename-action cancel"
                  title="Скасувати"
                  :disabled="isItemBusy(item)"
                  @click="cancelRename"
                >✕</button>
              </div>
              <button
                v-else
                class="rename-action"
                title="Перейменувати"
                :disabled="isItemBusy(item)"
                @click="startRename(item)"
              >✏️</button>
              <input
                type="number"
                min="1"
                max="1000"
                class="qty-edit"
                :value="quantityDrafts.get(item.id) ?? item.quantity"
                title="Змінити кількість (шт)"
                :disabled="isItemBusy(item) || isFormWriteBlocked(`item:quantity:${item.id}`)"
                @change="saveQuantity(item, $event.target.value)"
                @keydown.enter.prevent="saveQuantity(item, $event.target.value)"
              />
            </div>

            <!-- Кнопка видалення: для організатора або автора речі (важливу — спершу зняти мітку) -->
            <button
              v-if="canModifyItem(item)"
              @click="emit('delete', item.id)"
              class="delete-item-btn"
              :title="item.is_critical ? 'Важливу річ не можна видалити. Спочатку зніміть мітку «Важлива».' : 'Видалити річ'"
              :disabled="item.is_critical || isItemBusy(item)"
            >
              ❌
            </button>

          </li>
        </ul>
      </div>
    </div>
  </div>
</template>

<style scoped>
.items-section {
  background: white;
  padding: 20px;
  border-radius: 10px;
  box-shadow: 0 2px 5px rgba(0,0,0,0.05);
}
.item-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 15px;
  background: #f8f9fa;
  padding: 10px 14px;
  border-radius: 8px;
  margin-bottom: 16px;
}
.filter-check {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  color: #34495e;
  cursor: pointer;
}
.filter-check input[type="checkbox"] {
  width: 16px;
  height: 16px;
  cursor: pointer;
  accent-color: #42b883;
}
.filter-select {
  padding: 5px 8px;
  border: 1px solid #d5dbe1;
  border-radius: 5px;
  font-size: 13px;
  color: #34495e;
  background: white;
  cursor: pointer;
}
.filter-sort {
  display: flex;
  align-items: center;
}
.category-group {
  margin-bottom: 20px;
  border-radius: 8px;
  transition: background-color 0.15s, outline 0.15s;
}
.category-group.drag-over {
  background-color: #eafaf1;
  outline: 2px dashed #42b883;
  outline-offset: 4px;
}
.drag-hint {
  font-size: 13px;
  color: #95a5a6;
  margin: -6px 0 14px;
}
.category-header {
  display: flex;
  align-items: center;
  gap: 8px;
}
.category-actions {
  display: flex;
  gap: 4px;
  margin-left: auto;
}
.cat-action {
  background: none;
  border: none;
  cursor: pointer;
  font-size: 14px;
  padding: 4px 6px;
  border-radius: 4px;
  opacity: 0.6;
  transition: opacity 0.2s, background-color 0.2s;
}
.cat-action:hover {
  opacity: 1;
  background-color: #e2e6ea;
}
.cat-action.save {
  color: #27ae60;
  font-weight: bold;
}
.cat-action.cancel {
  color: #e74c3c;
  font-weight: bold;
}
.category-title {
  background-color: #f8f9fa;
  padding: 8px 12px;
  border-radius: 6px;
  color: #2c3e50;
  margin: 0 0 10px 0;
  font-size: 15px;
  border-left: 4px solid #42b883;
}
.items-list {
  list-style: none;
  padding: 0;
  margin: 0;
}
.item-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 12px;
  border-bottom: 1px solid #eee;
  transition: opacity 0.15s;
}
.item-row.draggable {
  cursor: grab;
}
.item-row.draggable:active {
  cursor: grabbing;
}
.item-row.dragging {
  opacity: 0.35;
}
.item-row:last-child {
  border-bottom: none;
}
.item-label {
  display: flex;
  align-items: center;
  gap: 12px;
  cursor: pointer;
}
.item-label input[type="checkbox"] {
  width: 20px;
  height: 20px;
  cursor: pointer;
  accent-color: #27ae60;
}
.item-name {
  font-size: 16px;
  font-weight: 500;
  transition: all 0.2s ease;
}
.item-name.assigned {
  text-decoration: line-through;
  color: #95a5a6;
}
.item-info {
  display: flex;
  flex-direction: column;
}
.qty-badge {
  background-color: #e8f5e9;
  color: #27ae60;
  padding: 1px 7px;
  border-radius: 10px;
  font-size: 12px;
  font-weight: bold;
  margin-left: 6px;
}
.critical-badge {
  font-size: 14px;
  margin-left: 6px;
  background: none;
  border: none;
  padding: 0;
}
.critical-badge.clickable {
  cursor: pointer;
  opacity: 0.85;
}
.critical-badge.clickable:hover {
  opacity: 1;
  transform: scale(1.15);
}
.item-note {
  font-size: 12px;
  color: #95a5a6;
  margin-top: 2px;
}
.qty-edit {
  width: 52px;
  padding: 3px 6px;
  border: 1px solid #ddd;
  border-radius: 4px;
  font-size: 13px;
}
.qty-edit:focus {
  outline: none;
  border-color: #42b883;
}
.taken-count {
  font-size: 12px;
  color: #2980b9;
  font-weight: bold;
  margin-left: 6px;
}
.taken-count.full {
  color: #27ae60;
}
.assignee-badge {
  background-color: #e8f4f8;
  color: #2980b9;
  padding: 4px 12px;
  border-radius: 15px;
  font-size: 13px;
  font-weight: bold;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.qty-stepper {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: 8px;
}
.stepper-btn {
  width: 22px;
  height: 22px;
  border: 1px solid #ddd;
  border-radius: 4px;
  background: #f8f9fa;
  cursor: pointer;
  font-size: 14px;
  line-height: 1;
  color: #2c3e50;
}
.stepper-btn:hover:not(:disabled) {
  background: #e8f5e9;
  border-color: #27ae60;
}
.stepper-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.stepper-value {
  min-width: 22px;
  text-align: center;
  font-size: 13px;
  font-weight: bold;
  color: #2c3e50;
}
.assignee-qty {
  margin-left: 4px;
  font-weight: normal;
  opacity: 0.85;
}
.creator-badge {
  background-color: #fdf2e3;
  color: #b9770e;
  padding: 4px 12px;
  border-radius: 15px;
  font-size: 13px;
  font-weight: bold;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.owner-unassign {
  display: inline-flex;
  gap: 6px;
}
.unassign-inline-btn {
  background-color: #e74c3c;
  color: white;
  border: none;
  padding: 3px 10px;
  border-radius: 12px;
  font-size: 12px;
  font-weight: bold;
  cursor: pointer;
  white-space: nowrap;
}
.unassign-inline-btn:hover {
  background-color: #c0392b;
}
.empty {
  text-align: center;
  color: #666;
  margin-top: 20px;
}
.item-content {
  display: flex;
  align-items: center;
  gap: 12px;
  flex: 1;
}
.delete-item-btn {
  background: none;
  border: none;
  font-size: 16px;
  cursor: pointer;
  opacity: 0.5;
  transition: opacity 0.2s;
  padding: 4px;
}
.delete-item-btn:hover {
  opacity: 1;
}
.rename-section {
  margin-left: auto;
  margin-right: 8px;
  display: flex;
  align-items: center;
}
.rename-editor {
  display: flex;
  align-items: center;
  gap: 4px;
}
.rename-action {
  background: none;
  border: none;
  cursor: pointer;
  font-size: 16px;
  padding: 4px 6px;
  border-radius: 4px;
  opacity: 0.6;
  transition: opacity 0.2s, background-color 0.2s;
}
.rename-action:hover {
  opacity: 1;
  background-color: #eef2f5;
}
.rename-action.save {
  color: #27ae60;
  font-weight: bold;
}
.rename-action.cancel {
  color: #e74c3c;
  font-weight: bold;
}
.rename-input {
  padding: 4px 8px;
  border: 1px solid #ddd;
  border-radius: 4px;
  font-size: 14px;
  width: 150px;
}
.rename-input:focus {
  outline: none;
  border-color: #42b883;
}
</style>
