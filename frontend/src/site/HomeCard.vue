<script setup lang="ts">
// The large article card of the portal home page and its lists: cover (or a band in the collection's colour), tags, title, excerpt.
// Featured cards are tinted and carry a star instead of the date; popular cards carry their rank on the cover.
import { computed } from 'vue'
import { RouterLink, type RouteLocationRaw } from 'vue-router'
import { coverAspect } from '../coverFit'
import UiIcon from '../app/components/UiIcon.vue'
import { markedTerms } from '../pdf/page'
import HighlightText from '../HighlightText.vue'
import AlbumThumb from './AlbumThumb.vue'
import { cardDate, collectionStyle, colorClass, publicDate, type PublicCard } from './public'

const props = defineProps<{ card: PublicCard; to: RouteLocationRaw; member?: boolean; featured?: boolean; rank?: number; terms?: string[] }>()
const marked = computed(() => markedTerms(props.card.format, props.terms ?? []))
const path = computed(() => props.card.path.map(item => item.name).join(' › '))
// Featured and popular come from the public lists, which carry no `public` flag: everything there is public.
const isPublic = computed(() => props.card.public ?? true)
</script>

<template>
  <RouterLink :to="to" class="card" :class="{ featured }" :style="collectionStyle(card.collection)">
    <span class="card-top">
      <AlbumThumb v-if="card.cover?.url" :cover="card.cover" variant="wide" />
      <span v-else class="card-band" :style="{ aspectRatio: coverAspect }" aria-hidden="true" />
      <span v-if="rank" class="rank" :aria-label="`第 ${rank} 名`">{{ rank }}</span>
    </span>
    <span class="card-meta">
      <UiIcon v-if="featured" name="star" :size="15" filled class="star" aria-label="精選" />
      <span v-if="card.path.length" class="tag" :class="colorClass(card.collection)">{{ path }}</span>
      <span v-if="member" class="visibility" :class="{ public: isPublic }">{{ isPublic ? '公開' : '內部' }}</span>
      <time v-if="!featured" :datetime="cardDate(card)">{{ publicDate(cardDate(card)) }}</time>
      <span v-if="card.questions !== undefined" class="notebook">錯題本</span>
      <span v-else-if="card.page_count">{{ card.page_count.toLocaleString() }} 頁</span>
      <span v-else>約 {{ card.reading_minutes }} 分鐘</span>
    </span>
    <span class="card-title"><HighlightText :text="card.title" :terms="terms ?? []" /></span>
    <!-- P16b: a search shows where each result matched instead of its opening lines. -->
    <span v-if="card.matches?.snippets.length" class="card-excerpt">
      <template v-for="(piece, index) in card.matches.snippets" :key="index"><b v-if="card.matches.pages?.[index]" class="card-page">第 {{ card.matches.pages[index].toLocaleString() }} 頁</b><HighlightText :text="piece" :terms="marked" /><br v-if="index < card.matches.snippets.length - 1"></template>
    </span>
    <span v-else-if="card.excerpt" class="card-excerpt">{{ card.excerpt }}</span>
    <span v-if="(card.matches?.page_total ?? 0) > 1" class="card-total">共 {{ card.matches!.page_total!.toLocaleString() }} 頁符合</span>
  </RouterLink>
</template>

<style scoped>
.card-total { color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.card-page { margin-right: .375rem; color: var(--ui-text); font-weight: 600; white-space: nowrap; }
.card { display: flex; flex-direction: column; gap: .625rem; overflow: hidden; padding: 0 1.375rem 1.25rem; border: 1px solid var(--ui-border); border-radius: .875rem; background: var(--ui-bg-surface); color: var(--ui-text); text-decoration: none; transition: border-color .15s, box-shadow .15s; }
.card:hover { border-color: var(--ui-border-strong); box-shadow: var(--ui-shadow-sm); }
.card:hover .card-title { color: var(--ui-accent); }
.card.featured { background: var(--ui-accent-soft); border-color: color-mix(in srgb, var(--ui-accent) 25%, var(--ui-border)); }
/* The cover runs to the card's edges above the padded text. */
.card-top { position: relative; display: block; margin: 0 -1.375rem .375rem; }
/* Decision 39: a card without a cover gets a plain band in the cover's shape and its collection's colour, so a row of cards lines up. */
.card-band { display: block;
  background: linear-gradient(135deg, var(--col-bg, var(--ui-col-gray-bg)) 0%, color-mix(in srgb, var(--col-fg, var(--ui-col-gray-fg)) 22%, var(--col-bg, var(--ui-col-gray-bg))) 100%); }
.rank { position: absolute; left: .875rem; top: .875rem; display: grid; place-items: center; width: 2.25rem; height: 2.25rem; border-radius: 50%; background: var(--ui-bg-surface); color: var(--ui-text); font-size: 1.0625rem; font-weight: 700; font-variant-numeric: tabular-nums; box-shadow: 0 1px 4px rgb(0 0 0 / .3); }
.card-meta { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2); color: var(--ui-text-muted); font-size: var(--ui-text-xs); }
.star { color: #d99a00; }
.tag { padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-sm); font-weight: 600; }
.visibility { padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-sm); background: var(--ui-private-bg); color: var(--ui-private-text); font-weight: 600; }
.visibility.public { background: var(--ui-public-bg); color: var(--ui-public-text); }
.notebook { padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-sm); background: var(--ui-col-amber-bg); color: var(--ui-col-amber-fg); font-weight: 600; }
.card-title { font-size: 1.0625rem; font-weight: 700; line-height: 1.4; overflow-wrap: anywhere; }
.card-excerpt { color: var(--ui-text-secondary); font-size: .90625rem; line-height: 1.7; overflow-wrap: anywhere; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; line-clamp: 3; overflow: hidden; }
</style>
