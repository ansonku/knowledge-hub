<script setup lang="ts">
import Button from 'primevue/button'
import InputText from 'primevue/inputtext'
import Menu from 'primevue/menu'
import type { MenuItem } from 'primevue/menuitem'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'
import Skeleton from 'primevue/skeleton'
import ToggleSwitch from 'primevue/toggleswitch'
import { useConfirm } from 'primevue/useconfirm'
import { useToast } from 'primevue/usetoast'
import { computed, defineAsyncComponent, h, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, RouterLink, useRoute, useRouter } from 'vue-router'
import { api, upload } from '../api'
import MarkdownBody from '../MarkdownBody.vue'
import { renderMarkdown } from '../markdown'
import { staticHtmlDocument } from '../staticHtml'
import { albumLayout, LAYOUT_LABELS, type GalleryLayout } from '../gallery'
import { jumpToHeading } from '../headings'
import { useSession } from '../stores/session'
import { useTheme } from '../stores/theme'
import { UNCATEGORIZED, useTaxonomy } from '../stores/taxonomy'
import MetadataDialog from './components/MetadataDialog.vue'
import UiIcon from './components/UiIcon.vue'
import { currentPublicArticle, openPublic } from './publicLink'
import { contentsOf, isLinkBook, isNotebook } from './types'
import UploadDialog from './components/UploadDialog.vue'
import { useDocument, type DocumentDetails, type PublicationStatus } from './composables/useDocument'
import { incomingLinks } from './links'
import { draftImageIds, readDraft, removeDraft, writeDraft, type Draft, type DraftWrite } from './drafts'
import InfoTab from './inspector/InfoTab.vue'
import OutlineNav from '../OutlineNav.vue'
import SearchHighlightBar from '../SearchHighlightBar.vue'
import { useSearchHighlight } from '../searchHighlight'
import { searchTerms } from '../searchTerms'
import { pageOf } from '../pdf/page'
import ActivityTab from './inspector/ActivityTab.vue'
import LinksTab from './inspector/LinksTab.vue'
import PublishTab from './inspector/PublishTab.vue'
import VersionsTab from './inspector/VersionsTab.vue'
import { formatLabel, longDateTime, shortDate, type DocumentRow } from './types'
import { useSite } from '../stores/site'

const site = useSite()
type Mode = 'read' | 'edit' | 'split'
type Tab = 'outline' | 'info' | 'versions' | 'links' | 'activity' | 'publish'

const route = useRoute()
const router = useRouter()
const session = useSession()
const taxonomy = useTaxonomy()
const confirm = useConfirm()
const toast = useToast()
const theme = useTheme()

const documentId = computed(() => String(route.params.id))
const versionId = computed(() => typeof route.query.version === 'string' ? route.query.version : undefined)
const doc = useDocument(documentId, versionId)
const { file, historical, shownVersion, draft, dirty, loading, error, saving, saveError } = doc

const PdfView = defineAsyncComponent(() => import('../pdf/PdfView.vue'))
/** One file per version, so the address is always the version's own. */
const pdfUrl = computed(() => file.value?.format === 'pdf' && shownVersion.value
  ? `/api/documents/${encodeURIComponent(file.value.id)}/versions/${encodeURIComponent(shownVersion.value.id)}/download/` : '')
const pdfPage = computed(() => pageOf(route.query.page))
const NotebookView = defineAsyncComponent(() => import('./mistakes/NotebookView.vue'))
/** A mistake notebook keeps this page's frame, but has no editor, versions or publishing. */
const notebook = computed(() => isNotebook(file.value))
const ClipSource = defineAsyncComponent(() => import('./clipper/ClipSource.vue'))
const BookView = defineAsyncComponent(() => import('./linkbooks/BookView.vue'))
/** So does a link book. */
const linkBook = computed(() => isLinkBook(file.value))
const plain = computed(() => !notebook.value && !linkBook.value)
const Monaco = defineAsyncComponent({
  loader: () => import('../MarkdownEditor.vue'),
  loadingComponent: () => h(ProgressSpinner, { 'aria-label': '正在載入編輯器', style: 'width: 2rem; height: 2rem' }),
  errorComponent: () => h(Message, { severity: 'error' }, () => '無法載入編輯器，請重新整理頁面。'),
})

// ---- Modes and rendering ---------------------------------------------------
const mode = ref<Mode>('read')
const note = ref('')
const canEdit = computed(() => session.canEdit && file.value?.format === 'md' && plain.value && !historical.value)
const modes: { value: Mode; label: string }[] = [
  { value: 'read', label: '閱讀' }, { value: 'edit', label: '編輯' }, { value: 'split', label: '分割預覽' },
]
// Picture sizes let gallery layouts (P11b) take their final shape before the pictures load.
const imageSizes = ref<Record<string, [number, number]>>({})
const imageSizesReady = ref(false)
watch(() => [file.value?.id, file.value?.format] as const, async ([id, format]) => {
  imageSizes.value = {}
  imageSizesReady.value = false
  if (!id || format !== 'md' || isLinkBook(file.value)) return
  try {
    const sizes = await api<Record<string, [number, number]>>(`/api/documents/${encodeURIComponent(id)}/image-sizes/`)
    if (file.value?.id === id) {
      imageSizes.value = { ...sizes, ...imageSizes.value }
      imageSizesReady.value = true
    }
  } catch {
    // Without sizes, galleries still work: pictures settle once loaded.
  }
}, { immediate: true })
const albumMode = computed(() => file.value?.presentation === 'gallery')
// The split preview explains which layout the reading page will use, and why.
const albumLayoutLabel = computed(() => {
  const { layout, from } = albumLayout(draft.value, file.value?.gallery_layout ?? '', site.gallery.layout)
  const name = LAYOUT_LABELS[layout]
  if (from === 'document') return name
  if (from === 'block') return `${name}，取自 :::gallery ${layout}`
  return `${name}，系統預設`
})
const rendered = computed(() => renderMarkdown(doc.source.value, {
  imageSizes: imageSizes.value, galleryDefault: site.gallery.layout,
  album: albumMode.value ? { layout: (file.value?.gallery_layout ?? '') as GalleryLayout | '' } : undefined,
}))
/** Many Markdown files open with an H1 equal to the document title; the page header already shows it. */
const leadingTitle = computed(() => {
  const first = rendered.value.headings[0]
  return Boolean(first && first.level === 1 && first.id === 'section-1' && first.text.trim() === file.value?.title.trim())
})
const tocHeadings = computed(() => leadingTitle.value ? rendered.value.headings.slice(1) : rendered.value.headings)
const previewSource = ref('')
const preview = computed(() => renderMarkdown(previewSource.value, {
  sourceLines: true, imageSizes: imageSizes.value, galleryDefault: site.gallery.layout,
}))
watch(draft, (value, _, onCleanup) => {
  const timer = setTimeout(() => { previewSource.value = value }, 170)
  onCleanup(() => clearTimeout(timer))
}, { immediate: true })
const article = ref<HTMLElement>()
const previewPane = ref<HTMLElement>()

/** Images pasted, dropped or picked in the editor go to this document. */
async function uploadImage(image: File) {
  const form = new FormData()
  form.append('file', image)
  const saved = await upload<{ id: string; url: string; width: number; height: number }>(
    `/api/documents/${encodeURIComponent(documentId.value)}/images/`, form)
  imageSizes.value = { ...imageSizes.value, [saved.id]: [saved.width, saved.height] }
  return saved
}
/** Videos can be large: no time limit, progress for the placeholder, and cancelling when the placeholder goes. */
function uploadVideo(video: File, progress: (percent: number) => void, signal: AbortSignal) {
  const form = new FormData()
  form.append('file', video)
  return upload<{ url: string }>(`/api/documents/${encodeURIComponent(documentId.value)}/videos/`, form, progress,
    { timeout: 0, signal })
}
/** Image or video uploads still running in the editor: saving would keep their placeholders, leaving stops them. */
const uploadsRunning = ref(0)
function notify(message: string) {
  toast.add({ severity: 'error', summary: message, life: 6000 })
}

/** Ctrl+S in the editor: go to the version note, where Enter saves. Saving is never a single keystroke. */
function focusNote() {
  const input = document.getElementById('version-note') as HTMLInputElement | null
  input?.focus()
  input?.select()
}

/** Keeps the split preview at the part of the document the editor is showing. */
let editorLine = 1
function syncPreview(line: number) {
  editorLine = line
  const pane = previewPane.value
  if (!pane || mode.value !== 'split') return
  if (line === Infinity) { pane.scrollTop = pane.scrollHeight; return }
  const blocks = Array.from(pane.querySelectorAll<HTMLElement>('[data-source-line]'))
  const paneTop = pane.getBoundingClientRect().top - pane.scrollTop
  const top = (element: HTMLElement) => element.getBoundingClientRect().top - paneTop
  let index = -1
  for (const [position, block] of blocks.entries()) if (Number(block.dataset.sourceLine) <= line) index = position
  if (index < 0 || line <= 1) { pane.scrollTop = 0; return }
  const block = blocks[index], next = blocks[index + 1]
  const from = Number(block.dataset.sourceLine)
  const to = next ? Number(next.dataset.sourceLine) : from + 1
  const end = next ? top(next) : top(block) + block.offsetHeight
  pane.scrollTop = Math.max(0, top(block) + (end - top(block)) * Math.min(1, (line - from) / Math.max(1, to - from)) - 12)
}
// The preview re-renders a moment after typing; put it back where the editor is.
watch(preview, () => syncPreview(editorLine), { flush: 'post' })
watch(mode, next => { if (next !== 'split') editorLine = 1 })

/** ?line=N with ?mode=split (P18b: 編輯第 N 行) puts the cursor on that line. */
const startLine = ref<number>()
watch([documentId, versionId], () => {
  mode.value = 'read'
  focusEditor.value = false
  startLine.value = undefined
  note.value = ''
  closePreview()
  previewError.value = ''
})
// ---- Drafts kept in this browser (P12) ---------------------------------------------
// While editing, the draft is written to localStorage a moment after typing stops (and at once when the
// tab is hidden or closed), so a crash or a reload does not lose it. Coming back offers to restore it.
const draftAccount = computed(() => session.account?.id)
const pendingDraft = ref<Draft>()
const draftChecked = ref(false)
const draftStatus = ref<{ state: DraftWrite; at: number }>()
// Only a draft this page wrote is removed when the changes are undone; another tab may be keeping its own.
let wroteDraft = false
const draftable = computed(() => canEdit.value && file.value?.format === 'md' && !!draftAccount.value)
function checkDraft() {
  pendingDraft.value = undefined
  draftStatus.value = undefined
  wroteDraft = false
  const account = draftAccount.value, current = file.value
  if (!draftable.value || !account || !current) { draftChecked.value = true; return }
  const stored = readDraft(account, current.id)
  // Nothing to offer when it matches the saved text (e.g. saved in another tab).
  if (stored && stored.text === doc.source.value) removeDraft(account, current.id)
  else pendingDraft.value = stored
  draftChecked.value = true
}
function flushDraft() {
  const account = draftAccount.value, current = file.value
  if (!draftChecked.value || pendingDraft.value || !draftable.value || !account || !current) return
  if (!dirty.value) {
    if (wroteDraft) removeDraft(account, current.id)
    wroteDraft = false
    draftStatus.value = undefined
    return
  }
  wroteDraft = true
  const state = writeDraft(account, current.id, {
    text: draft.value, baseId: current.current_version.id, baseNumber: current.current_version.number, savedAt: Date.now(),
  })
  draftStatus.value = { state, at: Date.now() }
}
watch(draft, (_, __, onCleanup) => {
  const timer = setTimeout(flushDraft, 1000)
  onCleanup(() => clearTimeout(timer))
})
const onHide = () => { if (document.visibilityState === 'hidden') flushDraft() }
watch([documentId, versionId], () => { draftChecked.value = false; pendingDraft.value = undefined; draftStatus.value = undefined })
const draftOutdated = computed(() => !!pendingDraft.value && !!file.value && pendingDraft.value.baseId !== file.value.current_version.id)
/** Pictures of this site the draft shows that the 24-hour cleanup has removed since. */
const draftMissingImages = computed(() => {
  if (!pendingDraft.value || !imageSizesReady.value) return 0
  return draftImageIds(pendingDraft.value.text).filter(id => !(id in imageSizes.value)).length
})
const draftNote = computed(() => {
  const status = draftStatus.value
  if (!status || !dirty.value) return ''
  if (status.state === 'too-large') return '文件太大，無法暫存草稿'
  if (status.state === 'unavailable') return '瀏覽器無法暫存草稿'
  return `草稿已暫存 ${new Date(status.at).toLocaleTimeString('zh-TW', { hour: '2-digit', minute: '2-digit', hour12: false })}`
})
const draftTime = (at: number) => new Date(at).toLocaleString('zh-TW', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })
function restoreDraft() {
  const stored = pendingDraft.value
  if (!stored) return
  pendingDraft.value = undefined
  draft.value = stored.text
  setMode('split')
  flushDraft()
}
function dropDraft() {
  const account = draftAccount.value, current = file.value
  if (account && current) removeDraft(account, current.id)
  pendingDraft.value = undefined
}
function downloadDraft() {
  const stored = pendingDraft.value
  if (!stored || !file.value) return
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([stored.text], { type: 'text/markdown;charset=utf-8' }))
  link.download = `${file.value.title.replace(/[\\/:*?"<>|]+/g, ' ').trim() || 'document'}（草稿）.md`
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

// ?mode=split (e.g. right after creating a document) opens the editor with the cursor ready to type.
const focusEditor = ref(false)
watch(() => [loading.value, file.value?.id] as const, ([busy]) => {
  if (busy) return
  site.setTitle(file.value?.title)
  if (!historical.value) checkDraft()
  if (route.query.mode === 'split') {
    const { mode: _ignored, line, ...rest } = route.query
    void router.replace({ query: rest })
    if (canEdit.value) {
      startLine.value = typeof line === 'string' && /^\d+$/.test(line) ? Number(line) : undefined
      focusEditor.value = true
      setMode('split')
    }
  }
  const anchor = window.location.hash.slice(1)
  // A search highlight scrolls to its first match instead.
  if (/^section-\d+$/.test(anchor) && !highlightTerms.value.length) requestAnimationFrame(() => jumpToHeading(article.value, anchor, false))
})

// ---- P16c: words from a search (?hl=) marked in the article ------------------------------------
const highlightTerms = computed(() => searchTerms(typeof route.query.hl === 'string' ? route.query.hl : ''))
function dropHighlight() {
  const { hl: _ignored, ...rest } = route.query
  void router.replace({ query: rest, hash: route.hash })
}
const highlight = useSearchHighlight({
  root: () => article.value,
  terms: () => highlightTerms.value,
  content: () => rendered.value.html,
  enabled: () => file.value?.format === 'md' && mode.value === 'read',
  onClose: dropHighlight,
})
// Editing has no marks to step through: leaving the reading view ends the search.
watch(mode, next => { if (next !== 'read' && highlightTerms.value.length) dropHighlight() })

const editorBar = ref<HTMLElement>()
function setMode(next: Mode) {
  const entering = mode.value === 'read' && next !== 'read'
  mode.value = next
  // The editor is as tall as the window: bring its save bar up under the top bar so all of it is in view.
  if (entering) void nextTick(() => editorBar.value?.scrollIntoView({ block: 'start', behavior: 'smooth' }))
}
// Monaco has one global theme; follow the workspace appearance whenever an editor is on screen.
watch([() => theme.isDark, mode], ([dark, current]) => {
  if (current !== 'read') void import('../monaco').then(({ editor }) => editor.setTheme(dark ? 'vs-dark' : 'vs'))
}, { immediate: true })
// Editing needs the width: hide the inspector while editing, restore the saved preference afterwards.
watch(mode, (next, previous) => {
  if (next !== 'read' && previous === 'read') inspectorOpen.value = false
  else if (next === 'read' && previous !== 'read') inspectorOpen.value = !narrow.matches && storedInspector()
})

async function save() {
  if (uploadsRunning.value) return
  const number = await doc.save(note.value)
  if (!number) return
  if (draftAccount.value && file.value) removeDraft(draftAccount.value, file.value.id)
  draftStatus.value = undefined
  note.value = ''
  toast.add({ severity: 'success', summary: `已儲存為 v${number}`, life: 3000 })
  void loadPublication()
}

function discard() {
  confirm.require({
    header: '捨棄變更',
    message: '編輯區會回到目前版本的內容，未儲存的修改將遺失。',
    acceptProps: { label: '捨棄變更', severity: 'danger' },
    rejectProps: { label: '繼續編輯', severity: 'secondary', text: true },
    accept: () => {
      doc.discard()
      if (draftAccount.value && file.value) removeDraft(draftAccount.value, file.value.id)
      draftStatus.value = undefined
      mode.value = 'read'
    },
  })
}

// ---- HTML preview (sandboxed, short-lived URL) -------------------------------
const previewUrl = ref('')
const previewError = ref('')
const previewLoading = ref(false)
// Each request gets a number so a slow ticket for a previous document/version never replaces a newer one.
let previewRequest = 0
async function openPreview() {
  const request = ++previewRequest
  previewLoading.value = true
  previewError.value = ''
  previewUrl.value = ''
  try {
    const url = await doc.issuePreview()
    if (request === previewRequest) previewUrl.value = url
  } catch (cause) {
    if (request === previewRequest) previewError.value = cause instanceof Error ? cause.message : '目前無法開啟 HTML 預覽。'
  } finally {
    if (request === previewRequest) previewLoading.value = false
  }
}
function closePreview() {
  previewRequest++
  previewLoading.value = false
  previewUrl.value = ''
}

// Loading the preview lets the document fetch its external HTTPS resources, so each
// browser remembers whether to do that on open (default) or only after a click.
const autoPreviewKey = 'knowledge-hub.app.html-autopreview'
function storedAutoPreview() {
  try { return localStorage.getItem(autoPreviewKey) !== 'off' } catch { return true }
}
const autoPreview = ref(storedAutoPreview())
watch(autoPreview, on => {
  try { localStorage.setItem(autoPreviewKey, on ? 'on' : 'off') } catch { /* storage may be disabled */ }
  if (on && !previewUrl.value && !previewLoading.value) void maybeAutoPreview()
})
function maybeAutoPreview() {
  if (!autoPreview.value || loading.value || file.value?.format !== 'html' || !file.value.preview_available) return
  return openPreview()
}
watch(() => [loading.value, file.value?.id, shownVersion.value?.id] as const, ([busy]) => {
  if (!busy) void maybeAutoPreview()
})

// ---- HTML reading copy where preview is off (P26) -----------------------------
// The public site never runs a document's scripts; members read the same script-free copy as the public
// page (sandbox="" and a restrictive CSP, see staticHtml.ts) for the version being viewed.
const readingBody = ref<string>()
const readingError = ref('')
let readingRequest = 0
async function loadReading() {
  const version = shownVersion.value
  if (!file.value || file.value.format !== 'html' || file.value.preview_available || !version) return
  const request = ++readingRequest
  readingBody.value = undefined
  readingError.value = ''
  try {
    const { body } = await api<{ body: string }>(
      `/api/documents/${encodeURIComponent(file.value.id)}/versions/${encodeURIComponent(version.id)}/reading/`)
    if (request === readingRequest) readingBody.value = body
  } catch {
    if (request === readingRequest) readingError.value = '目前無法載入 HTML 內容。'
  }
}
const readingNote = computed(() => file.value?.html_mode === 'interactive'
  ? '網站目前不執行 HTML 文件裡的程式，這裡顯示去掉腳本的靜態版：文字、排版、表格與 SVG 都保留，互動功能請下載原始檔。'
  : '這份文件以靜態版顯示：去掉了腳本，文字、排版、表格與 SVG 都保留，互動功能請下載原始檔。')
const readingDocument = computed(() => readingBody.value === undefined ? '' : staticHtmlDocument(readingBody.value))
watch(() => [loading.value, file.value?.id, shownVersion.value?.id] as const, ([busy]) => {
  if (!busy) void loadReading()
}, { immediate: true })

// ---- Breadcrumb and header --------------------------------------------------
const crumbs = computed(() => file.value ? taxonomy.pathOf(file.value.category) : [])
const versionLine = computed(() => {
  const version = shownVersion.value
  if (!version) return ''
  return `${version.author ?? '系統'} · ${shortDate(version.created_at)}`
})

// ---- Publication status (admin only) ----------------------------------------
const publication = ref<PublicationStatus>()
const publicationError = ref('')
async function loadPublication() {
  publication.value = undefined
  publicationError.value = ''
  if (!session.isAdmin || !file.value || !plain.value) return
  try {
    publication.value = await api<PublicationStatus>(`/api/documents/${encodeURIComponent(file.value.id)}/publication/`)
  } catch (cause) {
    publicationError.value = cause instanceof Error ? cause.message : '無法讀取發布狀態。'
  }
}
watch(() => file.value?.id, loadPublication)
// A new title: publishing checks it against the one the status was read with, so read it again (without blanking it).
watch(() => file.value?.title, async (next, before) => {
  if (!before || next === before || !session.isAdmin || !file.value || !publication.value) return
  try {
    publication.value = await api<PublicationStatus>(`/api/documents/${encodeURIComponent(file.value.id)}/publication/`)
  } catch { /* the next visit reads it again */ }
})
// Admins get live status from the publication API; everyone else uses the detail fields.
const publishedNumber = computed(() => publication.value
  ? publication.value.publication?.version__number
  : file.value?.published_version ?? undefined)
const visibility = computed(() => {
  if (!file.value || (session.isAdmin && !publication.value)) return undefined
  const published = publishedNumber.value
  if (!published) return { kind: 'private', label: '私人' }
  const behind = (file.value?.current_version.number ?? published) - published
  const oldTitle = publication.value?.publication?.title
  const titleNote = oldTitle && oldTitle !== file.value.title ? ' · 標題待更新' : ''
  return behind > 0
    ? { kind: 'lagging', label: `公開 v${published} · 落後 ${behind} 版${titleNote}` }
    : titleNote ? { kind: 'lagging', label: `公開 v${published}${titleNote}` } : { kind: 'public', label: `公開 v${published}` }
})
// The public-site page, for the "在公開站查看" link, the menu and the command palette.
const publicPath = computed(() => file.value && visibility.value && visibility.value.kind !== 'private' ? `/articles/${file.value.id}/` : null)
watch([publicPath, () => file.value?.title], () => {
  currentPublicArticle.value = publicPath.value && file.value ? { id: file.value.id, title: file.value.title } : null
}, { immediate: true })
onBeforeUnmount(() => { currentPublicArticle.value = null })

// ---- Favourite and recent views ----------------------------------------------------
const favoriteBusy = ref(false)
async function toggleFavorite() {
  const current = file.value
  if (!current || favoriteBusy.value) return
  const next = !current.is_favorite
  favoriteBusy.value = true
  doc.applyMetadata({ is_favorite: next })
  try {
    await api(`/api/documents/${encodeURIComponent(current.id)}/favorite/`, next ? 'PUT' : 'DELETE')
    toast.add({ severity: 'success', summary: next ? '已加入收藏' : '已取消收藏', life: 2000 })
  } catch (cause) {
    doc.applyMetadata({ is_favorite: !next })
    toast.add({ severity: 'error', summary: '無法更新收藏', detail: cause instanceof Error ? cause.message : '', life: 4000 })
  } finally {
    favoriteBusy.value = false
  }
}
// Record the visit once per document load (private to the viewer).
watch(() => file.value?.id, id => {
  if (id) void api(`/api/documents/${encodeURIComponent(id)}/view/`, 'POST').catch(() => undefined)
})

// ---- Inspector -------------------------------------------------------------------
const inspectorKey = 'knowledge-hub.app.inspector'
const narrow = window.matchMedia('(max-width: 1100px)')
function storedInspector() {
  try { return localStorage.getItem(inspectorKey) !== 'closed' } catch { return true }
}
// ?panel=versions (anyone) or ?panel=publish (Admins) opens the inspector on that tab.
const requestedTab: Tab | undefined = route.query.panel === 'versions' ? 'versions'
  : route.query.panel === 'publish' && session.isAdmin ? 'publish' : undefined
const inspectorOpen = ref(Boolean(requestedTab) || (!narrow.matches && storedInspector()))
// P14a: the last tab picked in the tab strip is remembered; a tab this document lacks falls back to
// 目錄 (Markdown with at least two headings) or 資訊, without forgetting the remembered choice.
const tabKey = 'knowledge-hub.app.inspector-tab'
function storedTab(): Tab | undefined {
  try { return (localStorage.getItem(tabKey) ?? undefined) as Tab | undefined } catch { return undefined }
}
const hasOutline = computed(() => file.value?.format === 'md' && tocHeadings.value.length >= 2)
const chosenTab = ref<Tab | undefined>(requestedTab ?? storedTab())
const tab = computed<Tab>({
  get: () => chosenTab.value && tabs.value.some(item => item.value === chosenTab.value) ? chosenTab.value
    : hasOutline.value ? 'outline' : 'info',
  set: next => { chosenTab.value = next },
})
function pickTab(next: Tab) {
  tab.value = next
  try { localStorage.setItem(tabKey, next) } catch { /* storage may be disabled */ }
}
const tabs = computed(() => [
  ...(hasOutline.value ? [{ value: 'outline' as const, label: '目錄' }] : []),
  { value: 'info' as const, label: '資訊' },
  ...(!plain.value ? [] : [{ value: 'versions' as const, label: '版本' }, { value: 'links' as const, label: '連結' }]),
  { value: 'activity' as const, label: '活動' },
  ...(session.isAdmin && plain.value ? [{ value: 'publish' as const, label: '發布' }] : []),
])
function setInspector(open: boolean) {
  inspectorOpen.value = open
  if (!narrow.matches && !linkBook.value) {
    try { localStorage.setItem(inspectorKey, open ? 'open' : 'closed') } catch { /* storage may be disabled */ }
  }
}
// A link book is a list, not something to read: it takes the width of the other lists, with the panel closed until
// asked for. That leaves the choice made for documents alone.
watch(linkBook, book => {
  if (book) inspectorOpen.value = Boolean(route.query.panel)
  else if (file.value) inspectorOpen.value = !narrow.matches && storedInspector()
}, { flush: 'sync' })
function openTab(next: Tab) {
  tab.value = next
  setInspector(true)
}
function onNarrowChange(event: MediaQueryListEvent) {
  inspectorOpen.value = !event.matches && !linkBook.value && storedInspector()
}

function jump(id: string) {
  if (narrow.matches) inspectorOpen.value = false
  mode.value = 'read'
  requestAnimationFrame(() => jumpToHeading(article.value, id))
}

// ---- Actions menu -------------------------------------------------------------
const moreMenu = ref<InstanceType<typeof Menu>>()
const uploadOpen = ref(false)
const editing = ref<DocumentRow>()
const asRow = computed<DocumentRow | undefined>(() => file.value as DocumentRow | undefined)

const menuItems = computed<MenuItem[]>(() => {
  if (!file.value) return []
  if (!plain.value) {
    return session.canEdit ? [
      { label: '編輯標題與標籤', command: () => { editing.value = asRow.value } },
      { separator: true }, { label: '移入回收桶', class: 'danger-item', command: moveToTrash },
    ] : []
  }
  const items: MenuItem[] = [{ label: historical.value ? `下載 v${historical.value.number}` : '下載原始檔', url: doc.downloadUrl.value }]
  if (publicPath.value) items.push({ label: '在公開站查看', command: () => openPublic(publicPath.value!) })
  if (session.canEdit) {
    items.push(
      { label: '編輯標題與標籤', command: () => { editing.value = asRow.value } },
    )
    // P27a: only admins add HTML and PDF versions.
    if (file.value.format === 'md' || session.isAdmin) items.push({ label: '上傳新版本', command: () => { uploadOpen.value = true } })
  }
  if (session.canEdit) items.push({ separator: true }, { label: '移入回收桶', class: 'danger-item', command: moveToTrash })
  return items
})

async function moveToTrash() {
  const current = file.value
  if (!current) return
  const linked = (await incomingLinks([current.id]))[current.id] ?? 0
  confirm.require({
    header: '移入回收桶',
    message: `「${current.title}」與${contentsOf(current)}會移入回收桶${publishedNumber.value ? '，公開網址也會立即失效' : ''}。之後可從回收桶還原。`
      + (linked ? `\n有 ${linked} 份文件連到這份文件，移入回收桶後這些連結會失效。` : ''),
    acceptProps: { label: '移入回收桶', severity: 'danger' },
    rejectProps: { label: '取消', severity: 'secondary', text: true },
    accept: async () => {
      try {
        await api(`/api/documents/${encodeURIComponent(current.id)}/`, 'DELETE')
        doc.discard()
        toast.add({ severity: 'success', summary: '已移入回收桶', detail: current.title, life: 3000 })
        await router.push(current.category ? { name: 'app-collection', params: { id: current.category } } : { name: 'app-library' })
      } catch (cause) {
        toast.add({ severity: 'error', summary: '無法移入回收桶', detail: cause instanceof Error ? cause.message : '', life: 5000 })
      }
    },
  })
}

function onMetadataSaved(saved: DocumentRow) {
  editing.value = undefined
  doc.applyMetadata(saved as Partial<DocumentDetails>)
}

function onUploaded() {
  void doc.load()
  void loadPublication()
}

function onRestored() {
  void router.replace({ name: 'app-document', params: { id: documentId.value } })
  void doc.load()
  void loadPublication()
}

// ---- Leaving with unsaved changes ------------------------------------------------
function canLeave() {
  if (saving.value) return false
  if (uploadsRunning.value) return window.confirm('還有檔案正在上傳，離開會中斷上傳並捨棄未儲存的草稿，要繼續嗎？')
  return !dirty.value || window.confirm('離開會捨棄未儲存的草稿，要繼續嗎？')
}
function beforeUnload(event: BeforeUnloadEvent) {
  if (dirty.value || saving.value || uploadsRunning.value) {
    event.preventDefault()
    event.returnValue = ''
  }
}
onBeforeRouteLeave(canLeave)
onBeforeRouteUpdate((to, from) => (to.params.id === from.params.id && to.query.version === from.query.version) || canLeave())
onMounted(() => {
  window.addEventListener('beforeunload', beforeUnload)
  window.addEventListener('pagehide', flushDraft)
  document.addEventListener('visibilitychange', onHide)
  narrow.addEventListener('change', onNarrowChange)
})
onBeforeUnmount(() => {
  flushDraft()
  window.removeEventListener('pagehide', flushDraft)
  document.removeEventListener('visibilitychange', onHide)
  doc.abort()
  window.removeEventListener('beforeunload', beforeUnload)
  narrow.removeEventListener('change', onNarrowChange)
})
</script>

<template>
  <div class="doc-page" :class="{ 'with-inspector': inspectorOpen && file }">
    <header class="topbar">
      <nav class="crumbs" aria-label="目前位置">
        <RouterLink :to="{ name: 'app-library' }">全部文件</RouterLink>
        <template v-if="file">
          <template v-for="item in crumbs" :key="item.id">
            <span aria-hidden="true">/</span>
            <RouterLink :to="{ name: 'app-collection', params: { id: item.id } }">{{ item.name }}</RouterLink>
          </template>
          <template v-if="!crumbs.length">
            <span aria-hidden="true">/</span>
            <RouterLink :to="{ name: 'app-collection', params: { id: UNCATEGORIZED } }">未分類</RouterLink>
          </template>
        </template>
      </nav>
      <div v-if="file" class="actions">
        <button type="button" class="icon-button star" :class="{ on: file.is_favorite }" :aria-pressed="Boolean(file.is_favorite)"
          :aria-label="file.is_favorite ? '取消收藏' : '加入收藏'" :disabled="favoriteBusy" @click="toggleFavorite">
          <UiIcon name="star" :size="18" :filled="file.is_favorite" />
        </button>
        <Button v-if="session.isAdmin && plain" outlined severity="secondary" size="small" class="action-button" @click="openTab('publish')">
          <UiIcon name="globe" :size="16" /><span>發布管理</span>
        </Button>
        <Button v-if="canEdit && mode === 'read'" size="small" class="action-button" @click="setMode('split')">
          <UiIcon name="edit" :size="16" /><span>編輯</span>
        </Button>
        <button v-if="menuItems.length" type="button" class="icon-button" aria-label="更多操作" aria-haspopup="menu" aria-controls="doc-menu"
          @click="moreMenu?.toggle($event)">
          <UiIcon name="more" :size="18" />
        </button>
        <button type="button" class="icon-button" :class="{ pressed: inspectorOpen }" aria-label="資訊面板"
          :aria-pressed="inspectorOpen" aria-controls="doc-inspector" @click="setInspector(!inspectorOpen)">
          <UiIcon name="panel" :size="18" />
        </button>
        <Menu id="doc-menu" ref="moreMenu" :model="menuItems" popup />
      </div>
    </header>

    <div class="layout">
      <section class="content" :class="{ editing: mode !== 'read', wide: linkBook }" aria-label="文件內容">
        <div v-if="loading" class="skeleton" aria-busy="true">
          <Skeleton width="60%" height="2.25rem" />
          <Skeleton width="40%" />
          <Skeleton width="100%" height="1rem" class="gap" />
          <Skeleton width="95%" />
          <Skeleton width="88%" />
          <Skeleton width="92%" />
        </div>

        <div v-else-if="error" class="state">
          <UiIcon name="alert" :size="28" />
          <p class="state-title">{{ error }}</p>
          <div class="state-actions">
            <Button label="重新載入" outlined @click="doc.load()" />
            <Button label="回到文件清單" text @click="router.push({ name: 'app-library' })" />
          </div>
        </div>

        <NotebookView v-else-if="file && notebook" :document="file" @changed="doc.applyMetadata" />
        <BookView v-else-if="file && linkBook" :document="file" @changed="doc.applyMetadata" />

        <template v-else-if="file && shownVersion">
          <div class="head">
            <Message v-if="historical" severity="info" class="banner">
              正在檢視舊版 v{{ historical.number }}（{{ longDateTime(historical.created_at) }}）。
              <RouterLink :to="{ name: 'app-document', params: { id: file.id } }">回到目前版本 v{{ file.current_version.number }}</RouterLink>
            </Message>
            <h1>{{ file.title }}</h1>
            <div class="meta">
              <span class="chip">{{ formatLabel(file.format) }}</span>
              <span v-if="shownVersion.page_count" class="chip">{{ shownVersion.page_count.toLocaleString() }} 頁</span>
              <span class="chip">v{{ shownVersion.number }}</span>
              <button v-if="visibility && session.isAdmin" type="button" class="chip status" :class="visibility.kind" @click="openTab('publish')">
                <span class="dot" aria-hidden="true" />{{ visibility.label }}
              </button>
              <span v-else-if="visibility" class="chip status" :class="visibility.kind">
                <span class="dot" aria-hidden="true" />{{ visibility.label }}
              </span>
              <a v-if="publicPath" :href="publicPath" target="_blank" rel="noopener" class="public-link"
                :title="visibility?.kind === 'lagging' ? '公開站顯示的是已發布的版本，不是目前的版本' : undefined">
                在公開站查看<UiIcon name="external" :size="13" />
              </a>
              <span class="byline">{{ versionLine }}</span>
            </div>
            <ClipSource v-if="file.clipped" :source="file.clipped" />
            <div v-if="canEdit" class="modes" role="group" aria-label="檢視模式">
              <button v-for="item in modes" :key="item.value" type="button" class="mode" :class="{ on: mode === item.value }"
                :aria-pressed="mode === item.value" :disabled="saving || (uploadsRunning > 0 && item.value === 'read')"
                :title="uploadsRunning && item.value === 'read' ? '檔案上傳完成後才能切換到閱讀' : undefined"
                @click="setMode(item.value)">{{ item.label }}</button>
            </div>
          </div>

          <!-- Draft kept in this browser (P12) -->
          <div v-if="pendingDraft && file.format === 'md'" class="draft-banner" :class="{ outdated: draftOutdated }" role="status">
            <UiIcon :name="draftOutdated ? 'alert' : 'info'" :size="18" />
            <div class="draft-banner-text">
              <p>你有一份尚未儲存的草稿（{{ draftTime(pendingDraft.savedAt) }} 暫存）。</p>
              <p v-if="draftOutdated">
                草稿是根據 v{{ pendingDraft.baseNumber }} 編輯的，之後已有新版本（目前是 v{{ file.current_version.number }}）。
                恢復並儲存，會以草稿內容成為 v{{ file.current_version.number + 1 }}，之後版本的修改不會併入（仍保留在版本歷史中）。
                建議先下載草稿，或到版本歷史比對再決定。
              </p>
              <p v-if="draftMissingImages">草稿中有 {{ draftMissingImages }} 張圖片已被清除（超過 24 小時沒有存進任何版本），需要重新貼上。</p>
            </div>
            <div class="draft-banner-actions">
              <Button label="恢復草稿" size="small" @click="restoreDraft" />
              <Button label="下載草稿" size="small" severity="secondary" outlined @click="downloadDraft" />
              <Button label="捨棄草稿" size="small" severity="secondary" text @click="dropDraft" />
            </div>
          </div>

          <SearchHighlightBar v-if="highlightTerms.length && mode === 'read' && !pdfUrl" :terms="highlightTerms" :count="highlight.count.value"
            :index="highlight.index.value" :unsupported="file.format !== 'md'" @previous="highlight.previous" @next="highlight.next"
            @close="highlight.close" />

          <!-- Markdown: read -->
          <div v-if="file.format === 'md' && mode === 'read'" ref="article" class="reading" :class="{ 'skip-title': leadingTitle }">
            <MarkdownBody :rendered="rendered" download doc-links />
          </div>

          <!-- Markdown: edit / split -->
          <div v-else-if="file.format === 'md'" class="editor">
            <form ref="editorBar" class="editor-bar" @submit.prevent="save">
              <span class="draft-state" :class="{ dirty }" role="status">
                <span class="dot" aria-hidden="true" />{{ dirty ? '尚未儲存的變更' : '沒有變更' }}
              </span>
              <span v-if="draftNote" class="draft-note" :class="{ warn: draftStatus?.state !== 'saved' }">{{ draftNote }}</span>
              <label for="version-note" class="ui-visually-hidden">更新說明</label>
              <InputText id="version-note" v-model="note" maxlength="500" placeholder="更新說明（選填），按 Enter 儲存" size="small"
                class="note" :disabled="saving" />
              <Button v-if="dirty" type="button" label="捨棄變更" text severity="secondary" size="small" :disabled="saving" @click="discard" />
              <span v-if="uploadsRunning" class="upload-wait" role="status">檔案上傳中，完成後才能儲存</span>
              <Button type="submit" :label="`儲存為 v${file.current_version.number + 1}`" size="small" :loading="saving"
                :disabled="!dirty || !draft.trim() || uploadsRunning > 0" />
            </form>
            <Message v-if="saveError" severity="error" size="small" class="save-error">{{ saveError }}</Message>
            <div class="panes" :class="{ split: mode === 'split' }">
              <Monaco v-model="draft" :readonly="saving" :autofocus="focusEditor" :start-line="startLine" :upload-image="uploadImage" :document-id="file.id" :category-id="file.category"
                :upload-video="uploadVideo" @notify="notify" @uploading="uploadsRunning = $event"
                @save="focusNote" @scroll-line="syncPreview" />
              <div v-if="mode === 'split'" ref="previewPane" class="preview" aria-label="即時預覽">
                <span class="preview-label">即時預覽</span>
                <p v-if="albumMode" class="album-note" role="note">
                  閱讀頁與公開文章以「相簿模式」呈現（{{ albumLayoutLabel }}）：所有圖片集中成一本相簿，文字放在上方當作說明。
                  每張圖片的說明請寫在 <code>![說明]</code> 裡。
                </p>
                <MarkdownBody :rendered="preview" download doc-links />
              </div>
            </div>
          </div>

          <!-- PDF -->
          <template v-else-if="pdfUrl">
            <Message v-if="file.has_text === false && !historical" severity="info" size="small" class="banner">
              這份 PDF 沒有文字（可能是掃描檔），搜尋不到內文。
            </Message>
            <PdfView :url="pdfUrl" :page="pdfPage" :find="highlightTerms.join(' ')" />
          </template>

          <!-- HTML -->
          <div v-else class="html">
            <template v-if="file.preview_available">
              <Message severity="warn" size="small">
                HTML 預覽在隔離的沙箱中執行。相容模式可載入外部 HTTPS 資源，外部服務可能收到你的連線資訊。關閉「自動載入」後，需按下按鈕才會載入。
              </Message>
              <div class="html-actions">
                <Button :label="previewUrl ? '重新載入預覽' : '開啟 HTML 預覽'" size="small" :loading="previewLoading" @click="openPreview" />
                <Button v-if="previewUrl" label="關閉預覽" text size="small" @click="closePreview" />
                <span class="auto-preview">
                  <ToggleSwitch v-model="autoPreview" input-id="html-autopreview" />
                  <label for="html-autopreview">自動載入</label>
                </span>
                <a :href="doc.downloadUrl.value" class="download">下載原始檔</a>
              </div>
              <Message v-if="previewError" severity="error" size="small">{{ previewError }}</Message>
              <p v-if="previewUrl" class="frame-label">以下是文件內容，不是本站的介面。</p>
              <iframe v-if="previewUrl" :key="previewUrl" :src="previewUrl" title="HTML 文件沙箱預覽"
                sandbox="allow-scripts" referrerpolicy="no-referrer" class="html-frame" />
            </template>
            <template v-else>
              <div class="reading-note">
                <p>{{ readingNote }}</p>
                <a :href="doc.downloadUrl.value" class="download">下載原始檔</a>
              </div>
              <div v-if="readingError" class="reading-error" role="alert">
                <Message severity="error" size="small">{{ readingError }}</Message>
                <Button label="重試" size="small" text @click="loadReading" />
              </div>
              <Skeleton v-else-if="readingBody === undefined" height="32rem" class="reading-skeleton" />
              <iframe v-else :key="shownVersion.id" :srcdoc="readingDocument" sandbox="" referrerpolicy="no-referrer"
                title="HTML 文件靜態版" class="html-frame" />
            </template>
          </div>
        </template>
      </section>

      <div v-if="inspectorOpen && file" class="scrim" aria-hidden="true" @click="setInspector(false)" />
      <aside v-if="inspectorOpen && file" id="doc-inspector" class="inspector" aria-label="文件資訊面板">
        <div class="tabs" role="tablist" aria-label="面板分頁">
          <button v-for="item in tabs" :id="`tab-${item.value}`" :key="item.value" type="button" role="tab" class="tab"
            :class="{ on: tab === item.value }" :aria-selected="tab === item.value" :aria-controls="`panel-${item.value}`"
            @click="pickTab(item.value)">{{ item.label }}</button>
          <span class="tabs-spacer" />
          <button type="button" class="icon-button close" aria-label="關閉資訊面板" @click="setInspector(false)">
            <UiIcon name="close" :size="16" />
          </button>
        </div>
        <div :id="`panel-${tab}`" role="tabpanel" :aria-labelledby="`tab-${tab}`" class="panel">
          <div v-if="tab === 'outline'" class="outline-panel">
            <OutlineNav :headings="tocHeadings" :root="article" @jump="jump" />
          </div>
          <InfoTab v-else-if="tab === 'info'" :document="file" :editable="session.canEdit"
            :published-title="publication ? publication.publication?.title ?? null : undefined"
            @updated="doc.applyMetadata" @publish="openTab('publish')" />
          <VersionsTab v-else-if="tab === 'versions'" :document="file" :shown-id="historical?.id" :can-restore="session.canEdit"
            :can-delete="session.isAdmin"
            :published-number="publishedNumber" @restored="onRestored" />
          <LinksTab v-else-if="tab === 'links'" :document-id="file.id" :revision="`${file.current_version.id}-${file.updated_at}`" />
          <ActivityTab v-else-if="tab === 'activity'" :document-id="file.id" :revision="`${file.current_version.id}-${file.updated_at}`" />
          <PublishTab v-else :document="file" :status="publication" :error="publicationError"
            @updated="doc.applyMetadata" @changed="status => { publication = status }" />
        </div>
      </aside>
    </div>

    <UploadDialog v-if="asRow" v-model:visible="uploadOpen" :target="asRow"
      @uploaded="onUploaded" />
    <MetadataDialog :document="editing" @close="editing = undefined" @saved="onMetadataSaved" />
  </div>
</template>

<style scoped>
.doc-page { min-height: 100vh; display: flex; flex-direction: column; }
.topbar {
  position: sticky; top: 0; z-index: 10; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: var(--ui-space-2) var(--ui-space-4); min-height: var(--ui-topbar-height); padding: var(--ui-space-2) var(--ui-space-5);
  box-sizing: border-box; border-bottom: 1px solid var(--ui-border); background: var(--ui-bg-surface);
}
.crumbs { display: flex; flex-wrap: wrap; align-items: center; gap: .375rem; min-width: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.crumbs a { color: inherit; text-decoration: none; }
.crumbs a:hover { color: var(--ui-accent); text-decoration: underline; }
.actions { display: flex; align-items: center; gap: var(--ui-space-2); }
.action-button { gap: var(--ui-space-2); }
.icon-button {
  display: grid; place-items: center; width: 2.25rem; height: 2.25rem; border: 1px solid var(--ui-border-strong);
  border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text-secondary); cursor: pointer;
}
.icon-button:hover { background: var(--ui-bg-subtle); }
.icon-button.star { border-color: transparent; }
.icon-button.star.on { color: #d99a00; }
.icon-button.pressed { background: var(--ui-accent-soft); border-color: var(--ui-accent); color: var(--ui-accent-on-soft); }

.layout { flex: 1; display: flex; align-items: stretch; min-height: 0; }
.content { flex: 1; min-width: 0; padding: var(--ui-space-6) clamp(1rem, 4vw, 3.5rem) var(--ui-space-7); box-sizing: border-box; }
/* Markdown and HTML read in the same 74rem column as the public article page, title included (Markdown was 48rem until 2026-11-24). */
.content > * { max-width: 74rem; margin-inline: auto; }
/* A link book lines up with the document lists. */
.content.wide { padding: var(--ui-space-6) var(--ui-gutter) var(--ui-space-7); }
.content.wide > * { max-width: calc(100rem - 2 * var(--ui-gutter)); margin-inline: 0; }
/* Writing Markdown uses all the room there is (the inspector is closed while editing). */
.content.editing > * { max-width: 120rem; }
.skeleton { display: grid; gap: var(--ui-space-3); }
.skeleton .gap { margin-top: var(--ui-space-5); }
.state { display: grid; justify-items: center; gap: var(--ui-space-3); padding: var(--ui-space-7) 0; color: var(--ui-text-muted); text-align: center; }
.state-title { margin: 0; color: var(--ui-text); font-weight: 600; font-size: var(--ui-text-lg); }
.state-actions { display: flex; gap: var(--ui-space-2); }

.head { margin-bottom: var(--ui-space-5); }
.banner { margin-bottom: var(--ui-space-4); }
.banner a { color: inherit; font-weight: 600; }
h1 { margin: 0 0 var(--ui-space-3); font-size: var(--ui-text-title); line-height: 1.25; font-weight: 700; letter-spacing: -.01em; overflow-wrap: anywhere; }
.meta { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2); color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.chip { display: inline-flex; align-items: center; gap: .375rem; padding: 2px var(--ui-space-2); border: 0; border-radius: var(--ui-radius-sm); background: var(--ui-bg-muted); color: var(--ui-text-secondary); font: inherit; font-size: var(--ui-text-sm); font-weight: 500; }
.chip.status { font-weight: 600; cursor: pointer; }
.chip .dot { width: 6px; height: 6px; border-radius: 50%; }
.chip.public { background: var(--ui-public-bg); color: var(--ui-public-text); }
.chip.public .dot { background: var(--ui-public-dot); }
.chip.lagging { background: var(--ui-lagging-bg); color: var(--ui-lagging-text); }
.chip.lagging .dot { background: var(--ui-lagging-dot); }
.chip.private { background: var(--ui-private-bg); color: var(--ui-private-text); }
.chip.private .dot { background: var(--ui-private-dot); }
.byline { margin-left: var(--ui-space-1); }
.modes { display: inline-flex; gap: 2px; margin-top: var(--ui-space-5); padding: 3px; border-radius: .5625rem; background: var(--ui-bg-muted); }
.mode { min-height: 1.875rem; padding: 0 .875rem; border: 0; border-radius: .4375rem; background: transparent; color: var(--ui-text-muted); font: inherit; font-size: var(--ui-text-sm); font-weight: 500; cursor: pointer; }
.mode.on { background: var(--ui-bg-surface); color: var(--ui-text); font-weight: 600; box-shadow: var(--ui-shadow-sm); }
.mode:disabled { cursor: default; }

/* Reading typography */
.reading, .preview { color: var(--ui-text-reading-color); font-size: var(--ui-text-reading); line-height: var(--ui-leading-reading); overflow-wrap: anywhere; }
.reading :deep(.markdown-body > div > *:first-child) { margin-top: 0; }
.reading.skip-title :deep(.markdown-body > div > h1:first-child) { display: none; }
.reading.skip-title :deep(.markdown-body > div > h1:first-child + *) { margin-top: 0; }
.reading :deep(h1), .reading :deep(h2), .reading :deep(h3), .reading :deep(h4),
.preview :deep(h1), .preview :deep(h2), .preview :deep(h3), .preview :deep(h4) {
  color: var(--ui-text); line-height: 1.35; scroll-margin-top: calc(var(--ui-topbar-height) + 1rem);
}
.reading :deep(h1) { font-size: 1.625rem; margin: 2.25rem 0 .75rem; }
.reading :deep(h2) { font-size: 1.375rem; margin: 2.25rem 0 .75rem; }
.reading :deep(h3) { font-size: 1.1875rem; margin: 1.75rem 0 .5rem; }
.reading :deep(h4) { font-size: 1.0625rem; margin: 1.5rem 0 .5rem; }
.reading :deep(p), .reading :deep(ul), .reading :deep(ol), .reading :deep(blockquote) { margin: 0 0 1.125rem; }
.reading :deep(a), .preview :deep(a) { color: var(--ui-accent); text-underline-offset: .18em; }
.reading :deep(:not(pre) > code), .preview :deep(:not(pre) > code) {
  padding: .125rem .375rem; border-radius: var(--ui-radius-sm); background: var(--ui-code-inline-bg); font-size: .875em;
}
.reading :deep(pre), .preview :deep(pre) {
  overflow-x: auto; margin: 0 0 1.25rem; padding: var(--ui-space-4) 1.125rem; border: 1px solid var(--ui-border);
  border-radius: var(--ui-radius-lg); background: var(--ui-bg-subtle); font-size: .8125rem; line-height: 1.7;
}
.reading :deep(blockquote), .preview :deep(blockquote) { padding: .25rem 1rem; border-left: 3px solid var(--ui-border-strong); color: var(--ui-text-secondary); }
.reading :deep(table), .preview :deep(table) { display: block; max-width: 100%; overflow-x: auto; margin: 0 0 1.25rem; border-collapse: collapse; font-size: .9375rem; }
.reading :deep(th), .reading :deep(td), .preview :deep(th), .preview :deep(td) { padding: .5rem .875rem; border: 1px solid var(--ui-border); text-align: left; }
.reading :deep(th), .preview :deep(th) { background: var(--ui-bg-subtle); font-weight: 600; }
.reading :deep(img), .preview :deep(img) { max-width: 100%; height: auto; border-radius: var(--ui-radius-md); }
.reading :deep(hr) { border: 0; border-top: 1px solid var(--ui-border); margin: 2rem 0; }

/* Editor */
/* Editor and preview fill the window below the top bar and the save bar (was 100vh - 23rem until 2026-11-24). */
.editor { --editor-height: clamp(28rem, calc(100vh - var(--ui-topbar-height) - 6.5rem), 90rem); display: grid; gap: var(--ui-space-3); }
.editor-bar {
  scroll-margin-top: calc(var(--ui-topbar-height) + var(--ui-space-3));
  display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2); padding: var(--ui-space-2) var(--ui-space-3);
  border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-subtle);
}
.draft-state { display: inline-flex; align-items: center; gap: .375rem; margin-right: auto; color: var(--ui-text-muted); font-size: var(--ui-text-sm); font-weight: 600; }
.draft-state .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--ui-private-dot); }
.draft-state.dirty { color: var(--ui-lagging-text); }
.draft-state.dirty .dot { background: var(--ui-lagging-dot); }
.note { flex: 1 1 14rem; max-width: 24rem; }
.album-note { margin: 0 0 var(--ui-space-3); padding: var(--ui-space-2) var(--ui-space-3); border-radius: var(--ui-radius-md); background: var(--ui-accent-soft); color: var(--ui-accent-on-soft); font-size: var(--ui-text-sm); line-height: 1.6; }
.album-note code { font-size: .9em; }
.draft-note { color: var(--ui-text-muted); font-size: var(--ui-text-xs); white-space: nowrap; }
.draft-note.warn { color: var(--ui-lagging-text); }
.draft-banner {
  display: flex; flex-wrap: wrap; align-items: flex-start; gap: var(--ui-space-3); margin: 0 0 var(--ui-space-4); padding: var(--ui-space-3) var(--ui-space-4);
  border: 1px solid var(--ui-accent); border-radius: var(--ui-radius-md); background: var(--ui-accent-soft); color: var(--ui-accent-on-soft);
}
.draft-banner.outdated { border-color: var(--ui-lagging-border); background: var(--ui-lagging-bg); color: var(--ui-lagging-text); }
.draft-banner-text { flex: 1 1 18rem; min-width: 0; }
.draft-banner-text p { margin: 0; line-height: 1.6; font-size: var(--ui-text-sm); }
.draft-banner-text p + p { margin-top: var(--ui-space-1); }
.draft-banner-actions { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.upload-wait { color: var(--ui-accent); font-size: var(--ui-text-sm); font-weight: 600; white-space: nowrap; }
.panes { display: grid; gap: var(--ui-space-3); min-height: var(--editor-height); }
.panes.split { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.preview {
  max-height: var(--editor-height); overflow: auto; padding: var(--ui-space-4) var(--ui-space-5);
  border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); box-sizing: border-box; font-size: 1rem;
}
.preview-label { display: block; margin-bottom: var(--ui-space-2); color: var(--ui-text-muted); font-size: var(--ui-text-xs); font-weight: 600; }

/* HTML */
.html { display: grid; gap: var(--ui-space-3); }
.html-actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2); }
.auto-preview { display: inline-flex; align-items: center; gap: var(--ui-space-2); margin-left: var(--ui-space-2); color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.auto-preview label { cursor: pointer; }
.download { margin-left: auto; color: var(--ui-accent); font-size: var(--ui-text-sm); font-weight: 600; }
.content { --search-bar-top: calc(var(--ui-topbar-height) + .75rem); }  /* below the top bar, or the phone header (same height) */
.frame-label { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-xs); }
.reading-note { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--ui-space-2) var(--ui-space-4); }
.reading-note p { margin: 0; flex: 1 1 24rem; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.reading-error { display: flex; align-items: center; gap: var(--ui-space-2); }
.reading-skeleton { border-radius: var(--ui-radius-lg); }
.html-frame { box-sizing: border-box; width: 100%; min-height: 72vh; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: #fff; }

/* Inspector */
.inspector {
  flex: none; width: var(--ui-inspector-width); box-sizing: border-box; border-left: 1px solid var(--ui-border);
  background: var(--ui-bg-panel); position: sticky; top: var(--ui-topbar-height); align-self: flex-start;
  height: calc(100vh - var(--ui-topbar-height)); overflow-y: auto;
}
/* Up to six tabs (目錄 … 公開) and the close button share 20rem: keep labels on one line; scroll sideways if a font runs wide. */
.tabs {
  position: sticky; top: 0; z-index: 1; display: flex; align-items: center; gap: 2px; padding: var(--ui-space-2) var(--ui-space-2) 0;
  border-bottom: 1px solid var(--ui-border); background: var(--ui-bg-panel); overflow-x: auto; scrollbar-width: none;
}
.tab { flex: none; white-space: nowrap; min-height: 2.375rem; padding: 0 .375rem; border: 0; border-bottom: 2px solid transparent; background: transparent; color: var(--ui-text-muted); font: inherit; font-weight: 500; cursor: pointer; }
.tab:hover { color: var(--ui-text); }
.tab.on { border-bottom-color: var(--ui-accent); color: var(--ui-accent-on-soft); font-weight: 600; }
.tabs-spacer { flex: 1; }
.close { flex: none; width: 2rem; height: 2rem; border: 0; background: transparent; margin-bottom: var(--ui-space-1); }
.scrim { display: none; }
.outline-panel { padding: var(--ui-space-4) var(--ui-space-4) var(--ui-space-6); }

@media (max-width: 1100px) {
  .inspector {
    position: fixed; z-index: 45; top: 0; right: 0; height: 100%; width: min(90vw, 22rem);
    box-shadow: var(--ui-shadow-lg);
  }
  .scrim { display: block; position: fixed; z-index: 44; inset: 0; background: rgb(16 24 40 / .35); }
  .panes.split { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 900px) {
  .topbar { position: static; padding-inline: var(--ui-space-4); }
  .editor-bar { scroll-margin-top: var(--ui-space-3); }
}
.public-link { display: inline-flex; align-items: center; gap: .25rem; color: var(--ui-accent); font-size: var(--ui-text-sm); font-weight: 600; text-decoration: none; }
.public-link:hover { text-decoration: underline; }
</style>
