<script setup lang="ts">
// M7c R3: how the last restore or reset ended, at the top of the backup section until it is acknowledged.
import Button from 'primevue/button'
import { computed, ref } from 'vue'
import { longDateTime } from '../types'
import { backupTime, type LastOperation } from './backups'

const props = defineProps<{ operation: LastOperation }>()
const KEY = 'hub.lastOperationSeen'
const seen = ref(localStorage.getItem(KEY) === props.operation.finished_at)
const done = computed(() => props.operation.status === 'done')
const what = computed(() => props.operation.operation === 'reset' ? '重設網站' : `還原到 ${props.operation.backup}`)
const undone = computed(() => ({
  rolled_back: `網站已自動換回操作前的狀態（${props.operation.pre}）。`,
  finished_reset: '這次重設沒有先備份，網站已完成清空。',
  files_put_back: '檔案已換回操作前的狀態。',
  nothing_changed: '網站沒有任何變動。',
  failed: '自動換回也沒有成功，請在主機上用 start.sh backup-restore 還原。',
} as Record<string, string>)[props.operation.undone ?? ''] ?? '')
function dismiss() {
  localStorage.setItem(KEY, props.operation.finished_at)
  seen.value = true
}
</script>

<template>
  <div v-if="!seen" class="last" :class="done ? 'ok' : 'bad'" role="status">
    <p>
      <strong>
        <time :datetime="operation.finished_at" :title="longDateTime(operation.finished_at)">{{ backupTime(operation.finished_at) }}</time>
        {{ what }}{{ done ? '完成' : '失敗' }}
      </strong>
      <template v-if="operation.actor">（由 {{ operation.actor }} 執行）</template>。
      <template v-if="done && operation.pre">操作前的狀態存成 <code>{{ operation.pre }}</code>，需要時可以從清單還原回來。</template>
      <template v-if="done && operation.missing">有 {{ operation.missing }} 個檔案缺少，請在主機上執行 <code>check_document_storage</code> 查看。</template>
      <template v-if="!done">{{ operation.error }} {{ undone }}</template>
    </p>
    <Button label="知道了" size="small" text @click="dismiss" />
  </div>
</template>

<style scoped>
.last { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-3); padding: var(--ui-space-3) var(--ui-space-4); border-radius: var(--ui-radius-md); font-size: var(--ui-text-sm); line-height: 1.6; }
.last p { flex: 1 1 28rem; margin: 0; }
.last code { font-family: var(--ui-font-mono); font-size: .75rem; }
.ok { background: var(--ui-public-bg); color: var(--ui-public-text); }
.bad { background: var(--ui-danger-bg); color: var(--ui-danger); border: 1px solid var(--ui-danger-border); }
.last :deep(.p-button) { color: inherit; }
</style>
