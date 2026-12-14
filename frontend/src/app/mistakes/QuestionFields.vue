<script setup lang="ts">
// 為什麼錯 and the note: fields for Editors and Admins, plain text for a Viewer.
import { useMistakes } from '../../stores/mistakes'
import type { MistakeItem } from './mistakes'
import NoteField from './NoteField.vue'

defineProps<{ item: MistakeItem; editable: boolean }>()
const emit = defineEmits<{ reason: [value: string]; noted: [item: MistakeItem] }>()
const mistakes = useMistakes()
</script>

<template>
  <template v-if="editable">
    <div class="reason">
      <label :for="`why-${item.id}`">為什麼錯</label>
      <select :id="`why-${item.id}`" :value="item.reason" @change="emit('reason', ($event.target as HTMLSelectElement).value)">
        <option value="">還沒選</option>
        <option v-for="reason in mistakes.reasons" :key="reason.value" :value="reason.value">{{ reason.label }}</option>
      </select>
    </div>
    <NoteField :key="item.id" :item="item" @saved="saved => emit('noted', saved)" />
  </template>
  <template v-else>
    <div><h3>為什麼錯</h3><p :class="{ muted: !item.reason }">{{ mistakes.reasonLabel(item.reason) || '還沒選' }}</p></div>
    <div><h3>筆記</h3><p class="text" :class="{ muted: !item.note }">{{ item.note || '還沒寫' }}</p></div>
  </template>
</template>

<style scoped>
h3 { margin: 0 0 var(--ui-space-1); font-size: var(--ui-text-sm); font-weight: 600; }
p { margin: 0; line-height: 1.7; overflow-wrap: anywhere; }
.text { white-space: pre-wrap; }
.muted { color: var(--ui-text-muted); }
.reason { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-1) var(--ui-space-3); }
.reason label { font-size: var(--ui-text-sm); font-weight: 600; }
select { flex: 0 1 12rem; min-height: 2.5rem; padding: 0 var(--ui-space-3); border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text); font: inherit; }
@media (max-width: 640px) { select { min-height: var(--ui-target); font-size: 1rem; } }
</style>
