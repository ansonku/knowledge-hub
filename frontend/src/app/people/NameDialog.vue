<script setup lang="ts">
// F5: 這是誰？ — name one or more faces: type a new name, or pick someone already named. Also 忽略 (strangers).
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { api, ApiError } from '../../api'
import { cropUrl, type Face, type PersonRow } from './people'

const props = defineProps<{ faces: Face[]; people: PersonRow[]; title?: string; ignore?: boolean }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ done: [message: string] }>()

const text = ref('')
const error = ref('')
const saving = ref(false)
watch(open, value => { if (value) { text.value = ''; error.value = '' } })

const typed = computed(() => text.value.split(/\s+/).filter(Boolean).join(' '))
const exact = computed(() => props.people.find(person => person.name === typed.value))
const matches = computed(() => {
  const query = typed.value.toLowerCase()
  const rows = query ? props.people.filter(person => person.name.toLowerCase().includes(query)) : props.people
  return rows.slice(0, 8)
})
const shown = computed(() => props.faces.slice(0, 12))

async function send(body: Record<string, unknown>, message: string) {
  saving.value = true
  error.value = ''
  try {
    await api('/api/faces/faces/', 'POST', { faces: props.faces.map(face => face.id), ...body })
    open.value = false
    emit('done', message)
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '無法儲存，請稍後再試。'
  } finally {
    saving.value = false
  }
}
function pick(person: PersonRow) {
  void send({ action: 'name', person: person.id }, `已指定給${person.name}`)
}
function submit() {
  if (!typed.value) return
  if (exact.value) return pick(exact.value)
  void send({ action: 'name', name: typed.value }, `已命名為${typed.value}`)
}
</script>

<template>
  <Dialog v-model:visible="open" :header="title ?? '這是誰？'" modal :closable="!saving" :style="{ width: 'min(94vw, 32rem)' }">
    <form class="dialog" @submit.prevent="submit">
      <div class="faces" :class="{ single: faces.length === 1 }">
        <img v-for="face in shown" :key="face.id" :src="cropUrl(face.id)" alt="" class="crop" loading="lazy">
        <span v-if="faces.length > shown.length" class="more">＋{{ faces.length - shown.length }}</span>
      </div>
      <p v-if="faces.length === 1" class="note">
        出自 <RouterLink :to="{ name: 'app-document', params: { id: faces[0].document } }" @click="open = false">{{ faces[0].title || '（未命名）' }}</RouterLink>
        <template v-if="faces[0].reason">・{{ faces[0].reason }}，不會自動比對</template>
      </p>
      <label for="face-name" class="label">名字</label>
      <InputText id="face-name" v-model="text" autocomplete="off" maxlength="60" placeholder="輸入名字，或從下面選" :disabled="saving" autofocus />
      <div v-if="matches.length" class="people" role="group" aria-label="已命名的人">
        <button v-for="person in matches" :key="person.id" type="button" class="person" :class="{ exact: exact?.id === person.id }"
          :disabled="saving" @click="pick(person)">
          <img v-if="person.cover" :src="cropUrl(person.cover)" alt="" class="avatar">
          <span v-else class="avatar blank" aria-hidden="true">{{ person.name.slice(0, 1) }}</span>
          {{ person.name }}
        </button>
      </div>
      <Message v-if="error" severity="error" size="small">{{ error }}</Message>
      <div class="dialog-actions">
        <Button v-if="ignore" type="button" label="忽略" text severity="secondary" :disabled="saving" class="left"
          @click="send({ action: 'ignore' }, faces.length > 1 ? `已忽略 ${faces.length} 張臉` : '已忽略這張臉')" />
        <Button type="button" label="取消" text severity="secondary" :disabled="saving" @click="open = false" />
        <Button type="submit" :label="exact ? `指定給${exact.name}` : '命名'" :loading="saving" :disabled="!typed" />
      </div>
    </form>
  </Dialog>
</template>

<style scoped>
.dialog { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-3); }
.faces { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.crop { width: 4rem; height: 4rem; border-radius: var(--ui-radius-md); object-fit: cover; background: var(--ui-bg-muted); }
.faces.single .crop { width: 8rem; height: 8rem; }
.more { align-self: center; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.note { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.note a { color: var(--ui-accent); }
.label { font-weight: 600; font-size: var(--ui-text-sm); }
.people { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.person { display: inline-flex; align-items: center; gap: var(--ui-space-2); height: 2.25rem; padding: 0 var(--ui-space-3) 0 .25rem; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-pill); background: var(--ui-bg-surface); color: var(--ui-text); font: inherit; font-size: var(--ui-text-sm); cursor: pointer; }
.person:hover:not(:disabled) { border-color: var(--ui-border-strong); }
.person.exact { border-color: var(--ui-accent); background: var(--ui-accent-soft); }
.avatar { width: 1.75rem; height: 1.75rem; border-radius: 50%; object-fit: cover; }
.avatar.blank { display: grid; place-items: center; background: var(--ui-bg-muted); color: var(--ui-text-secondary); font-size: var(--ui-text-xs); font-weight: 700; }
.dialog-actions { display: flex; justify-content: flex-end; gap: var(--ui-space-2); }
.dialog-actions .left { margin-right: auto; }
</style>
