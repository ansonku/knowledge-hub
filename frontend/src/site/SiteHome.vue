<script setup lang="ts">
import Skeleton from 'primevue/skeleton'
import CoverPicture from '../CoverPicture.vue'
import HomeCard from './HomeCard.vue'
import { resultQuery } from '../pdf/page'
import { searchTerms } from '../searchTerms'
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter, type LocationQueryRaw } from 'vue-router'
import UiIcon from '../app/components/UiIcon.vue'
import { useSite } from '../stores/site'
import {
  collectionStyle, colorClass, markOf, portalMode, portals, publicApi, shortPublicDate, usePublicNav,
  type PublicCard, type PublicCardPage,
} from './public'
import { KIND_FILTERS, WORDS, countLine, kindCounts, usePortalWords, type KindFilter } from './wording'

const route = useRoute()
const router = useRouter()
const site = useSite()
const mode = portalMode(route)
const names = portals[mode]
const member = mode === 'member'
const portal = usePublicNav(mode)
const { words, eyebrow } = usePortalWords(mode)

const queryText = (key: string) => typeof route.query[key] === 'string' ? route.query[key] as string : ''
const keywords = computed(() => queryText('q').trim())
const terms = computed(() => searchTerms(keywords.value))
const collection = computed(() => queryText('collection'))
const showAll = computed(() => queryText('view') === 'all')
const page = computed(() => Math.max(1, Number.parseInt(queryText('page') || '1', 10) || 1))
/** Articles only or albums only; empty for both. */
const kindFilter = computed(() => (KIND_FILTERS as string[]).includes(queryText('kind')) ? queryText('kind') as KindFilter : '')
/** Overview (featured, latest, popular) unless the reader searched, picked a collection or asked for every article. */
const listing = computed(() => Boolean(keywords.value || collection.value || showAll.value || kindFilter.value))
/** Words for a list: the filter's kind, the member portal's 文件, or the public site's words. */
const listWords = computed(() => kindFilter.value ? WORDS[kindFilter.value] : member ? { noun: '文件', measure: '篇', eyebrow: '' } : words.value)
/** Featured and popular hold public articles on both portals; the member portal keeps calling them 文章. */
const publicNoun = computed(() => member ? '文章' : words.value.noun)
const counts = computed(() => kindCounts(portal.nav.value))
/** Both kinds published (or readable): cards say which is which and lists can be narrowed. */
const bothKinds = computed(() => counts.value.articles > 0 && counts.value.albums > 0)

function setQuery(patch: Record<string, string | number | undefined>) {
  const query: LocationQueryRaw = { ...route.query, page: undefined, ...patch }
  for (const key of Object.keys(query)) if (query[key] === '' || query[key] === undefined || query[key] === 1) delete query[key]
  void router.replace({ query })
}

/** Page buttons: a history entry per page (Back returns to it) and the new page starts at the top. */
function goToPage(target: number) {
  const query: LocationQueryRaw = { ...route.query, page: target > 1 ? target : undefined }
  if (query.page === undefined) delete query.page
  void router.push({ query }).then(() => window.scrollTo({ top: 0 }))
}

// ---- Articles from the API (cards need excerpts) ----------------------------------------------------
const data = ref<PublicCardPage>()
const loading = ref(true)
const error = ref('')
let controller: AbortController | undefined
async function loadArticles() {
  controller?.abort()
  const request = new AbortController()
  controller = request
  loading.value = true
  error.value = ''
  const params = new URLSearchParams({ page: String(listing.value ? page.value : 1) })
  if (keywords.value) params.set('q', keywords.value)
  if (collection.value) params.set('collection', collection.value)
  if (kindFilter.value) params.set('kind', kindFilter.value)
  try {
    const result = await publicApi<PublicCardPage>(`${names.list}?${params}`, request.signal)
    if (request.signal.aborted) return
    data.value = result
    if (listing.value && result.page !== page.value) setQuery({ page: result.page })
  } catch (cause) {
    if (request.signal.aborted) return
    data.value = undefined
    error.value = (cause as { status?: number }).status === 400 ? '找不到這個集合。' : `暫時無法載入${listWords.value.noun}，請稍後再試。`
  } finally {
    if (!request.signal.aborted) loading.value = false
  }
}
watch([keywords, collection, showAll, kindFilter, page], loadArticles, { immediate: true })

const latest = computed(() => data.value?.results.slice(0, 6) ?? [])

// ---- Featured and popular: the public lists, on both home pages (the member portal shows them too) ---------------
// Featured: picked by Admins. Popular: the top three by recent public views, skipping featured; empty until
// enough articles have views. Both carry public articles only.
const featured = ref<PublicCard[]>([])
const popular = ref<PublicCard[]>([])
void publicApi<{ results: PublicCard[] }>('/api/public/featured/').then(result => { featured.value = result.results }).catch(() => { featured.value = [] })
void publicApi<{ results: PublicCard[] }>('/api/public/popular/').then(result => { popular.value = result.results }).catch(() => { popular.value = [] })

// ---- Hero: a fan of the newest covers, and the figures under the lead ---------------------------------------------
const FAN_SIZE = 4
const fan = computed(() => [...portal.nav.value.articles]
  .filter(article => article.cover?.url)
  .sort((a, b) => b.date.localeCompare(a.date))
  .slice(0, FAN_SIZE))
// A single cover does not make a fan: below two the hero keeps to its text.
const showFan = computed(() => fan.value.length >= 2)
const FAN_TILT = [-6, 3, -2, 5]
const FAN_LIFT = [10, -6, 4, -2]
const roots = computed(() => portal.childrenOf(null))
const figures = computed(() => {
  const nav = portal.nav.value
  const parts = [member ? `${nav.articles.length} 篇文件` : countLine(counts.value, words.value), `${nav.collections.length} 個集合`]
  if (portal.lastUpdated.value) parts.push(`${shortPublicDate(portal.lastUpdated.value)} 更新`)
  return parts.join('，')
})

// ---- Listing header ---------------------------------------------------------------------------------------------
const activeNode = computed(() => portal.byId(collection.value))
const activePath = computed(() => portal.pathIds(collection.value).map(id => portal.byId(id)!).filter(Boolean))
const listHeading = computed(() => {
  if (keywords.value) return `搜尋「${keywords.value}」`
  if (collection.value) return activeNode.value?.name ?? '集合'
  return member && !kindFilter.value ? '全部文件' : `全部${listWords.value.noun}`
})

watch([listHeading, listing, () => site.name], () => site.setTitle(listing.value ? listHeading.value : undefined), { immediate: true })
</script>

<template>
  <div class="home">
    <!-- Overview -->
    <template v-if="!listing">
      <section class="hero" :class="{ 'has-fan': showFan }" aria-labelledby="hero-title">
        <div class="inner hero-inner">
          <div class="hero-text">
            <span v-if="eyebrow" class="eyebrow">{{ eyebrow }}</span>
            <h1 id="hero-title">{{ site.name }}</h1>
            <p v-if="member" class="lead">團隊所有文件的閱讀入口，包含內部文件。標示「公開」的文件也會出現在公開知識站。</p>
            <p v-else-if="site.tagline" class="lead">{{ site.tagline }}</p>
            <p v-if="portal.navLoaded.value" class="figures">{{ figures }}</p>
          </div>
          <div v-if="showFan" class="fan" :aria-label="`最新${words.noun}的封面`">
            <RouterLink v-for="(article, index) in fan" :key="article.document_id" :to="{ name: names.articleRoute, params: { id: article.document_id } }"
              class="fan-item" :style="{ '--tilt': `${FAN_TILT[index]}deg`, '--lift': `${FAN_LIFT[index]}px` }">
              <CoverPicture :src="article.cover!.url!" :width="article.cover!.width" :height="article.cover!.height" :alt="article.title" />
            </RouterLink>
          </div>
        </div>
      </section>

      <!-- Narrow screens hide the side navigation behind the menu button; the top collections stay one tap away here. -->
      <nav v-if="roots.length" class="root-chips" aria-label="集合">
        <RouterLink v-for="node in roots" :key="node.id" :to="{ name: names.home, query: { collection: node.id } }" class="root-chip">
          <span class="ui-col-mark root-mark" :class="colorClass(node)" aria-hidden="true">{{ markOf(node.name) }}</span>{{ node.name }}<span class="chip-count">{{ node.total_count }}</span>
        </RouterLink>
      </nav>

      <div class="inner content">
        <section v-if="featured.length" class="block" aria-labelledby="featured-title">
          <div class="block-head">
            <h2 id="featured-title">精選{{ publicNoun }}</h2>
            <span class="block-note">管理員推薦的入門與重點{{ publicNoun }}</span>
          </div>
          <!-- The same grid as the latest articles, so both rows of cards are the same size. -->
          <div class="cards">
            <HomeCard v-for="card in featured" :key="card.document_id" :card="card" :member="member" featured
              :to="{ name: names.articleRoute, params: { id: card.document_id } }" />
          </div>
        </section>

        <section class="block" aria-labelledby="latest-title">
          <div class="block-head">
            <h2 id="latest-title">{{ member ? '最近更新' : `最新${words.noun}` }}</h2>
            <nav v-if="bothKinds" class="chips kind-links" aria-label="只看文章或相簿">
              <RouterLink :to="{ name: names.home, query: { view: 'all', kind: 'article' } }" class="chip">文章<span class="chip-count">{{ counts.articles }}</span></RouterLink>
              <RouterLink :to="{ name: names.home, query: { view: 'all', kind: 'album' } }" class="chip">相簿<span class="chip-count">{{ counts.albums }}</span></RouterLink>
            </nav>
            <RouterLink :to="{ name: names.home, query: { view: 'all' } }" class="more">{{ member ? '全部文件' : `全部${words.noun}` }} <UiIcon name="arrowRight" :size="14" /></RouterLink>
          </div>
          <p v-if="error" class="state" role="alert">{{ error }} <button type="button" class="link" @click="loadArticles">重試</button></p>
          <div v-else class="cards">
            <template v-if="loading && !data">
              <Skeleton v-for="index in 6" :key="index" height="10rem" border-radius="14px" />
            </template>
            <HomeCard v-for="card in latest" v-else :key="card.document_id" :card="card" :member="member"
              :to="{ name: names.articleRoute, params: { id: card.document_id } }" />
            <p v-if="!loading && !latest.length" class="state">{{ member ? '這裡還沒有文件。' : `這裡還沒有公開${words.noun}。` }}</p>
          </div>
        </section>

        <section v-if="popular.length" class="block" aria-labelledby="popular-title">
          <div class="block-head">
            <h2 id="popular-title">熱門{{ publicNoun }}</h2>
            <span class="block-note">{{ member ? '公開知識站最近 30 天最多人閱讀' : '最近 30 天最多人閱讀' }}</span>
          </div>
          <div class="cards">
            <HomeCard v-for="(card, index) in popular" :key="card.document_id" :card="card" :member="member" :rank="index + 1"
              :to="{ name: names.articleRoute, params: { id: card.document_id } }" />
          </div>
        </section>
      </div>
    </template>

    <!-- Listing: search, a collection, or every article -->
    <div v-else class="inner content listing">
      <header class="list-head" :style="activeNode ? collectionStyle(activeNode) : undefined">
        <nav v-if="activePath.length > 1" class="crumbs" aria-label="上層集合">
          <RouterLink :to="{ name: names.home }">首頁</RouterLink>
          <template v-for="node in activePath.slice(0, -1)" :key="node.id">
            <span aria-hidden="true">/</span>
            <RouterLink :to="{ name: names.home, query: { collection: node.id } }">{{ node.name }}</RouterLink>
          </template>
        </nav>
        <div class="list-title">
          <span v-if="activeNode" class="ui-col-mark list-mark" :class="colorClass(activeNode)" aria-hidden="true">{{ markOf(activeNode.name) }}</span>
          <h1>{{ listHeading }}</h1>
        </div>
        <p class="result-line" aria-live="polite">{{ loading && !data ? '正在載入…' : `${data?.count ?? 0} ${listWords.measure}${listWords.noun}` }}</p>
        <div v-if="bothKinds || kindFilter" class="kind-filter" role="group" aria-label="類型">
          <button type="button" class="kind" :class="{ on: !kindFilter }" :aria-pressed="!kindFilter" @click="setQuery({ kind: undefined, view: keywords || collection ? undefined : 'all' })">全部</button>
          <button v-for="kind in KIND_FILTERS" :key="kind" type="button" class="kind" :class="{ on: kindFilter === kind }" :aria-pressed="kindFilter === kind"
            @click="setQuery({ kind })">{{ WORDS[kind].noun }}</button>
        </div>
        <div v-if="activeNode && portal.childrenOf(activeNode.id).length" class="chips">
          <span class="chips-label">子集合</span>
          <RouterLink v-for="child in portal.childrenOf(activeNode.id)" :key="child.id" :to="{ name: names.home, query: { collection: child.id } }" class="chip">
            <span class="ui-col-mark chip-mark" :class="colorClass(child)" aria-hidden="true">{{ markOf(child.name) }}</span>{{ child.name }}<span class="chip-count">{{ child.total_count }}</span>
          </RouterLink>
        </div>
      </header>

      <p v-if="error" class="state" role="alert">{{ error }} <button type="button" class="link" @click="loadArticles">重試</button></p>
      <div v-else-if="loading && !data" class="cards"><Skeleton v-for="index in 6" :key="index" height="10rem" border-radius="14px" /></div>
      <div v-else-if="data?.results.length" class="cards" :class="{ stale: loading }">
        <HomeCard v-for="card in data.results" :key="card.document_id" :card="card" :member="member" :terms="terms"
          :to="{ name: names.articleRoute, params: { id: card.document_id }, query: resultQuery(card.format, terms, card.matches) }" />
      </div>
      <div v-else class="empty">
        <UiIcon name="search" :size="28" />
        <p class="empty-title">{{ keywords ? `找不到符合「${keywords}」的${listWords.noun}` : member && !kindFilter ? '這裡還沒有文件' : `這裡還沒有${member ? '' : '公開'}${listWords.noun}` }}</p>
        <RouterLink :to="{ name: names.home }" class="more">回到首頁</RouterLink>
      </div>

      <nav v-if="data && data.pages > 1" class="pager" aria-label="分頁">
        <button type="button" class="page-button" :disabled="page <= 1" @click="goToPage(page - 1)"><UiIcon name="chevronLeft" :size="16" />上一頁</button>
        <span>第 {{ data.page }} / {{ data.pages }} 頁</span>
        <button type="button" class="page-button" :disabled="page >= data.pages" @click="goToPage(page + 1)">下一頁<UiIcon name="chevronRight" :size="16" /></button>
      </nav>
    </div>
  </div>
</template>

<style scoped>
.inner { box-sizing: border-box; max-width: 85rem; margin: 0 auto; }
.hero { padding: clamp(1.75rem, 3vw, 2.5rem) clamp(1rem, 3vw, 3rem); border-bottom: 1px solid var(--ui-border-subtle); background: color-mix(in srgb, var(--ui-accent-soft) 70%, var(--ui-bg-surface)); overflow: hidden; }
.hero-inner { display: grid; align-items: center; gap: var(--ui-space-5); }
.has-fan .hero-inner { grid-template-columns: minmax(0, 1fr) minmax(0, 1.05fr); }
.hero-text { display: grid; gap: var(--ui-space-3); max-width: 40rem; }
.eyebrow { color: var(--ui-accent-on-soft); font-size: var(--ui-text-sm); font-weight: 600; letter-spacing: .02em; }
h1 { margin: 0; font-size: clamp(1.875rem, 1.3rem + 2vw, 2.75rem); line-height: 1.15; font-weight: 700; letter-spacing: -.02em; overflow-wrap: anywhere; }
.lead { margin: 0; color: var(--ui-text-secondary); font-size: 1.0625rem; line-height: 1.7; text-wrap: pretty; }
.figures { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
/* The newest covers, overlapped and slightly turned like prints on a desk; the one under the pointer straightens. */
.fan { display: flex; justify-content: center; padding: var(--ui-space-2) 0; }
.fan-item { position: relative; flex: 0 1 10rem; margin-left: -1.75rem; border: 5px solid var(--ui-bg-surface); border-radius: .75rem; overflow: hidden; background: var(--ui-bg-surface);
  box-shadow: 0 6px 18px rgb(11 26 74 / .16); transform: translateY(var(--lift)) rotate(var(--tilt)); transition: transform .2s; }
.fan-item:first-child { margin-left: 0; }
.fan-item:hover, .fan-item:focus-visible { z-index: 1; transform: translateY(calc(var(--lift) - 8px)) rotate(0deg); }
.root-chips { display: none; gap: var(--ui-space-2); overflow-x: auto; padding: var(--ui-space-3) clamp(1rem, 3vw, 3rem); border-bottom: 1px solid var(--ui-border-subtle); scrollbar-width: none; }
.root-chip { flex: none; display: inline-flex; align-items: center; gap: var(--ui-space-2); min-height: 2.75rem; padding: 0 .875rem 0 .625rem; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-pill); color: var(--ui-text); font-weight: 600; text-decoration: none; white-space: nowrap; }
.root-chip:hover { border-color: var(--ui-border-strong); }
.root-mark { width: 1.5rem; height: 1.5rem; border-radius: .375rem; font-size: .75rem; }

.content { width: 100%; padding: clamp(1.5rem, 3vw, 2.5rem) clamp(1rem, 3vw, 3rem) clamp(2.5rem, 5vw, 4rem); display: grid; gap: clamp(2rem, 4vw, 3rem); align-content: start; }
.block { display: grid; gap: var(--ui-space-4); }
.block-head { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: var(--ui-space-3); }
h2 { margin: 0; font-size: 1.25rem; font-weight: 700; }
.block-note { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.more { display: inline-flex; align-items: center; gap: var(--ui-space-1); color: var(--ui-accent); font-size: var(--ui-text-sm); font-weight: 600; text-decoration: none; }
.more:hover { text-decoration: underline; }

.chips { display: flex; flex-wrap: wrap; align-items: center; gap: .375rem; font-size: var(--ui-text-sm); }
.chips-label { color: var(--ui-text-muted); }
.chip { display: inline-flex; align-items: center; gap: .375rem; padding: 2px .625rem 2px 3px; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-pill); color: var(--ui-text-secondary); text-decoration: none; }
.chip:hover { border-color: var(--ui-border-strong); color: var(--ui-text); }
.chip-mark { width: 1.125rem; height: 1.125rem; border-radius: 50%; font-size: .625rem; }
.chip-count { color: var(--ui-text-muted); }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 20rem), 1fr)); gap: var(--ui-space-4); }
.cards.stale { opacity: .6; }
.list-head { display: grid; gap: var(--ui-space-2); padding-bottom: var(--ui-space-2); }
.crumbs { display: flex; flex-wrap: wrap; gap: .375rem; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.crumbs a { color: inherit; text-decoration: none; }
.crumbs a:hover { color: var(--ui-accent); text-decoration: underline; }
.list-title { display: flex; align-items: center; gap: var(--ui-space-3); }
.list-title h1 { font-size: clamp(1.625rem, 1.2rem + 1.4vw, 2.25rem); }
.list-mark { width: 2.5rem; height: 2.5rem; border-radius: .625rem; font-size: 1.0625rem; }
.result-line { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
/* Both articles and albums: narrow a list to one kind. */
.kind-filter { display: inline-flex; flex-wrap: wrap; gap: .375rem; }
.kind { min-height: 2rem; padding: 0 .875rem; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-pill); background: var(--ui-bg-surface); color: var(--ui-text-secondary); font: inherit; font-size: var(--ui-text-sm); cursor: pointer; }
.kind:hover { border-color: var(--ui-border-strong); color: var(--ui-text); }
.kind.on { border-color: var(--ui-text); background: var(--ui-text); color: var(--ui-bg-surface); font-weight: 600; }
.kind:focus-visible { outline: 2px solid var(--ui-accent); outline-offset: 2px; }
.kind-links .chip { padding: 2px .625rem; }
.kind-links { margin-right: auto; }
.state { margin: 0; color: var(--ui-text-muted); }
.link { padding: 0; border: 0; background: none; color: var(--ui-accent); font: inherit; font-weight: 600; cursor: pointer; }
.empty { display: grid; justify-items: center; gap: var(--ui-space-2); padding: var(--ui-space-7) 0; border: 1px dashed var(--ui-border-strong); border-radius: var(--ui-radius-lg); color: var(--ui-text-muted); text-align: center; }
.empty p { margin: 0; }
.empty-title { color: var(--ui-text); font-weight: 600; font-size: var(--ui-text-lg); }
.pager { display: flex; align-items: center; justify-content: space-between; gap: var(--ui-space-3); color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.page-button { display: inline-flex; align-items: center; gap: var(--ui-space-1); min-height: 2.5rem; padding: 0 var(--ui-space-3); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text-secondary); font: inherit; cursor: pointer; }
.page-button:disabled { opacity: .45; cursor: default; }
@media (max-width: 1000px) {
  .root-chips { display: flex; }
}
@media (max-width: 760px) {
  .has-fan .hero-inner { grid-template-columns: minmax(0, 1fr); }
  .fan { justify-content: flex-start; }
  .fan-item { flex-basis: 7.5rem; margin-left: -1.25rem; }
  .fan-item:nth-child(4) { display: none; }
}
@media (prefers-reduced-motion: reduce) { .fan-item { transition: none; } }
</style>
