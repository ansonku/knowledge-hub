<script setup lang="ts">
// P25c: 網站設定 › 帳號安全 — require admins to use two-factor. P27c: allow running HTML documents.
import Message from 'primevue/message'
import ToggleSwitch from 'primevue/toggleswitch'
import { useToast } from 'primevue/usetoast'
import { onMounted, ref } from 'vue'
import { api } from '../../api'
import { activateUrl } from '../../mfaGate'
import { useSession } from '../../stores/session'

type Security = {
  require_admin_mfa: boolean; admins: number; admins_without_mfa: number
  /** P27: offered only once the security gate passed; html_run_enabled is sent only then. */
  html_run_available: boolean; html_run_enabled?: boolean
}
const toast = useToast()
const session = useSession()
const data = ref<Security>()
const saving = ref(false)
const error = ref('')

onMounted(async () => {
  try { data.value = await api<Security>('/api/admin/security/') } catch (cause) { error.value = cause instanceof Error ? cause.message : '無法載入。' }
})

async function change(value: boolean) {
  await save({ require_admin_mfa: value }, value ? '已要求管理員開啟雙因素驗證' : '已取消要求')
}
async function changeHtmlRun(value: boolean) {
  await save({ html_run_enabled: value }, value ? '已允許執行互動版 HTML 文件' : '已關閉，全站只顯示靜態版')
}
async function save(payload: Partial<Security>, summary: string) {
  if (!data.value) return
  saving.value = true
  error.value = ''
  try {
    data.value = await api<Security>('/api/admin/security/', 'PUT', payload)
    toast.add({ severity: 'success', summary, life: 2500 })
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '無法儲存。'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section id="security" class="card" aria-labelledby="security-title">
    <h2 id="security-title">帳號安全</h2>
    <div v-if="data" class="toggle-row">
      <label for="require-admin-mfa" class="toggle-text">
        <strong>要求管理員開啟雙因素驗證</strong>
        <span>開啟後，還沒有雙因素驗證的管理員要先完成設定，才能使用管理中心與管理功能；工作區不受影響。</span>
      </label>
      <ToggleSwitch :model-value="data.require_admin_mfa" input-id="require-admin-mfa" :disabled="saving || (!data.require_admin_mfa && !session.mfa?.enabled)"
        @update:model-value="change" />
    </div>
    <p v-if="data && !data.require_admin_mfa && !session.mfa?.enabled" class="note">
      請先<a :href="activateUrl()">為自己的帳號開啟雙因素驗證</a>，才能要求所有管理員開啟。
    </p>
    <p v-if="data" class="note">
      {{ data.admins }} 位管理員中，{{ data.admins_without_mfa ? `有 ${data.admins_without_mfa} 位尚未開啟。` : '全部都已開啟。' }}
    </p>
    <div v-if="data?.html_run_available" class="toggle-row html-run">
      <label for="html-run-enabled" class="toggle-text">
        <strong>允許在正式站執行 HTML 文件</strong>
        <span>只有管理員設為「互動版」的 HTML 文件會執行，而且一律在隔離的沙箱裡；其他文件與關閉時都顯示去掉腳本的靜態版。公開頁要訪客按下「執行互動內容」才執行。</span>
      </label>
      <ToggleSwitch :model-value="data.html_run_enabled" input-id="html-run-enabled" :disabled="saving" @update:model-value="changeHtmlRun" />
    </div>
    <p v-if="data?.html_run_available" class="note">
      互動版裡的腳本可以把該文件本身的內容送到外部網站、在文件區塊裡畫出假的表單，外部資源也會看到讀者的 IP。私人文件設成互動版前請先考慮這些情況。
    </p>
    <p class="note">手機與復原碼都遺失時，由其他管理員在「成員管理」重設；只有一位管理員時，在主機上執行 <code>reset_hub_mfa &lt;Email&gt; --reason "…"</code>。</p>
    <Message v-if="error" severity="error" size="small">{{ error }}</Message>
  </section>
</template>

<style scoped src="./systemPages.css"></style>
<style scoped>
.toggle-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: var(--ui-space-3); align-items: center; }
.toggle-text { display: grid; gap: 2px; cursor: pointer; }
.toggle-text span { color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.card h2 { margin: 0; }
.html-run { padding-top: var(--ui-space-3); border-top: 1px solid var(--ui-border-subtle); }
</style>
