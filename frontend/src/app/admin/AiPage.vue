<script setup lang="ts">
// F3: 系統 › AI — turn face recognition on, download the model, watch the progress, tune matching and delete
// everything (docs/docs/AI_SERVICE_PLAN.md, 管理中心 › AI). Admins only; nothing here is ever public.
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputNumber from 'primevue/inputnumber'
import Message from 'primevue/message'
import ProgressBar from 'primevue/progressbar'
import Skeleton from 'primevue/skeleton'
import ToggleSwitch from 'primevue/toggleswitch'
import { useConfirm } from 'primevue/useconfirm'
import { useToast } from 'primevue/usetoast'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, ApiError } from '../../api'
import { useAttention } from '../../stores/attention'
import { longDateTime, shortDate } from '../types'
import IdentityField from './IdentityField.vue'
import { bytes } from './system'

type Download = { state: 'idle' | 'downloading' | 'done' | 'failed'; received: number; total: number; error: string }
type Overview = {
  settings: { enabled: boolean; paused: boolean; package: string; threshold: number; margin: number; min_size: number }
  service: { online: boolean; seen_at: string | null; ai_state: string; ai_detail: string; memory_bytes: number | null; loaded: boolean }
  model: { name: string; title: string; size: number; license: string; source: string; downloaded: boolean; download: Download } | null
  package: { name: string; size: number | null; detector: string; recognizer: string }
  limits: { min_score: number; min_blur: number; max_yaw: number }
  progress: {
    images: number; done: number; failed: number; retrying: number; waiting: number
    average_ms: number | null; remaining_seconds: number
    faces: number; unclear: number; people: number; suggested: number
    failures: { image: string; document: string; title: string; error: string; at: string | null }[]
  }
  mfa: boolean
}

const URL = '/api/admin/faces/'
const toast = useToast()
const confirm = useConfirm()
const attention = useAttention()
const data = ref<Overview>()
const error = ref('')
const saving = ref(false)

async function load() {
  try {
    data.value = await api<Overview>(URL)
    error.value = ''
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '無法載入 AI 設定。'
  }
}
function failed(cause: unknown, fallback: string) {
  toast.add({ severity: 'error', summary: cause instanceof ApiError ? cause.message : fallback, life: 6000 })
}

// Poll while something moves: a download, or pictures waiting while recognition runs.
let timer: number | undefined
const busy = computed(() => {
  const value = data.value
  if (!value) return false
  return value.model?.download.state === 'downloading'
    || (value.settings.enabled && !value.settings.paused && value.progress.waiting > 0)
})
watch(busy, value => {
  window.clearInterval(timer)
  timer = value ? window.setInterval(() => { if (!saving.value) void load() }, 4000) : undefined
})
onMounted(load)
onBeforeUnmount(() => window.clearInterval(timer))

async function save(values: Partial<Overview['settings']>, done?: string) {
  saving.value = true
  try {
    data.value = await api<Overview>(URL, 'PUT', values)
    if (done) toast.add({ severity: 'success', summary: done, life: 3000 })
  } catch (cause) {
    failed(cause, '無法儲存，請稍後再試。')
    await load()
  } finally {
    saving.value = false
    void attention.load(true)
  }
}
function toggle(enabled: boolean) {
  if (!enabled) return void save({ enabled }, '已關閉人臉辨識')
  confirm.require({
    header: '開啟人臉辨識',
    message: `會下載 ${data.value?.model?.title ?? data.value?.package.name} 模型（約 ${bytes(data.value?.package.size)}），然後逐張處理所有圖片。模型只限非商業用途；人臉資料只有管理員看得到。`,
    acceptProps: { label: '開啟' },
    rejectProps: { label: '取消', text: true, severity: 'secondary' },
    accept: () => void save({ enabled: true }, '已開啟人臉辨識'),
  })
}
async function download() {
  saving.value = true
  try {
    data.value = await api<Overview>(`${URL}download/`, 'POST')
  } catch (cause) {
    failed(cause, '無法開始下載。')
  } finally {
    saving.value = false
  }
}
async function reprocess(scope: 'all' | 'failed') {
  saving.value = true
  try {
    data.value = await api<Overview>(`${URL}reprocess/`, 'POST', { scope })
    toast.add({ severity: 'success', life: 3000, summary: scope === 'all' ? '所有圖片會重新處理' : '失敗的圖片會再試一次' })
  } catch (cause) {
    failed(cause, '無法重新處理。')
  } finally {
    saving.value = false
  }
}
function askReprocessAll() {
  confirm.require({
    header: '全部重新處理',
    message: `${data.value?.progress.images ?? 0} 張圖片會再送給 ai 服務一次。已命名、已確認的臉會保留；只在換了偵測方式或調整過後需要。`,
    acceptProps: { label: '重新處理' },
    rejectProps: { label: '取消', text: true, severity: 'secondary' },
    accept: () => void reprocess('all'),
  })
}

// ---- Matching settings --------------------------------------------------------------------------------
const threshold = ref(0.5)
const margin = ref(0.05)
const minSize = ref(50)
watch(() => data.value?.settings, value => {
  if (!value) return
  threshold.value = value.threshold
  margin.value = value.margin
  minSize.value = value.min_size
}, { immediate: true })
const matchingChanged = computed(() => {
  const value = data.value?.settings
  return Boolean(value) && (threshold.value !== value!.threshold || margin.value !== value!.margin || minSize.value !== value!.min_size)
})
function resetMatching() {
  threshold.value = 0.5
  margin.value = 0.05
  minSize.value = 50
}

// ---- Delete everything -----------------------------------------------------------------------------------
const deleteOpen = ref(false)
const deleteIdentity = ref('')
const deleteIdentityError = ref('')
const deleteError = ref('')
function openDelete() {
  deleteIdentity.value = ''
  deleteIdentityError.value = ''
  deleteError.value = ''
  deleteOpen.value = true
}
async function submitDelete() {
  saving.value = true
  deleteIdentityError.value = ''
  deleteError.value = ''
  try {
    data.value = await api<Overview>(URL, 'DELETE', data.value?.mfa ? { code: deleteIdentity.value } : { password: deleteIdentity.value })
    deleteOpen.value = false
    toast.add({ severity: 'success', life: 4000, summary: '已刪除所有人臉資料，人臉辨識已關閉' })
  } catch (cause) {
    const body = cause instanceof ApiError ? cause.body as { identity?: boolean } | undefined : undefined
    if (body?.identity) deleteIdentityError.value = (cause as ApiError).message
    else deleteError.value = cause instanceof ApiError ? cause.message : '無法刪除，請稍後再試。'
  } finally {
    saving.value = false
  }
}

// ---- What to show ------------------------------------------------------------------------------------------
const status = computed<{ tone: 'ok' | 'warn' | 'off' | 'busy'; text: string } | undefined>(() => {
  const value = data.value
  if (!value) return undefined
  if (!value.settings.enabled) return { tone: 'off', text: '已關閉' }
  if (value.model?.download.state === 'downloading') return { tone: 'busy', text: '下載模型中' }
  if (!value.service.online) return { tone: 'warn', text: 'faces 服務沒有回應' }
  if (value.service.ai_state === 'unreachable') return { tone: 'warn', text: '連不到 ai 服務' }
  if (value.service.ai_state === 'model_missing' || value.model?.download.state === 'failed') return { tone: 'warn', text: '缺少模型' }
  if (value.settings.paused) return { tone: 'off', text: '已暫停' }
  if (value.progress.waiting > 0) return { tone: 'busy', text: '處理中' }
  return { tone: 'ok', text: '已完成' }
})
const downloadPercent = computed(() => {
  const value = data.value?.model?.download
  return value && value.total ? Math.min(100, Math.round(value.received / value.total * 100)) : 0
})
const donePercent = computed(() => {
  const value = data.value?.progress
  return value && value.images ? Math.round((value.done + value.failed) / value.images * 100) : 0
})
function duration(seconds: number) {
  if (seconds < 60) return '不到 1 分鐘'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `約 ${minutes} 分鐘`
  const hours = Math.floor(minutes / 60)
  return `約 ${hours} 小時${minutes % 60 ? ` ${minutes % 60} 分鐘` : ''}`
}
const number = (value: number) => value.toLocaleString('zh-TW')
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div>
        <h1>AI</h1>
        <p class="subtitle">人臉辨識：找出圖片裡的臉，依你命名、確認過的臉建議其他照片是誰。只有管理員看得到，不會出現在公開站。</p>
      </div>
    </header>

    <Message v-if="error" severity="error">{{ error }}</Message>
    <Skeleton v-else-if="!data" height="20rem" />
    <template v-else>
      <section class="card" aria-labelledby="faces-h">
        <div class="card-head">
          <div>
            <h2 id="faces-h">人臉辨識</h2>
            <p class="note">開啟後會在主機上下載模型，之後所有運算都在主機上進行，圖片和人臉資料不會送到外部。</p>
          </div>
          <span v-if="status" class="pill" :class="status.tone"><span class="dot" />{{ status.text }}</span>
          <label class="switch-line" for="faces-enabled">
            <ToggleSwitch :model-value="data.settings.enabled" input-id="faces-enabled" :disabled="saving" @update:model-value="toggle" />
            開啟
          </label>
        </div>
        <dl class="rows">
          <div>
            <dt>模型</dt>
            <dd>
              {{ data.model?.title ?? data.package.name }}
              <span class="sub">偵測 {{ data.package.detector }}・特徵 {{ data.package.recognizer }}・{{ bytes(data.package.size) }}</span>
              <span v-if="data.model?.license" class="sub">授權：{{ data.model.license }}</span>
            </dd>
            <dd class="actions">
              <template v-if="data.model?.downloaded"><span class="state ok">已下載</span></template>
              <Button v-else-if="data.settings.enabled && data.model && data.model.download.state !== 'downloading'"
                :label="data.model.download.state === 'failed' ? '重新下載' : '下載'" size="small" outlined :loading="saving" @click="download" />
            </dd>
          </div>
          <div v-if="data.model?.download.state === 'downloading'" class="span">
            <dt>下載進度</dt>
            <dd>
              <ProgressBar :value="downloadPercent" :show-value="false" style="height: .5rem" aria-label="模型下載進度" />
              <span class="sub">{{ bytes(data.model.download.received) }} / {{ bytes(data.model.download.total) }}（{{ downloadPercent }}%）</span>
            </dd>
          </div>
          <div v-if="data.model?.download.state === 'failed' && data.model.download.error" class="span">
            <dt>下載失敗</dt><dd class="warn-text">{{ data.model.download.error }}</dd>
          </div>
          <div>
            <dt>ai 服務</dt>
            <dd>
              <template v-if="data.model === null"><span class="warn-text">沒有回應。請在主機上執行 <code>sudo ./start.sh</code>。</span></template>
              <template v-else>
                執行中・{{ data.service.loaded ? '模型已載入' : '模型未載入（閒置 10 分鐘會自動卸載）' }}<template v-if="data.service.memory_bytes">・記憶體 {{ bytes(data.service.memory_bytes) }}</template>
              </template>
            </dd>
          </div>
          <div>
            <dt>faces 服務</dt>
            <dd>
              <template v-if="data.service.online">執行中・最後回報 {{ data.service.seen_at ? shortDate(data.service.seen_at) : '' }}</template>
              <span v-else class="warn-text">沒有回應<template v-if="data.service.seen_at">（最後回報 {{ longDateTime(data.service.seen_at) }}）</template>。請在主機上執行 <code>sudo ./start.sh</code>。</span>
            </dd>
          </div>
        </dl>
      </section>

      <section class="card" aria-labelledby="progress-h">
        <div class="card-head">
          <div>
            <h2 id="progress-h">處理進度</h2>
            <p class="note">新上傳的圖片會自動處理，由新到舊一次一張。動態圖只看第一格。</p>
          </div>
          <label class="switch-line" for="faces-paused">
            <ToggleSwitch :model-value="data.settings.paused" input-id="faces-paused" :disabled="saving || !data.settings.enabled"
              @update:model-value="value => save({ paused: value }, value ? '已暫停處理' : '已繼續處理')" />
            暫停
          </label>
        </div>
        <div class="meter-block">
          <ProgressBar :value="donePercent" :show-value="false" style="height: .5rem" aria-label="處理進度" />
          <p class="note">
            {{ number(data.progress.done) }} / {{ number(data.progress.images) }} 張已處理<template v-if="data.progress.waiting">・剩 {{ number(data.progress.waiting) }} 張<template v-if="data.progress.remaining_seconds && data.settings.enabled && !data.settings.paused">，{{ duration(data.progress.remaining_seconds) }}</template></template><template v-if="data.progress.average_ms">・每張約 {{ (data.progress.average_ms / 1000).toFixed(1) }} 秒</template>
          </p>
        </div>
        <ul class="stats">
          <li class="stat"><span class="stat-value">{{ number(data.progress.faces) }}</span><span class="stat-label">張臉</span></li>
          <li class="stat"><span class="stat-value">{{ number(data.progress.unclear) }}</span><span class="stat-label">不清楚（不自動比對）</span></li>
          <li class="stat"><span class="stat-value">{{ number(data.progress.people) }}</span><span class="stat-label">位人物</span></li>
          <li class="stat"><span class="stat-value">{{ number(data.progress.suggested) }}</span><span class="stat-label">張待確認</span></li>
          <li class="stat"><span class="stat-value" :class="{ alert: data.progress.failed }">{{ number(data.progress.failed) }}</span><span class="stat-label">張失敗</span></li>
        </ul>
        <div v-if="data.progress.failures.length" class="table-wrap">
          <table class="table">
            <caption class="ui-visually-hidden">處理失敗的圖片</caption>
            <thead><tr><th scope="col">文件</th><th scope="col">原因</th><th scope="col">時間</th></tr></thead>
            <tbody>
              <tr v-for="row in data.progress.failures" :key="row.image">
                <td><RouterLink :to="{ name: 'app-document', params: { id: row.document } }">{{ row.title || '（未命名）' }}</RouterLink></td>
                <td>{{ row.error || '—' }}</td>
                <td class="nowrap">{{ row.at ? shortDate(row.at) : '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="data.progress.retrying" class="note">{{ data.progress.retrying }} 張暫時失敗，稍後會自動重試（最多 3 次）。</p>
        <div class="buttons">
          <Button v-if="data.progress.failed" label="重試失敗的圖片" size="small" outlined :disabled="saving" @click="reprocess('failed')" />
          <Button label="全部重新處理…" size="small" outlined severity="secondary" :disabled="saving || !data.progress.done" @click="askReprocessAll" />
        </div>
      </section>

      <section class="card" aria-labelledby="matching-h">
        <div>
          <h2 id="matching-h">比對設定</h2>
          <p class="note">相似度以 0 到 1 表示，同一個人通常在 0.5 以上。調整後會重新計算所有「可能是」的建議，已確認的不受影響。</p>
        </div>
        <form class="fields" @submit.prevent="save({ threshold, margin, min_size: minSize }, '已儲存比對設定')">
          <div class="field">
            <label for="threshold" class="label">相似度門檻</label>
            <InputNumber v-model="threshold" input-id="threshold" :min="0.3" :max="0.8" :step="0.01" :min-fraction-digits="2" :max-fraction-digits="2" show-buttons :disabled="saving" />
            <span class="sub">高於這個值才建議。調高會少一些建議、也少一些錯誤。</span>
          </div>
          <div class="field">
            <label for="margin" class="label">與第二名的差距</label>
            <InputNumber v-model="margin" input-id="margin" :min="0" :max="0.2" :step="0.01" :min-fraction-digits="2" :max-fraction-digits="2" show-buttons :disabled="saving" />
            <span class="sub">最像的人要比第二像的人高出這麼多才建議，避免長得像的家人互相混淆。</span>
          </div>
          <div class="field">
            <label for="min-size" class="label">最小臉寬（px）</label>
            <InputNumber v-model="minSize" input-id="min-size" :min="20" :max="400" :step="10" show-buttons :disabled="saving" />
            <span class="sub">比這小的臉仍會框出，但不自動比對。另外偵測分數低於 {{ data.limits.min_score }}、太模糊或側轉超過 {{ data.limits.max_yaw }}° 的臉也不比對。</span>
          </div>
          <div class="form-actions">
            <Button type="button" label="恢復預設值" text severity="secondary" size="small" :disabled="saving" @click="resetMatching" />
            <Button type="submit" label="儲存" size="small" :disabled="saving || !matchingChanged" />
          </div>
        </form>
      </section>

      <section class="card danger-zone" aria-labelledby="delete-h">
        <div class="card-head">
          <div>
            <h2 id="delete-h">刪除所有人臉資料</h2>
            <p class="note">刪除所有人臉、人物、命名與比對結果，並關閉人臉辨識。圖片和文件不受影響；已下載的模型保留在主機上。</p>
          </div>
          <Button label="全部刪除…" severity="danger" outlined size="small" :disabled="saving || (!data.progress.faces && !data.progress.people && !data.progress.done)" @click="openDelete" />
        </div>
      </section>
    </template>

    <Dialog v-model:visible="deleteOpen" header="刪除所有人臉資料" modal :closable="!saving" :style="{ width: 'min(94vw, 34rem)' }">
      <form class="dialog" @submit.prevent="submitDelete">
        <p class="note">
          會刪除 {{ number(data?.progress.faces ?? 0) }} 張臉和 {{ number(data?.progress.people ?? 0) }} 位人物，無法復原（除非從備份還原）。
          之後重新開啟，會從頭處理所有圖片，人物要重新命名。
        </p>
        <IdentityField v-model="deleteIdentity" :mfa="Boolean(data?.mfa)" :disabled="saving" :error="deleteIdentityError" />
        <Message v-if="deleteError" severity="error" size="small">{{ deleteError }}</Message>
        <div class="dialog-actions">
          <Button type="button" label="取消" text severity="secondary" :disabled="saving" @click="deleteOpen = false" />
          <Button type="submit" label="全部刪除" severity="danger" :loading="saving" :disabled="!deleteIdentity" />
        </div>
      </form>
    </Dialog>
  </div>
</template>

<style scoped src="./systemPages.css"></style>
<style scoped>
.page { max-width: 72rem; }
.card-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: var(--ui-space-3); }
.card-head > div { flex: 1 1 24rem; display: grid; gap: var(--ui-space-1); }
.card > div:not(.card-head):not(.table-wrap):not(.meter-block):not(.buttons) { display: grid; gap: var(--ui-space-1); }
.pill { display: inline-flex; align-items: center; gap: .375rem; padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-pill); font-size: var(--ui-text-xs); font-weight: 600; white-space: nowrap; }
.pill .dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.pill.ok { background: var(--ui-public-bg); color: var(--ui-public-text); }
.pill.warn { background: var(--ui-danger-bg); color: var(--ui-danger); }
.pill.off { background: var(--ui-bg-muted); color: var(--ui-text-secondary); }
.pill.busy { background: var(--ui-accent-soft); color: var(--ui-accent); }
.switch-line { display: inline-flex; align-items: center; gap: var(--ui-space-2); font-size: var(--ui-text-sm); color: var(--ui-text-secondary); }
.rows { margin: 0; display: grid; gap: 0; }
.rows > div { display: grid; grid-template-columns: 9rem minmax(0, 1fr) auto; gap: var(--ui-space-2) var(--ui-space-4); align-items: center; padding: var(--ui-space-3) 0; border-top: 1px solid var(--ui-border-subtle); font-size: var(--ui-text-sm); }
.rows > div.span { grid-template-columns: 9rem minmax(0, 1fr); }
.rows dt { color: var(--ui-text-muted); }
.rows dd { margin: 0; color: var(--ui-text); display: grid; gap: 2px; }
.rows code { font-family: var(--ui-font-mono); font-size: .8125rem; }
.sub { display: block; color: var(--ui-text-muted); font-size: var(--ui-text-xs); }
.actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--ui-space-2); white-space: nowrap; }
.warn-text { color: var(--ui-danger); }
.state { font-size: var(--ui-text-xs); font-weight: 600; }
.state.ok { color: var(--ui-public-text); }
.meter-block { display: grid; gap: var(--ui-space-2); }
.stat { grid-template-columns: 1fr; grid-template-areas: "value" "label"; }
.stat-value.alert { color: var(--ui-danger); }
.table-wrap { overflow-x: auto; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); }
.table { width: 100%; min-width: 32rem; border-collapse: collapse; font-size: var(--ui-text-sm); }
.table th { padding: .5rem var(--ui-space-3); background: var(--ui-bg-subtle); border-bottom: 1px solid var(--ui-border); color: var(--ui-text-muted); font-size: var(--ui-text-xs); font-weight: 600; text-align: left; }
.table td { padding: var(--ui-space-3); border-bottom: 1px solid var(--ui-border-subtle); color: var(--ui-text-secondary); }
.table tbody tr:last-child td { border-bottom: 0; }
.table a { color: var(--ui-accent); font-weight: 600; text-decoration: none; }
.table a:hover { text-decoration: underline; }
.nowrap { white-space: nowrap; }
.buttons { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr)); gap: var(--ui-space-4); }
.field { display: grid; gap: var(--ui-space-1); align-content: start; }
.field .label { font-weight: 600; font-size: var(--ui-text-sm); }
.field :deep(.p-inputnumber) { width: 10rem; }
.form-actions { grid-column: 1 / -1; display: flex; justify-content: flex-end; gap: var(--ui-space-2); }
.danger-zone { border-color: var(--ui-danger-border); }
.dialog { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-3); }
.dialog-actions { display: flex; justify-content: flex-end; gap: var(--ui-space-2); }
@media (max-width: 640px) {
  .rows > div, .rows > div.span { grid-template-columns: minmax(0, 1fr); }
  .actions { justify-content: flex-start; }
}
</style>
