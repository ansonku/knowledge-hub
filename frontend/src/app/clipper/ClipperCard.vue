<script setup lang="ts">
// 個人設定 › 網頁剪藏: the browsers that may save articles, and how to get the extension. Not there while the site has it off.
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import Message from 'primevue/message'
import { useToast } from 'primevue/usetoast'
import { onMounted, ref } from 'vue'
import { api } from '../../api'
import { day } from '../linkbooks/connections'
import { moment, problemOf } from '../linkbooks/links'
import InstallSteps from './InstallSteps.vue'

type Connection = {
  id: string; name: string; tool: string; state: 'active' | 'expired' | 'signed_out'
  articles: number; last_used_at: string | null; expires_at: string; created_at: string
}
type Connections = { max: number; connections: Connection[] }

const toast = useToast()
const data = ref<Connections>()
const problem = ref('')
async function load() {
  problem.value = ''
  try {
    const { enabled } = await api<{ enabled: boolean }>('/api/admin/clipper/')
    data.value = enabled ? await api<Connections>('/api/clipper/connections/') : undefined
  } catch (cause) {
    problem.value = problemOf(cause)
  }
}
onMounted(load)

const useOf = (row: Connection) => `收藏了 ${row.articles} 篇，${row.last_used_at ? `${moment(row.last_used_at)} 用過` : '還沒用過'}，${day(row.expires_at)} 到期`

const installing = ref(false)
const asking = ref(false)
const chosen = ref<Connection>()
const deleting = ref(false)
const working = ref(false)
const failure = ref('')
function ask(row: Connection, remove: boolean) {
  chosen.value = row
  deleting.value = remove
  failure.value = ''
  asking.value = true
}
async function confirmed() {
  if (!chosen.value || working.value) return
  working.value = true
  failure.value = ''
  const address = `/api/clipper/connections/${chosen.value.id}/`
  try {
    data.value = await (deleting.value ? api<Connections>(address, 'DELETE') : api<Connections>(`${address}stop/`, 'POST'))
    asking.value = false
    toast.add({ severity: 'success', summary: `已${deleting.value ? '刪除' : '停用'}「${chosen.value.name}」`, life: 2500 })
  } catch (cause) {
    failure.value = problemOf(cause)
  } finally {
    working.value = false
  }
}
</script>

<template>
  <section v-if="data || problem" id="clipper" class="connections" aria-labelledby="clipper-title">
    <div class="top">
      <div>
        <h2 id="clipper-title">網頁剪藏</h2>
        <p class="note">在 Chrome 按一下，把文章的內文和圖片收藏到這裡，去掉廣告。</p>
      </div>
      <Button v-if="data" label="下載與安裝" @click="installing = true" />
    </div>
    <Message v-if="problem" severity="error" size="small" class="problem">{{ problem }} <button type="button" class="again" @click="load">再試一次</button></Message>
    <ul v-if="data?.connections.length">
      <li v-for="row in data.connections" :key="row.id" :data-connection="row.name">
        <div class="text">
          <strong>{{ row.name }} <span class="tag">{{ row.tool }}</span>
            <span v-if="row.state === 'expired'" class="tag late">已到期</span><span v-else-if="row.state === 'signed_out'" class="tag late">已登出</span></strong>
          <span>{{ useOf(row) }}{{ row.state === 'active' ? '' : '。在擴充功能重新登入就能繼續。' }}</span>
        </div>
        <div class="buttons">
          <Button v-if="row.state === 'active'" label="停用" severity="secondary" outlined :aria-label="`停用：${row.name}`" @click="ask(row, false)" />
          <Button label="刪除" severity="secondary" outlined :aria-label="`刪除：${row.name}`" @click="ask(row, true)" />
        </div>
      </li>
    </ul>
    <p v-if="data" class="note foot">{{ data.connections.length ? `${data.connections.length} 個連線，` : '還沒有連線，' }}最多 {{ data.max }} 個。</p>

    <Dialog v-model:visible="installing" header="下載與安裝" modal :style="{ width: 'min(94vw, 38rem)' }" @hide="load">
      <div class="steps">
        <InstallSteps />
        <div class="actions"><Button label="知道了" @click="installing = false" /></div>
      </div>
    </Dialog>

    <Dialog v-model:visible="asking" :header="`${deleting ? '刪除' : '停用'}「${chosen?.name ?? ''}」`" modal :closable="!working" :style="{ width: 'min(94vw, 30rem)' }">
      <div class="steps">
        <p>這個連線馬上不能再用，已收藏的文章不受影響。</p>
        <p class="note">{{ deleting ? '確定不再使用時才需要。' : '電腦遺失，或懷疑有人拿走登入資料時使用。之後可以重新登入。' }}</p>
        <Message v-if="failure" severity="error" size="small">{{ failure }}</Message>
        <div class="actions">
          <Button label="取消" severity="secondary" text :disabled="working" @click="asking = false" />
          <Button :label="deleting ? '刪除這個連線' : '停用'" severity="danger" :loading="working" @click="confirmed" />
        </div>
      </div>
    </Dialog>
  </section>
</template>

<style scoped>
.connections { border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); scroll-margin-top: var(--ui-space-5); }
.top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--ui-space-3); padding: var(--ui-space-4) var(--ui-space-5); }
.top > div { flex: 1 1 18rem; min-width: 0; }
h2 { margin: 0; font-size: 1rem; font-weight: 600; }
.note { margin: var(--ui-space-1) 0 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.problem { margin: 0 var(--ui-space-5) var(--ui-space-4); }
.again { padding: 0; border: 0; background: none; color: inherit; font: inherit; font-weight: 600; text-decoration: underline; cursor: pointer; }
ul { margin: 0; padding: 0; list-style: none; }
li { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--ui-space-3); padding: var(--ui-space-4) var(--ui-space-5); border-top: 1px solid var(--ui-border-subtle); }
.text { display: grid; flex: 1 1 18rem; gap: 2px; min-width: 0; overflow-wrap: anywhere; }
.text > span { color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.tag { display: inline-block; margin-left: var(--ui-space-1); padding: 1px var(--ui-space-2); border-radius: var(--ui-radius-pill); background: var(--ui-bg-muted); color: var(--ui-text-secondary); font-size: var(--ui-text-xs); font-weight: 600; vertical-align: 1px; }
.tag.late { background: var(--ui-lagging-bg); color: var(--ui-lagging-text); }
.buttons { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.foot { margin: 0; padding: var(--ui-space-4) var(--ui-space-5); border-top: 1px solid var(--ui-border-subtle); }
.steps { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-4); }
.steps > p { margin: 0; }
.actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--ui-space-2); }
</style>
