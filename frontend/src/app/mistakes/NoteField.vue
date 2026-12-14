<script setup lang="ts">
// The note under a question: saved by itself a moment after typing stops, and when the field loses focus.
// Somebody else's change is never overwritten: both versions show, and the member picks.
import Button from 'primevue/button'
import { useToast } from 'primevue/usetoast'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, ApiError } from '../../api'
import { useMistakes } from '../../stores/mistakes'
import { problemOf, type MistakeItem } from './mistakes'

const props = defineProps<{ item: MistakeItem }>()
const emit = defineEmits<{ saved: [item: MistakeItem] }>()
const mistakes = useMistakes()
const toast = useToast()

const PAUSE = 1200
const text = ref(props.item.note)
const saved = ref(props.item.note)
let revision = props.item.note_revision
const state = ref<'idle' | 'saving' | 'saved' | 'failed'>('idle')
const error = ref('')
const conflict = ref<MistakeItem>()
// The server stores notes as NFC; compare in that form, or an accent typed on a Mac would look unsaved forever.
const dirty = computed(() => text.value.normalize('NFC') !== saved.value)
const id = `note-${props.item.id}`

watch(() => props.item.note_revision, () => {
  // Read again from the server: take it, unless something is being written here.
  if (dirty.value || props.item.note_revision === revision) return
  text.value = saved.value = props.item.note
  revision = props.item.note_revision
})

let timer = 0
let running: Promise<void> | undefined
let gone = false

watch(text, () => {
  window.clearTimeout(timer)
  if (dirty.value && !conflict.value) timer = window.setTimeout(save, PAUSE)
})

async function send() {
  while (dirty.value && !conflict.value) {
    const note = text.value
    state.value = 'saving'
    try {
      const item = await api<MistakeItem>(`/api/mistakes/items/${props.item.id}/`, 'PATCH', { note, note_revision: revision })
      saved.value = item.note
      revision = item.note_revision
      state.value = 'saved'
      emit('saved', item)
    } catch (cause) {
      state.value = 'failed'
      const other = cause instanceof ApiError && cause.status === 409 ? (cause.body as { item?: MistakeItem } | null)?.item : undefined
      if (other && !gone) conflict.value = other
      error.value = `筆記沒有存成功。${problemOf(cause)}`
      if (gone) toast.add({ severity: 'error', summary: '筆記沒有存成功', detail: `${error.value}\n沒存到的內容：${note}`, life: 20_000 })
      return
    }
  }
}
/** One save at a time; typing during a save is picked up by the same run. */
function save() {
  window.clearTimeout(timer)
  running ??= send().finally(() => { running = undefined })
  return running
}

function keepMine() {
  if (!conflict.value) return
  revision = conflict.value.note_revision
  saved.value = conflict.value.note
  conflict.value = undefined
  void save()
}
function takeTheirs() {
  const other = conflict.value
  if (!other) return
  text.value = saved.value = other.note
  revision = other.note_revision
  conflict.value = undefined
  state.value = 'idle'
  emit('saved', other)
}

function beforeUnload(event: BeforeUnloadEvent) {
  if (!dirty.value) return
  void save()
  event.preventDefault()
  event.returnValue = ''
}
onMounted(() => window.addEventListener('beforeunload', beforeUnload))
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', beforeUnload)
  window.clearTimeout(timer)
  gone = true
  if (conflict.value) toast.add({ severity: 'warn', summary: '有一則筆記沒有存', detail: `別人也改過這則筆記。沒存到的內容：${text.value}`, life: 20_000 })
  else void save()
})
</script>

<template>
  <div class="note">
    <div class="note-head">
      <label :for="id">我的筆記</label>
      <span class="state" role="status">{{ state === 'saving' ? '儲存中…' : state === 'saved' && !dirty ? '已儲存' : '' }}</span>
    </div>
    <textarea :id="id" v-model="text" rows="2" :maxlength="mistakes.maxNote" placeholder="還沒寫" @blur="save" />
    <div v-if="conflict" class="conflict" role="alert">
      <p><strong>別人剛剛改過這則筆記，你的還沒存。</strong>對方寫的是：</p>
      <p class="theirs">{{ conflict.note || '（清空了）' }}</p>
      <div class="choices">
        <Button label="用我的" size="small" @click="keepMine" />
        <Button label="用對方的" size="small" severity="secondary" outlined @click="takeTheirs" />
      </div>
    </div>
    <p v-else-if="state === 'failed'" class="failed" role="alert">{{ error }} <button type="button" @click="save">再存一次</button></p>
  </div>
</template>

<style scoped>
.note { display: grid; gap: var(--ui-space-1); }
.note-head { display: flex; align-items: baseline; justify-content: space-between; gap: var(--ui-space-2); }
label { font-size: var(--ui-text-sm); font-weight: 600; }
.state { color: var(--ui-text-muted); font-size: var(--ui-text-xs); }
textarea {
  box-sizing: border-box; width: 100%; min-height: 4rem; max-height: 24rem; field-sizing: content; resize: vertical; padding: var(--ui-space-2) var(--ui-space-3);
  border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text); font: inherit; line-height: 1.7;
}
textarea::placeholder { color: var(--ui-text-muted); }
.conflict { display: grid; gap: var(--ui-space-2); padding: var(--ui-space-3); border: 1px solid var(--ui-lagging-border); border-radius: var(--ui-radius-md); background: var(--ui-lagging-bg); color: var(--ui-lagging-text); font-size: var(--ui-text-sm); }
.conflict p { margin: 0; }
.theirs { max-height: 10rem; overflow-y: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
.choices { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.failed { margin: 0; color: var(--ui-danger); font-size: var(--ui-text-sm); }
.failed button { padding: 0; border: 0; background: none; color: inherit; font: inherit; font-weight: 600; text-decoration: underline; cursor: pointer; }
@media (max-width: 640px) { textarea { font-size: 1rem; } }
</style>
