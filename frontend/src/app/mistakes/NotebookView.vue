<script setup lang="ts">
// The questions of a mistake notebook, inside the document page (its header, menu and 資訊 panel stay the same).
import Button from 'primevue/button'
import Message from 'primevue/message'
import Skeleton from 'primevue/skeleton'
import Toast from 'primevue/toast'
import { useToast } from 'primevue/usetoast'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { api } from '../../api'
import { useMistakes } from '../../stores/mistakes'
import { useSession } from '../../stores/session'
import { useSite } from '../../stores/site'
import UiIcon from '../components/UiIcon.vue'
import type { DocumentDetails } from '../composables/useDocument'
import { searchTerms } from '../../searchTerms'
import { shortDate } from '../types'
import { enlarge, leavePhotos, pastedFiles, problemOf, type MistakeItem, type Notebook, type RemovedItem } from './mistakes'
import QuestionCard from './QuestionCard.vue'
import { useItemChanges } from './saving'

const props = defineProps<{ document: DocumentDetails }>()
const emit = defineEmits<{ changed: [part: Partial<DocumentDetails>] }>()
const mistakes = useMistakes()
const session = useSession()
const site = useSite()
const toast = useToast()
const router = useRouter()
const route = useRoute()
const { change, noted, failed } = useItemChanges()

const items = ref<MistakeItem[]>([])
const removed = ref<RemovedItem[]>([])
const loading = ref(true)
const error = ref('')
const busy = ref(false)
const base = computed(() => `/api/mistakes/books/${props.document.id}/`)
const addRoute = computed(() => ({ name: 'app-add-photos', params: { id: props.document.id } }))

let request = 0
async function load(quiet = false) {
  const current = ++request
  if (!quiet) loading.value = true
  error.value = ''
  try {
    const [book] = await Promise.all([api<Notebook>(base.value), mistakes.load()])
    if (current !== request) return
    items.value = book.items
    removed.value = book.removed ?? []
    emit('changed', { updated_at: book.document.updated_at })
  } catch (cause) {
    if (current === request) error.value = problemOf(cause)
  } finally {
    if (current === request) loading.value = false
  }
}

// ---- Filters --------------------------------------------------------------------------------------------------
type Filter = 'all' | 'top' | 'todo' | 'found'
// Opened from a search (?hl=): the questions whose note has one of the words, if any has.
const words = computed(() => searchTerms(typeof route.query.hl === 'string' ? route.query.hl : ''))
const has = (item: MistakeItem) => words.value.some(word => item.note.toLowerCase().includes(word.toLowerCase()))
const filters = computed<{ value: Filter; label: string }[]>(() => [
  ...(items.value.some(has) || filter.value === 'found' ? [{ value: 'found' as const, label: `筆記有「${words.value.join(' ')}」` }] : []),
  { value: 'all', label: '全部' }, { value: 'top', label: '四星以上' }, { value: 'todo', label: '還沒學會' },
])
const filter = ref<Filter>('all')
// Who matches is decided when the filter is picked: a question just ticked or starred stays where it is, so a slip
// can be put right and a note half written does not vanish.
const matching = ref(new Set<string>())
function choose(next: Filter) {
  filter.value = next
  matching.value = new Set(items.value.filter(item => next === 'top' ? item.stars >= 4 : next === 'found' ? has(item) : !item.learned).map(item => item.id))
}
const shown = computed(() => filter.value === 'all' ? items.value : items.value.filter(item => matching.value.has(item.id)))
async function begin() {
  filter.value = 'all'
  items.value = []
  await load()
  if (items.value.some(has)) choose('found')
  // Back from a question (#q-…): to where it is in the list.
  const spot = route.hash.startsWith('#q-') ? route.hash.slice(1) : ''
  if (spot) void nextTick(() => document.getElementById(spot)?.closest('article')?.scrollIntoView({ block: 'start' }))
}
watch([() => props.document.id, () => route.query.hl], () => void begin(), { immediate: true })

// ---- Order, removing and bringing back ------------------------------------------------------------------------
const renumber = () => items.value.forEach((item, index) => { item.number = index + 1 })

async function move(item: MistakeItem, by: -1 | 1) {
  const from = items.value.indexOf(item)
  const to = from + by
  if (busy.value || from < 0 || to < 0 || to >= items.value.length) return
  busy.value = true
  const before = [...items.value]
  const heading = () => document.getElementById(`q-${item.id}`)?.getBoundingClientRect().top ?? 0
  const top = heading()
  items.value.splice(from, 1)
  items.value.splice(to, 0, item)
  renumber()
  // The question stays under the pointer, so the same arrow can be pressed again.
  void nextTick(() => window.scrollBy(0, heading() - top))
  try {
    await api(`${base.value}order/`, 'PUT', { items: items.value.map(row => row.id) })
  } catch (cause) {
    items.value = before
    renumber()
    failed('順序沒有改成功', cause)
    void load(true)
  } finally {
    busy.value = false
  }
}

async function remove(item: MistakeItem) {
  if (busy.value) return
  busy.value = true
  const number = item.number
  try {
    await api(`/api/mistakes/items/${item.id}/`, 'DELETE')
    items.value = items.value.filter(row => row.id !== item.id)
    renumber()
    toast.removeGroup('mistakes')
    toast.add({ group: 'mistakes', severity: 'secondary', summary: `已移除第 ${number} 題`, detail: item.id, life: 10_000 })
    await load(true)
  } catch (cause) {
    failed('沒有移除成功', cause)
  } finally {
    busy.value = false
  }
}
async function restore(id: string) {
  if (busy.value) return
  busy.value = true
  toast.removeGroup('mistakes')
  try {
    const item = await api<MistakeItem>(`/api/mistakes/items/${id}/restore/`, 'POST')
    toast.add({ severity: 'success', summary: `已復原，現在是第 ${item.number} 題`, life: 3000 })
    matching.value.add(id)
    await load(true)
  } catch (cause) {
    failed('沒有復原成功', cause)
  } finally {
    busy.value = false
  }
}

/** The arrows go through the questions listed now; closing leaves the list at the one seen last. */
async function open(item: MistakeItem) {
  try {
    const last = await enlarge(shown.value, item, site.lightboxLook)
    if (!last || last === item) return
    const card = document.getElementById(`q-${last.id}`)?.closest('article')
    card?.scrollIntoView({ block: 'start' })
    card?.querySelector<HTMLElement>('.photo')?.focus({ preventScroll: true })
  } catch (cause) {
    failed('無法放大照片', cause)
  }
}

// ---- Photos dropped or pasted here go to the page that adds them --------------------------------------------------------
const over = ref(false)
const hasFiles = (event: DragEvent) => session.canEdit && Array.from(event.dataTransfer?.types ?? []).includes('Files')
function onDragOver(event: DragEvent) {
  if (!hasFiles(event)) return
  event.preventDefault()
  over.value = true
}
function onDragLeave(event: DragEvent) {
  if (!(event.currentTarget as Element).contains(event.relatedTarget as Node | null)) over.value = false
}
function onDrop(event: DragEvent) {
  over.value = false
  if (!hasFiles(event)) return
  event.preventDefault()
  event.stopPropagation()
  const files = Array.from(event.dataTransfer?.files ?? [])
  if (files.length) bring(files)
}
function bring(files: File[]) {
  leavePhotos(files)
  void router.push(addRoute.value)
}
function onPaste(event: ClipboardEvent) {
  const files = session.canEdit ? pastedFiles(event) : []
  if (!files.length) return
  event.preventDefault()
  bring(files)
}
onMounted(() => document.addEventListener('paste', onPaste))
onBeforeUnmount(() => document.removeEventListener('paste', onPaste))
</script>

<template>
  <div class="notebook" data-file-drop @dragover="onDragOver" @dragleave="onDragLeave" @drop="onDrop">
    <Toast group="mistakes" position="bottom-center">
      <template #message="{ message }">
        <div class="undo">
          <span>{{ message.summary }}</span>
          <Button label="復原" size="small" text @click="restore(message.detail)" />
        </div>
      </template>
    </Toast>
    <header class="head">
      <div class="titles">
        <h1>{{ document.title }}</h1>
        <p class="meta"><span class="chip">錯題本</span><template v-if="!loading && !error">{{ items.length }} 題，</template>{{ shortDate(document.updated_at) }} 更新</p>
      </div>
      <RouterLink v-if="session.canEdit && !error" v-slot="{ navigate }" :to="addRoute" custom>
        <Button class="add" @click="() => navigate()"><UiIcon name="plus" :size="16" /><span>加照片</span></Button>
      </RouterLink>
    </header>

    <div v-if="loading" class="list" aria-busy="true"><Skeleton v-for="index in 2" :key="index" height="20rem" border-radius="12px" /></div>
    <Message v-else-if="error" severity="error">{{ error }} <Button label="重試" size="small" text @click="load()" /></Message>
    <div v-else-if="!items.length" class="empty">
      <UiIcon name="mistake" :size="28" />
      <p class="empty-title">還沒有題目</p>
      <p>{{ session.canEdit ? '加上照片就有題目了，一張照片就是一題。也可以直接按 Ctrl+V 貼上圖片。' : '家人加上題目後會顯示在這裡。' }}</p>
    </div>
    <template v-else>
      <div class="filters" role="group" aria-label="篩選題目">
        <button v-for="option in filters" :key="option.value" type="button" class="filter" :class="{ on: filter === option.value }"
          :aria-pressed="filter === option.value" @click="choose(option.value)">{{ option.label }}</button>
        <span class="count" aria-live="polite">顯示 {{ shown.length }} 題</span>
      </div>
      <div class="list">
        <QuestionCard v-for="item in shown" :key="item.id" :item="item" :editable="session.canEdit"
          :fixed="filter === 'all' ? '' : '切換到「全部」才能調整順序'" :last="item.number === items.length"
          @change="part => change(item, part)" @learned="learned => change(item, { learned })" @noted="saved => noted(item, saved)"
          @open="open(item)" @move="by => move(item, by)" @remove="remove(item)" />
        <p v-if="!shown.length" class="none">沒有符合的題目</p>
      </div>
    </template>

    <details v-if="removed.length && !loading" class="removed">
      <summary>最近移除的 {{ removed.length }} 題</summary>
      <p>移除後 24 小時內可以復原，之後會連照片一起刪除。</p>
      <ul>
        <li v-for="item in removed" :key="item.id">
          <img :src="item.image.thumb" alt="" loading="lazy">
          <span class="until">可以復原到 {{ shortDate(item.until) }}</span>
          <Button label="復原" size="small" severity="secondary" outlined :disabled="busy" @click="restore(item.id)" />
        </li>
      </ul>
    </details>
    <div v-if="over" class="drop" aria-hidden="true"><strong>放開就加到這份錯題本</strong><span>一張照片就是一題</span></div>
  </div>
</template>

<style scoped>
.notebook { position: relative; display: grid; gap: var(--ui-space-4); min-height: 60vh; align-content: start; }
.head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: var(--ui-space-4); }
.titles { min-width: 0; }
h1 { margin: 0 0 var(--ui-space-2); font-size: var(--ui-text-title); line-height: 1.25; font-weight: 700; letter-spacing: -.01em; overflow-wrap: anywhere; }
.meta { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.chip { margin-right: var(--ui-space-2); padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-sm); background: var(--ui-col-amber-bg); color: var(--ui-col-amber-fg); font-weight: 500; }
.add { gap: var(--ui-space-2); }
.filters { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2); }
.filter { min-height: 2.5rem; padding: 0 var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text-secondary); font: inherit; cursor: pointer; }
.filter.on { border-color: var(--ui-accent); background: var(--ui-accent-soft); color: var(--ui-accent-on-soft); font-weight: 600; }
.count { margin-left: auto; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.list { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-4); }
.none, .empty { color: var(--ui-text-muted); text-align: center; }
.none { margin: 0; padding: var(--ui-space-6); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); }
.empty { display: grid; justify-items: center; gap: var(--ui-space-2); padding: var(--ui-space-7) var(--ui-space-4); border: 1px dashed var(--ui-border-strong); border-radius: var(--ui-radius-lg); }
.empty p { margin: 0; }
.empty-title { color: var(--ui-text); font-weight: 600; font-size: var(--ui-text-lg); }
.undo { display: flex; flex: 1; align-items: center; justify-content: space-between; gap: var(--ui-space-3); }
.removed { color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.removed summary { display: inline-flex; align-items: center; min-height: var(--ui-target); cursor: pointer; text-decoration: underline; text-underline-offset: .18em; }
.removed p { margin: 0 0 var(--ui-space-2); }
.removed ul { display: grid; gap: var(--ui-space-2); margin: 0; padding: 0; list-style: none; }
.removed li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-3); padding: var(--ui-space-2) var(--ui-space-3); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); }
.removed img { width: 4.5rem; height: 3.375rem; object-fit: contain; border-radius: var(--ui-radius-sm); background: var(--ui-bg-muted); }
.until { flex: 1; }
.drop { position: fixed; inset: 0; z-index: 30; display: grid; place-content: center; justify-items: center; gap: var(--ui-space-1); border: 3px dashed var(--ui-accent); background: rgb(29 78 216 / .12); color: var(--ui-text); pointer-events: none; }
.drop strong, .drop span { padding: var(--ui-space-1) var(--ui-space-4); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); }
.drop strong { font-size: var(--ui-text-lg); }
@media (max-width: 640px) { .add { width: 100%; justify-content: center; min-height: var(--ui-target); } .filter { min-height: var(--ui-target); } }
</style>
