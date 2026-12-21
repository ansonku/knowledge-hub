<script setup lang="ts">
// 網站設定 › 連結本: one switch, saved when it is flipped. Off hides every book and keeps all of them.
import Message from 'primevue/message'
import ToggleSwitch from 'primevue/toggleswitch'
import { useToast } from 'primevue/usetoast'
import { onMounted, ref } from 'vue'
import { api } from '../../api'
import { useLinkBooks } from '../../stores/linkbooks'
import { useTaxonomy } from '../../stores/taxonomy'
import { problemOf } from '../linkbooks/links'

const toast = useToast()
const linkBooks = useLinkBooks()
const taxonomy = useTaxonomy()
const enabled = ref<boolean>()
const saving = ref(false)
const problem = ref('')

onMounted(async () => {
  try {
    enabled.value = (await api<{ enabled: boolean }>('/api/admin/linkbooks/')).enabled
  } catch (cause) {
    problem.value = problemOf(cause)
  }
})
async function set(value: boolean) {
  if (saving.value) return
  const before = enabled.value
  enabled.value = value
  saving.value = true
  problem.value = ''
  try {
    enabled.value = (await api<{ enabled: boolean }>('/api/admin/linkbooks/', 'PUT', { enabled: value })).enabled
    toast.add({ severity: 'success', summary: enabled.value ? '已開啟連結本' : '已關閉連結本', life: 2500 })
    // The 新增連結本 buttons and the collections' counts follow the switch.
    void linkBooks.load(true)
    void taxonomy.load().catch(() => undefined)
  } catch (cause) {
    enabled.value = before
    problem.value = problemOf(cause)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section id="linkbooks" class="card" aria-labelledby="linkbooks-title">
    <div class="card-title-row">
      <h2 id="linkbooks-title">連結本</h2>
      <span v-if="enabled !== undefined" class="notice-state" :class="{ on: enabled }">{{ enabled ? '開啟' : '關閉' }}</span>
    </div>
    <label v-if="enabled !== undefined" class="switch-row" for="linkbooks-enabled">
      <ToggleSwitch :model-value="enabled" input-id="linkbooks-enabled" :disabled="saving" @update:model-value="set" />
      <span>使用連結本</span>
    </label>
    <p class="note">把常用的網址依主題收在一起，例如 Claude 文件、規格和工具。只有管理員看得到，Editor、Viewer 和訪客都不會知道有連結本。</p>
    <p class="note">關閉後，所有連結本都會隱藏，連結會保留，重新開啟就會回來。</p>
    <p v-if="enabled" class="note">要讓 Claude Code 自己登記，請到<RouterLink to="/app/settings/#connections">個人設定的「AI 工具連線」</RouterLink>。</p>
    <Message v-if="problem" severity="error" size="small">{{ problem }}</Message>
  </section>
</template>

<style scoped src="./systemPages.css"></style>
<style scoped>
.note a { color: var(--ui-accent); font-weight: 600; }
</style>
