<script setup lang="ts">
// Adding a link to a book, or changing one. An address that is kept already leads to the link that has it.
import Button from 'primevue/button'
import Checkbox from 'primevue/checkbox'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import Select from 'primevue/select'
import { computed, nextTick, ref, watch } from 'vue'
import { api } from '../../api'
import { useLinkBooks } from '../../stores/linkbooks'
import { longDateTime } from '../types'
import type { Connection } from './connections'
import { changedMeanwhile, plainUrl, problemOf, twinOf, type LinkGroup, type LinkItem, type LinkStatus, type PlacedLink, type Twin } from './links'

const visible = defineModel<boolean>('visible', { required: true })
/** `item`: the link to change; none adds one. */
const props = defineProps<{ book: { id: string; title: string }; groups: LinkGroup[]; item?: LinkItem }>()
const emit = defineEmits<{ saved: [item: LinkItem]; removed: [item: LinkItem]; show: [item: PlacedLink]; restored: [item: LinkItem] }>()
const linkBooks = useLinkBooks()

const UNGROUPED = '', NEW_GROUP = '\n'  // no name can be a line break
const url = ref('')
const title = ref('')
const purpose = ref('')
const group = ref(UNGROUPED)
const newGroup = ref('')
const status = ref<LinkStatus>('active')
const starred = ref(false)
const target = ref('')
const revision = ref(0)
const NOBODY = ''
const updater = ref(NOBODY)
const connections = ref<Connection[]>([])
const shelf = ref<{ id: string; title: string; groups: string[] }[]>([])
const twin = ref<Twin>()
const latest = ref<LinkItem>()
const error = ref('')
const working = ref(false)
const answer = ref<HTMLElement>()

function fill(item?: LinkItem) {
  url.value = item?.url ?? ''
  title.value = item?.title ?? ''
  purpose.value = item?.purpose ?? ''
  group.value = props.groups.find(row => row.id === item?.group)?.name ?? UNGROUPED
  newGroup.value = ''
  status.value = item?.status ?? 'active'
  starred.value = item?.starred ?? false
  target.value = props.book.id
  revision.value = item?.revision ?? 0
  updater.value = item?.connection?.id ?? NOBODY
  twin.value = latest.value = undefined
  error.value = ''
}
watch(visible, open => {
  if (!open) return
  fill(props.item)
  shelf.value = [{ ...props.book, groups: props.groups.map(row => row.name) }]
  if (props.item) void api<{ books: typeof shelf.value }>('/api/linkbooks/shelf/').then(answer => { shelf.value = answer.books }).catch(() => undefined)
  if (props.item) void api<{ connections: Connection[] }>('/api/linkbooks/connections/').then(answer => { connections.value = answer.connections }).catch(() => undefined)
}, { immediate: true })

const groupNames = computed(() => {
  const names = target.value === props.book.id ? props.groups.map(row => row.name) : shelf.value.find(row => row.id === target.value)?.groups ?? []
  // Moving to a book without this group makes one of the same name there.
  return group.value && group.value !== NEW_GROUP && !names.includes(group.value) ? [...names, group.value] : names
})
const groupOptions = computed(() => [
  { value: UNGROUPED, label: '未分組' }, ...groupNames.value.map(name => ({ value: name, label: name })), { value: NEW_GROUP, label: '新的分組…' },
])
/** Their own connections, the one it has now (which may be another admin's), and nobody. */
const updaters = computed(() => {
  const now = props.item?.connection
  const rows = connections.value.map(row => ({ value: row.id, label: `${row.name}（${row.tool}）` }))
  if (now && !rows.some(row => row.value === now.id)) rows.unshift({ value: now.id, label: `${now.name}（${now.tool}）` })
  return rows.length ? [...rows, { value: NOBODY, label: '不指定' }] : []
})
const naming = computed(() => group.value === NEW_GROUP)
const statuses = computed(() => linkBooks.statuses)
const chosenGroup = computed(() => naming.value ? newGroup.value.trim() : group.value)
const complete = computed(() => Boolean(url.value.trim() && title.value.trim() && (!naming.value || newGroup.value.trim())))

// ---- Is it kept already? ----------------------------------------------------------------------------------------
let asked = 0
watch(url, () => { asked++; twin.value = undefined; error.value = '' })
async function look() {
  const value = url.value.trim()
  if (!value || value === props.item?.url) return
  const current = ++asked
  try {
    const { results: [found] } = await api<{ results: { state: string; detail?: string; item: PlacedLink | null }[] }>(
      `/api/linkbooks/${props.book.id}/check/`, 'POST', { urls: [value] })
    if (current !== asked || !visible.value) return
    if (found.state === 'invalid') error.value = found.detail ?? ''
    else if (found.item && found.item.id !== props.item?.id) twin.value = found as Twin
  } catch { /* saving asks again */ }
}
const place = (item: PlacedLink) => `「${item.book}」${item.group_name ? `的「${item.group_name}」` : ''}`
const blocked = computed(() => Boolean(twin.value && twin.value.state !== 'previous'))

async function restore() {
  if (!twin.value || working.value) return
  working.value = true
  try {
    const item = await api<LinkItem>(`/api/linkbooks/items/${twin.value.item.id}/restore/`, 'POST')
    visible.value = false
    emit('restored', item)
    if (item.document !== props.book.id) emit('show', twin.value.item)
  } catch (cause) {
    error.value = problemOf(cause)
  } finally {
    working.value = false
  }
}
function show() {
  if (!twin.value) return
  visible.value = false
  emit('show', twin.value.item)
}

// ---- Saving -----------------------------------------------------------------------------------------------------
async function save() {
  if (!complete.value || blocked.value || working.value) return
  working.value = true
  error.value = ''
  asked++
  const values = { url: url.value.trim(), title: title.value.trim(), purpose: purpose.value.trim(), group: chosenGroup.value, starred: starred.value }
  try {
    const saved = props.item
      ? await api<LinkItem>(`/api/linkbooks/items/${props.item.id}/`, 'PATCH', { ...values, status: status.value, document: target.value, revision: revision.value,
          ...(updater.value === (props.item.connection?.id ?? NOBODY) ? {} : { connection: updater.value || null }) })
      : await api<LinkItem>(`/api/linkbooks/${props.book.id}/items/`, 'POST', values)
    visible.value = false
    emit('saved', saved)
  } catch (cause) {
    twin.value = twinOf(cause)
    latest.value = changedMeanwhile(cause)
    if (!twin.value && !latest.value) error.value = problemOf(cause)
  } finally {
    working.value = false
    // The answer stands below the fields, out of sight on a small screen.
    void nextTick(() => answer.value?.scrollIntoView({ block: 'nearest' }))
  }
}
/** Somebody else changed it meanwhile: keep what is typed here, or start again from theirs. */
function keepMine() {
  revision.value = latest.value!.revision
  latest.value = undefined
  void save()
}
async function remove() {
  if (!props.item || working.value) return
  working.value = true
  error.value = ''
  try {
    await api(`/api/linkbooks/items/${props.item.id}/`, 'DELETE')
    visible.value = false
    emit('removed', props.item)
  } catch (cause) {
    error.value = problemOf(cause)
  } finally {
    working.value = false
  }
}
</script>

<template>
  <Dialog v-model:visible="visible" :header="item ? '編輯連結' : '加連結'" modal :closable="!working" :style="{ width: 'min(94vw, 38rem)' }">
    <form class="link-form" novalidate @submit.prevent="save">
      <p v-if="item" class="hint">加入 {{ longDateTime(item.created_at) }}，最後更新 {{ longDateTime(item.updated_at) }}</p>
      <p v-else class="hint">加到「{{ book.title }}」</p>

      <div class="field address">
        <label for="link-url">網址</label>
        <InputText id="link-url" v-model="url" inputmode="url" maxlength="2000" autocomplete="off" :autofocus="!item" :disabled="working"
          placeholder="https://" @change="look" />
        <p v-if="item" class="hint">網址換了，就把新的貼在這裡</p>
      </div>
      <div v-if="twin" class="twin" role="status">
        <p class="twin-head">{{ twin.state === 'active' ? '這個網址已經存過了，不用再加' : twin.state === 'removed' ? '這個連結以前存過，後來移除了'
          : twin.state === 'trashed' ? '這個網址已經存過了，但是那一本在回收桶' : '這是以前的網址，現在已經換成新的' }}</p>
        <p class="twin-title">{{ twin.item.title }}</p>
        <p>{{ twin.state === 'removed' ? '原本在' : '在' }}{{ place(twin.item) }}</p>
        <p v-if="twin.state === 'trashed'">先到回收桶還原那一本，就會看到這個連結。</p>
        <p v-else-if="twin.state === 'previous'">如果真的需要，還是可以另外加。</p>
        <Button v-if="twin.state === 'active' || twin.state === 'previous'" type="button" label="看原本那個" size="small" outlined :disabled="working" @click="show" />
        <Button v-else-if="twin.state === 'removed'" type="button" label="復原原本那個" size="small" outlined :loading="working" @click="restore" />
      </div>

      <template v-if="!blocked">
        <div class="field title">
          <label for="link-title">標題</label>
          <InputText id="link-title" v-model="title" maxlength="240" autocomplete="off" :autofocus="Boolean(item)" :disabled="working" />
        </div>
        <div class="field">
          <label for="link-purpose">這份是做什麼用的 <span class="optional">選填</span></label>
          <InputText id="link-purpose" v-model="purpose" maxlength="300" autocomplete="off" :disabled="working" />
          <p v-if="!item" class="hint">寫一句就好，之後找的時候才認得出來</p>
        </div>
        <div v-if="item?.previous.length" class="field">
          <span class="label">以前的網址</span>
          <ul class="previous"><li v-for="row in item.previous" :key="row.url">{{ plainUrl(row.url) }}，用到 {{ longDateTime(row.used_until) }}</li></ul>
        </div>
        <div v-if="item && shelf.length > 1" class="field">
          <label for="link-book">放在哪一本</label>
          <Select v-model="target" input-id="link-book" :options="shelf" option-label="title" option-value="id" :filter="shelf.length > 8" :disabled="working" />
        </div>
        <div class="field">
          <label for="link-group">放在哪一組</label>
          <Select v-model="group" input-id="link-group" placeholder="未分組" :options="groupOptions" option-label="label" option-value="value" :disabled="working" />
        </div>
        <div v-if="naming" class="field">
          <label for="link-new-group">新分組的名稱</label>
          <InputText id="link-new-group" v-model="newGroup" maxlength="40" autocomplete="off" autofocus :disabled="working" />
          <p v-if="newGroup.trim()" class="hint">{{ groupNames.some(name => name.toLowerCase() === newGroup.trim().toLowerCase()) ? '這個分組已經有了，會放進去'
            : `存起來之後，就多一個「${newGroup.trim()}」分組` }}</p>
        </div>
        <div v-if="item" class="field">
          <label for="link-status">狀態</label>
          <Select v-model="status" input-id="link-status" :options="statuses" option-label="label" option-value="value" :disabled="working" />
        </div>
        <div v-if="item && updaters.length" class="field">
          <label for="link-updater">由哪個連線更新</label>
          <Select v-model="updater" input-id="link-updater" :options="updaters" option-label="label" option-value="value" placeholder="不指定" :disabled="working" />
          <p class="hint">「不指定」時，下一個登記這個網址的連線會接手，只要它可以用這本連結本。</p>
        </div>
        <div class="check">
          <Checkbox v-model="starred" input-id="link-starred" binary :disabled="working" /><label for="link-starred">加星號，同時放在最上面</label>
        </div>
      </template>

      <div ref="answer" class="answer">
      <div v-if="latest" class="twin" role="alert">
        <p class="twin-head">這個連結剛剛被別人改過</p>
        <p class="twin-title">{{ latest.title }}</p>
        <p v-if="latest.purpose">{{ latest.purpose }}</p>
        <p>{{ plainUrl(latest.url) }}</p>
        <div class="both">
          <Button type="button" label="用我寫的" size="small" :disabled="working" @click="keepMine" />
          <Button type="button" label="改用上面這個" size="small" outlined :disabled="working" @click="fill(latest)" />
        </div>
      </div>
      <Message v-if="error" severity="error" size="small">{{ error }}</Message>
      </div>
      <div class="actions">
        <Button v-if="item" type="button" class="remove" label="移除連結" severity="danger" outlined :disabled="working" @click="remove" />
        <Button type="button" label="取消" severity="secondary" text :disabled="working" @click="visible = false" />
        <Button v-if="!blocked && !latest" type="submit" :label="item ? '儲存' : '加進去'" :loading="working" :disabled="!complete" />
      </div>
    </form>
  </Dialog>
</template>

<style scoped>
.link-form { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-4); }
.field { display: grid; gap: var(--ui-space-2); }
.field label, .label { font-weight: 600; }
.optional { color: var(--ui-text-muted); font-weight: 400; font-size: var(--ui-text-sm); }
.hint { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.previous { margin: 0; padding: 0; list-style: none; color: var(--ui-text-secondary); font-size: var(--ui-text-sm); overflow-wrap: anywhere; }
.check { display: flex; align-items: center; gap: var(--ui-space-3); min-height: var(--ui-target); }
.twin { display: grid; justify-items: start; gap: var(--ui-space-1); padding: var(--ui-space-4); border: 1px solid var(--ui-lagging-border); border-radius: var(--ui-radius-lg); background: var(--ui-lagging-bg); color: var(--ui-text); overflow-wrap: anywhere; }
.twin p { margin: 0; }
.twin-head { color: var(--ui-lagging-text); font-weight: 600; }
.twin-title { font-weight: 600; }
.twin :deep(.p-button) { margin-top: var(--ui-space-2); }
.answer { display: grid; gap: var(--ui-space-4); }
.answer:empty { display: none; }
.both { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--ui-space-2); }
.remove { margin-right: auto; }
</style>
