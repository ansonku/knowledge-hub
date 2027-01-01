<script setup lang="ts">
import Skeleton from 'primevue/skeleton'
import { computed, defineAsyncComponent, nextTick, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import UiIcon from '../app/components/UiIcon.vue'
import MarkdownBody from '../MarkdownBody.vue'
import { renderMarkdown } from '../markdown'
import type { GalleryLayout } from '../gallery'
import { jumpToHeading } from '../headings'
import OutlineNav from '../OutlineNav.vue'
import AlbumThumb from './AlbumThumb.vue'
import CommentSection from './CommentSection.vue'
import SearchHighlightBar from '../SearchHighlightBar.vue'
import { useSearchHighlight } from '../searchHighlight'
import { searchTerms } from '../searchTerms'
import { pageOf } from '../pdf/page'
import { staticHtmlDocument } from '../staticHtml'
import { api } from '../api'
import { cardDate, collectionStyle, colorClass, portalMode, portals, publicApi, publicDate, usePublicNav, type PublicArticle } from './public'
import { useSession } from '../stores/session'
import { useSite } from '../stores/site'
import { usePortalWords } from './wording'

const PdfView = defineAsyncComponent(() => import('../pdf/PdfView.vue'))

const site = useSite()
const session = useSession()
const route = useRoute()
const router = useRouter()
const id = computed(() => String(route.params.id))
const article = ref<PublicArticle>()
const loading = ref(true)
/** Why the article could not be shown: 404 (gone) or anything else; the words follow the site settings, which may arrive later. */
const failure = ref<'missing' | 'other' | ''>('')
const error = computed(() => failure.value === 'missing'
  ? (member ? '找不到這份文件，可能已經移入回收桶。' : `找不到這${words.value.measure}公開${words.value.noun}，可能已經下架。`)
  : failure.value ? `暫時無法載入${member ? '文件' : words.value.noun}，請稍後再試。` : '')
const content = ref<HTMLElement>()
const mode = portalMode(route)
const { words } = usePortalWords(mode)
const names = portals[mode]
const member = mode === 'member'
const portal = usePublicNav(mode)

let controller: AbortController | undefined
async function load() {
  controller?.abort()
  const request = new AbortController()
  controller = request
  loading.value = true
  failure.value = ''
  try {
    const result = await publicApi<PublicArticle>(names.article(id.value), request.signal)
    if (request.signal.aborted) return
    if (member && result.presentation === 'mistakes') {
      // Stars, notes and 學會了 live in the workspace.
      void router.replace({ name: 'app-document', params: { id: id.value }, query: route.query })
      return
    }
    article.value = result
    if (!member) recordView(id.value)
    site.setTitle(result.title)
    await nextTick()
    const anchor = window.location.hash.slice(1)
    // A search highlight (?hl=) scrolls to its first match instead.
    if (highlightTerms.value.length && rendered.value) return
    if (/^section-\d+$/.test(anchor)) requestAnimationFrame(() => jumpToHeading(content.value, anchor, false))
    else window.scrollTo({ top: 0 })
  } catch (cause) {
    if (request.signal.aborted) return
    article.value = undefined
    const status = (cause as { status?: number }).status
    if (member && (status === 401 || status === 403)) {
      window.location.assign(`/accounts/login/?next=${encodeURIComponent(route.fullPath)}`)
      return
    }
    failure.value = status === 404 ? 'missing' : 'other'
    site.setTitle()
  } finally {
    if (!request.signal.aborted) loading.value = false
  }
}
watch(id, load, { immediate: true })

// ---- P27c: run an interactive HTML article, only when the reader asks -------------------------------
// The static copy shows first, so opening an article never loads its scripts or external resources.
// Running uses a one-time URL for the sandboxed /preview/ page (published version on the public site).
const runUrl = ref('')
const running = ref(false)
const runError = ref('')
let runRequest = 0
watch(id, () => { runRequest++; runUrl.value = ''; runError.value = ''; running.value = false })
async function runInteractive() {
  const request = ++runRequest
  running.value = true
  runError.value = ''
  try {
    const path = `/api/${member ? 'read' : 'public'}/articles/${encodeURIComponent(id.value)}/run/`
    let url: unknown
    if (member) {
      ;({ url } = await api<{ url: unknown }>(path, 'POST'))
    } else {
      const response = await fetch(path, { method: 'POST', cache: 'no-store', credentials: 'omit', headers: { Accept: 'application/json' } })
      if (!response.ok) throw new Error(response.status === 429 ? '執行次數太多，請稍後再試。' : '目前無法執行互動內容。')
      ;({ url } = await response.json() as { url: unknown })
    }
    if (typeof url !== 'string' || !/^\/preview\/[A-Za-z0-9_-]{43}\/$/.test(url)) throw new Error('目前無法執行互動內容。')
    if (request === runRequest) runUrl.value = url
  } catch (cause) {
    if (request === runRequest) runError.value = cause instanceof Error && cause.message ? cause.message : '目前無法執行互動內容。'
  } finally {
    if (request === runRequest) running.value = false
  }
}
function showStatic() {
  runRequest++
  runUrl.value = ''
}

// ---- Public view count: one per browser, per article, per local day (nothing about the visitor is sent) ----
function recordView(documentId: string) {
  const today = new Date()
  const key = `knowledge-hub.viewed.${documentId}.${today.getFullYear()}-${today.getMonth() + 1}-${today.getDate()}`
  try {
    if (sessionStorage.getItem(key)) return
    sessionStorage.setItem(key, '1')
  } catch { /* storage disabled: still count once for this page load */ }
  void fetch(`/api/public/articles/${encodeURIComponent(documentId)}/view/`, { method: 'POST', credentials: 'omit', keepalive: true })
    .catch(() => { /* counting is best effort */ })
}

// ---- Markdown -------------------------------------------------------------------------
const rendered = computed(() => article.value?.format === 'md' ? renderMarkdown(article.value.body, {
  imageSizes: article.value.image_sizes, galleryDefault: site.gallery.layout,
  album: article.value.presentation === 'gallery' ? { layout: (article.value.gallery_layout ?? '') as GalleryLayout | '' } : undefined,
}) : undefined)
/** Many Markdown files open with an H1 equal to the title; the page header already shows it. */
const leadingTitle = computed(() => {
  const first = rendered.value?.headings[0]
  return Boolean(first && first.level === 1 && first.id === 'section-1' && first.text.trim() === article.value?.title.trim())
})
const headings = computed(() => {
  const list = rendered.value?.headings ?? []
  return leadingTitle.value ? list.slice(1) : list
})
function jump(target: string) {
  jumpToHeading(content.value, target)
}

// ---- P16c: words from a search (?hl=) marked in the article ------------------------------------
const highlightTerms = computed(() => searchTerms(typeof route.query.hl === 'string' ? route.query.hl : ''))
const highlight = useSearchHighlight({
  root: () => content.value,
  terms: () => highlightTerms.value,
  content: () => rendered.value?.html,
  enabled: () => Boolean(rendered.value),
  onClose: () => {
    const { hl: _ignored, ...rest } = route.query
    void router.replace({ query: rest, hash: route.hash })
  },
})

// ---- PDF (member portal only) ----
const pdfUrl = computed(() => member && article.value?.format === 'pdf' && article.value.version_id
  ? `/api/documents/${encodeURIComponent(id.value)}/versions/${encodeURIComponent(article.value.version_id)}/download/` : '')
const pdfPage = computed(() => pageOf(route.query.page))

// ---- HTML: static, script-free reading copy (sandbox="" and a restrictive CSP, see staticHtml.ts) ----------
const htmlDocument = computed(() => staticHtmlDocument(article.value?.body ?? ''))

// ---- Previous / next in the navigation's reading order -------------------------------------
const position = computed(() => portal.ordered.value.findIndex(item => item.document_id === id.value))
const newer = computed(() => position.value > 0 ? portal.ordered.value[position.value - 1] : undefined)
const older = computed(() => position.value >= 0 ? portal.ordered.value[position.value + 1] : undefined)

// ---- Copy link -------------------------------------------------------------------------
const copied = ref(false)
async function copyLink() {
  const url = `${window.location.origin}${member ? '/read' : '/articles'}/${id.value}/`
  try {
    await navigator.clipboard.writeText(url)
    copied.value = true
    setTimeout(() => { copied.value = false }, 2000)
  } catch {
    window.prompt('複製這個連結：', url)
  }
}
</script>

<template>
  <div class="article-page" :class="{ 'has-toc': headings.length, 'is-html': article?.format === 'html' }">
    <div v-if="loading && !article" class="loading">
      <Skeleton width="30%" /><Skeleton width="60%" height="2.5rem" /><Skeleton height="14rem" />
    </div>
    <div v-else-if="error" class="state" role="alert">
      <UiIcon name="alert" :size="28" />
      <p class="state-title">{{ error }}</p>
      <div class="state-actions">
        <button type="button" class="text-button" @click="load">重試</button>
        <RouterLink :to="{ name: names.home }" class="text-button">回到首頁</RouterLink>
      </div>
    </div>

    <template v-else-if="article">
      <!-- Header band tinted with the article's collection colour -->
      <header class="band" :style="collectionStyle(article.collection)">
        <div class="band-inner">
          <nav class="crumbs" aria-label="目前位置">
            <RouterLink :to="{ name: names.home }">首頁</RouterLink>
            <template v-for="node in article.path" :key="node.id">
              <span aria-hidden="true">/</span>
              <RouterLink :to="{ name: names.home, query: { collection: node.id } }">{{ node.name }}</RouterLink>
            </template>
          </nav>
          <h1>{{ article.title }}</h1>
          <div class="meta">
            <template v-for="(node, index) in article.path" :key="node.id">
              <span v-if="index" class="sep" aria-hidden="true">›</span>
              <RouterLink :to="{ name: names.home, query: { collection: node.id } }" class="tag" :class="colorClass(node)">{{ node.name }}</RouterLink>
            </template>
            <span v-if="member" class="visibility" :class="{ public: article.public }">{{ article.public ? '公開' : '內部' }}</span>
            <span v-if="member && article.version_number">v{{ article.version_number }}</span>
            <span>{{ member ? '更新於' : '發布於' }} <time :datetime="cardDate(article)">{{ publicDate(cardDate(article)) }}</time></span>
            <span aria-hidden="true">·</span>
            <span v-if="article.page_count">{{ article.page_count.toLocaleString() }} 頁</span>
            <span v-else>約 {{ article.reading_minutes }} 分鐘閱讀</span>
            <span class="spacer" />
            <a v-if="member" :href="`/app/docs/${id}/`" class="copy">
              <UiIcon name="edit" :size="15" />在工作區開啟
            </a>
            <button v-else type="button" class="copy" @click="copyLink">
              <UiIcon :name="copied ? 'check' : 'files'" :size="15" />{{ copied ? '已複製連結' : '複製連結' }}
            </button>
          </div>
        </div>
      </header>

      <div class="columns">
        <article class="body" :aria-busy="loading">
          <SearchHighlightBar v-if="highlightTerms.length && article && !pdfUrl" :terms="highlightTerms" :count="highlight.count.value"
            :index="highlight.index.value" :unsupported="!rendered" @previous="highlight.previous" @next="highlight.next"
            @close="highlight.close" />
          <div v-if="rendered" ref="content" class="reading" :class="{ 'skip-title': leadingTitle }">
            <!-- Signed-in members also get the lightbox download button; visitors do not. -->
            <MarkdownBody :rendered="rendered" :download="session.status === 'member'"
              :site-links="{ base: member ? '/read' : '/articles', allowed: article.linked_documents ?? [] }" />
          </div>
          <PdfView v-else-if="pdfUrl" :url="pdfUrl" :page="pdfPage" :find="highlightTerms.join(' ')" />
          <template v-else>
            <div v-if="article.interactive" class="run-bar">
              <p>{{ runUrl ? '以下是文件內容，不是本站的介面。' : '這篇文章有互動內容。執行後會在隔離的區塊裡載入文件的程式與外部資源。' }}</p>
              <button v-if="runUrl" type="button" class="text-button" @click="showStatic">回到靜態版</button>
              <button v-else type="button" class="run-button" :disabled="running" @click="runInteractive">
                {{ running ? '準備中…' : '執行互動內容' }}
              </button>
              <p v-if="runError" class="run-error" role="alert">{{ runError }}</p>
            </div>
            <iframe v-if="runUrl" :key="runUrl" :src="runUrl" sandbox="allow-scripts" referrerpolicy="no-referrer"
              title="HTML 文章互動內容" class="html-frame" />
            <iframe v-else :srcdoc="htmlDocument" sandbox="" referrerpolicy="no-referrer" title="HTML 文章正文" class="html-frame" />
          </template>

          <nav v-if="newer || older" class="neighbours" aria-label="上一篇與下一篇">
            <RouterLink v-if="newer" :to="{ name: names.articleRoute, params: { id: newer.document_id } }" class="neighbour" :class="{ 'with-thumb': newer.cover?.url }">
              <AlbumThumb v-if="newer.cover" :cover="newer.cover" />
              <span class="neighbour-text">
                <span class="neighbour-label"><UiIcon name="chevronLeft" :size="14" />上一篇</span>
                <span class="neighbour-title">{{ newer.title }}</span>
              </span>
            </RouterLink>
            <span v-else />
            <RouterLink v-if="older" :to="{ name: names.articleRoute, params: { id: older.document_id } }" class="neighbour next" :class="{ 'with-thumb': older.cover?.url }">
              <AlbumThumb v-if="older.cover" :cover="older.cover" />
              <span class="neighbour-text">
                <span class="neighbour-label">下一篇<UiIcon name="chevronRight" :size="14" /></span>
                <span class="neighbour-title">{{ older.title }}</span>
              </span>
            </RouterLink>
          </nav>
          <!-- In the member portal only for what is public: the comments are the public page's. -->
          <CommentSection v-if="!member || article.public" :key="id" :document-id="id" :portal="member" :album="article.presentation === 'gallery'" />
        </article>

        <aside v-if="headings.length" class="toc">
          <OutlineNav :headings="headings" :root="content" title="本頁目錄" @jump="jump" />
          <p class="toc-foot">更新於 {{ publicDate(cardDate(article)) }}<br>{{ member ? '團隊內部文件庫' : '由團隊成員發布' }}</p>
        </aside>
      </div>
    </template>
  </div>
</template>

<style scoped>
.article-page { display: flex; flex-direction: column; }
.loading { display: grid; gap: var(--ui-space-4); padding: var(--ui-space-6) clamp(1rem, 3.5vw, 3.5rem); }
.band { padding: clamp(1.5rem, 3vw, 2rem) clamp(1rem, 3.5vw, 3.5rem) clamp(1.25rem, 2.5vw, 1.75rem); border-bottom: 1px solid color-mix(in srgb, var(--col-bg) 80%, var(--ui-border)); background: color-mix(in srgb, var(--col-bg) 45%, var(--ui-bg-surface)); }
.band-inner { max-width: 74rem; display: grid; gap: var(--ui-space-3); }
.crumbs { display: flex; flex-wrap: wrap; gap: .375rem; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.crumbs a { color: inherit; text-decoration: none; }
.crumbs a:hover { color: var(--ui-accent); text-decoration: underline; }
h1 { margin: 0; font-size: clamp(1.75rem, 1.3rem + 1.5vw, 2.375rem); line-height: 1.22; font-weight: 700; letter-spacing: -.015em; overflow-wrap: anywhere; }
.meta { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem .75rem; color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.tag { padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-sm); font-weight: 600; text-decoration: none; }
.visibility { padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-sm); background: var(--ui-private-bg); color: var(--ui-private-text); font-weight: 600; }
.visibility.public { background: var(--ui-public-bg); color: var(--ui-public-text); }
a.copy { text-decoration: none; }
.tag:hover { text-decoration: underline; }
.sep { margin: 0 -.375rem; color: var(--ui-text-muted); }
.spacer { flex: 1; }
.copy { display: inline-flex; align-items: center; gap: .375rem; min-height: 2.125rem; padding: 0 var(--ui-space-3); border: 1px solid color-mix(in srgb, var(--col-fg) 25%, var(--ui-border)); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text-secondary); font: inherit; font-weight: 600; cursor: pointer; }
.copy:hover { color: var(--ui-text); }

.columns { display: flex; align-items: flex-start; justify-content: space-between; gap: clamp(2rem, 4vw, 3rem); padding: clamp(1.5rem, 3vw, 2.5rem) clamp(1rem, 3.5vw, 3.5rem) clamp(2.5rem, 5vw, 4rem); }
/* Markdown and HTML share the title band's 74rem column, here and on the workspace document page. */
.body { flex: 1 1 auto; min-width: 0; max-width: 74rem; }
.body { --search-bar-top: 5rem; }
.reading { color: var(--ui-text-reading-color); font-size: var(--ui-text-reading); line-height: var(--ui-leading-reading); overflow-wrap: anywhere; }
.reading :deep(.markdown-body > div > *:first-child) { margin-top: 0; }
.reading.skip-title :deep(.markdown-body > div > h1:first-child) { display: none; }
.reading.skip-title :deep(.markdown-body > div > h1:first-child + *) { margin-top: 0; }
.reading :deep(h1), .reading :deep(h2), .reading :deep(h3), .reading :deep(h4) { color: var(--ui-text); line-height: 1.35; scroll-margin-top: 5.5rem; }
.reading :deep(h1) { font-size: 1.625rem; margin: 2.25rem 0 .75rem; }
.reading :deep(h2) { font-size: 1.5rem; margin: 2.25rem 0 .75rem; }
.reading :deep(h3) { font-size: 1.1875rem; margin: 1.75rem 0 .5rem; }
.reading :deep(h4) { font-size: 1.0625rem; margin: 1.5rem 0 .5rem; }
.reading :deep(p), .reading :deep(ul), .reading :deep(ol), .reading :deep(blockquote) { margin: 0 0 1.125rem; }
.reading :deep(a) { color: var(--ui-accent); text-underline-offset: .18em; }
.reading :deep(:not(pre) > code) { padding: .125rem .375rem; border-radius: var(--ui-radius-sm); background: var(--ui-code-inline-bg); font-size: .875em; }
.reading :deep(pre) { overflow-x: auto; margin: 0 0 1.25rem; padding: var(--ui-space-4) 1.125rem; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-subtle); font-size: .84375rem; line-height: 1.7; }
.reading :deep(blockquote) { padding: .625rem 1.125rem; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); background: var(--ui-bg-subtle); color: var(--ui-text-secondary); }
.reading :deep(table) { display: block; max-width: 100%; overflow-x: auto; margin: 0 0 1.25rem; border-collapse: collapse; font-size: .9375rem; }
.reading :deep(th), .reading :deep(td) { padding: .5rem .875rem; border: 1px solid var(--ui-border); text-align: left; }
.reading :deep(th) { background: var(--ui-bg-subtle); font-weight: 600; }
.reading :deep(img) { max-width: 100%; height: auto; border-radius: var(--ui-radius-md); }
.reading :deep(hr) { border: 0; border-top: 1px solid var(--ui-border); margin: 2rem 0; }
.html-frame { display: block; box-sizing: border-box; width: 100%; height: 78vh; min-height: 32rem; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: #fff; }

.neighbours { display: grid; grid-template-columns: 1fr 1fr; gap: var(--ui-space-3); margin-top: var(--ui-space-7); padding-top: var(--ui-space-5); border-top: 1px solid var(--ui-border-subtle); }
.neighbour { display: grid; gap: var(--ui-space-1); padding: var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); color: var(--ui-text); text-decoration: none; }
.neighbour:hover { border-color: var(--ui-accent); }
.neighbour.next { text-align: right; justify-items: end; }
.neighbour-label { display: inline-flex; align-items: center; gap: var(--ui-space-1); color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.neighbour-title { font-weight: 600; overflow-wrap: anywhere; }
.neighbour-text { display: grid; gap: var(--ui-space-1); min-width: 0; }
.neighbour.next .neighbour-text { justify-items: end; }
/* P21b: an album neighbour shows its cover beside the text (on the outer side for 下一篇). */
.neighbour.with-thumb { display: flex; align-items: center; gap: var(--ui-space-3); }
.neighbour.next.with-thumb { flex-direction: row-reverse; }

.toc { flex: 0 0 15rem; margin-left: auto; position: sticky; top: 5.5rem; max-height: calc(100vh - 7rem); overflow-y: auto; display: flex; flex-direction: column; gap: 2px; font-size: var(--ui-text-sm); }
.toc-foot { margin: var(--ui-space-5) 0 0; padding-top: var(--ui-space-4); border-top: 1px solid var(--ui-border-subtle); color: var(--ui-text-muted); font-size: var(--ui-text-xs); line-height: 1.6; }

.state { display: grid; justify-items: center; gap: var(--ui-space-3); padding: var(--ui-space-7) var(--ui-space-4); color: var(--ui-text-muted); text-align: center; }
.state-title { margin: 0; color: var(--ui-text); font-size: var(--ui-text-lg); font-weight: 600; }
.state-actions { display: flex; gap: var(--ui-space-4); }
.run-bar { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2) var(--ui-space-4); margin-bottom: var(--ui-space-3); }
.run-bar > p { margin: 0; flex: 1 1 20rem; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.run-bar .run-error { flex-basis: 100%; color: var(--ui-danger); }
.run-button { padding: var(--ui-space-2) var(--ui-space-4); border: 0; border-radius: var(--ui-radius-md); background: var(--ui-accent); color: #fff; font: inherit; font-weight: 600; cursor: pointer; }
.run-button:hover:not(:disabled) { background: var(--ui-accent-hover); }
.run-button:disabled { opacity: .6; cursor: progress; }
.text-button { padding: 0; border: 0; background: none; color: var(--ui-accent); font: inherit; font-weight: 600; text-decoration: none; cursor: pointer; }

/* Below 1360px (nav + body + contents no longer fit comfortably) the table of contents gives
   its room to the body; previous/next stack on phones. */
@media (max-width: 1360px) {
  .toc { display: none; }
}
@media (max-width: 560px) {
  .neighbours { grid-template-columns: 1fr; }
  .neighbour.next { text-align: left; justify-items: start; }
  .neighbour.next .neighbour-text { justify-items: start; }
  .neighbour.next.with-thumb { flex-direction: row; }
  .spacer { display: none; }
}
</style>
