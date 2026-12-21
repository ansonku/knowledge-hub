<script setup lang="ts">
// Asks before many links are removed, with their names: some of them may be out of sight. The page removes them.
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import Message from 'primevue/message'
import { ref, watch } from 'vue'
import { problemOf, type LinkItem } from './links'

const visible = defineModel<boolean>('visible', { required: true })
const props = defineProps<{ items: LinkItem[]; outOfSight: number; remove: () => Promise<void> }>()

const SHOWN = 5
const asked = ref<{ titles: string[]; outOfSight: number }>({ titles: [], outOfSight: 0 })  // as it was when asked
const error = ref('')
const working = ref(false)
watch(visible, open => {
  if (!open) return
  asked.value = { titles: props.items.map(item => item.title), outOfSight: props.outOfSight }
  error.value = ''
})
async function confirm() {
  if (working.value) return
  working.value = true
  error.value = ''
  try {
    await props.remove()
    visible.value = false
  } catch (cause) {
    error.value = problemOf(cause)
  } finally {
    working.value = false
  }
}
</script>

<template>
  <Dialog v-model:visible="visible" :header="`移除 ${asked.titles.length} 個連結？`" modal :closable="!working" :style="{ width: 'min(94vw, 30rem)' }">
    <div class="ask">
      <ul>
        <li v-for="(title, index) in asked.titles.slice(0, SHOWN)" :key="index">{{ title }}</li>
        <li v-if="asked.titles.length > SHOWN" class="hint">還有 {{ asked.titles.length - SHOWN }} 個</li>
      </ul>
      <Message v-if="asked.outOfSight" severity="warn" size="small">其中 {{ asked.outOfSight }} 個現在看不到，也會一起移除。</Message>
      <p class="hint">24 小時內可以復原，之後會清掉。連結打開的網頁不受影響。</p>
      <Message v-if="error" severity="error" size="small">{{ error }}</Message>
      <div class="actions">
        <Button label="取消" severity="secondary" text autofocus :disabled="working" @click="visible = false" />
        <Button label="移除" severity="danger" :loading="working" @click="confirm" />
      </div>
    </div>
  </Dialog>
</template>

<style scoped>
.ask { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-4); }
ul { margin: 0; padding-left: 1.25rem; overflow-wrap: anywhere; }
.hint { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
li.hint { list-style: none; }
.actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--ui-space-2); }
</style>
