<script setup lang="ts">
// Where a search found a PDF: the best pages first, and on request every page with the words, in the order of the file.
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { api } from '../../api'
import HighlightText from '../../HighlightText.vue'
import { markedTerms } from '../../pdf/page'
import type { SearchMatches } from '../../searchTerms'

type Found = { page: number; snippet: string }
const props = defineProps<{ id: string; title: string; terms: string[]; matches: SearchMatches }>()
const total = computed(() => props.matches.page_total ?? 0)
const best = computed<Found[]>(() => props.matches.snippets.map((snippet, index) => ({ snippet, page: props.matches.pages?.[index] ?? 1 })))
/** More pages than the best ones shown. */
const more = computed(() => total.value > new Set(best.value.map(item => item.page)).size)
const marked = computed(() => markedTerms('pdf', props.terms))

const open = ref(false)
const all = ref<Found[]>([])
const count = ref(0)
const loading = ref(false)
const failed = ref(false)
let run = 0
const shown = computed(() => (open.value && all.value.length ? all.value : best.value))

async function load() {
  const mine = ++run
  loading.value = true
  failed.value = false
  try {
    const query = new URLSearchParams({ q: props.terms.join(' '), page: String(Math.floor(all.value.length / 20) + 1) })
    const part = await api<{ count: number; results: Found[] }>(`/api/documents/${encodeURIComponent(props.id)}/pages/?${query}`)
    if (mine !== run) return
    all.value = [...all.value, ...part.results]
    count.value = part.count
  } catch {
    if (mine === run) failed.value = true
  } finally {
    if (mine === run) loading.value = false
  }
}
function toggle() {
  open.value = !open.value
  if (open.value && !all.value.length) void load()
}
// Another search, or the same one read again.
watch(() => props.matches, () => {
  run++
  open.value = loading.value = failed.value = false
  all.value = []
})
</script>

<template>
  <ul v-if="shown.length" class="found" :class="{ open }">
    <li v-for="(item, index) in shown" :key="`${item.page}-${index}`">
      <RouterLink :to="{ name: 'app-document', params: { id }, query: { page: String(item.page), hl: terms.join(' ') } }" class="doc-page">第 {{ item.page.toLocaleString() }} 頁</RouterLink>
      <HighlightText :text="item.snippet" :terms="marked" />
    </li>
  </ul>
  <p v-if="more" class="more">
    <button type="button" :aria-expanded="open" :aria-label="`${open ? '收合' : '展開'}「${title}」符合的頁`" @click="toggle">共 {{ total.toLocaleString() }} 頁符合，{{ open ? '收合' : '展開全部' }}</button>
    <span v-if="loading" role="status">正在載入…</span>
    <span v-else-if="failed" role="alert">無法載入。<button type="button" @click="load">重試</button></span>
    <button v-else-if="open && all.length < count" type="button" @click="load">再顯示 {{ Math.min(20, count - all.length) }} 頁（還有 {{ (count - all.length).toLocaleString() }} 頁）</button>
  </p>
</template>

<style scoped>
.found { margin: 2px 0 0; padding: 0; list-style: none; color: var(--ui-text-secondary); font-size: var(--ui-text-sm); line-height: 1.55; overflow-wrap: anywhere; }
.found.open { max-height: 24rem; overflow-y: auto; }
.found li + li { margin-top: 2px; }
.doc-page { margin-right: .375rem; color: var(--ui-accent); font-weight: 600; white-space: nowrap; }
.more { display: flex; flex-wrap: wrap; gap: .125rem var(--ui-space-3); margin: 2px 0 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.more button { padding: .125rem 0; border: 0; background: none; color: var(--ui-accent); font: inherit; cursor: pointer; }
.more button:hover { text-decoration: underline; text-underline-offset: .18em; }
@media (pointer: coarse) { .more button { min-height: 2.25rem; } }
</style>
