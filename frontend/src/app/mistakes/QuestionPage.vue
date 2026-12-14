<script setup lang="ts">
// One question, large: the photo (enlarge, turn, replace) beside its stars, reason, note and, later, AI 分析.
import Button from 'primevue/button'
import Message from 'primevue/message'
import Skeleton from 'primevue/skeleton'
import { useToast } from 'primevue/usetoast'
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { api, ApiError, upload } from '../../api'
import { overLimit } from '../../fileLimits'
import { useMistakes } from '../../stores/mistakes'
import { useSession } from '../../stores/session'
import { useSite } from '../../stores/site'
import { useTaxonomy } from '../../stores/taxonomy'
import UiIcon from '../components/UiIcon.vue'
import { shortDate } from '../types'
import LearnedCheck from './LearnedCheck.vue'
import { enlarge, PHOTO_TYPES, photoProblem, problemOf, type MistakeItem, type Notebook } from './mistakes'
import QuestionFields from './QuestionFields.vue'
import QuestionPhoto from './QuestionPhoto.vue'
import { useItemChanges } from './saving'
import StarRating from './StarRating.vue'

const route = useRoute()
const router = useRouter()
const mistakes = useMistakes()
const session = useSession()
const site = useSite()
const taxonomy = useTaxonomy()
const toast = useToast()
const { change, noted, failed } = useItemChanges()

const book = ref<Notebook>()
const error = ref('')
const bookId = computed(() => String(route.params.id))
const item = computed(() => book.value?.items.find(row => row.id === route.params.item))
const index = computed(() => item.value ? book.value!.items.indexOf(item.value) : -1)
const previous = computed(() => index.value > 0 ? book.value!.items[index.value - 1] : undefined)
const following = computed(() => index.value >= 0 ? book.value!.items[index.value + 1] : undefined)

async function load() {
  const id = bookId.value
  error.value = ''
  book.value = undefined
  try {
    const [found] = await Promise.all([api<Notebook>(`/api/mistakes/books/${encodeURIComponent(id)}/`), mistakes.load()])
    if (id === bookId.value) book.value = found
  } catch (cause) {
    if (id === bookId.value) error.value = cause instanceof ApiError && cause.status === 404 ? '找不到這份錯題本，可能已移入回收桶。' : problemOf(cause)
  }
}
watch(bookId, load, { immediate: true })
watch([item, book], () => {
  site.setTitle(item.value ? `第 ${item.value.number} 題 · ${book.value!.document.title}` : '錯題')
}, { immediate: true })

// Going to the next question replaces this one in the history, so 回… leads where the reader came from.
const go = (to: MistakeItem) => router.replace({ name: 'app-question', params: { id: bookId.value, item: to.id } })
const cameFrom = String(window.history.state?.back ?? '')
const fromFind = cameFrom === '/app/mistakes/' || cameFrom.startsWith('/app/mistakes/?')
const bookRoute = computed(() => ({ name: 'app-document', params: { id: bookId.value }, hash: item.value ? `#q-${item.value.id}` : '' }))
const leave = () => fromFind ? router.back() : router.push(bookRoute.value)

// ---- The photo ------------------------------------------------------------------------------------------------
const chooser = ref<HTMLInputElement>()
const progress = ref<number>()
function turn() {
  if (item.value) change(item.value, { rotation: (item.value.rotation + 90) % 360 as MistakeItem['rotation'] })
}
async function replace(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  const target = item.value
  input.value = ''
  if (!file || !target || progress.value !== undefined) return
  const problem = photoProblem(file) || overLimit('image', file.size, session.limits)
  if (problem) { toast.add({ severity: 'error', summary: '不能用這張照片', detail: problem, life: 8000 }); return }
  const form = new FormData()
  form.append('file', file)
  progress.value = 0
  try {
    const saved = await upload<MistakeItem>(`/api/mistakes/items/${target.id}/photo/`, form, percent => { progress.value = percent })
    Object.assign(target, { image: saved.image, rotation: saved.rotation })
    toast.add({ severity: 'success', summary: '已換照片', detail: '星號和筆記都還在。', life: 3000 })
  } catch (cause) {
    failed('照片沒有換成功', cause)
  } finally {
    progress.value = undefined
  }
}
/** The arrows go through the whole notebook; closing leads to the question seen last. */
async function open(target: MistakeItem) {
  const id = bookId.value
  try {
    const last = await enlarge(book.value!.items, target, site.lightboxLook)
    if (last && last !== target && id === bookId.value && item.value === target) void go(last)
  } catch (cause) {
    failed('無法放大照片', cause)
  }
}
</script>

<template>
  <div class="page">
    <header class="head">
      <div class="titles">
        <nav v-if="book" class="crumbs" aria-label="目前位置">
          <span>{{ taxonomy.pathLabel(book.document.category) }}</span><span aria-hidden="true">›</span>
          <RouterLink :to="bookRoute">{{ book.document.title }}</RouterLink>
        </nav>
        <h1>{{ item ? `第 ${item.number} 題` : '錯題' }}</h1>
        <p v-if="item" class="lead">共 {{ book!.items.length }} 題，{{ shortDate(item.created_at) }} 加入</p>
      </div>
      <div class="actions">
        <Button severity="secondary" outlined class="with-icon" @click="leave">
          <UiIcon name="chevronLeft" :size="16" /><span>{{ fromFind ? '回找錯題' : '回錯題本' }}</span>
        </Button>
        <template v-if="item">
          <Button label="前一題" severity="secondary" outlined :disabled="!previous" @click="previous && go(previous)" />
          <Button label="後一題" severity="secondary" outlined :disabled="!following" @click="following && go(following)" />
        </template>
      </div>
    </header>

    <Message v-if="error" severity="error">{{ error }} <Button label="重試" size="small" text @click="load" /></Message>
    <div v-else-if="!book" class="columns"><Skeleton height="24rem" border-radius="12px" /><Skeleton height="24rem" border-radius="12px" /></div>
    <p v-else-if="!item" class="none">找不到這一題，可能已經被移除了。</p>
    <div v-else class="columns">
      <section class="card" aria-label="題目照片">
        <button type="button" class="photo" :aria-label="`放大第 ${item.number} 題的照片`" @click="open(item)">
          <QuestionPhoto :key="item.image.id" :item="item" :tall="44" sizes="(max-width: 900px) 92vw, 800px" />
        </button>
        <div class="photo-actions">
          <Button label="放大" severity="secondary" outlined @click="open(item)" />
          <template v-if="session.canEdit">
            <Button label="旋轉" severity="secondary" outlined @click="turn" />
            <Button :label="progress === undefined ? '換照片' : `上傳中 ${progress}%`" severity="secondary" outlined :disabled="progress !== undefined" @click="chooser?.click()" />
            <input ref="chooser" type="file" :accept="PHOTO_TYPES" hidden @change="replace">
          </template>
        </div>
      </section>
      <div class="side">
        <section class="card" aria-label="複習紀錄">
          <div class="marks">
            <StarRating :model-value="item.stars" :label="`第 ${item.number} 題的重要性`" :editable="session.canEdit" @update:model-value="stars => change(item!, { stars })" />
            <LearnedCheck :learned="item.learned" :label="`第 ${item.number} 題學會了`" @change="learned => change(item!, { learned })" />
          </div>
          <QuestionFields :item="item" :editable="session.canEdit" @reason="reason => change(item!, { reason })" @noted="saved => noted(item!, saved)" />
        </section>
        <section class="card">
          <h2>AI 分析</h2>
          <p class="muted">還沒有分析。</p>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.page { box-sizing: border-box; display: grid; grid-template-columns: minmax(0, 1fr); align-content: start; gap: var(--ui-space-5); max-width: 100rem; padding: var(--ui-space-6) var(--ui-gutter) var(--ui-space-7); }
.head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: var(--ui-space-4); }
.titles { min-width: 0; }
.crumbs { display: flex; flex-wrap: wrap; gap: .375rem; margin-bottom: var(--ui-space-1); color: var(--ui-text-muted); font-size: var(--ui-text-sm); overflow-wrap: anywhere; }
.crumbs a { color: inherit; }
h1 { margin: 0; font-size: var(--ui-text-title); line-height: var(--ui-leading-tight); }
.lead { margin: var(--ui-space-1) 0 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.actions { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.with-icon { gap: var(--ui-space-1); }
.columns { display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); align-items: start; gap: var(--ui-space-5); }
.side { display: grid; gap: var(--ui-space-5); }
.card { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-4); padding: var(--ui-space-5); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); }
.photo { display: grid; justify-items: center; width: 100%; padding: 0; overflow: hidden; border: 1px solid var(--ui-border-subtle); border-radius: var(--ui-radius-md); background: var(--ui-bg-muted); cursor: zoom-in; }
.photo-actions { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.marks { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--ui-space-1) var(--ui-space-4); }
h2 { margin: 0; font-size: 1.0625rem; }
.muted { margin: 0; color: var(--ui-text-muted); }
.none { margin: 0; padding: var(--ui-space-6); color: var(--ui-text-muted); text-align: center; }
@media (max-width: 1000px) { .columns { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 640px) {
  .page { padding-top: var(--ui-space-5); gap: var(--ui-space-4); }
  .card { padding: var(--ui-space-4); }
  .actions { width: 100%; }
  .actions :deep(.p-button) { flex: 1; min-height: var(--ui-target); justify-content: center; white-space: nowrap; }
  .photo-actions :deep(.p-button) { min-height: var(--ui-target); }
}
</style>
