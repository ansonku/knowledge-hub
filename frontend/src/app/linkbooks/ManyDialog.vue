<script setup lang="ts">
// Where the picked links go: a group, a state or another book. The page does the change; this asks which.
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import { computed, nextTick, ref, watch } from 'vue'
import { api } from '../../api'
import { useLinkBooks } from '../../stores/linkbooks'
import { problemOf, type LinkGroup, type LinkItem, type LinkStatus } from './links'

export type ManyKind = 'group' | 'status' | 'document'
export type ManyChange = { group: string } | { status: LinkStatus } | { document: string }

const visible = defineModel<boolean>('visible', { required: true })
const props = defineProps<{
  kind: ManyKind
  count: number
  book: string
  groups: LinkGroup[]
  items: LinkItem[]
  change: (values: ManyChange, words: string) => Promise<void>
}>()
const linkBooks = useLinkBooks()

const NEW_GROUP = '\n'  // no name can be a line break
const amount = ref(0)  // as it was when asked: the page lets go of the links before this has faded
const chosen = ref<string>()
const newGroup = ref('')
const nameField = ref<HTMLElement>()
const others = ref<{ id: string; title: string }[]>()
const error = ref('')
const working = ref(false)

watch(visible, async open => {
  if (!open) return
  amount.value = props.count
  chosen.value = undefined
  newGroup.value = error.value = ''
  if (props.kind !== 'document') return
  others.value = undefined
  try {
    others.value = (await api<{ books: { id: string; title: string }[] }>('/api/linkbooks/shelf/')).books.filter(row => row.id !== props.book)
  } catch (cause) {
    error.value = problemOf(cause)
  }
})
watch(chosen, async value => {
  if (value !== NEW_GROUP) return
  await nextTick()
  nameField.value?.querySelector('input')?.focus()
})

const words = computed(() => ({
  group: { title: `把 ${amount.value} 個連結移到哪一組`, action: '移過去', hint: '更新時間不會變，排序也不會亂。' },
  status: { title: `把 ${amount.value} 個連結改成`, action: '改狀態', hint: '改成舊版或打不開了，會收到最下面。' },
  document: { title: `把 ${amount.value} 個連結搬到哪一本`, action: '搬過去', hint: '分組會跟著過去。那一本沒有同名的分組時，會自動建立。' },
}[props.kind]))
const options = computed<{ value: string; label: string; count?: number }[]>(() => {
  if (props.kind === 'status') return linkBooks.statuses.map(row => ({ value: row.value, label: row.label }))
  if (props.kind === 'document') return (others.value ?? []).map(row => ({ value: row.id, label: row.title }))
  const inside = (id: string | null) => props.items.filter(item => item.group === id).length
  return [
    ...props.groups.map(row => ({ value: row.name, label: row.name, count: inside(row.id) })),
    { value: '', label: '未分組', count: inside(null) }, { value: NEW_GROUP, label: '新的分組…' },
  ]
})
const naming = computed(() => props.kind === 'group' && chosen.value === NEW_GROUP)
const complete = computed(() => chosen.value !== undefined && (!naming.value || Boolean(newGroup.value.trim())))

async function save() {
  if (!complete.value || working.value) return
  working.value = true
  error.value = ''
  const value = naming.value ? newGroup.value.trim() : chosen.value!
  const label = naming.value ? value : options.value.find(row => row.value === value)!.label
  try {
    if (props.kind === 'group') await props.change({ group: value }, `已把 ${amount.value} 個連結移到「${label}」`)
    else if (props.kind === 'status') await props.change({ status: value as LinkStatus }, `已把 ${amount.value} 個連結改成「${label}」`)
    else await props.change({ document: value }, `已把 ${amount.value} 個連結搬到「${label}」`)
    visible.value = false
  } catch (cause) {
    error.value = problemOf(cause)
  } finally {
    working.value = false
  }
}
</script>

<template>
  <Dialog v-model:visible="visible" :header="words.title" modal :closable="!working" :style="{ width: 'min(94vw, 30rem)' }">
    <form class="many" novalidate @submit.prevent="save">
      <p v-if="kind === 'document' && others && !others.length" class="hint">還沒有其他連結本。先新增一本，再把連結搬過去。</p>
      <div v-else-if="options.length" class="options" role="radiogroup" :aria-label="words.title">
        <label v-for="row in options" :key="row.value">
          <input v-model="chosen" type="radio" name="many-target" :value="row.value" :disabled="working">
          <span>{{ row.label }}</span><small v-if="row.count !== undefined">{{ row.count }} 個</small>
        </label>
      </div>
      <div v-if="naming" ref="nameField" class="field">
        <label for="many-new-group">新分組的名稱</label>
        <InputText id="many-new-group" v-model="newGroup" maxlength="40" autocomplete="off" :disabled="working" />
      </div>
      <p v-if="options.length" class="hint">{{ words.hint }}</p>
      <Message v-if="error" severity="error" size="small">{{ error }}</Message>
      <div class="actions">
        <Button type="button" label="取消" severity="secondary" text :disabled="working" @click="visible = false" />
        <Button type="submit" :label="words.action" :loading="working" :disabled="!complete" />
      </div>
    </form>
  </Dialog>
</template>

<style scoped>
.many { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-4); }
.options { max-height: min(24rem, 50vh); overflow-y: auto; border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); }
.options label { display: flex; align-items: center; gap: var(--ui-space-3); min-height: var(--ui-target); padding: var(--ui-space-1) var(--ui-space-3); cursor: pointer; }
.options label + label { border-top: 1px solid var(--ui-border); }
.options label:hover { background: var(--ui-bg-subtle); }
.options input { flex: none; width: 1.125rem; height: 1.125rem; margin: 0; accent-color: var(--ui-accent); }
.options span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.options small, .hint { color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.options small { flex: none; }
.hint { margin: 0; }
.field { display: grid; gap: var(--ui-space-2); }
.field label { font-weight: 600; }
.actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--ui-space-2); }
</style>
