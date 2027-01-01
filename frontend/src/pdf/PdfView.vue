<script setup lang="ts">
// A PDF document on the page (docs/docs/PDF_PLAN.md), in the workspace and the member reading portal: pages drawn as
// they come into view, page number, zoom, search, the table of contents, and a view that fills the window.
import type { PDFDocumentProxy } from 'pdfjs-dist'
import type { PDFViewer, PDFLinkService, EventBus } from 'pdfjs-dist/web/pdf_viewer.mjs'
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import UiIcon from '../app/components/UiIcon.vue'
import { searchTerms, termPattern } from '../searchTerms'
import { loadEngine, openPdf } from './engine'
import { spellings } from './page'
import PdfOutline, { type OutlineItem } from './PdfOutline.vue'

const props = defineProps<{
  /** The file of one version; it never changes. */
  url: string
  /** Open at this page (1 is the first of the file). */
  page?: number
  /** Words to mark from the start, from a search of the site: each on its own, not as a phrase. */
  find?: string
}>()

const container = ref<HTMLDivElement>()
const pages = ref<HTMLDivElement>()
const findInput = ref<HTMLInputElement>()
const state = ref<'loading' | 'ready' | 'failed'>('loading')
const error = ref('')
const current = ref(1)
const total = ref(0)
const outline = ref<OutlineItem[]>([])
const outlineOpen = ref(false)
const full = ref(false)
const query = ref('')
const found = ref<{ current: number; total: number }>()
const finding = ref(false)

// PDF.js objects stay out of Vue's reactivity.
let viewer: PDFViewer | undefined
let links: PDFLinkService | undefined
let bus: EventBus | undefined
let close: (() => void) | undefined
let run = 0

function problem(cause: unknown) {
  const status = (cause as { status?: number } | undefined)?.status
  if (status === 401 || status === 403) return '登入已經過期，請重新登入後再開啟。'
  if (status === 404) return '找不到這個檔案，可能已經移入回收桶。'
  return '目前無法顯示這份 PDF。可以重試，或下載原始檔用其他程式開啟。'
}

function shut() {
  run++
  viewer?.setDocument(null as unknown as PDFDocumentProxy)
  links?.setDocument(null)
  close?.()
  viewer = links = bus = close = undefined
}

async function open() {
  shut()
  const mine = run
  arrived()
  state.value = 'loading'
  error.value = ''
  found.value = undefined
  finding.value = false
  outline.value = []
  try {
    const { core, parts } = await loadEngine()
    if (mine !== run || !container.value || !pages.value) return
    const opened = openPdf(core, props.url)
    close = opened.close
    bus = new parts.EventBus()
    links = new parts.PDFLinkService({
      eventBus: bus, externalLinkTarget: parts.LinkTarget.BLANK, externalLinkRel: 'noopener noreferrer nofollow',
      ignoreDestinationZoom: true,  // going to a chapter keeps the reader's zoom
    })
    const addLink = links.addLinkAttributes.bind(links)
    links.addLinkAttributes = (link, url, newWindow) => { if (/^(https?|mailto):/i.test(url)) addLink(link, url, newWindow) }
    // A match found late must not pull back a reader who has moved on.
    Object.defineProperty(links, 'page', {
      get: () => viewer?.currentPageNumber ?? 1,
      set: (page: number) => { if (viewer && !left()) viewer.currentPageNumber = page },
    })
    const finder = new parts.PDFFindController({ eventBus: bus, linkService: links })
    const showMatch = finder.scrollMatchIntoView.bind(finder)
    // Only the pages move: the browser's own way would push the toolbar off the screen too.
    finder.scrollMatchIntoView = match => showMatch({
      ...match, element: match.element && { scrollIntoView: () => { if (!left()) reveal(match.element as HTMLElement) } } as HTMLElement,
    })
    viewer = new parts.PDFViewer({
      container: container.value, viewer: pages.value, eventBus: bus, linkService: links, findController: finder,
      // Links work; forms are only shown, and scripts inside the file never run (there is no scripting manager).
      annotationMode: core.AnnotationMode.ENABLE, annotationEditorMode: core.AnnotationEditorType.DISABLE,
    })
    links.setViewer(viewer)
    bus.on('pagechanging', (event: { pageNumber: number }) => { current.value = event.pageNumber })
    bus.on('updatefindmatchescount', (event: { matchesCount: { current: number; total: number } }) => { found.value = { ...event.matchesCount } })
    bus.on('updatefindcontrolstate', (event: { state: number; matchesCount: { current: number; total: number } }) => {
      finding.value = event.state === parts.FindState.PENDING
      found.value = { ...event.matchesCount }
      if (!finding.value) CSS.highlights?.delete(ARRIVAL)
    })
    bus.on('textlayerrendered', (event: { pageNumber: number }) => { if (event.pageNumber === arrival?.page) markArrival(event.pageNumber) })
    bus.on('pagesinit', () => {
      if (!viewer) return
      viewer.currentScaleValue = 'page-width'
      if (props.page) goTo(props.page)
      state.value = 'ready'
      if (props.find) lookFromSite(props.find)
    })
    const file = await opened.ready
    if (mine !== run) return
    total.value = file.numPages
    current.value = 1
    links.setDocument(file)
    viewer.setDocument(file)
    const items = await file.getOutline().catch(() => null)
    if (mine === run) outline.value = (items ?? []) as OutlineItem[]
  } catch (cause) {
    if (mine !== run) return
    error.value = problem(cause)
    state.value = 'failed'
  }
}

function goTo(page: number) {
  if (viewer && Number.isInteger(page)) viewer.currentPageNumber = Math.min(Math.max(1, page), total.value || 1)
}
function typedPage(event: Event) {
  const input = event.target as HTMLInputElement
  moved()
  goTo(Math.round(Number(input.value)) || current.value)
  input.value = String(current.value)
}
const zoom = (direction: 1 | -1) => viewer?.updateScale({ steps: direction, drawingDelay: 200 })
const fitWidth = () => { if (viewer) viewer.currentScaleValue = 'page-width' }
function openEntry(dest: NonNullable<OutlineItem['dest']>) {
  moved()
  void links?.goToDestination(dest as never)
  if (window.matchMedia('(max-width: 700px)').matches) outlineOpen.value = false
}

// ---- Search inside the document -----------------------------------------------------
let sought = ''
function look(again?: 'next' | 'previous', words?: string[]) {
  clearTimeout(typing)
  if (!words) arrived()
  const text = query.value.trim()
  const repeat = again && text === sought
  sought = text
  if (!text) { found.value = undefined; finding.value = false }
  bus?.dispatch('find', {
    source: globalThis, type: repeat ? 'again' : '', query: text ? (words ?? [text]).flatMap(spellings) : '', caseSensitive: false, entireWord: false,
    highlightAll: true, findPrevious: repeat ? again === 'previous' : false, matchDiacritics: false,
  })
}

// Opened from a search of the site. PDF.js reads every page before this one first, some seconds in a long datasheet, so
// the words on the page opened are marked at once, and until it is done the reader may move away.
const ARRIVAL = 'pdf-arrival'
let arrival: { page: number; moved: boolean } | undefined
function lookFromSite(text: string) {
  arrival = { page: props.page ?? 1, moved: false }
  query.value = text
  look(undefined, searchTerms(text))
}
function arrived() {
  arrival = undefined
  CSS.highlights?.delete(ARRIVAL)
}
function moved() {
  if (arrival) arrival.moved = true
}
const left = () => Boolean(arrival?.moved)
function markArrival(page: number) {
  const layer = pages.value?.querySelector(`.page[data-page-number="${page}"] .textLayer`)
  const pattern = termPattern(searchTerms(query.value).flatMap(spellings))
  if (!finding.value || !layer || !pattern || !CSS.highlights) return
  // One string of the whole page, as a name may be in several pieces.
  const pieces: { node: Text; start: number }[] = []
  let text = ''
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT)
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    pieces.push({ node, start: text.length })
    text += node.data
  }
  const place = (at: number) => {
    const piece = pieces.filter(({ start }) => start <= at).at(-1)!
    return [piece.node, at - piece.start] as const
  }
  const ranges = Array.from(text.matchAll(pattern), match => {
    const range = new Range()
    range.setStart(...place(match.index))
    const [node, offset] = place(match.index + match[0].length - 1)
    range.setEnd(node, offset + 1)
    return range
  })
  if (!ranges.length) return
  CSS.highlights.set(ARRIVAL, new Highlight(...ranges))
  if (!left()) reveal(ranges[0])
}
/** Scroll the pages, and nothing else, until a match is in sight. */
function reveal(match: HTMLElement | Range) {
  const frame = container.value
  if (!frame) return
  const at = match.getBoundingClientRect()
  const view = frame.getBoundingClientRect()
  if (at.top < view.top || at.bottom > view.bottom - view.height / 4) frame.scrollTop += at.top - view.top - view.height / 4
  if (at.left < view.left || at.right > view.right) frame.scrollLeft += at.left - view.left - view.width / 4
}

let typing: ReturnType<typeof setTimeout> | undefined
function typed() {
  clearTimeout(typing)
  typing = setTimeout(() => look(), 350)
}

// ---- Filling the window --------------------------------------------------------------
function setFull(next: boolean) {
  const page = current.value
  full.value = next
  document.documentElement.style.overflow = next ? 'hidden' : ''
  void nextTick(() => goTo(page))
}
function onKey(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'f') {
    // The browser's own search only knows the pages drawn so far.
    event.preventDefault()
    findInput.value?.focus()
    findInput.value?.select()
  }
}
function onEscape(event: KeyboardEvent) {
  if (event.key === 'Escape' && full.value && !event.defaultPrevented) setFull(false)
}

// A page that fits the width keeps doing so when the frame changes (the side panel, a turned phone).
const resized = new ResizeObserver(() => {
  if (viewer?.currentScaleValue === 'page-width') viewer.currentScaleValue = 'page-width'
})
onMounted(() => {
  if (container.value) resized.observe(container.value)
  window.addEventListener('keydown', onEscape)
  void open()
})
onBeforeUnmount(() => {
  clearTimeout(typing)
  arrived()
  resized.disconnect()
  window.removeEventListener('keydown', onEscape)
  if (full.value) document.documentElement.style.overflow = ''
  shut()
})
watch(() => props.url, open)
watch(() => props.page, page => { if (page && state.value === 'ready') goTo(page) })
watch(() => props.find, text => {
  if (state.value !== 'ready') return
  if (text) return lookFromSite(text)
  query.value = ''
  look()
})
</script>

<template>
  <section class="pdf" :class="{ full }" aria-label="PDF 內容" @keydown="onKey">
    <div class="bar" role="toolbar" aria-label="PDF 工具列">
      <button v-if="outline.length" type="button" class="tool" :class="{ on: outlineOpen }" :aria-pressed="outlineOpen" aria-label="目錄" title="目錄"
        @click="outlineOpen = !outlineOpen"><UiIcon name="outline" :size="17" /></button>
      <span class="pages">
        <input class="page" type="text" inputmode="numeric" aria-label="頁碼" :value="current" :disabled="state !== 'ready'"
          @change="typedPage" @focus="($event.target as HTMLInputElement).select()">
        <span class="total">/ {{ total || '–' }}</span>
      </span>
      <span class="group">
        <button type="button" class="tool" aria-label="縮小" title="縮小" :disabled="state !== 'ready'" @click="zoom(-1)"><UiIcon name="minus" :size="17" /></button>
        <button type="button" class="tool" aria-label="放大" title="放大" :disabled="state !== 'ready'" @click="zoom(1)"><UiIcon name="plus" :size="17" /></button>
        <button type="button" class="tool fit" aria-label="符合寬度" title="符合寬度" :disabled="state !== 'ready'" @click="fitWidth"><UiIcon name="fitWidth" :size="17" /></button>
      </span>
      <span class="find" role="search">
        <UiIcon name="search" :size="15" />
        <input ref="findInput" v-model="query" type="search" placeholder="在文件中搜尋" aria-label="在文件中搜尋" maxlength="200" :disabled="state !== 'ready'"
          @input="typed" @keydown.enter.prevent="look($event.shiftKey ? 'previous' : 'next')">
        <span v-if="query.trim()" class="count" role="status">{{ found?.total ? `${found.current} / ${found.total}` : finding ? '搜尋中…' : found ? '找不到' : '' }}</span>
        <button type="button" class="tool" aria-label="上一處" title="上一處（Shift+Enter）" :disabled="!found?.total" @click="look('previous')"><UiIcon name="chevronUp" :size="16" /></button>
        <button type="button" class="tool" aria-label="下一處" title="下一處（Enter）" :disabled="!found?.total" @click="look('next')"><UiIcon name="chevronDown" :size="16" /></button>
      </span>
      <a class="tool" :href="url" aria-label="下載原始檔" title="下載原始檔"><UiIcon name="download" :size="17" /></a>
      <button type="button" class="tool" :aria-pressed="full" :aria-label="full ? '結束全畫面' : '全畫面'" :title="full ? '結束全畫面（Esc）' : '全畫面'"
        @click="setFull(!full)"><UiIcon :name="full ? 'close' : 'expand'" :size="17" /></button>
    </div>
    <div class="stage">
      <nav v-if="outlineOpen && outline.length" class="outline" aria-label="PDF 目錄"><PdfOutline :items="outline" @go="openEntry" /></nav>
      <div class="view">
        <!-- PDF.js needs an absolutely positioned scroll container. -->
        <div ref="container" class="scroller" tabindex="0" aria-label="PDF 頁面"
          @wheel.passive="moved" @touchmove.passive="moved" @pointerdown="moved" @keydown="moved"><div ref="pages" class="pdfViewer" /></div>
        <p v-if="state === 'loading'" class="cover" role="status">正在開啟 PDF…</p>
        <div v-else-if="state === 'failed'" class="cover" role="alert">
          <p>{{ error }}</p>
          <p class="cover-actions"><button type="button" @click="open">重試</button><a :href="url">下載原始檔</a></p>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.pdf { display: flex; flex-direction: column; height: calc(100dvh - var(--ui-topbar-height, 4rem) - 1.5rem); min-height: 26rem; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); overflow: hidden; }
.pdf.full { position: fixed; inset: 0; z-index: 1000; max-width: none; margin: 0; height: auto; min-height: 0; border: 0; border-radius: 0; }
.bar { display: flex; flex-wrap: wrap; align-items: center; gap: .25rem .5rem; padding: .375rem .5rem; border-bottom: 1px solid var(--ui-border); color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.group { display: inline-flex; }
.tool { flex: none; display: grid; place-items: center; width: 2rem; height: 2rem; padding: 0; border: 0; border-radius: var(--ui-radius-md); background: none; color: inherit; cursor: pointer; }
.tool:hover:not(:disabled) { background: var(--ui-bg-muted); color: var(--ui-text); }
.tool:disabled { opacity: .4; cursor: default; }
.tool.on { background: var(--ui-accent-soft); color: var(--ui-accent-on-soft); }
.bar input { height: 2rem; box-sizing: border-box; border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text); font: inherit; }
.pages { display: inline-flex; align-items: center; gap: .375rem; white-space: nowrap; }
.page { width: 3.75rem; text-align: right; padding: 0 .5rem; font-variant-numeric: tabular-nums; }
.find { flex: 1 1 15rem; display: flex; align-items: center; justify-content: flex-end; gap: .125rem; min-width: 0; }
.find input { flex: 0 1 14rem; min-width: 0; margin: 0 .25rem; padding: 0 .625rem; }
.count { min-width: 3.5rem; text-align: center; white-space: nowrap; font-variant-numeric: tabular-nums; }
.stage { flex: 1; display: flex; min-height: 0; position: relative; }
.outline { flex: 0 0 17rem; overflow: auto; padding: var(--ui-space-2); border-right: 1px solid var(--ui-border); background: var(--ui-bg-surface); }
.view { flex: 1; min-width: 0; position: relative; background: var(--ui-bg-muted); }
.scroller { position: absolute; inset: 0; overflow: auto; outline-offset: -2px; }
.cover { position: absolute; inset: 0; margin: 0; display: grid; place-content: center; justify-items: center; gap: var(--ui-space-2); padding: var(--ui-space-5); background: var(--ui-bg-muted); color: var(--ui-text-secondary); text-align: center; }
.cover p { margin: 0; }
.cover-actions { display: flex; gap: var(--ui-space-4); }
.cover-actions > * { padding: 0; border: 0; background: none; color: var(--ui-accent); font: inherit; font-weight: 600; text-decoration: underline; cursor: pointer; }
@media (max-width: 700px) {
  /* The search takes a line of its own; the contents lie over the pages. */
  .find { order: 1; flex-basis: 100%; }
  .find input { flex: 1; }
  .pages { margin-right: auto; }
  .bar .page { width: 3.25rem; padding: 0 .25rem; }
  .bar .fit { display: none; }
  .outline { position: absolute; inset: 0; z-index: 2; border: 0; }
  .bar input { font-size: 1rem; }
}
@media (pointer: coarse) { .tool { width: 2.375rem; height: 2.5rem; } .bar input { height: 2.5rem; } }

/* The parts of PDF.js's own stylesheet (6.5.438) that reading needs: pages, the text over them, and links. */
.pdfViewer { --scale-factor: 1; }
.pdfViewer :deep(.page) {
  --user-unit: 1; --total-scale-factor: calc(var(--scale-factor) * var(--user-unit)); --scale-round-x: 1px; --scale-round-y: 1px;
  position: relative; box-sizing: content-box; overflow: visible; margin: 1px auto -8px; border: 9px solid transparent; background: #fff content-box; direction: ltr;
}
.pdfViewer :deep(.canvasWrapper) { width: 100%; height: 100%; overflow: hidden; }
.pdfViewer :deep(.canvasWrapper canvas) { position: absolute; top: 0; left: 0; display: block; width: 100%; height: 100%; margin: 0; contain: content; }
.pdfViewer :deep([data-main-rotation="90"]) { transform: rotate(90deg) translateY(-100%); }
.pdfViewer :deep([data-main-rotation="180"]) { transform: rotate(180deg) translate(-100%, -100%); }
.pdfViewer :deep([data-main-rotation="270"]) { transform: rotate(270deg) translateX(-100%); }
.pdfViewer :deep(.textLayer) {
  --min-font-size: 1; --text-scale-factor: calc(var(--total-scale-factor) * var(--min-font-size)); --min-font-size-inv: calc(1 / var(--min-font-size));
  position: absolute; inset: 0; z-index: 0; overflow: clip; color-scheme: only light; text-align: initial; line-height: 1; letter-spacing: normal;
  word-spacing: normal; -webkit-text-size-adjust: none; text-size-adjust: none; forced-color-adjust: none; transform-origin: 0 0;
}
.pdfViewer :deep(.textLayer :is(span, br)) { position: absolute; color: transparent; white-space: pre; cursor: text; transform-origin: 0% 0%; }
.pdfViewer :deep(.textLayer > :not(.markedContent)), .pdfViewer :deep(.textLayer .markedContent span:not(.markedContent)) {
  --font-height: 0; --scale-x: 1; --rotate: 0deg; z-index: 1; font-size: calc(var(--text-scale-factor) * var(--font-height));
  transform: rotate(var(--rotate)) scaleX(var(--scale-x)) scale(var(--min-font-size-inv));
}
.pdfViewer :deep(.textLayer .markedContent) { display: contents; }
.pdfViewer :deep(.textLayer .highlight) { margin: -1px; padding: 1px; border-radius: 3px; background: rgb(255 200 0 / .45); }
.pdfViewer :deep(.textLayer .highlight.appended) { position: initial; }
.pdfViewer :deep(.textLayer .highlight.selected) { background: rgb(255 120 0 / .6); }
.pdfViewer :deep(.textLayer)::highlight(pdf-arrival) { background: rgb(255 120 0 / .6); }
.pdfViewer :deep(.textLayer ::selection) { background: rgb(0 90 255 / .25); color: transparent; }
.pdfViewer :deep(.textLayer br::selection) { background: transparent; }
.pdfViewer :deep(.textLayer .endOfContent) { display: block; position: absolute; inset: 100% 0 0; z-index: 0; cursor: default; user-select: none; }
.pdfViewer :deep(.textLayer.selecting .endOfContent) { top: 0; }
.pdfViewer :deep(.annotationLayer) { position: absolute; top: 0; left: 0; pointer-events: none; transform-origin: 0 0; }
.pdfViewer :deep(.annotationLayer section) { position: absolute; box-sizing: border-box; transform-origin: 0 0; }
.pdfViewer :deep(.annotationLayer section:not(.linkAnnotation)) { display: none; }
.pdfViewer :deep(.annotationLayer .linkAnnotation > a) { position: absolute; top: 0; left: 0; width: 100%; height: 100%; font-size: 1em; pointer-events: auto; }
.pdfViewer :deep(.annotationLayer .linkAnnotation > a:hover) { background: rgb(0 90 255 / .12); }
</style>
