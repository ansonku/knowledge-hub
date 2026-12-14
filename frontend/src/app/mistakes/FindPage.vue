<script setup lang="ts">
// 找錯題: questions from every notebook, the most important first. The choices live in the address.
import Button from 'primevue/button'
import Message from 'primevue/message'
import Select from 'primevue/select'
import Skeleton from 'primevue/skeleton'
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter, type LocationQueryRaw } from 'vue-router'
import { api, ApiError } from '../../api'
import { useMistakes } from '../../stores/mistakes'
import { useSession } from '../../stores/session'
import { useSite } from '../../stores/site'
import { useTaxonomy } from '../../stores/taxonomy'
import UiIcon from '../components/UiIcon.vue'
import LearnedCheck from './LearnedCheck.vue'
import { problemOf, type MistakeItem } from './mistakes'
import QuestionPhoto from './QuestionPhoto.vue'
import { useItemChanges, type Part } from './saving'
import StarRating from './StarRating.vue'

type Found = MistakeItem & { title: string; category: string | null; category_name: string | null }
type FoundPage = { count: number; page: number; page_size: number; results: Found[] }

const route = useRoute()
const router = useRouter()
const mistakes = useMistakes()
const session = useSession()
const taxonomy = useTaxonomy()
const { change } = useItemChanges()
useSite().setTitle('找錯題')
void mistakes.load()

const text = (key: string) => typeof route.query[key] === 'string' ? route.query[key] as string : ''
const category = computed(() => text('category'))
const stars = computed(() => ['3', '4', '5'].includes(text('stars')) ? Number(text('stars')) : 0)
const reason = computed(() => text('reason'))
const words = computed(() => text('q'))
/** Questions already learned are left out unless asked for: this page is for what to practise next. */
const withLearned = computed(() => text('learned') === '1')
const starChoices = [{ value: 0, label: '不限' }, { value: 3, label: '三星以上' }, { value: 4, label: '四星以上' }, { value: 5, label: '五星' }]

function setQuery(patch: LocationQueryRaw) {
  const query: LocationQueryRaw = { ...route.query, ...patch }
  for (const key of Object.keys(query)) if (!query[key]) delete query[key]
  void router.replace({ query })
}
const typed = ref(words.value)
watch(words, value => { if (value !== typed.value.trim()) typed.value = value })
watch(typed, (value, _, onCleanup) => {
  const timer = setTimeout(() => { if (value.trim() !== words.value) setQuery({ q: value.trim() }) }, 300)
  onCleanup(() => clearTimeout(timer))
})
const filtered = computed(() => Boolean(category.value || stars.value || reason.value || words.value || withLearned.value))
function clear() {
  typed.value = ''
  void router.replace({ query: {} })
}

// ---- Results --------------------------------------------------------------------------------------------------
const rows = ref<Found[]>([])
const count = ref(0)
const loading = ref(true)
const more = ref(false)
const error = ref('')
let request = 0
let next = 1
let last = 1
// A question ticked or starred here keeps its place until the choices change, but the server's pages shift:
// reading on then starts over from the first page and skips what is already shown.
let shifted = false

function read(page: number) {
  const params = new URLSearchParams({ page: String(page) })
  if (category.value) params.set('category', category.value)
  if (stars.value) params.set('stars', String(stars.value))
  if (reason.value) params.set('reason', reason.value)
  if (words.value) params.set('q', words.value)
  if (!withLearned.value) params.set('unlearned', 'true')
  return api<FoundPage>(`/api/mistakes/find/?${params}`)
}
const problem = (cause: unknown) => cause instanceof ApiError && cause.status === 404 ? '錯題本目前沒有開放，請管理員打開。' : problemOf(cause)

async function load() {
  const current = ++request
  loading.value = true
  error.value = ''
  more.value = false
  try {
    const data = await read(1)
    if (current !== request) return
    rows.value = data.results
    count.value = data.count
    next = 2
    last = Math.ceil(data.count / data.page_size)
    shifted = false
  } catch (cause) {
    if (current === request) error.value = problem(cause)
  } finally {
    if (current === request) loading.value = false
  }
}
const exhausted = ref(false)
async function loadMore() {
  const current = request
  more.value = true
  try {
    if (shifted) { next = 1; shifted = false }
    let added = 0
    while (!added) {
      const data = await read(next)
      if (current !== request) return
      next++
      last = Math.ceil(data.count / data.page_size)
      const known = new Set(rows.value.map(row => row.id))
      const fresh = data.results.filter(row => !known.has(row.id))
      rows.value.push(...fresh)
      added = fresh.length
      if (next > last) break
    }
    exhausted.value = next > last && !shifted
  } catch (cause) {
    if (current === request) error.value = problem(cause)
  } finally {
    if (current === request) more.value = false
  }
}
watch([category, stars, reason, words, withLearned], () => { exhausted.value = false; void load() }, { immediate: true })
const hasMore = computed(() => !exhausted.value && rows.value.length < count.value)
function mark(row: Found, part: Part) {
  shifted = true
  change(row, part)
}
const place = (row: Found) => taxonomy.pathLabel(row.category)
</script>

<template>
  <div class="page">
    <header>
      <h1>找錯題</h1>
      <p class="lead">從全部的錯題本裡挑出要複習的題目，重要的排在前面。</p>
    </header>

    <section class="filters" role="search" aria-label="篩選錯題">
      <div class="field wide">
        <label for="find-words">文字</label>
        <div class="search"><UiIcon name="search" :size="16" /><input id="find-words" v-model="typed" type="search" maxlength="240" placeholder="筆記或錯題本的標題"></div>
      </div>
      <div class="field">
        <label for="find-category">集合</label>
        <Select input-id="find-category" :model-value="category || null" :options="taxonomy.categoryOptions" option-label="name" option-value="id" show-clear filter
          placeholder="全部" fluid @update:model-value="value => setQuery({ category: value ?? '' })" />
      </div>
      <div class="field">
        <span id="find-stars" class="label">重要性</span>
        <div class="chips" role="group" aria-labelledby="find-stars">
          <button v-for="choice in starChoices" :key="choice.value" type="button" class="chip" :class="{ on: stars === choice.value }" :aria-pressed="stars === choice.value"
            @click="setQuery({ stars: choice.value ? String(choice.value) : '' })">{{ choice.label }}</button>
        </div>
      </div>
      <div class="field">
        <label for="find-reason">為什麼錯</label>
        <Select input-id="find-reason" :model-value="reason || null" :options="mistakes.reasons" option-label="label" option-value="value" show-clear placeholder="不限" fluid
          @update:model-value="value => setQuery({ reason: value ?? '' })" />
      </div>
      <label class="check"><input type="checkbox" :checked="!withLearned" @change="setQuery({ learned: ($event.target as HTMLInputElement).checked ? '' : '1' })">只看還沒學會的</label>
    </section>

    <Message v-if="error" severity="error">{{ error }} <Button label="重試" size="small" text @click="load" /></Message>
    <div v-else-if="loading && !rows.length" class="results"><Skeleton v-for="index in 3" :key="index" height="20rem" border-radius="12px" /></div>
    <template v-else>
      <p class="count" aria-live="polite">找到 {{ count }} 題<Button v-if="filtered" label="清除條件" size="small" text @click="clear" /></p>
      <ul v-if="rows.length" class="results" :class="{ stale: loading }">
        <li v-for="row in rows" :key="row.id" class="card">
          <RouterLink :to="{ name: 'app-question', params: { id: row.document, item: row.id } }" class="photo" tabindex="-1" aria-hidden="true">
            <QuestionPhoto :item="row" :tall="13" sizes="(max-width: 640px) 92vw, 400px" />
          </RouterLink>
          <StarRating :model-value="row.stars" :label="`${row.title}第 ${row.number} 題的重要性`" :editable="session.canEdit" @update:model-value="value => mark(row, { stars: value })" />
          <p><b>為什麼錯</b>　<span :class="{ muted: !row.reason }">{{ mistakes.reasonLabel(row.reason) || '還沒選' }}</span></p>
          <p v-if="row.note" class="note">{{ row.note }}</p>
          <p class="muted">{{ place(row) }}<br>{{ row.title }}，第 {{ row.number }} 題</p>
          <div class="foot">
            <LearnedCheck :learned="row.learned" :label="`${row.title}第 ${row.number} 題學會了`" @change="learned => mark(row, { learned })" />
            <RouterLink :to="{ name: 'app-question', params: { id: row.document, item: row.id } }" class="open" :aria-label="`打開${row.title}第 ${row.number} 題`">打開這題</RouterLink>
          </div>
        </li>
      </ul>
      <p v-else class="none">{{ filtered ? '沒有符合的題目。' : '沒有還沒學會的題目。' }}</p>
      <Button v-if="rows.length && hasMore" class="more" label="看更多" severity="secondary" outlined :loading="more" @click="loadMore" />
    </template>
  </div>
</template>

<style scoped>
.page { box-sizing: border-box; display: grid; grid-template-columns: minmax(0, 1fr); align-content: start; gap: var(--ui-space-4); max-width: 100rem; padding: var(--ui-space-6) var(--ui-gutter) var(--ui-space-7); }
h1 { margin: 0; font-size: var(--ui-text-title); line-height: var(--ui-leading-tight); }
.lead { margin: var(--ui-space-1) 0 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.filters { display: flex; flex-wrap: wrap; align-items: flex-end; gap: var(--ui-space-4); padding: var(--ui-space-4) var(--ui-space-5); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); }
.field { flex: 0 1 12rem; min-width: 0; display: grid; gap: var(--ui-space-2); }
.field:has(.chips) { flex: 0 0 auto; max-width: 100%; }
.field.wide { flex: 1 1 14rem; }
.field label, .label { font-size: var(--ui-text-sm); font-weight: 600; }
.search { display: flex; align-items: center; gap: var(--ui-space-2); box-sizing: border-box; min-height: 2.5rem; padding: 0 var(--ui-space-3); border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); color: var(--ui-text-muted); }
.search:focus-within { border-color: var(--ui-accent); box-shadow: var(--ui-focus-ring); }
.search input { flex: 1; min-width: 0; border: 0; outline: none; background: transparent; color: var(--ui-text); font: inherit; }
.search input:focus-visible { box-shadow: none; }
.chips { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.chip { min-height: 2.5rem; padding: 0 var(--ui-space-3); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text-secondary); font: inherit; cursor: pointer; }
.chip.on { border-color: var(--ui-accent); background: var(--ui-accent-soft); color: var(--ui-accent-on-soft); font-weight: 600; }
.check { display: inline-flex; align-items: center; gap: var(--ui-space-2); min-height: 2.5rem; cursor: pointer; }
.check input { width: 1.25rem; height: 1.25rem; margin: 0; accent-color: var(--ui-accent); }
.count { display: flex; align-items: center; gap: var(--ui-space-2); min-height: 2.25rem; margin: 0; color: var(--ui-text-muted); }
.results { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 18rem), 1fr)); gap: var(--ui-space-4); margin: 0; padding: 0; list-style: none; }
.stale { opacity: .6; }
.card { box-sizing: border-box; min-width: 0; display: flex; flex-direction: column; gap: var(--ui-space-2); padding: var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); }
.photo { display: grid; place-items: center; height: 13rem; overflow: hidden; border-radius: var(--ui-radius-md); background: var(--ui-bg-muted); }
.photo > * { justify-self: center; }
.card p { margin: 0; font-size: var(--ui-text-sm); line-height: 1.6; overflow-wrap: anywhere; }
.note { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow: hidden; white-space: pre-line; }
.muted { color: var(--ui-text-muted); }
.foot { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--ui-space-2); margin-top: auto; }
.open { display: inline-flex; align-items: center; min-height: 2.5rem; padding: 0 var(--ui-space-4); border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); color: var(--ui-text-secondary); font-weight: 500; text-decoration: none; }
.open:hover { background: var(--ui-bg-subtle); }
.none { margin: 0; padding: var(--ui-space-6); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); color: var(--ui-text-muted); text-align: center; }
.more { justify-self: center; }
@media (max-width: 640px) {
  .filters { padding: var(--ui-space-4); }
  .field, .field.wide, .field:has(.chips) { flex: 1 1 100%; }
  .chip, .open, .check, .search { min-height: var(--ui-target); }
  .search input { font-size: 1rem; }
}
</style>
