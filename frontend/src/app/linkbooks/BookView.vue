<script setup lang="ts">
// The links of a book, inside the document page (its header, menu and 資訊 panel stay the same). Admins only.
import Button from 'primevue/button'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import Select from 'primevue/select'
import Skeleton from 'primevue/skeleton'
import Toast from 'primevue/toast'
import { useToast } from 'primevue/usetoast'
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../../api'
import { useLinkBooks } from '../../stores/linkbooks'
import UiIcon from '../components/UiIcon.vue'
import type { DocumentDetails } from '../composables/useDocument'
import GroupsDialog from './GroupsDialog.vue'
import ImportDialog from './ImportDialog.vue'
import LinkDialog from './LinkDialog.vue'
import LinkRow from './LinkRow.vue'
import { matching, moment, ORDERS, problemOf, sorted, type Book, type LinkGroup, type LinkItem, type Order, type PlacedLink, type RemovedLink } from './links'

const props = defineProps<{ document: DocumentDetails }>()
const emit = defineEmits<{ changed: [part: Partial<DocumentDetails>] }>()
const linkBooks = useLinkBooks()
const toast = useToast()
const route = useRoute()
const router = useRouter()

const items = ref<LinkItem[]>([])
const groups = ref<LinkGroup[]>([])
const removed = ref<RemovedLink[]>([])
const loading = ref(true)
const error = ref('')

let request = 0
async function load(quiet = false) {
  const current = ++request
  if (!quiet) loading.value = true
  error.value = ''
  try {
    const [book] = await Promise.all([api<Book>(`/api/linkbooks/${props.document.id}/`), linkBooks.load()])
    if (current !== request) return
    items.value = book.items
    groups.value = book.groups
    removed.value = book.removed
    emit('changed', { updated_at: book.document.updated_at })
  } catch (cause) {
    if (current !== request) return
    if (quiet) failed('沒有讀到最新的內容', cause)
    else error.value = problemOf(cause)
  } finally {
    if (current === request) loading.value = false
  }
}
function failed(summary: string, cause: unknown) {
  toast.add({ severity: 'error', summary, detail: problemOf(cause), life: 6000 })
}

// ---- What is shown ----------------------------------------------------------------------------------------------
const ORDER_KEY = 'hub:link-order'
function storedOrder(): Order {
  try {
    const value = localStorage.getItem(ORDER_KEY)
    return ORDERS.find(row => row.value === value)?.value ?? 'updated'
  } catch { return 'updated' }
}
const order = ref<Order>(storedOrder())
watch(order, value => { try { localStorage.setItem(ORDER_KEY, value) } catch { /* storage may be disabled */ } })
const query = ref('')
const showOld = ref(false)

const inUse = computed(() => items.value.filter(item => item.status === 'active'))
const found = computed(() => sorted(matching(items.value, query.value), order.value))
const sections = computed(() => {
  const shown = found.value.filter(item => item.status === 'active')
  const loose = shown.filter(item => !item.group)
  return [
    { key: 'starred', name: '加星號', items: shown.filter(item => item.starred) },
    ...groups.value.map(group => ({ key: group.id, name: group.name, items: shown.filter(item => item.group === group.id) })),
    // Without any group there is nothing to tell apart.
    { key: 'loose', name: groups.value.length ? '未分組' : '全部連結', items: loose },
  ].filter(section => section.items.length)
})
/** 舊版 and 打不開了, out of the way until asked for; a search looks there too. */
const old = computed(() => found.value.filter(item => item.status !== 'active'))
const oldShown = computed(() => showOld.value || Boolean(query.value.trim()))
const statusLabel = (item: LinkItem) => linkBooks.statuses.find(row => row.value === item.status)?.label

// ---- To one link (?link=, or from the dialog) -------------------------------------------------------------------
const spotted = ref('')
async function spot(id: string) {
  const item = items.value.find(row => row.id === id)
  if (!item) return
  query.value = ''
  if (item.status !== 'active') showOld.value = true
  spotted.value = id
  await nextTick()
  // The last one is in its own group, where its neighbours are.
  const rows = document.querySelectorAll<HTMLElement>(`[data-link="${id}"]`)
  const row = rows[rows.length - 1]
  row?.scrollIntoView({ block: 'center' })
  row?.querySelector<HTMLElement>('a')?.focus({ preventScroll: true })
}
function show(item: PlacedLink) {
  if (item.document === props.document.id) void spot(item.id)
  else void router.push({ name: 'app-document', params: { id: item.document }, query: { link: item.id } })
}
watch([() => props.document.id, () => route.query.link], async ([id, link], before) => {
  if (id !== before?.[0]) {
    items.value = []
    query.value = ''
    spotted.value = ''
    showOld.value = false
    await load()
  }
  if (typeof link === 'string') void spot(link)
}, { immediate: true })

// ---- Changes ----------------------------------------------------------------------------------------------------
const dialogOpen = ref(false)
const editing = ref<LinkItem>()
const arranging = ref(false)
const importing = ref(false)
function open(item?: LinkItem) {
  editing.value = item
  dialogOpen.value = true
}
const book = computed(() => ({ id: props.document.id, title: props.document.title }))

async function saved(item: LinkItem) {
  const adding = !editing.value
  if (item.document !== props.document.id) {
    toast.add({ severity: 'success', summary: `已搬走「${item.title}」`, life: 3000 })
    return load(true)
  }
  toast.add({ severity: 'success', summary: adding ? `已加入「${item.title}」` : `已儲存「${item.title}」`, life: 2500 })
  await load(true)
  if (adding) await spot(item.id)
}

/** Shown at once and put back when refused. */
const starring = new Set<string>()
async function star(item: LinkItem) {
  if (starring.has(item.id)) return
  starring.add(item.id)
  const value = !item.starred
  item.starred = value
  try {
    await api(`/api/linkbooks/items/${item.id}/`, 'PATCH', { starred: value })
  } catch (cause) {
    item.starred = !value
    failed('星號沒有存成功', cause)
  } finally {
    starring.delete(item.id)
  }
}

function gone(item: LinkItem) {
  toast.removeGroup('linkbooks')
  toast.add({ group: 'linkbooks', severity: 'secondary', summary: `已移除「${item.title}」`, detail: item.id, life: 10_000 })
  void load(true)
}
const restoring = ref(false)
async function restore(id: string) {
  if (restoring.value) return
  restoring.value = true
  toast.removeGroup('linkbooks')
  try {
    await restored(await api<LinkItem>(`/api/linkbooks/items/${id}/restore/`, 'POST'))
  } catch (cause) {
    failed('沒有復原成功', cause)
    void load(true)
  } finally {
    restoring.value = false
  }
}
async function restored(item: LinkItem) {
  toast.add({ severity: 'success', summary: `已復原「${item.title}」`, life: 2500 })
  await load(true)
  await spot(item.id)
}
function imported(count: number) {
  toast.add({ severity: 'success', summary: `已加入 ${count} 個連結`, life: 3000 })
  void load(true)
}
function arranged(saved: LinkGroup[]) {
  groups.value = saved
  void load(true)  // groups that became one carry their links along
}
</script>

<template>
  <div class="book">
    <Toast group="linkbooks" position="bottom-center">
      <template #message="{ message }">
        <div class="undo"><span>{{ message.summary }}</span><Button label="復原" size="small" text @click="restore(message.detail)" /></div>
      </template>
    </Toast>
    <header class="head">
      <div class="titles">
        <h1>{{ document.title }}</h1>
        <p class="meta"><span v-if="!loading && !error && items.length">{{ inUse.length }} 個使用中的連結</span><span class="private"><UiIcon name="lock" :size="15" />只有管理員看得到</span></p>
      </div>
      <div v-if="!error && !loading && items.length" class="head-actions">
        <Button label="一次加很多個" severity="secondary" outlined @click="importing = true" />
        <Button v-if="groups.length" label="整理分組" severity="secondary" outlined @click="arranging = true" />
        <Button class="add" @click="open()"><UiIcon name="link" :size="16" /><span>加連結</span></Button>
      </div>
    </header>

    <div v-if="loading" class="sections" aria-busy="true"><Skeleton v-for="index in 2" :key="index" height="12rem" border-radius="12px" /></div>
    <Message v-else-if="error" severity="error">{{ error }} <Button label="重試" size="small" text @click="load()" /></Message>
    <div v-else-if="!items.length" class="empty">
      <UiIcon name="link" :size="28" />
      <p class="empty-title">這本還沒有連結</p>
      <p>把 Claude 文件或任何網頁的網址貼進來</p>
      <Button class="add" @click="open()"><UiIcon name="link" :size="16" /><span>加第一個連結</span></Button>
      <Button label="一次加很多個" severity="secondary" text @click="importing = true" />
    </div>
    <template v-else>
      <div class="tools" role="search">
        <div class="field find">
          <label for="link-find">在這本裡面找</label>
          <InputText id="link-find" v-model="query" type="search" maxlength="240" placeholder="例如：報告" autocomplete="off" />
        </div>
        <div class="field order">
          <label for="link-order">排序</label>
          <Select v-model="order" input-id="link-order" :options="ORDERS" option-label="label" option-value="value" />
        </div>
      </div>
      <p class="ui-visually-hidden" aria-live="polite">{{ query.trim() ? `找到 ${found.length} 個` : '' }}</p>
      <div class="sections">
        <section v-for="section in sections" :key="section.key" class="section" :aria-labelledby="`links-${section.key}`">
          <h2 :id="`links-${section.key}`">{{ section.name }}</h2>
          <ul><LinkRow v-for="item in section.items" :key="item.id" :item="item" :found="spotted === item.id" @star="star(item)" @edit="open(item)" /></ul>
        </section>
        <p v-if="query.trim() && !found.length" class="none">沒有符合「{{ query.trim() }}」的連結</p>
        <p v-else-if="!sections.length && !query.trim()" class="none">沒有使用中的連結</p>
        <button v-if="old.length && !query.trim()" type="button" class="show-old" :aria-expanded="showOld" @click="showOld = !showOld">
          {{ showOld ? '收起舊版和打不開的' : `顯示 ${old.length} 個舊版和打不開的` }}
        </button>
        <section v-if="old.length && oldShown" class="section" aria-labelledby="links-old">
          <h2 id="links-old">舊版和打不開的</h2>
          <ul><LinkRow v-for="item in old" :key="item.id" :item="item" :status-label="statusLabel(item)" :found="spotted === item.id" @star="star(item)" @edit="open(item)" /></ul>
        </section>
      </div>
    </template>

    <details v-if="removed.length && !loading" class="removed">
      <summary>最近移除的 {{ removed.length }} 個連結</summary>
      <p>移除後 24 小時內可以復原。</p>
      <ul>
        <li v-for="item in removed" :key="item.id">
          <span class="removed-title">{{ item.title }}</span>
          <span>可以復原到 {{ moment(item.until) }}</span>
          <Button label="復原" size="small" severity="secondary" outlined :disabled="restoring" @click="restore(item.id)" />
        </li>
      </ul>
    </details>

    <LinkDialog v-model:visible="dialogOpen" :book="book" :groups="groups" :item="editing" @saved="saved" @removed="gone" @show="show"
      @restored="item => item.document === document.id && restored(item)" />
    <ImportDialog v-model:visible="importing" :book="book" :groups="groups" @saved="imported" />
    <GroupsDialog v-model:visible="arranging" :book="document.id" :groups="groups" @saved="arranged" @outdated="load(true)" />
  </div>
</template>

<style scoped>
/* The rows follow the room there is: the 資訊 panel takes some. */
.book { container: book / inline-size; display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-5); align-content: start; }
.head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: var(--ui-space-4); }
.titles { min-width: 0; }
h1 { margin: 0 0 var(--ui-space-2); font-size: var(--ui-text-title); line-height: 1.25; font-weight: 700; letter-spacing: -.01em; overflow-wrap: anywhere; }
.meta { display: flex; flex-wrap: wrap; gap: var(--ui-space-1) var(--ui-space-4); margin: 0; color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.private { display: inline-flex; align-items: center; gap: var(--ui-space-2); }
.head-actions { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.add { gap: var(--ui-space-2); }
.tools { display: flex; flex-wrap: wrap; gap: var(--ui-space-4); }
.field { display: grid; gap: var(--ui-space-2); }
.field label { font-size: var(--ui-text-sm); font-weight: 600; }
.find { flex: 0 1 26rem; }
.order { flex: 0 1 12rem; }
.sections { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-5); }
.section { overflow: hidden; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); }
.section h2 { margin: 0; padding: var(--ui-space-3) var(--ui-space-4); border-bottom: 1px solid var(--ui-border); background: var(--ui-bg-subtle); font-size: var(--ui-text-lg); font-weight: 600; overflow-wrap: anywhere; }
.section ul { margin: 0; padding: 0; list-style: none; }
.none, .empty { color: var(--ui-text-muted); text-align: center; }
.none { margin: 0; padding: var(--ui-space-6); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); overflow-wrap: anywhere; }
.empty { display: grid; justify-items: center; gap: var(--ui-space-2); padding: var(--ui-space-7) var(--ui-space-4); border: 1px dashed var(--ui-border-strong); border-radius: var(--ui-radius-lg); }
.empty p { margin: 0; }
.empty .add { margin-top: var(--ui-space-3); }
.empty-title { color: var(--ui-text); font-weight: 600; font-size: var(--ui-text-lg); }
.show-old { justify-self: start; min-height: var(--ui-target); padding: 0; border: 0; background: none; color: var(--ui-accent); font: inherit; font-weight: 600; cursor: pointer; }
.show-old:hover { text-decoration: underline; text-underline-offset: .18em; }
.undo { display: flex; flex: 1; align-items: center; justify-content: space-between; gap: var(--ui-space-3); min-width: 0; overflow-wrap: anywhere; }
.undo :deep(.p-button) { flex: none; }
.removed { color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.removed summary { display: inline-flex; align-items: center; min-height: var(--ui-target); cursor: pointer; text-decoration: underline; text-underline-offset: .18em; }
.removed p { margin: 0 0 var(--ui-space-2); }
.removed ul { display: grid; gap: var(--ui-space-2); margin: 0; padding: 0; list-style: none; }
.removed li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2) var(--ui-space-4); padding: var(--ui-space-2) var(--ui-space-3); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); }
.removed-title { flex: 1 1 12rem; min-width: 0; color: var(--ui-text); overflow-wrap: anywhere; }
@container book (max-width: 40rem) {
  .head-actions { width: 100%; }
  .head-actions > * { flex: 1; justify-content: center; min-height: var(--ui-target); }
  .find { flex: 1 1 100%; }
  .order { flex: 1 1 100%; }
}
</style>
