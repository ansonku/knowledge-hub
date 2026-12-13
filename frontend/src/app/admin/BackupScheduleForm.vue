<script setup lang="ts">
// M7b B1: backups by themselves, inside the backup section (docs/docs/OFFSITE_BACKUP_PLAN.md).
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import Message from 'primevue/message'
import Select from 'primevue/select'
import ToggleSwitch from 'primevue/toggleswitch'
import { useToast } from 'primevue/usetoast'
import { computed, reactive, ref, watch } from 'vue'
import { api, ApiError } from '../../api'
import { backupTime, everyLabels, weekdays, type BackupOverview, type BackupSchedule } from './backups'

const props = defineProps<{ schedule: BackupSchedule; offline: boolean }>()
const emit = defineEmits<{ saved: [overview: BackupOverview] }>()
const toast = useToast()

const FIELDS = ['enabled', 'every', 'weekday', 'day', 'time', 'keep'] as const
const pick = (from: BackupSchedule) => Object.fromEntries(FIELDS.map(field => [field, from[field]])) as Pick<BackupSchedule, typeof FIELDS[number]>
const form = reactive(pick(props.schedule))
const changed = computed(() => FIELDS.some(field => form[field] !== props.schedule[field]))
// The page is read again while a job runs: what is being typed stays, unless what was saved changed.
watch(() => JSON.stringify(pick(props.schedule)), () => Object.assign(form, pick(props.schedule)))

const everyOptions = Object.entries(everyLabels).map(([value, label]) => ({ value, label }))
const weekdayOptions = weekdays.map((label, value) => ({ value, label: `星期${label}` }))
const keepOptions = Array.from({ length: 30 }, (_, index) => ({ value: index + 1, label: `${index + 1} 份` }))
const dayOptions = Array.from({ length: 28 }, (_, index) => ({ value: index + 1, label: `${index + 1} 號` }))
const reach = computed(() => `${form.keep} ${{ day: '天', week: '週', month: '個月' }[form.every]}`)

// The time is the host's, which need not be this browser's (many servers run on UTC).
const otherClock = computed(() => {
  const offset = props.schedule.utc_offset_minutes
  if (offset === null || offset === -new Date().getTimezoneOffset()) return ''
  const hours = Math.abs(offset) / 60
  return `UTC${offset < 0 ? '−' : '+'}${Number.isInteger(hours) ? hours : hours.toFixed(1)}`
})

const last = computed(() => {
  const { last_run_at: at, last_outcome: outcome, last_name: name, retry_at: retry } = props.schedule
  if (!at || !outcome) return ''
  if (outcome === 'done') return `上次 ${backupTime(at)}：完成 ${name}`
  if (outcome === 'unchanged') return `上次 ${backupTime(at)}：已檢查，內容和 ${name} 相同，沒有另外備份`
  return `上次 ${backupTime(at)}：失敗${retry ? `，${backupTime(retry)} 會再試一次` : ''}`
})

const saving = ref(false)
const problem = ref('')
/** The backups that go because fewer are kept; asked first. */
const going = ref<string[]>()
async function save() {
  if (saving.value || !changed.value) return
  saving.value = true
  problem.value = ''
  try {
    emit('saved', await api<BackupOverview>('/api/admin/backups/schedule/', 'PUT', { ...form, confirm_prune: going.value }))
    going.value = undefined
    toast.add({ severity: 'success', summary: form.enabled ? '已儲存，會自動備份' : '已關閉自動備份', life: 2500 })
  } catch (cause) {
    const body = cause instanceof ApiError ? cause.body as { prune?: string[] } | undefined : undefined
    if (body?.prune) { going.value = body.prune; return }
    going.value = undefined
    problem.value = cause instanceof Error ? cause.message : '無法儲存。'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <form id="backup-schedule" class="schedule" aria-labelledby="schedule-title" @submit.prevent="save">
    <div class="title">
      <h3 id="schedule-title">自動備份</h3>
      <span class="notice-state" :class="{ on: schedule.enabled }">{{ schedule.enabled ? '開啟' : '關閉' }}</span>
    </div>
    <label class="switch-row" for="schedule-enabled">
      <ToggleSwitch v-model="form.enabled" input-id="schedule-enabled" />
      <span>照週期自動備份</span>
    </label>
    <div v-if="form.enabled" class="when">
      <Select v-model="form.every" :options="everyOptions" option-label="label" option-value="value" aria-label="週期" />
      <Select v-if="form.every === 'week'" v-model="form.weekday" :options="weekdayOptions" option-label="label" option-value="value" aria-label="星期幾" />
      <Select v-if="form.every === 'month'" v-model="form.day" :options="dayOptions" option-label="label" option-value="value" aria-label="幾號" />
      <input v-model="form.time" type="time" class="time" required aria-label="時間">
      <span v-if="otherClock" class="note">主機的時間（{{ otherClock }}）</span>
    </div>
    <p class="note">
      內容沒有變動時會略過，不多占一份。主機當時沒開機，會在開機後補做。
    </p>
    <div v-if="form.enabled" class="when">
      <label for="schedule-keep" class="keep">保留份數</label>
      <Select v-model="form.keep" :options="keepOptions" option-label="label" option-value="value" input-id="schedule-keep" aria-label="保留份數" />
      <span class="note">大約可以回到 {{ reach }}前。只算自動備份，手動備份另外計算。</span>
    </div>
    <p v-if="schedule.enabled && !changed" class="note status" role="status">
      <strong v-if="schedule.next_run_at">下次：{{ backupTime(schedule.next_run_at) }}</strong>
      <span v-else-if="!offline">正在安排下次的時間…</span>
      <span v-if="last" :class="{ failed: schedule.last_outcome === 'failed' }">{{ last }}</span>
    </p>
    <Message v-if="problem" severity="error" size="small">{{ problem }}</Message>
    <div v-if="changed" class="buttons">
      <Button type="submit" label="儲存" size="small" :loading="saving" :disabled="form.enabled && !form.time" />
      <Button type="button" label="還原" size="small" text severity="secondary" :disabled="saving" @click="Object.assign(form, pick(schedule))" />
    </div>
  </form>
  <Dialog :visible="Boolean(going)" header="減少保留份數" modal :closable="!saving" :close-on-escape="!saving" :style="{ width: 'min(94vw, 30rem)' }"
    @update:visible="open => { if (!open && !saving) going = undefined }">
    <div v-if="going" class="going">
      <p>只保留最近 {{ form.keep }} 份自動備份，下面 {{ going.length }} 份較舊的會刪除，無法復原：</p>
      <ul><li v-for="name in going" :key="name"><code>{{ name }}</code></li></ul>
      <div class="buttons end">
        <Button type="button" label="取消" text severity="secondary" :disabled="saving" @click="going = undefined" />
        <Button type="button" :label="`刪除 ${going.length} 份並儲存`" severity="danger" :loading="saving" @click="save" />
      </div>
    </div>
  </Dialog>
</template>

<style scoped src="./systemPages.css"></style>
<style scoped>
.schedule { display: grid; gap: var(--ui-space-3); padding: var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); scroll-margin-top: 5rem; }
.title { display: flex; align-items: center; gap: var(--ui-space-2); }
h3 { margin: 0; font-size: var(--ui-text-md, 1rem); }
.switch-row { justify-self: start; }
.when { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2); }
.time { box-sizing: border-box; min-height: 2.5rem; padding: 0 var(--ui-space-3); border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text); color-scheme: inherit; font: inherit; }
.status { display: flex; flex-wrap: wrap; gap: var(--ui-space-1) var(--ui-space-4); overflow-wrap: anywhere; }
.status strong { color: var(--ui-text); }
.failed { color: var(--ui-danger); font-weight: 600; }
.keep { font-weight: 600; font-size: var(--ui-text-sm); }
.going { display: grid; gap: var(--ui-space-3); }
.going p, .going ul { margin: 0; }
.going ul { max-height: 14rem; overflow-y: auto; padding-left: 1.25rem; }
.going code { font-family: var(--ui-font-mono); font-size: .8125rem; }
.buttons.end { justify-content: flex-end; }
.buttons { display: flex; gap: var(--ui-space-2); }
</style>
