<script setup lang="ts">
// 網站設定 › 網頁剪藏: one switch, saved when it is flipped, and the extension to download. Off stops saving; articles stay.
import Message from 'primevue/message'
import ToggleSwitch from 'primevue/toggleswitch'
import { useToast } from 'primevue/usetoast'
import { onMounted, ref } from 'vue'
import { api } from '../../api'
import InstallSteps from '../clipper/InstallSteps.vue'
import { problemOf } from '../linkbooks/links'

const toast = useToast()
const enabled = ref<boolean>()
const saving = ref(false)
const problem = ref('')

onMounted(async () => {
  try {
    enabled.value = (await api<{ enabled: boolean }>('/api/admin/clipper/')).enabled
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
    enabled.value = (await api<{ enabled: boolean }>('/api/admin/clipper/', 'PUT', { enabled: value })).enabled
    toast.add({ severity: 'success', summary: enabled.value ? '已開啟網頁剪藏' : '已關閉網頁剪藏', life: 2500 })
  } catch (cause) {
    enabled.value = before
    problem.value = problemOf(cause)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section id="clipper" class="card" aria-labelledby="clipper-title">
    <div class="card-title-row">
      <h2 id="clipper-title">網頁剪藏</h2>
      <span v-if="enabled !== undefined" class="notice-state" :class="{ on: enabled }">{{ enabled ? '開啟' : '關閉' }}</span>
    </div>
    <label v-if="enabled !== undefined" class="switch-row" for="clipper-enabled">
      <ToggleSwitch :model-value="enabled" input-id="clipper-enabled" :disabled="saving" @update:model-value="set" />
      <span>使用網頁剪藏</span>
    </label>
    <p class="note">在 Chrome 按一下，把文章的內文和圖片收藏到這裡，去掉廣告。只有管理員能收藏；收藏的文章登入的成員都看得到，但不能公開。</p>
    <p class="note">關閉後不能再收藏，已收藏的文章不受影響。</p>
    <InstallSteps />
    <p v-if="enabled" class="note">已連接的電腦列在<RouterLink to="/app/settings/#clipper">個人設定的「網頁剪藏」</RouterLink>。</p>
    <Message v-if="problem" severity="error" size="small">{{ problem }}</Message>
  </section>
</template>

<style scoped src="./systemPages.css"></style>
<style scoped>
.note a { color: var(--ui-accent); font-weight: 600; }
</style>
