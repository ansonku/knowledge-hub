<script setup lang="ts">
// M7c R3: 危險操作 › 重設網站. The backup service backs up (when there is room), empties the site and reopens the
// setup wizard, where the person can restore any backup or start fresh (docs/docs/RESET_RESTORE_PLAN.md).
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import { useToast } from 'primevue/usetoast'
import { computed, ref } from 'vue'
import { api, ApiError } from '../../api'
import { followOperation, lastFinished, type SiteInfo } from './backups'
import IdentityField from './IdentityField.vue'
import { bytes } from './system'

const toast = useToast()
const open = ref(false)
const site = ref<SiteInfo>()
const typed = ref('')
const identity = ref('')
const identityError = ref('')
const understood = ref(false)
const busy = ref(false)
const started = ref(false)
const lowDisk = computed(() => site.value?.space ? !site.value.space.enough : false)
const ready = computed(() => site.value && typed.value === site.value.site_name && identity.value && (!lowDisk.value || understood.value))

async function ask() {
  typed.value = ''
  identity.value = ''
  identityError.value = ''
  understood.value = false
  started.value = false
  try {
    site.value = await api<SiteInfo>('/api/admin/site/')
    open.value = true
  } catch {
    toast.add({ severity: 'error', summary: '無法載入重設資訊，請稍後再試。', life: 5000 })
  }
}

async function confirmReset() {
  if (!ready.value || !site.value) return
  busy.value = true
  identityError.value = ''
  const before = await lastFinished()
  try {
    await api('/api/admin/site/reset', 'POST', {
      confirm: typed.value, skip_backup: lowDisk.value, ...(site.value.mfa ? { code: identity.value } : { password: identity.value }),
    })
    started.value = true
    if (!await followOperation(before)) {
      toast.add({ severity: 'warn', summary: '重設已排入，但 backup 服務還沒開始', detail: '請稍後重新整理這一頁。', life: 8000 })
      started.value = false
      open.value = false
    }
  } catch (cause) {
    const body = cause instanceof ApiError ? cause.body as { identity?: boolean } | undefined : undefined
    if (body?.identity) identityError.value = (cause as ApiError).message
    else toast.add({ severity: 'error', summary: '無法重設', detail: cause instanceof ApiError ? cause.message : '請稍後再試。', life: 6000 })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section id="danger" class="card wide danger" aria-labelledby="danger-title">
    <div class="head">
      <h2 id="danger-title">危險操作</h2>
      <p class="note">這些操作會影響整個網站。執行前要輸入網站名稱並重新驗證身分。</p>
    </div>
    <div class="item">
      <div class="item-text">
        <strong>重設網站</strong>
        <span>清掉所有帳號、文件、集合、網站設定與稽核紀錄，回到剛安裝好的狀態，重新開啟首次設定精靈；在精靈裡可以選擇從任一份備份還原，或建立新的網站。
          備份與 <code>.env</code> 會保留；空間足夠時，重設前會自動備份一份 <code>pre-reset</code>。</span>
      </div>
      <Button label="重設網站…" severity="danger" outlined @click="ask" />
    </div>

    <Dialog :visible="open" header="重設網站" modal :closable="!busy && !started" :close-on-escape="!busy && !started"
      :style="{ width: 'min(94vw, 36rem)' }" @update:visible="value => { if (!value && !busy && !started) open = false }">
      <form v-if="site" class="confirm" @submit.prevent="confirmReset">
        <Message severity="error" size="small">網站會回到剛安裝好的狀態，所有人（包括你）都會被登出。</Message>
        <div class="lists">
          <div><strong class="gone">會清掉</strong><ul><li>所有帳號與登入紀錄</li><li>文件、版本、圖片、影片</li><li>集合、標籤、公開文章</li><li>網站設定與稽核紀錄</li></ul></div>
          <div><strong class="kept">會保留</strong><ul><li>所有備份與更新前的匯出</li><li><code>.env</code>（密鑰、郵件、Google 設定）</li><li>程式版本</li></ul></div>
        </div>
        <p v-if="!lowDisk" class="note">重設前會自動備份成 <code>pre-reset</code>。重設後在首次設定精靈選「從備份還原」就能換回它或其他備份；選「建立新的網站」則重新開始。</p>
        <div v-else class="low" role="alert">
          <strong>磁碟空間不足，這次會跳過重設前的備份。</strong>
          <span v-if="site.space">磁碟剩 {{ bytes(site.space.free_bytes) }}，備份至少需要 {{ bytes(site.space.need_bytes) }}。</span>
          沒有 <code>pre-reset</code> 備份，重設後就無法回到現在的狀態；之前的備份仍然保留。要保留目前的資料，請先清出空間或刪除不需要的備份。
          <label class="check"><input v-model="understood" type="checkbox" :disabled="busy || started">我了解這次重設沒有備份，無法反悔</label>
        </div>
        <Message v-if="!site.worker_online" severity="warn" size="small">backup 服務沒有在執行，現在無法重設。請在主機上執行 <code>sudo ./start.sh</code>。</Message>
        <label for="reset-confirm">輸入網站名稱「{{ site.site_name }}」確認</label>
        <InputText id="reset-confirm" v-model="typed" autocomplete="off" :disabled="busy || started" />
        <IdentityField v-model="identity" :mfa="site.mfa" :disabled="busy || started" :error="identityError" />
        <Message v-if="started" severity="info" size="small">已開始重設，馬上會轉到維護頁…</Message>
        <div class="confirm-actions">
          <Button type="button" label="取消" text severity="secondary" :disabled="busy || started" @click="open = false" />
          <Button type="submit" :label="lowDisk ? '不備份，直接重設' : '備份並重設網站'" severity="danger" :loading="busy || started"
            :disabled="!ready || !site.worker_online" />
        </div>
      </form>
    </Dialog>
  </section>
</template>

<style scoped src="./systemPages.css"></style>
<style scoped>
.danger { border-color: var(--ui-danger-border); }
.head { display: grid; gap: var(--ui-space-1); }
.head h2 { color: var(--ui-danger); }
.item { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-4); padding: var(--ui-space-4); border: 1px solid var(--ui-danger-border); border-radius: var(--ui-radius-md); background: var(--ui-danger-bg); }
.item-text { flex: 1 1 30rem; display: grid; gap: var(--ui-space-1); font-size: var(--ui-text-sm); color: var(--ui-text-secondary); line-height: 1.6; }
.item-text strong { color: var(--ui-text); font-size: var(--ui-text-md); }
code { font-family: var(--ui-font-mono); font-size: .75rem; }
.confirm { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-3); }
.confirm > label { font-weight: 600; font-size: var(--ui-text-sm); }
.confirm-actions { display: flex; justify-content: flex-end; gap: var(--ui-space-2); }
.lists { display: grid; grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); gap: var(--ui-space-4); font-size: var(--ui-text-sm); }
.lists ul { margin: var(--ui-space-1) 0 0; padding-left: 1.1rem; color: var(--ui-text-secondary); line-height: 1.6; }
.gone { color: var(--ui-danger); }
.kept { color: var(--ui-public-text); }
.low { display: grid; gap: var(--ui-space-2); padding: var(--ui-space-3) var(--ui-space-4); border: 1px solid var(--ui-lagging-border); border-radius: var(--ui-radius-md);
  background: var(--ui-lagging-bg); color: var(--ui-lagging-text); font-size: var(--ui-text-sm); line-height: 1.6; }
.check { display: flex; align-items: flex-start; gap: var(--ui-space-2); font-weight: 600; }
.check input { margin-top: 3px; accent-color: var(--ui-danger); }
</style>
