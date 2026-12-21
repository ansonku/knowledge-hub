<script setup lang="ts">
// One connection's name and books. More books than before need to know who is asking; anything else does not.
import Button from 'primevue/button'
import Checkbox from 'primevue/checkbox'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import { computed, nextTick, ref, watch } from 'vue'
import { ApiError, api } from '../../api'
import { useSession } from '../../stores/session'
import IdentityField from '../admin/IdentityField.vue'
import { day, type Connection, type Connections } from './connections'
import { problemOf } from './links'

const visible = defineModel<boolean>('visible', { required: true })
const props = defineProps<{ connection?: Connection }>()
const emit = defineEmits<{ saved: [answer: Connections]; remove: [connection: Connection] }>()
const session = useSession()

const shelf = ref<{ id: string; title: string }[]>([])
const name = ref('')
const ticked = ref<string[]>([])
const standard = ref('')
const identity = ref('')
const identityError = ref('')
const error = ref('')
const working = ref(false)
const answer = ref<HTMLElement>()
const mfa = computed(() => Boolean(session.mfa?.enabled))

watch(visible, async open => {
  const row = props.connection
  if (!open || !row) return
  name.value = row.name
  ticked.value = row.books.map(book => book.id)
  standard.value = row.default_book ?? ''
  identity.value = identityError.value = error.value = ''
  shelf.value = row.books
  try {
    shelf.value = (await api<{ books: { id: string; title: string }[] }>('/api/linkbooks/shelf/')).books
  } catch (cause) {
    error.value = problemOf(cause)
  }
})
// The default is always one of the ticked.
watch(ticked, ids => { if (!ids.includes(standard.value)) standard.value = shelf.value.find(book => ids.includes(book.id))?.id ?? '' })

const more = computed(() => ticked.value.some(id => !props.connection?.books.some(book => book.id === id)))
const complete = computed(() => Boolean(name.value.trim() && ticked.value.length && (!more.value || identity.value.trim())))
const left = (id: string) => ticked.value.includes(id) ? 0 : props.connection?.links_in[id] ?? 0

async function save() {
  if (!complete.value || working.value || !props.connection) return
  working.value = true
  error.value = identityError.value = ''
  try {
    const saved = await api<Connections>(`/api/linkbooks/connections/${props.connection.id}/`, 'PATCH', {
      name: name.value.trim(), books: ticked.value, default_book: standard.value,
      ...(more.value ? { [mfa.value ? 'code' : 'password']: identity.value } : {}),
    })
    visible.value = false
    emit('saved', saved)
  } catch (cause) {
    if (cause instanceof ApiError && (cause.body as { identity?: boolean } | null)?.identity) identityError.value = problemOf(cause)
    else error.value = problemOf(cause)
    void nextTick(() => answer.value?.scrollIntoView({ block: 'nearest' }))
  } finally {
    working.value = false
  }
}
</script>

<template>
  <Dialog v-model:visible="visible" :header="`「${connection?.name ?? ''}」的設定`" modal :closable="!working" :style="{ width: 'min(94vw, 36rem)' }">
    <form v-if="connection" class="form" novalidate @submit.prevent="save">
      <div class="field">
        <label for="connection-name">連線名稱</label>
        <InputText id="connection-name" v-model="name" maxlength="40" autocomplete="off" :disabled="working" />
      </div>
      <fieldset class="field">
        <legend>可以放進哪些連結本</legend>
        <ul>
          <li v-for="book in shelf" :key="book.id">
            <Checkbox v-model="ticked" :input-id="`connection-book-${book.id}`" :value="book.id" :disabled="working" />
            <label :for="`connection-book-${book.id}`">{{ book.title }}</label>
            <span v-if="ticked.includes(book.id) && book.id === standard" class="tag">預設</span>
            <button v-else-if="ticked.includes(book.id)" type="button" class="default" :aria-label="`設為預設：${book.title}`" :disabled="working" @click="standard = book.id">設為預設</button>
            <span v-else-if="left(book.id)" class="hint">有 {{ left(book.id) }} 個連結</span>
          </li>
        </ul>
        <p class="hint">至少要勾一本。取消勾選後，它加的連結會留著，但它看不到也不能更新；再勾回來就能繼續。</p>
      </fieldset>
      <div v-if="more" class="field">
        <p class="hint">多勾連結本等於放寬權限，所以要再確認一次是你本人。</p>
        <IdentityField v-model="identity" :mfa="mfa" :disabled="working" :error="identityError" />
      </div>
      <p class="hint">{{ connection.tool }}，{{ day(connection.expires_at) }} 到期。要延長，請在那台電腦重新登入。</p>
      <div ref="answer"><Message v-if="error" severity="error" size="small">{{ error }}</Message></div>
      <div class="actions">
        <Button type="button" class="remove" label="刪除這個連線" severity="danger" outlined :disabled="working" @click="emit('remove', connection)" />
        <Button type="button" label="取消" severity="secondary" text :disabled="working" @click="visible = false" />
        <Button type="submit" label="儲存" :loading="working" :disabled="!complete" />
      </div>
    </form>
  </Dialog>
</template>

<style scoped>
.form { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-4); }
.field { display: grid; gap: var(--ui-space-2); min-width: 0; margin: 0; padding: 0; border: 0; }
.field > label, legend { padding: 0; font-weight: 600; }
legend { margin-bottom: var(--ui-space-2); }
.hint { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
ul { margin: 0; padding: 0; border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); list-style: none; }
li { display: flex; align-items: center; gap: var(--ui-space-3); min-height: var(--ui-target); padding: 0 var(--ui-space-3); }
li + li { border-top: 1px solid var(--ui-border); }
li label { flex: 1; min-width: 0; padding: var(--ui-space-2) 0; overflow-wrap: anywhere; cursor: pointer; }
li .hint, .tag, .default { flex: none; }
.tag { padding: 1px var(--ui-space-2); border-radius: var(--ui-radius-pill); background: var(--ui-public-bg); color: var(--ui-public-text); font-size: var(--ui-text-xs); font-weight: 600; }
.default { min-height: var(--ui-target); padding: 0; border: 0; background: none; color: var(--ui-accent); font: inherit; font-size: var(--ui-text-sm); font-weight: 600; cursor: pointer; }
.actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--ui-space-2); }
.remove { margin-right: auto; }
</style>
