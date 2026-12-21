<script setup lang="ts">
// 個人設定 › AI 工具連線: what is connected, how to connect, and stopping or deleting one.
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import Message from 'primevue/message'
import { useToast } from 'primevue/usetoast'
import { nextTick, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../../api'
import ConnectionDialog from './ConnectionDialog.vue'
import { day, type Connection, type Connections } from './connections'
import { moment, problemOf } from './links'

const toast = useToast()
const route = useRoute()
const data = ref<Connections>()
const problem = ref('')
const card = ref<HTMLElement>()

async function load() {
  problem.value = ''
  try {
    data.value = await api<Connections>('/api/linkbooks/connections/')
  } catch (cause) {
    problem.value = problemOf(cause)
  }
}
onMounted(async () => {
  await load()
  if (route.hash === '#connections') void nextTick(() => card.value?.scrollIntoView({ block: 'start' }))
})

const booksOf = (row: Connection) => row.books.length
  ? row.books.map(book => book.id === row.default_book ? `${book.title}（預設）` : book.title).join('、') : '沒有可以用的連結本'
function useOf(row: Connection) {
  const used = row.last_used_at ? `${moment(row.last_used_at)} 用過` : '還沒用過'
  return `${row.links} 個連結，${used}，${day(row.expires_at)} 到期`
}

// ---- The command; closing it looks again, since a computer may have been connected meanwhile -------------------------------------------------------------------------------------------------
const showing = ref(false)
const copied = ref('')
async function copy(which: 'connect' | 'login') {
  try {
    await navigator.clipboard.writeText(data.value!.commands[which])
    copied.value = which
    window.setTimeout(() => { copied.value = '' }, 2000)
  } catch {
    toast.add({ severity: 'warn', summary: '無法自動複製，請選取指令後自行複製。', life: 4000 })
  }
}

// ---- Settings, stopping, deleting -----------------------------------------------------------------------------------
const changing = ref(false)
const asking = ref(false)
const chosen = ref<Connection>()
const deleting = ref(false)
const working = ref(false)
const failure = ref('')

function settings(row: Connection) {
  chosen.value = row
  changing.value = true
}
function ask(row: Connection, remove: boolean) {
  chosen.value = row
  deleting.value = remove
  failure.value = ''
  changing.value = false
  asking.value = true
}
function saved(answer: Connections) {
  data.value = answer
  toast.add({ severity: 'success', summary: '已儲存連線設定', life: 2500 })
}
async function confirmed() {
  if (!chosen.value || working.value) return
  working.value = true
  failure.value = ''
  const address = `/api/linkbooks/connections/${chosen.value.id}/`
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
  <section id="connections" ref="card" class="connections" aria-labelledby="connections-title">
    <div class="top">
      <div>
        <h2 id="connections-title">AI 工具連線</h2>
        <p class="note">讓 Claude Code 把做好的文件存進連結本。執行指令並按允許後，才會出現在這裡。</p>
      </div>
      <Button v-if="data" label="查看連接指令" @click="showing = true" />
    </div>
    <Message v-if="problem" severity="error" size="small" class="problem">{{ problem }} <button type="button" class="again" @click="load">再試一次</button></Message>
    <ul v-if="data?.connections.length">
      <li v-for="row in data.connections" :key="row.id" :data-connection="row.name">
        <div class="text">
          <strong>{{ row.name }} <span class="tag">{{ row.tool }}</span>
            <span v-if="row.state === 'expired'" class="tag late">已到期</span><span v-else-if="row.state === 'signed_out'" class="tag late">已登出</span></strong>
          <span>可以放進：{{ booksOf(row) }}</span>
          <span>{{ useOf(row) }}{{ row.state === 'active' ? '' : '。連結都還在，重新登入就能繼續。' }}</span>
        </div>
        <div class="buttons">
          <Button label="設定" severity="secondary" outlined :aria-label="`設定：${row.name}`" @click="settings(row)" />
          <Button v-if="row.state === 'active'" label="停用" severity="secondary" outlined :aria-label="`停用：${row.name}`" @click="ask(row, false)" />
          <Button v-else label="怎麼重新登入" severity="secondary" outlined :aria-label="`怎麼重新登入：${row.name}`" @click="showing = true" />
        </div>
      </li>
    </ul>
    <p v-if="data" class="note foot">{{ data.connections.length ? `${data.connections.length} 個連線，` : '還沒有連線，' }}最多 {{ data.max }} 個。沒有連接的電腦不會登記，也不會提醒你。</p>

    <Dialog v-model:visible="showing" header="連接 Claude Code" modal :style="{ width: 'min(94vw, 38rem)' }" @hide="load">
      <div v-if="data" class="steps">
        <div class="step">
          <h3>在要連接的電腦上，打開終端機執行</h3>
          <div class="code"><code>{{ data.commands.connect }}</code><Button :label="copied === 'connect' ? '已複製' : '複製'" size="small" severity="secondary" outlined aria-label="複製連接指令" @click="copy('connect')" /></div>
          <p class="note">裡面沒有機密，也可以貼給 Claude Code，請它代為執行。</p>
        </div>
        <p>瀏覽器會打開這個網站。按「允許」後，重新打開 Claude Code 就能用。</p>
        <div class="step">
          <h3>已經連接過，只是到期或停用</h3>
          <div class="code"><code>{{ data.commands.login }}</code><Button :label="copied === 'login' ? '已複製' : '複製'" size="small" severity="secondary" outlined aria-label="複製登入指令" @click="copy('login')" /></div>
        </div>
        <p class="note">用 SSH 連線、那台沒有瀏覽器，或 47123 埠被占用時，在 <code>{{ data.commands.login }}</code> 後面加上 <code>--no-browser</code>，在別台打開它顯示的網址，按允許後把網址列的內容貼回終端機。</p>
        <p class="note">每台電腦都要各做一次。連接前做好的文件，可以請 Claude Code「把剛才做的文件登記到連結本」，或在連結本用「一次加很多個」補上。</p>
        <div class="actions"><Button label="知道了" @click="showing = false" /></div>
      </div>
    </Dialog>

    <ConnectionDialog v-model:visible="changing" :connection="chosen" @saved="saved" @remove="row => ask(row, true)" />

    <Dialog v-model:visible="asking" :header="`${deleting ? '刪除' : '停用'}「${chosen?.name ?? ''}」`" modal :closable="!working" :style="{ width: 'min(94vw, 30rem)' }">
      <div class="steps">
        <p v-if="deleting">從清單移除這個連線，它馬上不能再用。它加的 {{ chosen?.links }} 個連結會留在連結本，改成「不指定」。</p>
        <p v-else>這個連線馬上不能再用。同一台電腦的其他連線不受影響。它加的 {{ chosen?.links }} 個連結不變，重新登入後繼續由它更新。</p>
        <p class="note">{{ deleting ? '確定不再使用時才需要。' : '電腦遺失，或懷疑有人拿走登入資料時使用。' }}</p>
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
h3 { margin: 0; font-size: var(--ui-text-sm); font-weight: 600; }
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
.step { display: grid; gap: var(--ui-space-2); }
.step .note { margin: 0; }
.code { display: flex; align-items: center; gap: var(--ui-space-3); padding: var(--ui-space-3); border-radius: var(--ui-radius-md); background: var(--ui-bg-muted); }
.code code { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.code :deep(button) { flex: none; }
code { font-family: var(--ui-font-mono); font-size: var(--ui-text-sm); }
.actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--ui-space-2); }
</style>
