<script setup lang="ts">
// Many links at once: paste them, look them over, then all are added together or none.
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import Select from 'primevue/select'
import Textarea from 'primevue/textarea'
import { computed, nextTick, ref, watch } from 'vue'
import { ApiError, api } from '../../api'
import { useLinkBooks } from '../../stores/linkbooks'
import { pastedLinks, plainUrl, problemOf, type LinkGroup, type PlacedLink } from './links'

type State = 'new' | 'previous' | 'active' | 'removed' | 'trashed' | 'repeated' | 'invalid'
type Row = { url: string; title: string; purpose: string; group: string; state: State; detail: string }

const visible = defineModel<boolean>('visible', { required: true })
const props = defineProps<{ book: { id: string; title: string }; groups: LinkGroup[] }>()
const emit = defineEmits<{ saved: [count: number] }>()
const linkBooks = useLinkBooks()

const UNGROUPED = '', NEW_GROUP = '\n'
/** Kept when the window is closed by mistake; gone once added, or in another book. */
const text = ref('')
const rows = ref<Row[]>()
const everywhere = ref(UNGROUPED)
const newGroup = ref('')
const error = ref('')
const working = ref(false)
const top = ref<HTMLElement>()
watch(visible, open => {
  if (!open) return
  rows.value = undefined
  everywhere.value = UNGROUPED
  newGroup.value = ''
  error.value = ''
})
watch(() => props.book.id, () => { text.value = '' })

const naming = computed(() => everywhere.value === NEW_GROUP)
const groupNames = computed(() => {
  const names = props.groups.map(group => group.name)
  const added = newGroup.value.trim()
  return naming.value && added && !names.includes(added) ? [...names, added] : names
})
const choices = computed(() => [{ value: UNGROUPED, label: '未分組' }, ...groupNames.value.map(name => ({ value: name, label: name }))])
const choicesForAll = computed(() => [{ value: UNGROUPED, label: '未分組' }, ...props.groups.map(group => ({ value: group.name, label: group.name })), { value: NEW_GROUP, label: '新的分組…' }])
/** Everything goes to the group chosen on top; single ones can then go elsewhere. */
watch([everywhere, newGroup], () => {
  const name = naming.value ? newGroup.value.trim() : everywhere.value
  for (const row of rows.value ?? []) row.group = name
})

const takes = (row: Row) => row.state === 'new' || row.state === 'previous'
const adding = computed(() => (rows.value ?? []).filter(takes))
const skipped = computed(() => (rows.value ?? []).filter(row => !takes(row)))
const untitled = computed(() => adding.value.filter(row => !row.title.trim()).length)
const summary = computed(() => {
  const kept = skipped.value.filter(row => row.state !== 'invalid').length, bad = skipped.value.length - kept
  return [`${adding.value.length} 個可以加入`, kept && `${kept} 個會略過`, bad && `${bad} 行不是網址`].filter(Boolean).join('，')
})

async function look() {
  if (working.value) return
  const lines = pastedLinks(text.value)
  error.value = ''
  if (!lines.length) return
  const links = lines.filter(line => line.url)
  if (!links.length) { error.value = '沒有找到網址。每一行要有一個 http 或 https 開頭的網址。'; return }
  if (links.length > linkBooks.maxImport) { error.value = `一次最多 ${linkBooks.maxImport} 個，這裡有 ${links.length} 個，請分成幾次加。`; return }
  working.value = true
  try {
    const { results } = await api<{ results: { state: State; detail?: string; item: PlacedLink | null }[] }>(
      `/api/linkbooks/${props.book.id}/check/`, 'POST', { urls: links.map(line => line.url) })
    const answers = new Map(links.map((line, index) => [line, results[index]]))
    rows.value = lines.map(line => {
      const found = answers.get(line)
      const row = { url: line.url ?? line.text, title: line.title, purpose: line.purpose, group: UNGROUPED }
      if (!found) return { ...row, state: 'invalid', detail: '這一行沒有網址' }
      const where = found.item ? `「${found.item.book}」` : ''
      return { ...row, state: found.state, detail: found.state === 'active' ? `已經存在${where}，會略過` : found.state === 'removed' ? `剛從${where}移除，可以到那一本復原，會略過`
        : found.state === 'trashed' ? `在回收桶的${where}裡，會略過` : found.state === 'repeated' ? '和前面的一樣，會略過'
        : found.state === 'previous' ? `這是「${found.item?.title}」以前的網址` : found.detail ?? '' }
    })
    void nextTick(() => top.value?.scrollIntoView({ block: 'nearest' }))
  } catch (cause) {
    error.value = problemOf(cause)
  } finally {
    working.value = false
  }
}
function back() {
  rows.value = undefined
  error.value = ''
}

async function save() {
  if (working.value || !adding.value.length || untitled.value || naming.value && !newGroup.value.trim()) return
  const sent = adding.value
  working.value = true
  error.value = ''
  try {
    const { count } = await api<{ count: number }>(`/api/linkbooks/${props.book.id}/import/`, 'POST',
      { items: sent.map(({ url, title, purpose, group }) => ({ url, title: title.trim(), purpose, group })) })
    text.value = ''
    visible.value = false
    emit('saved', count)
  } catch (cause) {
    error.value = problemOf(cause)
    // Kept or removed by somebody since the look: say so at each line.
    const refused = cause instanceof ApiError ? (cause.body as { items?: { index: string; detail: string }[] } | null)?.items : undefined
    for (const { index, detail } of Array.isArray(refused) ? refused : []) {
      const row = sent[Number(index)]
      if (row && detail) Object.assign(row, { state: 'active', detail: `${detail}會略過。` })
    }
    if (refused) error.value = '有些連結剛剛被別人加過了，這次全部都還沒有存。看過之後再按一次。'
    void nextTick(() => top.value?.scrollIntoView({ block: 'nearest' }))
  } finally {
    working.value = false
  }
}
</script>

<template>
  <Dialog v-model:visible="visible" :header="rows ? '檢查再加入' : '一次加很多個'" modal :closable="!working" :style="{ width: 'min(94vw, 46rem)' }">
    <form v-if="!rows" class="import" @submit.prevent="look">
      <p class="hint">加到「{{ book.title }}」</p>
      <div class="field">
        <label for="import-text">把連結貼進來，一行一個</label>
        <Textarea id="import-text" v-model="text" rows="9" autofocus :disabled="working" spellcheck="false"
          placeholder="測試報告 https://example.com/report&#10;https://example.com/spec" />
        <p class="hint">標題寫在網址前面，只有網址也可以。也可以請 Claude Code 列出你所有的文件，再整批貼過來。</p>
      </div>
      <Message v-if="error" severity="error" size="small">{{ error }}</Message>
      <div class="actions">
        <Button type="button" label="取消" severity="secondary" text :disabled="working" @click="visible = false" />
        <Button type="submit" label="下一步：檢查" :loading="working" :disabled="!text.trim()" />
      </div>
    </form>

    <form v-else class="import" novalidate @submit.prevent="save">
      <div ref="top" class="top">
        <p class="hint" aria-live="polite">{{ summary }}<template v-if="untitled">，還有 {{ untitled }} 個沒有標題</template></p>
        <Message v-if="error" severity="error" size="small">{{ error }}</Message>
      </div>
      <div v-if="adding.length" class="all">
        <div class="field">
          <label for="import-group">全部放在哪一組</label>
          <Select v-model="everywhere" input-id="import-group" placeholder="未分組" :options="choicesForAll" option-label="label" option-value="value" :disabled="working" />
        </div>
        <div v-if="naming" class="field">
          <label for="import-new-group">新分組的名稱</label>
          <InputText id="import-new-group" v-model="newGroup" maxlength="40" autocomplete="off" autofocus :disabled="working" />
        </div>
      </div>
      <ul v-if="adding.length">
        <li v-for="(row, index) in adding" :key="row.url">
          <div class="what">
            <InputText v-model="row.title" maxlength="240" autocomplete="off" placeholder="請填標題" :invalid="!row.title.trim()"
              :aria-label="`第 ${index + 1} 個的標題`" :disabled="working" />
            <p class="hint">{{ plainUrl(row.url) }}<template v-if="!row.title.trim()">，沒有標題</template></p>
            <p v-if="row.purpose" class="hint">用途：{{ row.purpose }}</p>
            <p v-if="row.detail" class="hint">{{ row.detail }}</p>
          </div>
          <Select v-model="row.group" placeholder="未分組" :options="choices" option-label="label" option-value="value" :aria-label="`第 ${index + 1} 個放在哪一組`" :disabled="working" />
        </li>
      </ul>
      <template v-if="skipped.length">
        <h3>不會加入的 {{ skipped.length }} 個</h3>
        <ul class="skipped">
          <li v-for="(row, index) in skipped" :key="index">
            <div class="what"><p v-if="row.title" class="name">{{ row.title }}</p><p class="hint">{{ row.state === 'invalid' ? row.url : plainUrl(row.url) }}</p></div>
            <span class="why">{{ row.detail }}</span>
          </li>
        </ul>
      </template>
      <div class="actions sticky">
        <Button type="button" label="上一步" severity="secondary" outlined :disabled="working" @click="back" />
        <Button type="submit" :label="adding.length ? `加入 ${adding.length} 個` : '沒有可以加入的'" :loading="working"
          :disabled="!adding.length || Boolean(untitled) || (naming && !newGroup.trim())" />
      </div>
    </form>
  </Dialog>
</template>

<style scoped>
.import { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-4); }
.field { display: grid; gap: var(--ui-space-2); }
.field label { font-weight: 600; }
.field :deep(textarea) { width: 100%; box-sizing: border-box; resize: vertical; line-height: 1.7; }
.hint { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); overflow-wrap: anywhere; }
.top { display: grid; gap: var(--ui-space-2); }
.all { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(14rem, 100%), 1fr)); gap: var(--ui-space-4); }
ul { margin: 0; padding: 0; list-style: none; }
li { display: grid; grid-template-columns: minmax(0, 1fr) 11rem; align-items: start; gap: var(--ui-space-2) var(--ui-space-3); padding: var(--ui-space-3) 0; border-top: 1px solid var(--ui-border); }
.what { display: grid; gap: var(--ui-space-1); min-width: 0; }
h3 { margin: 0; font-size: var(--ui-text-md); }
.skipped li { grid-template-columns: minmax(0, 1fr) auto; align-items: center; }
.name { margin: 0; color: var(--ui-text-secondary); font-weight: 600; overflow-wrap: anywhere; }
.why { max-width: 16rem; padding: 3px var(--ui-space-2); border-radius: var(--ui-radius-md); background: var(--ui-lagging-bg); color: var(--ui-lagging-text); font-size: var(--ui-text-sm); }
.actions { display: flex; justify-content: flex-end; gap: var(--ui-space-2); }
/* A long list scrolls behind the buttons. */
.sticky { position: sticky; bottom: calc(-1 * var(--p-dialog-content-padding-bottom, 1.25rem)); margin: 0 -2px; padding: var(--ui-space-3) 2px; border-top: 1px solid var(--ui-border); background: var(--p-dialog-background, var(--ui-bg-surface)); }
@media (max-width: 640px) { li, .skipped li { grid-template-columns: minmax(0, 1fr); } .why { max-width: none; justify-self: start; } }
</style>
