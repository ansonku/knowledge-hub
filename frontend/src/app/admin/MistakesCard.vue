<script setup lang="ts">
// 網站設定 › 錯題本: one switch, saved when it is flipped. Off hides every notebook and keeps all of them.
import Message from 'primevue/message'
import ToggleSwitch from 'primevue/toggleswitch'
import { useToast } from 'primevue/usetoast'
import { onMounted, ref } from 'vue'
import { api } from '../../api'
import { useMistakes } from '../../stores/mistakes'
import { useTaxonomy } from '../../stores/taxonomy'
import { problemOf } from '../mistakes/mistakes'

const toast = useToast()
const mistakes = useMistakes()
const taxonomy = useTaxonomy()
const enabled = ref<boolean>()
const saving = ref(false)
const problem = ref('')

onMounted(async () => {
  try {
    enabled.value = (await api<{ enabled: boolean }>('/api/admin/mistakes/')).enabled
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
    enabled.value = (await api<{ enabled: boolean }>('/api/admin/mistakes/', 'PUT', { enabled: value })).enabled
    toast.add({ severity: 'success', summary: enabled.value ? '已開啟錯題本' : '已關閉錯題本', life: 2500 })
    // The sidebar's 找錯題 and the collections' counts follow the switch.
    void mistakes.load(true)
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
  <section id="mistakes" class="card" aria-labelledby="mistakes-title">
    <div class="card-title-row">
      <h2 id="mistakes-title">錯題本</h2>
      <span v-if="enabled !== undefined" class="notice-state" :class="{ on: enabled }">{{ enabled ? '開啟' : '關閉' }}</span>
    </div>
    <label v-if="enabled !== undefined" class="switch-row" for="mistakes-enabled">
      <ToggleSwitch :model-value="enabled" input-id="mistakes-enabled" :disabled="saving" @update:model-value="set" />
      <span>使用錯題本</span>
    </label>
    <p class="note">把做錯的題目拍照收在一起，標上重要性和錯的原因，之後再找出來複習。Editor 和 Admin 可以新增與修改；Viewer 只能看，以及勾選「學會了」。錯題本不會出現在公開站。</p>
    <p class="note">關閉後，所有錯題本都會隱藏，內容與照片會保留，重新開啟就會回來。</p>
    <Message v-if="problem" severity="error" size="small">{{ problem }}</Message>
  </section>
</template>

<style scoped src="./systemPages.css"></style>
