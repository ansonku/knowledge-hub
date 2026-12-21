<script setup lang="ts">
// Links from the link books, above the documents a search found. Nothing at all when there are none.
import { ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { api } from '../../api'
import HighlightText from '../../HighlightText.vue'
import { searchTerms } from '../../searchTerms'
import { useLinkBooks } from '../../stores/linkbooks'
import UiIcon from '../components/UiIcon.vue'
import { safeUrl, type PlacedLink } from './links'

/** `category`: only the books in this collection and below it. */
const props = defineProps<{ query: string; category?: string }>()
const linkBooks = useLinkBooks()
const FEW = 5
const items = ref<PlacedLink[]>([])
const count = ref(0)
const all = ref(false)
const terms = ref<string[]>([])
let request = 0
watch([() => props.query, () => props.category], async ([query, category]) => {
  const current = ++request
  try {
    const found = await api<{ count: number; results: PlacedLink[] }>(`/api/linkbooks/search/?${new URLSearchParams({ q: query, category: category ?? '' })}`)
    if (current !== request) return
    items.value = found.results
    count.value = found.count
    terms.value = searchTerms(query)
  } catch {
    if (current === request) items.value = []
  }
  all.value = false
}, { immediate: true })
const statusLabel = (item: PlacedLink) => item.status === 'active' ? '' : linkBooks.statuses.find(row => row.value === item.status)?.label
</script>

<template>
  <section v-if="items.length" class="found" aria-labelledby="found-links">
    <h2 id="found-links">連結 <span>{{ count }} 個</span></h2>
    <ul>
      <li v-for="item in all ? items : items.slice(0, FEW)" :key="item.id">
        <span class="mark"><UiIcon name="link" :size="17" /></span>
        <div class="text">
          <a :href="safeUrl(item.url)" target="_blank" rel="noopener noreferrer"><HighlightText :text="item.title" :terms="terms" /><UiIcon name="external" :size="14" /><span class="ui-visually-hidden">（在新分頁打開）</span></a>
          <span v-if="statusLabel(item)" class="status">{{ statusLabel(item) }}</span>
          <p><template v-if="item.purpose"><HighlightText :text="item.purpose" :terms="terms" />，</template>在<RouterLink :to="{ name: 'app-document', params: { id: item.document }, query: { link: item.id } }">「<HighlightText :text="item.book" :terms="terms" />」</RouterLink></p>
        </div>
      </li>
    </ul>
    <button v-if="!all && items.length > FEW" type="button" class="more" @click="all = true">再顯示 {{ items.length - FEW }} 個</button>
    <p v-else-if="count > items.length" class="note">只列出最符合的 {{ items.length }} 個，多打幾個字可以找得更準。</p>
  </section>
</template>

<style scoped>
.found { overflow: hidden; margin-bottom: var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); }
h2 { margin: 0; padding: var(--ui-space-3) var(--ui-space-4); border-bottom: 1px solid var(--ui-border); background: var(--ui-bg-subtle); font-size: var(--ui-text-md); font-weight: 600; }
h2 span { margin-left: var(--ui-space-1); color: var(--ui-text-muted); font-weight: 400; }
ul { margin: 0; padding: 0; list-style: none; }
li { display: flex; align-items: center; gap: var(--ui-space-3); padding: var(--ui-space-3) var(--ui-space-4); }
li + li { border-top: 1px solid var(--ui-border-subtle); }
.mark { flex: none; display: grid; place-items: center; width: 2.25rem; height: 2rem; border-radius: var(--ui-radius-md); background: var(--ui-col-teal-bg); color: var(--ui-col-teal-fg); }
.text { min-width: 0; overflow-wrap: anywhere; }
.text > a { color: var(--ui-accent); font-weight: 600; text-decoration: none; }
.text > a:hover { text-decoration: underline; text-underline-offset: .18em; }
.text > a :deep(svg) { margin-left: .4rem; vertical-align: -.1em; }
.status { margin-left: var(--ui-space-2); padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-sm); background: var(--ui-bg-muted); color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
p { margin: 2px 0 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
p a { color: inherit; }
.more { display: block; width: 100%; min-height: var(--ui-target); border: 0; border-top: 1px solid var(--ui-border-subtle); background: none; color: var(--ui-accent); font: inherit; font-weight: 600; cursor: pointer; }
.more:hover { background: var(--ui-bg-subtle); }
.note { padding: 0 var(--ui-space-4) var(--ui-space-3); }
</style>
