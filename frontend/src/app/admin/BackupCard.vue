<script setup lang="ts">
// M7a.2: backups on 系統 › 維護與備份 — make one now, follow its progress, list and delete them, and copy the command
// that restores one on the host (restoring is never done from the web page; docs/docs/BACKUP_PLAN.md).
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import Skeleton from 'primevue/skeleton'
import { useToast } from 'primevue/usetoast'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, ApiError } from '../../api'
import { useAttention } from '../../stores/attention'
import UiIcon from '../components/UiIcon.vue'
import { longDateTime, shortDate } from '../types'
import { backupTime, EXPORT_FOLDER, exportCommand, restoreCommand, sourceLabels, steps, followOperation, lastFinished, type Backup, type BackupJob, type BackupOverview, type SiteInfo } from './backups'
import BackupScheduleForm from './BackupScheduleForm.vue'
import IdentityField from './IdentityField.vue'
import LastOperation from './LastOperation.vue'
import { bytes } from './system'

const URL = '/api/admin/backups/'
const POLL_MS = 2000

const toast = useToast()
const attention = useAttention()
const data = ref<BackupOverview>()
const error = ref('')
const starting = ref(false)
let timer: number | undefined
let watchedJob: number | undefined

async function load() {
  try {
    show(await api<BackupOverview>(URL))
    error.value = ''
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '無法載入備份。'
  }
}

/** Show a fresh overview; while a job runs, look again in a moment, and say how it ended. */
function show(overview: BackupOverview) {
  data.value = overview
  window.clearTimeout(timer)
  if (overview.job) {
    watchedJob = overview.job.id
    timer = window.setTimeout(load, POLL_MS)
    return
  }
  // The backup service works out the next time a moment after a change.
  if (overview.schedule.enabled && !overview.schedule.next_run_at && overview.state.worker_online) timer = window.setTimeout(load, POLL_MS)
  const ended = overview.last_job
  if (watchedJob !== undefined && ended?.id === watchedJob) {
    const made = ended.kind === 'create'
    if (ended.status === 'done') {
      toast.add({ severity: 'success', summary: made ? `備份完成：${ended.name}` : `已刪除 ${ended.name}`, life: 4000 })
    } else {
      toast.add({ severity: 'error', summary: made ? '備份失敗' : '刪除備份失敗', detail: ended.error, life: 8000 })
    }
    void attention.load(true)
  }
  watchedJob = undefined
}

onMounted(load)
defineExpose({ load })
onBeforeUnmount(() => window.clearTimeout(timer))

async function send(url: string, method: 'POST' | 'DELETE', body?: object) {
  try {
    show(await api<BackupOverview>(url, method, body))
    return true
  } catch (cause) {
    const detail = cause instanceof ApiError ? cause.message : '請稍後再試。'
    toast.add({ severity: cause instanceof ApiError && cause.status === 409 ? 'warn' : 'error', summary: '無法執行', detail, life: 6000 })
    void load()
    return false
  }
}

async function backUp() {
  starting.value = true
  await send(URL, 'POST')
  starting.value = false
}

// ---- Summary -----------------------------------------------------------------------------------
const job = computed(() => data.value?.job ?? null)
const busy = computed(() => Boolean(job.value))
const offline = computed(() => data.value ? !data.value.state.worker_online : false)
// Imported backups sit outside the retention counts (start.sh backup-import).
const kept = computed(() => data.value?.backups.filter(row => !row.imported) ?? [])
const automatic = computed(() => kept.value.filter(row => row.source === 'schedule'))
const manual = computed(() => kept.value.filter(row => row.kind === 'full' && row.source !== 'schedule'))
const preRestore = computed(() => kept.value.filter(row => row.kind === 'pre-restore'))
const preReset = computed(() => kept.value.filter(row => row.kind === 'pre-reset'))
const imported = computed(() => data.value?.backups.filter(row => row.imported) ?? [])
const latest = computed(() => data.value?.backups[0])
const diskShare = computed(() => {
  const state = data.value?.state
  return state?.disk_total_bytes ? Math.round((1 - (state.disk_free_bytes ?? 0) / state.disk_total_bytes) * 100) : null
})
const stepIndex = computed(() => job.value ? steps.findIndex(step => step.key === job.value!.step) : -1)
const lastDeleteFailed = computed(() => {
  const last = data.value?.last_job
  return last && last.kind === 'delete' && last.status === 'failed' ? last : null
})

// Finished backups and failed attempts in one list, newest first.
type Row = { key: string; time: string; backup?: Backup; failure?: BackupJob }
const rows = computed<Row[]>(() => {
  if (!data.value) return []
  const list: Row[] = [
    ...data.value.backups.map(backup => ({ key: backup.name, time: backup.created_at, backup })),
    ...data.value.failures.map(failure => ({ key: `failure-${failure.id}`, time: failure.finished_at ?? failure.created_at, failure })),
  ]
  return list.sort((a, b) => b.time.localeCompare(a.time))
})

// ---- Delete --------------------------------------------------------------------------------------
const deleting = ref<Backup>()
const typed = ref('')
const removing = ref(false)
function askDelete(backup: Backup) {
  deleting.value = backup
  typed.value = ''
}
async function confirmDelete() {
  if (!deleting.value || typed.value !== deleting.value.name) return
  removing.value = true
  const done = await send(`${URL}${deleting.value.name}/`, 'DELETE', { confirm: typed.value })
  removing.value = false
  if (done) deleting.value = undefined
}
const dismiss = (failure: BackupJob) => send(`${URL}failures/${failure.id}/`, 'DELETE')

// ---- Commands: restore and export on the host ------------------------------------------------------------
const restoring = ref<Backup>()
const copied = ref<'restore' | 'export'>()
const otherVersion = computed(() => restoring.value && data.value?.revision && restoring.value.revision
  && restoring.value.revision !== data.value.revision)
function askRestore(backup: Backup) {
  restoring.value = backup
  copied.value = undefined
}

// ---- Restore from here (M7c R3) -------------------------------------------------------------------------
const webRestoring = ref<Backup>()
const restoreTyped = ref('')
const identity = ref('')
const identityError = ref('')
const restoreBusy = ref(false)
const restoreStarted = ref(false)
const site = ref<SiteInfo>()
async function askWebRestore(backup: Backup) {
  webRestoring.value = backup
  restoreTyped.value = ''
  identity.value = ''
  identityError.value = ''
  restoreStarted.value = false
  site.value = await api<SiteInfo>('/api/admin/site/').catch(() => undefined)
}
async function confirmWebRestore() {
  const backup = webRestoring.value
  if (!backup || restoreTyped.value !== backup.name || !identity.value) return
  restoreBusy.value = true
  identityError.value = ''
  const before = await lastFinished()
  try {
    await api(`${URL}${backup.name}/restore`, 'POST', site.value?.mfa
      ? { confirm: restoreTyped.value, code: identity.value } : { confirm: restoreTyped.value, password: identity.value })
    restoreStarted.value = true
    if (!await followOperation(before)) {
      toast.add({ severity: 'warn', summary: '還原已排入，但 backup 服務還沒開始', detail: '請稍後重新整理這一頁。', life: 8000 })
      restoreStarted.value = false
      webRestoring.value = undefined
      void load()
    }
  } catch (cause) {
    const body = cause instanceof ApiError ? cause.body as { identity?: boolean } | undefined : undefined
    if (body?.identity) identityError.value = (cause as ApiError).message
    else toast.add({ severity: 'error', summary: '無法還原', detail: cause instanceof ApiError ? cause.message : '請稍後再試。', life: 6000 })
  } finally {
    restoreBusy.value = false
  }
}
const countsText = (backup: Backup) => backup.counts
  ? `成員 ${backup.counts.members}（管理員 ${backup.counts.admins}）・文件 ${backup.counts.documents}` : ''
async function copyCommand(which: 'restore' | 'export') {
  if (!restoring.value) return
  try {
    await navigator.clipboard.writeText((which === 'restore' ? restoreCommand : exportCommand)(restoring.value.name))
    copied.value = which
  } catch {
    toast.add({ severity: 'warn', summary: '無法自動複製，請選取指令後自行複製。', life: 4000 })
  }
}
</script>

<template>
  <section id="backups" class="card wide" aria-labelledby="backups-title">
    <div class="head">
      <div class="head-text">
        <h2 id="backups-title">備份</h2>
        <p class="note">每份備份包含資料庫和所有文件、圖片、影片，存在部署資料夾的 <code>backups/site/</code>。不包含 <code>.env</code>，請另外保存。</p>
      </div>
      <Button :loading="busy || starting" :disabled="!data || busy || offline || starting" @click="backUp">
        <UiIcon v-if="!busy && !starting" name="download" :size="16" /><span>{{ busy && job?.kind === 'create' ? '備份中…' : '立即備份' }}</span>
      </Button>
    </div>

    <p v-if="error" class="note">{{ error }}</p>
    <Skeleton v-else-if="!data" height="12rem" />
    <template v-else>
      <LastOperation v-if="data.last_operation" :key="data.last_operation.finished_at" :operation="data.last_operation" />
      <Message v-if="offline" severity="warn" size="small">backup 服務沒有在執行，現在無法備份或刪除。請在主機上執行 <code>sudo ./start.sh</code>。</Message>
      <Message v-if="lastDeleteFailed" severity="error" size="small">刪除 {{ lastDeleteFailed.name }} 失敗：{{ lastDeleteFailed.error }}</Message>

      <ul class="stats" aria-label="備份摘要">
        <li class="stat">
          <span class="stat-value">{{ latest ? backupTime(latest.created_at) : '—' }}</span>
          <span class="stat-label">最近一次備份<template v-if="latest">・{{ shortDate(latest.created_at) }}</template></span>
        </li>
        <li class="stat">
          <span class="stat-value"><span class="count">{{ manual.length }} / {{ data.keep.full }}<small v-if="data.schedule.enabled || automatic.length">手動</small></span><span v-if="data.schedule.enabled || automatic.length" class="count">{{ automatic.length }} / {{ data.schedule.keep }}<small>自動</small></span></span>
          <span class="stat-label">份數，超過時自動刪除最舊的<template v-if="preRestore.length">；另有 {{ preRestore.length }} 份還原前備份</template><template v-if="preReset.length">、{{ preReset.length }} 份重設前備份</template><template v-if="imported.length">{{ preRestore.length || preReset.length ? '、' : '；另有 ' }}{{ imported.length }} 份匯入（不自動刪除）</template></span>
        </li>
        <li class="stat">
          <span class="stat-value">{{ bytes(data.state.used_bytes) }}</span>
          <span class="stat-label">備份實際占用，沒變的檔案在各份間共用</span>
        </li>
        <li class="stat">
          <span class="stat-value">{{ bytes(data.state.disk_free_bytes) }}</span>
          <span class="stat-label">磁碟剩餘<template v-if="diskShare != null">，已使用 {{ diskShare }}%</template></span>
        </li>
      </ul>

      <BackupScheduleForm :schedule="data.schedule" :offline="offline" @saved="show" />

      <div v-if="job" class="progress" role="status">
        <div class="progress-head">
          <strong v-if="job.kind === 'create'">正在備份{{ job.name ? ` ${job.name}` : '' }}</strong>
          <strong v-else>正在刪除 {{ job.name }}</strong>
          <span>{{ job.requested_by ?? (job.source === 'schedule' ? '自動備份' : '指令') }} 建立・可以離開這頁，工作會繼續</span>
        </div>
        <ol v-if="job.kind === 'create'" class="steps">
          <li v-for="(step, index) in steps" :key="step.key" :class="{ done: index < stepIndex, now: index === stepIndex }">
            <span class="mark" aria-hidden="true"><UiIcon v-if="index < stepIndex" name="check" :size="12" /><template v-else>{{ index + 1 }}</template></span>
            {{ step.label }}<span v-if="index < stepIndex" class="ui-visually-hidden">（完成）</span><span v-else-if="index === stepIndex" class="ui-visually-hidden">（進行中）</span>
          </li>
        </ol>
      </div>

      <div v-if="rows.length" class="table-wrap">
        <table class="table">
          <caption class="ui-visually-hidden">所有備份</caption>
          <thead>
            <tr>
              <th scope="col">備份</th>
              <th scope="col">建立方式</th>
              <th scope="col">程式版本</th>
              <th scope="col" class="num">資料庫</th>
              <th scope="col" class="num">檔案</th>
              <th scope="col" class="num">刪除可釋出</th>
              <th scope="col">狀態</th>
              <th scope="col"><span class="ui-visually-hidden">操作</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.key">
              <template v-if="row.backup">
                <td>
                  <strong class="when"><time :datetime="row.time" :title="longDateTime(row.time)">{{ backupTime(row.time) }}</time></strong>
                  <code class="name">{{ row.backup.name }}</code>
                </td>
                <td>
                  <template v-if="row.backup.imported">
                    <span class="source imported" :title="`從 ${row.backup.imported.file} 匯入於 ${longDateTime(row.backup.imported.at)}`">匯入</span>
                    <span class="sub">原本：{{ sourceLabels[row.backup.source] ?? row.backup.source }}{{ row.backup.actor ? `（${row.backup.actor}）` : '' }}</span>
                    <span class="sub">不會自動刪除</span>
                  </template>
                  <template v-else>
                    <span class="source">{{ sourceLabels[row.backup.source] ?? row.backup.source }}</span>
                    <span v-if="row.backup.actor" class="sub">{{ row.backup.actor }}</span>
                  </template>
                </td>
                <td><code>{{ row.backup.revision || '—' }}</code></td>
                <td class="num">{{ bytes(row.backup.db_bytes) }}</td>
                <td class="num">{{ bytes(row.backup.file_bytes) }}<span class="sub">{{ row.backup.file_count.toLocaleString() }} 個檔案</span><span v-if="row.backup.counts" class="sub">{{ countsText(row.backup) }}</span></td>
                <td class="num">{{ bytes(row.backup.frees_bytes) }}</td>
                <td><span class="pill ok"><span class="dot" />完成</span></td>
                <td class="actions">
                  <Button label="還原" size="small" outlined :disabled="busy || offline" :aria-label="`還原到 ${row.backup.name}`" @click="askWebRestore(row.backup)" />
                  <Button label="指令" size="small" text :aria-label="`${row.backup.name} 的還原與匯出指令`" @click="askRestore(row.backup)" />
                  <Button label="刪除" size="small" text severity="danger" :disabled="busy || offline" :aria-label="`刪除 ${row.backup.name}`"
                    @click="askDelete(row.backup)" />
                </td>
              </template>
              <template v-else-if="row.failure">
                <td>
                  <strong class="when"><time :datetime="row.time" :title="longDateTime(row.time)">{{ backupTime(row.time) }}</time></strong>
                  <code v-if="row.failure.name" class="name">{{ row.failure.name }}</code>
                </td>
                <td>
                  <span class="source">{{ sourceLabels[row.failure.source] ?? row.failure.source }}</span>
                  <span v-if="row.failure.requested_by" class="sub">{{ row.failure.requested_by }}</span>
                </td>
                <td>—</td><td class="num">—</td><td class="num">—</td><td class="num">—</td>
                <td>
                  <span class="pill bad"><span class="dot" />失敗</span>
                  <span class="reason">{{ row.failure.error }}</span>
                </td>
                <td class="actions">
                  <Button label="移除" size="small" text severity="secondary" :aria-label="`從清單移除這筆失敗紀錄`" @click="dismiss(row.failure)" />
                </td>
              </template>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else-if="!job" class="empty">還沒有任何備份。按「立即備份」建立第一份。</p>

      <div class="explain">
        <UiIcon name="info" :size="18" />
        <p>
          <strong>「還原」由 backup 服務在網站上直接執行</strong>：帳號、文件和設定都會換回備份當時的樣子，期間所有人看到維護頁，完成後要重新登入；還原前會先自動備份目前的狀態。
          網站打不開時，改用「指令」裡的還原指令在 NAS 的終端機執行。
          備份和網站在同一顆硬碟上，硬碟損壞時會一起遺失：用「指令」裡的匯出指令複製到 USB 或另一顆硬碟，其他主機的備份用 <code>sudo ./start.sh backup-import</code> 放進來。
        </p>
      </div>
    </template>

    <Dialog :visible="Boolean(deleting)" header="刪除備份" modal :closable="!removing" :close-on-escape="!removing"
      :style="{ width: 'min(94vw, 32rem)' }" @update:visible="open => { if (!open && !removing) deleting = undefined }">
      <form v-if="deleting" class="confirm" @submit.prevent="confirmDelete">
        <Message severity="error" size="small">
          刪除 {{ backupTime(deleting.created_at) }} 的備份後無法復原。只存在這份備份裡的檔案會一起刪除，大約釋出 {{ bytes(deleting.frees_bytes) }}；其他備份不受影響。
        </Message>
        <label for="backup-confirm">輸入備份名稱 <code>{{ deleting.name }}</code> 確認</label>
        <InputText id="backup-confirm" v-model="typed" autocomplete="off" spellcheck="false" class="mono" :disabled="removing" />
        <div class="confirm-actions">
          <Button type="button" label="取消" text severity="secondary" :disabled="removing" @click="deleting = undefined" />
          <Button type="submit" label="刪除備份" severity="danger" :loading="removing" :disabled="typed !== deleting.name" />
        </div>
      </form>
    </Dialog>

    <Dialog :visible="Boolean(webRestoring)" :header="webRestoring ? `還原到 ${backupTime(webRestoring.created_at)}` : ''" modal
      :closable="!restoreBusy && !restoreStarted" :close-on-escape="!restoreBusy && !restoreStarted" :style="{ width: 'min(94vw, 34rem)' }"
      @update:visible="open => { if (!open && !restoreBusy && !restoreStarted) webRestoring = undefined }">
      <form v-if="webRestoring" class="confirm" @submit.prevent="confirmWebRestore">
        <dl class="summary">
          <dt>備份</dt><dd><code>{{ webRestoring.name }}</code></dd>
          <dt>建立</dt><dd>{{ backupTime(webRestoring.created_at) }}・{{ sourceLabels[webRestoring.source] ?? webRestoring.source }}<template v-if="webRestoring.actor">（{{ webRestoring.actor }}）</template></dd>
          <dt>內容</dt><dd>資料庫 {{ bytes(webRestoring.db_bytes) }}、{{ webRestoring.file_count.toLocaleString() }} 個檔案（{{ bytes(webRestoring.file_bytes) }}）<template v-if="webRestoring.counts">、{{ countsText(webRestoring) }}</template></dd>
          <dt>程式版本</dt><dd><code>{{ webRestoring.revision || '—' }}</code><template v-if="data?.revision && webRestoring.revision === data.revision">（和目前相同）</template></dd>
        </dl>
        <ul class="effects">
          <li>網站會暫停一兩分鐘，所有人看到維護頁；完成後所有人（包括你）要重新登入。</li>
          <li>{{ backupTime(webRestoring.created_at) }} 之後新增或修改的文件、成員和設定都會消失。</li>
          <li>還原前會自動備份目前的狀態，可以再還原回來。</li>
        </ul>
        <label for="restore-confirm">輸入備份名稱 <code>{{ webRestoring.name }}</code> 確認</label>
        <InputText id="restore-confirm" v-model="restoreTyped" autocomplete="off" spellcheck="false" class="mono" :disabled="restoreBusy || restoreStarted" />
        <IdentityField v-model="identity" :mfa="Boolean(site?.mfa)" :disabled="restoreBusy || restoreStarted" :error="identityError" />
        <Message v-if="restoreStarted" severity="info" size="small">已開始還原，馬上會轉到維護頁…</Message>
        <div class="confirm-actions">
          <Button type="button" label="取消" text severity="secondary" :disabled="restoreBusy || restoreStarted" @click="webRestoring = undefined" />
          <Button type="submit" label="備份目前狀態並還原" severity="danger" :loading="restoreBusy || restoreStarted"
            :disabled="restoreTyped !== webRestoring.name || !identity" />
        </div>
      </form>
    </Dialog>

    <Dialog :visible="Boolean(restoring)" :header="restoring ? `${backupTime(restoring.created_at)} 的指令` : ''" modal
      :style="{ width: 'min(94vw, 42rem)' }" @update:visible="open => { if (!open) restoring = undefined }">
      <div v-if="restoring" class="confirm">
        <p class="note">在 NAS 的部署資料夾執行。</p>
        <h3 class="command-title">還原</h3>
        <p class="note">網站打不開時也能用；依畫面提示輸入備份名稱確認。</p>
        <div class="command">
          <code>{{ restoreCommand(restoring.name) }}</code>
          <Button :label="copied === 'restore' ? '已複製' : '複製'" size="small" severity="secondary" :aria-label="copied === 'restore' ? '已複製還原指令' : '複製還原指令'" @click="copyCommand('restore')" />
        </div>
        <ol class="restore-steps">
          <li>檢查備份是否完整，並先自動備份目前的狀態</li>
          <li>暫停網站，換回備份的資料庫和檔案（目前的檔案改名保留，不刪除）</li>
          <li>重新啟動並檢查檔案和資料庫是否一致</li>
        </ol>
        <Message v-if="otherVersion" severity="warn" size="small">
          這份備份的程式版本（{{ restoring.revision }}）和目前（{{ data?.revision }}）不同。比目前舊沒有關係，網站啟動時會自動升級資料庫；
          比目前新的話，指令會說明怎麼先換到那個版本。
        </Message>
        <p class="note">還原後所有人要重新登入；備份之後新增的文件、成員和設定都會消失。</p>
        <h3 class="command-title">匯出到 NAS 以外</h3>
        <p class="note">把 <code>{{ EXPORT_FOLDER }}</code> 換成 USB 或另一顆硬碟的掛載點。會產生 <code>knowledge-hub-{{ restoring.name }}.tar</code> 和 <code>.sha256</code>，裡面有密碼雜湊，請放在安全的地方；<code>.env</code> 另外保存。</p>
        <div class="command">
          <code>{{ exportCommand(restoring.name) }}</code>
          <Button :label="copied === 'export' ? '已複製' : '複製'" size="small" severity="secondary" :aria-label="copied === 'export' ? '已複製匯出指令' : '複製匯出指令'" @click="copyCommand('export')" />
        </div>
        <p class="note">放回這台或另一台主機：<code>sudo ./start.sh backup-import 檔案.tar</code>，之後就能在這裡還原。</p>
        <div class="confirm-actions">
          <Button label="關閉" severity="secondary" outlined @click="restoring = undefined" />
        </div>
      </div>
    </Dialog>
  </section>
</template>

<style scoped src="./systemPages.css"></style>
<style scoped>
.head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: var(--ui-space-3); }
.head-text { display: grid; gap: var(--ui-space-1); flex: 1 1 24rem; }
.head :deep(.p-button) { gap: var(--ui-space-2); }
.stats { grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); }
.stat { grid-template-columns: 1fr; grid-template-areas: "value" "label"; }
.count { display: inline-block; margin-right: .75rem; white-space: nowrap; }
.count small { margin-left: .25rem; color: var(--ui-text-muted); font-size: var(--ui-text-sm); font-weight: 500; }
.progress { display: grid; gap: var(--ui-space-2); padding: var(--ui-space-3) var(--ui-space-4); border: 1px solid var(--ui-accent); border-radius: var(--ui-radius-md);
  background: var(--ui-accent-soft); color: var(--ui-accent-on-soft); font-size: var(--ui-text-sm); }
.progress-head { display: flex; flex-wrap: wrap; justify-content: space-between; gap: var(--ui-space-2); }
.steps { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: var(--ui-space-2) var(--ui-space-5); }
.steps li { display: inline-flex; align-items: center; gap: .375rem; color: var(--ui-text-muted); }
.steps li.done, .steps li.now { color: var(--ui-accent-on-soft); }
.steps li.now { font-weight: 700; }
.mark { display: inline-grid; place-items: center; width: 1.125rem; height: 1.125rem; border: 1.5px solid currentColor; border-radius: 50%; font-size: .6875rem; }
.table-wrap { position: relative; overflow-x: auto; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); }
.table { width: 100%; min-width: 58rem; border-collapse: collapse; font-size: var(--ui-text-sm); }
.table th { padding: .5rem var(--ui-space-3); background: var(--ui-bg-subtle); border-bottom: 1px solid var(--ui-border); color: var(--ui-text-muted);
  font-size: var(--ui-text-xs); font-weight: 600; text-align: left; white-space: nowrap; }
.table td { padding: var(--ui-space-3); border-bottom: 1px solid var(--ui-border-subtle); color: var(--ui-text-secondary); vertical-align: top; }
.table tbody tr:last-child td { border-bottom: 0; }
.table .num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.when { display: block; color: var(--ui-text); font-variant-numeric: tabular-nums; }
.name, .table code { font-family: var(--ui-font-mono); font-size: .75rem; color: var(--ui-text-muted); }
.source { display: inline-block; padding: 1px .45rem; border-radius: var(--ui-radius-sm); background: var(--ui-bg-muted); color: var(--ui-text-secondary); font-size: var(--ui-text-xs); font-weight: 500; }
.source.imported { background: var(--ui-accent-soft); color: var(--ui-accent-on-soft); }
.command-title { margin: var(--ui-space-2) 0 0; font-size: var(--ui-text-sm); font-weight: 700; color: var(--ui-text); }
.command-title:first-of-type { margin-top: 0; }
.note code, .explain code { font-family: var(--ui-font-mono); font-size: .8125em; }
.sub { display: block; margin-top: 2px; color: var(--ui-text-muted); font-size: var(--ui-text-xs); }
.pill { display: inline-flex; align-items: center; gap: .375rem; padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-pill); font-size: var(--ui-text-xs); font-weight: 600; white-space: nowrap; }
.pill .dot { width: 6px; height: 6px; border-radius: 50%; }
.pill.ok { background: var(--ui-public-bg); color: var(--ui-public-text); }
.pill.ok .dot { background: var(--ui-public-dot); }
.pill.bad { background: var(--ui-danger-bg); color: var(--ui-danger); }
.pill.bad .dot { background: var(--ui-danger); }
.reason { display: block; max-width: 16rem; margin-top: var(--ui-space-1); color: var(--ui-danger); font-size: var(--ui-text-xs); }
.actions { text-align: right; white-space: nowrap; }
.empty { margin: 0; padding: var(--ui-space-5); border: 1px dashed var(--ui-border-strong); border-radius: var(--ui-radius-md); color: var(--ui-text-muted); text-align: center; }
.explain { display: flex; gap: var(--ui-space-3); padding: var(--ui-space-3) var(--ui-space-4); border: 1px solid var(--ui-border-subtle); border-radius: var(--ui-radius-md);
  background: var(--ui-bg-subtle); color: var(--ui-text-muted); }
.explain .ui-icon { flex: none; margin-top: 2px; }
.explain p { margin: 0; font-size: var(--ui-text-sm); line-height: 1.6; }
.explain strong { color: var(--ui-text-secondary); }
.confirm { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-3); }
.confirm label { font-weight: 600; font-size: var(--ui-text-sm); }
.confirm-actions { display: flex; justify-content: flex-end; gap: var(--ui-space-2); }
.mono { font-family: var(--ui-font-mono); }
.command { display: flex; align-items: flex-start; gap: var(--ui-space-2); padding: var(--ui-space-2) var(--ui-space-2) var(--ui-space-2) var(--ui-space-3);
  border-radius: var(--ui-radius-md); background: var(--ui-code-bg); color: var(--ui-code-text); }
.command code { flex: 1; min-width: 0; padding-top: .25rem; font-family: var(--ui-font-mono); font-size: .8125rem; white-space: pre-wrap; overflow-wrap: anywhere; user-select: all; }
.command :deep(.p-button) { flex: none; }
.summary { margin: 0; display: grid; grid-template-columns: auto 1fr; gap: var(--ui-space-1) var(--ui-space-4); padding: var(--ui-space-3) var(--ui-space-4);
  border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); background: var(--ui-bg-subtle); font-size: var(--ui-text-sm); }
.summary dt { color: var(--ui-text-muted); }
.summary dd { margin: 0; color: var(--ui-text); }
.summary code { font-family: var(--ui-font-mono); font-size: .75rem; }
.effects { margin: 0; padding-left: 1.25rem; display: grid; gap: var(--ui-space-1); color: var(--ui-text-secondary); font-size: var(--ui-text-sm); line-height: 1.6; }
.restore-steps { margin: 0; padding-left: 1.25rem; display: grid; gap: var(--ui-space-1); color: var(--ui-text-secondary); font-size: var(--ui-text-sm); line-height: 1.6; }
</style>
