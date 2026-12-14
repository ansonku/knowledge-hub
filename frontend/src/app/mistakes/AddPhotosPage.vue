<script setup lang="ts">
// Photos for a notebook, one question each. They stay in this browser until 存成 N 題, then go up one at a time;
// one that fails does not hold back the others and can be tried again.
import Button from 'primevue/button'
import Message from 'primevue/message'
import Skeleton from 'primevue/skeleton'
import { useToast } from 'primevue/usetoast'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave, RouterLink, useRoute, useRouter } from 'vue-router'
import { api, ApiError, upload } from '../../api'
import { overLimit } from '../../fileLimits'
import { useMistakes } from '../../stores/mistakes'
import { useSession } from '../../stores/session'
import { useSite } from '../../stores/site'
import { useTaxonomy } from '../../stores/taxonomy'
import UiIcon from '../components/UiIcon.vue'
import { PHOTO_TYPES, pastedFiles, photoProblem, problemOf, takePhotos, type MistakeItem, type Notebook } from './mistakes'
import StarRating from './StarRating.vue'

type Shot = {
  key: number; file: File; src: string; stars: number; reason: string; note: string
  state: 'ready' | 'sending' | 'saved' | 'failed'; progress: number; message: string
  /** The photo is a question already: trying again cannot help. */
  twin: boolean; item?: string
}

const route = useRoute()
const router = useRouter()
const mistakes = useMistakes()
const session = useSession()
const site = useSite()
const taxonomy = useTaxonomy()
const toast = useToast()
site.setTitle('加照片')

const id = String(route.params.id)
const base = `/api/mistakes/books/${encodeURIComponent(id)}/`
const book = ref<Notebook>()
const error = ref('')
const shots = ref<Shot[]>([])
const refused = ref<{ name: string; why: string }[]>([])
const saving = ref(false)
let nextKey = 1

async function load() {
  error.value = ''
  try {
    const [found] = await Promise.all([api<Notebook>(base), mistakes.load()])
    book.value = found
    add(takePhotos())
  } catch (cause) {
    error.value = cause instanceof ApiError && cause.status === 404 ? '找不到這份錯題本，可能已移入回收桶。'
      : problemOf(cause)
  }
}

const started = computed(() => book.value?.items.length ?? 0)
const left = computed(() => shots.value.filter(shot => shot.state !== 'saved'))
const done = computed(() => shots.value.length - left.value.length)
// Numbers follow the questions already there. A failed photo is put back in its place once it is saved.
const numberOf = (index: number) => started.value + index + 1
const back = { name: 'app-document', params: { id } }

function add(files: Iterable<File>) {
  refused.value = []
  for (const file of files) {
    const why = photoProblem(file) || overLimit('image', file.size, session.limits)
      || (started.value + shots.value.length >= mistakes.maxItems ? `一份錯題本最多 ${mistakes.maxItems} 題，請另外建立一份。` : '')
    if (why) { refused.value.push({ name: file.name, why }); continue }
    shots.value.push({
      key: nextKey++, file, src: URL.createObjectURL(file), stars: 0, reason: '', note: '', state: 'ready', progress: 0, message: '', twin: false,
    })
  }
}
function onPick(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.files && !saving.value) add(Array.from(input.files))
  input.value = ''
}

// Once something was saved the order is settled on the server: only photos not sent yet trade places.
const canMove = (index: number, by: -1 | 1) => !saving.value && shots.value[index].state !== 'saved'
  && Boolean(shots.value[index + by]) && shots.value[index + by].state !== 'saved'
function move(index: number, by: -1 | 1) {
  if (!canMove(index, by)) return
  const [shot] = shots.value.splice(index, 1)
  shots.value.splice(index + by, 0, shot)
}
function drop(index: number) {
  URL.revokeObjectURL(shots.value[index].src)
  shots.value.splice(index, 1)
}

// ---- Saving ---------------------------------------------------------------------------------------------------
async function save() {
  if (saving.value || !left.value.length) return
  saving.value = true
  refused.value = []
  for (const shot of shots.value) {
    if (shot.state === 'saved' || shot.twin) continue
    Object.assign(shot, { state: 'sending', progress: 0, message: '' })
    const form = new FormData()
    form.append('file', shot.file)
    if (shot.stars) form.append('stars', String(shot.stars))
    if (shot.reason) form.append('reason', shot.reason)
    if (shot.note.trim()) form.append('note', shot.note)
    try {
      const item = await upload<MistakeItem>(`${base}items/`, form, percent => { shot.progress = percent })
      Object.assign(shot, { state: 'saved', item: item.id })
    } catch (cause) {
      const status = cause instanceof ApiError ? cause.status : 0
      Object.assign(shot, { state: 'failed', twin: status === 409, message: status ? problemOf(cause) : '連線中斷，這張還沒存好。' })
      if (status === 429) {
        // The hourly limit: every photo after this one would be refused as well.
        for (const rest of shots.value) if (rest.state === 'ready') Object.assign(rest, { state: 'failed', message: '還沒上傳，請稍後再試。' })
        break
      }
    }
  }
  if (!left.value.length) await finish()
  saving.value = false
}

/** Each photo went to the end when it was saved, so one that needed a second try sits behind those after it. */
async function settleOrder() {
  const wanted = shots.value.map(shot => shot.item!)
  const { items } = await api<Notebook>(base)
  const ids = items.map(item => item.id)
  const queue = wanted.filter(item => ids.includes(item))
  const ours = new Set(queue)
  const next = ids.map(item => ours.has(item) ? queue.shift()! : item)
  if (next.some((item, index) => item !== ids[index])) await api(`${base}order/`, 'PUT', { items: next })
}
async function finish() {
  const count = done.value
  if (count) {
    // The photos are safe either way; the order can be changed in the notebook.
    await settleOrder().catch(() => toast.add({ severity: 'warn', summary: '題目都存好了，但順序可能和這裡不同', life: 6000 }))
    toast.add({ severity: 'success', summary: `已加入 ${count} 題`, life: 3000 })
  }
  await router.push(back)
}
const sendable = computed(() => left.value.filter(shot => !shot.twin).length)
const retrying = computed(() => left.value.some(shot => shot.state === 'failed' && !shot.twin))
const saveLabel = computed(() => `${retrying.value ? '再試一次，存' : '存成'} ${sendable.value} 題`)
const sendingNow = computed(() => shots.value.findIndex(shot => shot.state === 'sending') + 1)

// ---- Dropping files anywhere on the page ----------------------------------------------------------------------
const over = ref(false)
const hasFiles = (event: DragEvent) => Array.from(event.dataTransfer?.types ?? []).includes('Files')
function onDragOver(event: DragEvent) {
  if (!hasFiles(event)) return
  event.preventDefault()
  over.value = !saving.value
}
function onDragLeave(event: DragEvent) {
  if (!(event.currentTarget as Element).contains(event.relatedTarget as Node | null)) over.value = false
}
function onDrop(event: DragEvent) {
  over.value = false
  if (!hasFiles(event)) return
  event.preventDefault()
  event.stopPropagation()
  if (book.value && !saving.value) add(Array.from(event.dataTransfer?.files ?? []))
}

// ---- Pasting a screenshot or copied photos --------------------------------------------------------------------
function onPaste(event: ClipboardEvent) {
  const files = pastedFiles(event)
  if (!files.length || !book.value || saving.value) return
  event.preventDefault()
  add(files)
}

// ---- Leaving with photos not saved ----------------------------------------------------------------------------
onBeforeRouteLeave(() => !left.value.length || window.confirm(`還有 ${left.value.length} 張照片沒有存，離開就不見了，要離開嗎？`))
function beforeUnload(event: BeforeUnloadEvent) {
  if (!left.value.length) return
  event.preventDefault()
  event.returnValue = ''
}
onMounted(() => {
  // The server refuses a Viewer as well; there is nothing to do here without that right.
  if (!session.canEdit) { void router.replace(back); return }
  window.addEventListener('beforeunload', beforeUnload)
  document.addEventListener('paste', onPaste)
  void load()
})
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', beforeUnload)
  document.removeEventListener('paste', onPaste)
  for (const shot of shots.value) URL.revokeObjectURL(shot.src)
})
</script>

<template>
  <div class="page" data-file-drop @dragover="onDragOver" @dragleave="onDragLeave" @drop="onDrop">
    <header class="head">
      <div class="titles">
        <nav v-if="book" class="crumbs" aria-label="目前位置">
          <span>{{ taxonomy.pathLabel(book.document.category) }}</span><span aria-hidden="true">›</span>
          <RouterLink :to="back">{{ book.document.title }}</RouterLink>
        </nav>
        <h1>加照片</h1>
        <p class="lead">一張照片就是一題，順序就是題號。</p>
      </div>
      <div class="actions">
        <Button :label="done ? '回錯題本' : '取消'" severity="secondary" outlined :disabled="saving" @click="router.push(back)" />
        <Button v-if="sendable" :label="saveLabel" :loading="saving" @click="save" />
        <Button v-else-if="done && !left.length" label="完成" :loading="saving" @click="finish" />
      </div>
    </header>

    <Message v-if="error" severity="error">{{ error }} <Button label="重試" size="small" text @click="load" /></Message>
    <Skeleton v-else-if="!book" height="11rem" border-radius="12px" />
    <template v-else>
      <label class="zone" :class="{ over, off: saving }">
        <UiIcon name="plus" :size="32" class="plus" />
        <strong>把照片拖到這裡、按 Ctrl+V 貼上，或按一下選檔案</strong>
        <span>截圖或複製的圖片可以直接貼上。可以一次選很多張，會接在後面。拍的時候避開寫過的答案，之後才能重做。</span>
        <input type="file" :accept="PHOTO_TYPES" multiple :disabled="saving" aria-label="選擇題目照片" @change="onPick">
      </label>
      <div class="pickers">
        <label class="picker main" :class="{ off: saving }">
          <UiIcon name="plus" :size="18" />拍照
          <input type="file" :accept="PHOTO_TYPES" capture="environment" :disabled="saving" @change="onPick">
        </label>
        <label class="picker" :class="{ off: saving }">
          從相簿選
          <input type="file" :accept="PHOTO_TYPES" multiple :disabled="saving" @change="onPick">
        </label>
      </div>

      <div v-if="refused.length" class="refused" role="alert">
        <strong>有 {{ refused.length }} 個檔案沒有加進來</strong>
        <ul><li v-for="(file, index) in refused" :key="index"><b>{{ file.name }}</b>：{{ file.why }}</li></ul>
      </div>
      <p class="ui-visually-hidden" role="status">{{ saving && sendingNow ? `正在存第 ${sendingNow} 張，共 ${shots.length} 張` : '' }}</p>

      <p v-if="!shots.length" class="none">還沒有照片</p>
      <ul v-else class="shots">
        <li v-for="(shot, index) in shots" :key="shot.key" class="shot" :class="shot.state">
          <div class="shot-head">
            <h2>第 {{ numberOf(index) }} 題</h2>
            <template v-if="shot.state !== 'saved'">
              <button type="button" class="icon mover" :aria-label="`第 ${numberOf(index)} 題往前移`" :disabled="!canMove(index, -1)" @click="move(index, -1)"><UiIcon name="chevronLeft" /></button>
              <button type="button" class="icon mover" :aria-label="`第 ${numberOf(index)} 題往後移`" :disabled="!canMove(index, 1)" @click="move(index, 1)"><UiIcon name="chevronRight" /></button>
              <button type="button" class="icon" :aria-label="`移除第 ${numberOf(index)} 題的照片`" :disabled="saving" @click="drop(index)"><UiIcon name="close" /></button>
            </template>
            <span v-else class="saved-mark"><UiIcon name="check" :size="16" />已存好</span>
          </div>
          <div class="frame"><img :src="shot.src" :alt="`第 ${numberOf(index)} 題的照片`" decoding="async"></div>
          <div v-if="shot.state !== 'saved'" class="fields">
            <StarRating v-model="shot.stars" :label="`第 ${numberOf(index)} 題的重要性`" editable :disabled="saving" />
            <select v-model="shot.reason" class="later" :aria-label="`第 ${numberOf(index)} 題為什麼錯`" :disabled="saving">
              <option value="">為什麼錯（可以之後再選）</option>
              <option v-for="reason in mistakes.reasons" :key="reason.value" :value="reason.value">{{ reason.label }}</option>
            </select>
            <textarea v-model="shot.note" class="later" rows="2" :maxlength="mistakes.maxNote" :aria-label="`第 ${numberOf(index)} 題的筆記`"
              placeholder="我的筆記（可以之後再寫）" :disabled="saving" />
            <progress v-if="shot.state === 'sending'" :value="shot.progress" max="100" :aria-label="`第 ${numberOf(index)} 題上傳進度`" />
            <p v-if="shot.state === 'failed'" class="failed">{{ shot.message }}<template v-if="shot.twin">請移除這張。</template></p>
          </div>
        </li>
      </ul>
      <p class="phone-hint">星號、為什麼錯和筆記都可以之後再補。拍的時候避開寫過的答案，之後才能重做。</p>
    </template>
    <div v-if="over" class="dropping" aria-hidden="true"><strong>放開就加進來</strong></div>
  </div>
</template>

<style scoped>
.page { position: relative; box-sizing: border-box; display: grid; grid-template-columns: minmax(0, 1fr); align-content: start; gap: var(--ui-space-4); max-width: 100rem; min-height: 100%; padding: var(--ui-space-6) var(--ui-gutter) var(--ui-space-7); }
.head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: var(--ui-space-4); }
.titles { min-width: 0; }
.crumbs { display: flex; flex-wrap: wrap; gap: .375rem; margin-bottom: var(--ui-space-1); color: var(--ui-text-muted); font-size: var(--ui-text-sm); overflow-wrap: anywhere; }
.crumbs a { color: inherit; }
h1 { margin: 0; font-size: var(--ui-text-title); line-height: var(--ui-leading-tight); }
.lead { margin: var(--ui-space-1) 0 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.actions { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.zone {
  position: relative; display: grid; place-content: center; justify-items: center; gap: var(--ui-space-1); min-height: 10.5rem; padding: var(--ui-space-5); box-sizing: border-box;
  border: 2px dashed var(--ui-border-strong); border-radius: var(--ui-radius-lg); color: var(--ui-text-muted); text-align: center; cursor: pointer;
}
.zone strong { color: var(--ui-text); font-size: 1.125rem; }
.zone .plus { color: var(--ui-accent); }
.zone:hover, .zone.over { border-color: var(--ui-accent); background: var(--ui-accent-soft); }
.zone input, .picker input { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; cursor: pointer; }
.zone:focus-within, .picker:focus-within { box-shadow: var(--ui-focus-ring); }
.off { opacity: .55; pointer-events: none; }
.pickers, .phone-hint { display: none; }
.refused { padding: var(--ui-space-3) var(--ui-space-4); border: 1px solid var(--ui-danger-border); border-radius: var(--ui-radius-md); background: var(--ui-danger-bg); color: var(--ui-danger); font-size: var(--ui-text-sm); }
.refused ul { margin: var(--ui-space-1) 0 0; padding-left: 1.25rem; }
.refused li { overflow-wrap: anywhere; line-height: 1.7; }
.none { margin: 0; padding: var(--ui-space-5); color: var(--ui-text-muted); text-align: center; }
.shots { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 18rem), 1fr)); gap: var(--ui-space-4); margin: 0; padding: 0; list-style: none; }
.shot { box-sizing: border-box; min-width: 0; display: flex; flex-direction: column; gap: var(--ui-space-2); padding: var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); }
.shot.failed { border-color: var(--ui-danger-border); }
.shot.sending { border-color: var(--ui-accent); }
.shot-head { display: flex; align-items: center; min-height: var(--ui-target); }
h2 { flex: 1; margin: 0; font-size: 1.0625rem; }
.icon { display: grid; place-items: center; width: var(--ui-target); height: var(--ui-target); padding: 0; border: 0; border-radius: var(--ui-radius-md); background: transparent; color: var(--ui-text-secondary); cursor: pointer; }
.icon:hover:not(:disabled) { background: var(--ui-bg-muted); }
.icon:disabled { opacity: .35; cursor: default; }
.saved-mark { display: inline-flex; align-items: center; gap: var(--ui-space-1); color: var(--ui-public-text); font-size: var(--ui-text-sm); font-weight: 600; }
.frame { aspect-ratio: 4 / 3; overflow: hidden; border-radius: var(--ui-radius-md); background: var(--ui-bg-muted); }
.frame img { display: block; width: 100%; height: 100%; object-fit: contain; }
.fields { display: grid; gap: var(--ui-space-2); }
select, textarea { box-sizing: border-box; width: 100%; min-height: 2.5rem; padding: var(--ui-space-2) var(--ui-space-3); border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text); font: inherit; }
textarea { resize: vertical; line-height: 1.6; }
textarea::placeholder { color: var(--ui-text-muted); }
progress { width: 100%; height: .5rem; accent-color: var(--ui-accent); }
.failed p, p.failed { margin: 0; color: var(--ui-danger); font-size: var(--ui-text-sm); line-height: 1.6; }
.dropping { position: fixed; inset: 0; z-index: 30; display: grid; place-content: center; border: 3px dashed var(--ui-accent); background: rgb(29 78 216 / .12); pointer-events: none; }
.dropping strong { padding: var(--ui-space-2) var(--ui-space-5); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); font-size: var(--ui-text-lg); }

/* Phones: take or pick photos, only stars for now, and the save button within reach of the thumb. */
@media (max-width: 640px) {
  .page { padding-bottom: 7rem; }
  .zone { display: none; }
  .pickers { display: flex; gap: var(--ui-space-3); }
  .picker { position: relative; flex: 1; display: inline-flex; align-items: center; justify-content: center; gap: var(--ui-space-2); min-height: 3rem; border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); font-weight: 600; }
  .picker.main { border-color: var(--ui-accent); background: var(--ui-accent); color: #fff; }
  .hub-dark .picker.main { color: #101828; }
  .phone-hint { display: block; margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
  .shots { grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-3); }
  .shot { display: grid; grid-template-columns: 5.75rem minmax(0, 1fr); gap: 0 var(--ui-space-3); padding: var(--ui-space-3); }
  .frame { grid-column: 1; grid-row: 1 / span 2; width: 5.75rem; height: 5.75rem; aspect-ratio: auto; }
  .shot-head, .fields { grid-column: 2; }
  .mover, .later { display: none; }
  .actions { position: fixed; z-index: 15; inset: auto 0 0; flex-wrap: nowrap; padding: var(--ui-space-3) var(--ui-space-4) calc(var(--ui-space-4) + env(safe-area-inset-bottom)); border-top: 1px solid var(--ui-border); background: var(--ui-bg-surface); }
  .actions :deep(.p-button) { flex: 1; min-height: 3rem; }
}
</style>
