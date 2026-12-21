<script setup lang="ts">
// The names and the order of a book's groups, saved together.
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import { computed, nextTick, ref, watch } from 'vue'
import { ApiError, api } from '../../api'
import UiIcon from '../components/UiIcon.vue'
import { problemOf, type LinkGroup } from './links'

const visible = defineModel<boolean>('visible', { required: true })
const props = defineProps<{ book: string; groups: LinkGroup[] }>()
const emit = defineEmits<{ saved: [groups: LinkGroup[]]; outdated: [] }>()

const rows = ref<LinkGroup[]>([])
const error = ref('')
const working = ref(false)
watch(visible, open => {
  if (!open) return
  rows.value = props.groups.map(group => ({ ...group }))
  error.value = ''
}, { immediate: true })

const key = (name: string) => name.trim().replace(/\s+/g, ' ').toLowerCase()
/** The row above this one with the same name takes its links. */
const joins = (index: number) => Boolean(key(rows.value[index].name)) && rows.value.findIndex(row => key(row.name) === key(rows.value[index].name)) < index
const complete = computed(() => rows.value.every(row => row.name.trim()))

function move(index: number, by: -1 | 1) {
  const [row] = rows.value.splice(index, 1)
  rows.value.splice(index + by, 0, row)
  // The buttons travel with their row; at the end of the list the one pressed goes grey, so the other takes over.
  void nextTick(() => {
    const buttons = document.querySelectorAll<HTMLButtonElement>(`[data-group="${row.id}"] button`)
    const same = buttons[by < 0 ? 0 : 1]
    ;(same?.disabled ? buttons[by < 0 ? 1 : 0] : same)?.focus()
  })
}
async function save() {
  if (!complete.value || working.value) return
  working.value = true
  error.value = ''
  try {
    const saved = await api<{ groups: LinkGroup[] }>(`/api/linkbooks/${props.book}/groups/`, 'PUT', { groups: rows.value })
    visible.value = false
    emit('saved', saved.groups)
  } catch (cause) {
    error.value = problemOf(cause)
    if (cause instanceof ApiError && cause.status === 409) emit('outdated')
  } finally {
    working.value = false
  }
}
</script>

<template>
  <Dialog v-model:visible="visible" header="整理分組" modal :closable="!working" :style="{ width: 'min(94vw, 34rem)' }">
    <form class="groups" @submit.prevent="save">
      <p class="hint">直接改名稱，或調整順序。分組裡沒有連結時會自動消失。</p>
      <ol>
        <li class="fixed"><span>加星號</span><span class="hint">固定在最上面</span></li>
        <li v-for="(row, index) in rows" :key="row.id" :data-group="row.id">
          <div class="name">
            <InputText v-model="row.name" maxlength="40" autocomplete="off" :aria-label="`第 ${index + 1} 組的名稱`" :disabled="working" />
            <p v-if="joins(index)" class="hint">名稱相同，會合成一組</p>
          </div>
          <button type="button" class="arrow" :aria-label="`${row.name} 往上`" :disabled="!index || working" @click="move(index, -1)"><UiIcon name="chevronUp" :size="18" /></button>
          <button type="button" class="arrow" :aria-label="`${row.name} 往下`" :disabled="index === rows.length - 1 || working" @click="move(index, 1)"><UiIcon name="chevronDown" :size="18" /></button>
        </li>
      </ol>
      <Message v-if="error" severity="error" size="small">{{ error }}</Message>
      <div class="actions">
        <Button type="button" label="取消" severity="secondary" text :disabled="working" @click="visible = false" />
        <Button type="submit" label="儲存" :loading="working" :disabled="!complete" />
      </div>
    </form>
  </Dialog>
</template>

<style scoped>
.groups { display: grid; gap: var(--ui-space-4); }
.hint { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
ol { display: grid; gap: var(--ui-space-2); margin: 0; padding: 0; list-style: none; }
li { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: start; gap: var(--ui-space-2); }
.fixed { grid-template-columns: 1fr auto; align-items: center; min-height: var(--ui-target); padding: 0 var(--ui-space-3); border-radius: var(--ui-radius-md); background: var(--ui-bg-muted); font-weight: 600; }
.fixed .hint { font-weight: 400; }
.name { display: grid; gap: var(--ui-space-1); }
.name :deep(input) { min-height: var(--ui-target); }
.arrow { display: grid; place-items: center; width: var(--ui-target); height: var(--ui-target); border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text); cursor: pointer; }
.arrow:disabled { opacity: .4; cursor: default; }
.actions { display: flex; justify-content: flex-end; gap: var(--ui-space-2); }
</style>
