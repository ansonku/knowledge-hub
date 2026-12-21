<script setup lang="ts">
// A new link book: the same three fields as a Markdown document, then straight into the empty book.
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import MultiSelect from 'primevue/multiselect'
import Select from 'primevue/select'
import { ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api'
import { useTaxonomy } from '../../stores/taxonomy'
import type { DocumentRow } from '../types'
import { problemOf } from './links'

const visible = defineModel<boolean>('visible', { required: true })
const props = defineProps<{ defaultCategory: string | null }>()

const taxonomy = useTaxonomy()
const router = useRouter()
const title = ref('')
const category = ref<string | null>(null)
const tags = ref<string[]>([])
const error = ref('')
const working = ref(false)

watch(visible, open => {
  if (!open) return
  title.value = ''
  category.value = props.defaultCategory && taxonomy.byId(props.defaultCategory) ? props.defaultCategory : null
  tags.value = []
  error.value = ''
}, { immediate: true })

async function create() {
  if (!title.value.trim() || working.value) return
  working.value = true
  error.value = ''
  try {
    const created = await api<DocumentRow>('/api/linkbooks/', 'POST',
      { title: title.value.trim(), category: category.value, tags: tags.value })
    window.dispatchEvent(new CustomEvent('hub:documents-changed'))
    visible.value = false
    void router.push({ name: 'app-document', params: { id: created.id } })
  } catch (cause) {
    error.value = problemOf(cause)
  } finally {
    working.value = false
  }
}
</script>

<template>
  <Dialog v-model:visible="visible" header="新增連結本" modal :closable="!working" :style="{ width: 'min(94vw, 32rem)' }">
    <form class="new-link-book" @submit.prevent="create">
      <div class="field">
        <label for="new-link-book-title">名稱</label>
        <InputText id="new-link-book-title" v-model="title" maxlength="240" required autofocus :disabled="working" autocomplete="off" />
      </div>
      <div class="field">
        <label for="new-link-book-category">集合</label>
        <Select v-model="category" input-id="new-link-book-category" :options="taxonomy.categoryOptions" option-label="name"
          option-value="id" show-clear placeholder="未分類" filter :disabled="working" />
      </div>
      <div class="field">
        <label for="new-link-book-tags">標籤 <span class="optional">選填</span></label>
        <MultiSelect v-model="tags" input-id="new-link-book-tags" :options="taxonomy.tags" option-label="name" option-value="id"
          placeholder="選擇標籤" filter display="chip" :disabled="working" />
      </div>
      <p class="hint">連結本只有管理員看得到。但是集合和標籤的名稱所有成員都看得到，不要在那裡寫不想讓別人知道的內容。</p>
      <Message v-if="error" severity="error" size="small">{{ error }}</Message>
      <div class="actions">
        <Button type="button" label="取消" severity="secondary" text :disabled="working" @click="visible = false" />
        <Button type="submit" label="建立" :loading="working" :disabled="!title.trim()" />
      </div>
    </form>
  </Dialog>
</template>

<style scoped>
.new-link-book { display: grid; gap: var(--ui-space-4); }
.field { display: grid; gap: var(--ui-space-2); }
.field label { font-weight: 600; }
.optional { color: var(--ui-text-muted); font-weight: 400; font-size: var(--ui-text-sm); }
.hint { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.actions { display: flex; justify-content: flex-end; gap: var(--ui-space-2); }
</style>
