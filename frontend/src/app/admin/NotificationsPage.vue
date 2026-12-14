<script setup lang="ts">
// C1.4: 系統 › 通知 — the Telegram bot, the admins' own Telegram accounts, which events to send and the
// latest messages (docs/docs/MESSAGING_PLAN.md). The token goes in and never comes back: only its last four.
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import Select from 'primevue/select'
import Skeleton from 'primevue/skeleton'
import ToggleSwitch from 'primevue/toggleswitch'
import { useConfirm } from 'primevue/useconfirm'
import { useToast } from 'primevue/usetoast'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, ApiError } from '../../api'
import { useAttention } from '../../stores/attention'
import UiIcon from '../components/UiIcon.vue'
import { longDateTime, shortDate } from '../types'
import IdentityField from './IdentityField.vue'

type Link = { display_name: string; username: string; linked_at: string }
type Overview = {
  bot: { state: 'missing' | 'ok' | 'undecryptable' | 'invalid' | 'offline' | 'error'; source: '' | 'env' | 'site'; tail: string; username: string; error: string }
  messenger: { online: boolean; seen_at: string | null; pending: number; ignored: number }
  admins: { id: number; name: string; me: boolean; link: Link | null }[]
  categories: { key: string; label: string }[]
  events: { key: string; category: string; label: string; hint: string; default: boolean; enabled: boolean }[]
  include_own: boolean
  recent: { id: number; created_at: string; summary: string; event: string; label: string; status: 'pending' | 'sent' | 'failed'; attempts: number; error: string; to: string }[]
  mfa: boolean
  unlinked?: number
  uploads: {
    enabled: boolean; default_album: string | null; new_album_category: string | null
    /** The site has the mistake notebook switched on: /mistake works. */
    notebooks: boolean
    albums: { id: string; title: string }[]; categories: { id: string; name: string }[]
    daily: number; max_mb: number; collection: string
  }
}

const URL = '/api/admin/messaging/'
const toast = useToast()
const confirm = useConfirm()
const attention = useAttention()
const data = ref<Overview>()
const error = ref('')
const saving = ref(false)

async function load() {
  try {
    data.value = await api<Overview>(URL)
    error.value = ''
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '無法載入通知設定。'
  }
}
onMounted(load)

const BOT_STATES: Record<Overview['bot']['state'], { tone: 'ok' | 'warn' | 'off'; text: string }> = {
  ok: { tone: 'ok', text: '已連線' },
  missing: { tone: 'off', text: '尚未設定' },
  undecryptable: { tone: 'warn', text: '無法解密' },
  invalid: { tone: 'warn', text: 'Telegram 不接受這個 token' },
  offline: { tone: 'warn', text: '服務沒有回應' },
  error: { tone: 'warn', text: '連線有問題' },
}
const botState = computed(() => data.value ? BOT_STATES[data.value.bot.state] : undefined)
const me = computed(() => data.value?.admins.find(admin => admin.me))
const ready = computed(() => ['ok', 'offline', 'error'].includes(data.value?.bot.state ?? ''))
const grouped = computed(() => (data.value?.categories ?? []).map(category => ({
  ...category, events: (data.value?.events ?? []).filter(event => event.category === category.key),
})))
const linkLabel = (link: Link) => [link.display_name, link.username && `@${link.username}`].filter(Boolean).join('・')

function failed(cause: unknown, fallback: string) {
  toast.add({ severity: 'error', summary: cause instanceof ApiError ? cause.message : fallback, life: 6000 })
}
const identityPayload = (value: string) => data.value?.mfa ? { code: value } : { password: value }
const identityError = (cause: unknown) => {
  const body = cause instanceof ApiError ? cause.body as { identity?: boolean } | undefined : undefined
  return body?.identity ? (cause as ApiError).message : ''
}

// ---- Token -------------------------------------------------------------------------------------------
const tokenOpen = ref(false)
const tokenRemove = ref(false)
const tokenValue = ref('')
const tokenIdentity = ref('')
const tokenIdentityError = ref('')
const tokenError = ref('')
function openToken(remove: boolean) {
  tokenRemove.value = remove
  tokenValue.value = ''
  tokenIdentity.value = ''
  tokenIdentityError.value = ''
  tokenError.value = ''
  tokenOpen.value = true
}
async function submitToken() {
  saving.value = true
  tokenIdentityError.value = ''
  tokenError.value = ''
  try {
    const result = tokenRemove.value
      ? await api<Overview>(`${URL}token/`, 'DELETE', identityPayload(tokenIdentity.value))
      : await api<Overview>(`${URL}token/`, 'PUT', { token: tokenValue.value.trim(), ...identityPayload(tokenIdentity.value) })
    data.value = result
    tokenOpen.value = false
    toast.add({ severity: 'success', life: 4000, summary: tokenRemove.value ? '已移除 Bot token' : `已連線到 @${result.bot.username}` })
    if (result.unlinked) toast.add({ severity: 'warn', life: 8000, summary: `換成了另一個 bot，${result.unlinked} 位管理員的綁定已解除，請重新綁定。` })
    void attention.load(true)
  } catch (cause) {
    tokenIdentityError.value = identityError(cause)
    if (!tokenIdentityError.value) tokenError.value = cause instanceof ApiError ? cause.message : '無法儲存，請稍後再試。'
  } finally {
    saving.value = false
  }
}

// ---- Linking ----------------------------------------------------------------------------------------
type Started = { id: number; url: string; qr: string; expires_at: string }
const linkOpen = ref(false)
const linkStep = ref<'identity' | 'waiting' | 'linked' | 'expired'>('identity')
const linkIdentity = ref('')
const linkIdentityError = ref('')
const started = ref<Started>()
const linked = ref<Link>()
const remaining = ref(0)
let poll: number | undefined
let tick: number | undefined
function stopPolling() {
  window.clearInterval(poll)
  window.clearInterval(tick)
  poll = tick = undefined
}
onBeforeUnmount(stopPolling)
function openLink() {
  linkStep.value = 'identity'
  linkIdentity.value = ''
  linkIdentityError.value = ''
  started.value = undefined
  linkOpen.value = true
}
async function startLink() {
  saving.value = true
  linkIdentityError.value = ''
  try {
    started.value = await api<Started>(`${URL}link/`, 'POST', identityPayload(linkIdentity.value))
    linkStep.value = 'waiting'
    const until = new Date(started.value.expires_at).getTime()
    const update = () => { remaining.value = Math.max(0, Math.round((until - Date.now()) / 1000)) }
    update()
    tick = window.setInterval(update, 1000)
    poll = window.setInterval(checkLink, 2000)
  } catch (cause) {
    linkIdentityError.value = identityError(cause)
    if (!linkIdentityError.value) failed(cause, '無法開始綁定，請稍後再試。')
  } finally {
    saving.value = false
  }
}
async function checkLink() {
  if (!started.value) return
  try {
    const result = await api<{ status: 'waiting' | 'linked' | 'expired'; link?: Link }>(`${URL}link/${started.value.id}/`)
    if (result.status === 'waiting') return
    stopPolling()
    linkStep.value = result.status
    linked.value = result.link
    if (result.status === 'linked') await load()
  } catch { /* try again on the next tick */ }
}
function closeLink() {
  stopPolling()
  linkOpen.value = false
}
const countdown = computed(() => `${Math.floor(remaining.value / 60)}:${String(remaining.value % 60).padStart(2, '0')}`)

function askUnlink() {
  confirm.require({
    header: '解除綁定',
    message: '這個 Telegram 帳號不會再收到通知。之後可以重新綁定。',
    acceptProps: { label: '解除綁定', severity: 'danger' },
    rejectProps: { label: '取消', severity: 'secondary', text: true },
    accept: async () => {
      try {
        data.value = await api<Overview>(`${URL}link/`, 'DELETE')
        toast.add({ severity: 'success', summary: '已解除綁定', life: 4000 })
      } catch (cause) { failed(cause, '無法解除綁定，請稍後再試。') }
    },
  })
}
async function sendTest() {
  try {
    data.value = await api<Overview>(`${URL}test/`, 'POST')
    toast.add({ severity: 'success', summary: '測試通知已排入，幾秒內會送到 Telegram', life: 4000 })
  } catch (cause) { failed(cause, '無法送出測試通知。') }
}

// ---- Switches ---------------------------------------------------------------------------------------
async function saveEvents(changes: Record<string, boolean>, includeOwn = data.value?.include_own ?? false) {
  saving.value = true
  try {
    data.value = await api<Overview>(`${URL}events/`, 'PUT', { events: changes, include_own: includeOwn })
  } catch (cause) {
    failed(cause, '無法儲存通知設定。')
  } finally {
    saving.value = false
  }
}

// ---- C3: photos sent to the bot ---------------------------------------------------------------------
// No choice is shown as the placeholder; the clear button goes back to it.
const albumOptions = computed(() => data.value?.uploads.albums ?? [])
const categoryOptions = computed(() => data.value?.uploads.categories ?? [])
const newCollection = computed(() => `自動建立「${data.value?.uploads.collection ?? 'Telegram 上傳'}」`)
async function saveUploads(changes: Partial<Pick<Overview['uploads'], 'enabled' | 'default_album' | 'new_album_category'>>) {
  if (!data.value) return
  const current = data.value.uploads
  saving.value = true
  try {
    data.value = await api<Overview>(`${URL}uploads/`, 'PUT', {
      enabled: current.enabled, default_album: current.default_album, new_album_category: current.new_album_category, ...changes,
    })
  } catch (cause) {
    failed(cause, '無法儲存上傳設定。')
  } finally {
    saving.value = false
  }
}

const STATUS: Record<string, { text: string; tone: string }> = {
  sent: { text: '已送出', tone: 'ok' }, pending: { text: '待送', tone: 'wait' }, failed: { text: '失敗', tone: 'bad' },
}
const statusText = (row: Overview['recent'][number]) => row.status === 'pending' && row.attempts
  ? `重試中（${row.attempts}／5）` : STATUS[row.status].text
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div>
        <h1>通知</h1>
        <p class="subtitle">用 Telegram 私訊已綁定的管理員：系統與安全警示，以及內容和成員的動態。訊息只放標題和連結，不放文件內容。</p>
      </div>
    </header>

    <Message v-if="error" severity="error">{{ error }}</Message>
    <Skeleton v-else-if="!data" height="20rem" />
    <template v-else>
      <section class="card" aria-labelledby="bot-h">
        <div class="card-head">
          <div>
            <h2 id="bot-h">Telegram Bot</h2>
            <p class="note">在 Telegram 找 @BotFather 用 <code>/newbot</code> 建立 bot，把拿到的 token 貼在這裡。開發站和正式站要用不同的 bot。</p>
          </div>
          <span v-if="botState" class="pill" :class="botState.tone"><span class="dot" />{{ botState.text }}</span>
        </div>
        <dl class="rows">
          <div><dt>Bot</dt><dd>{{ data.bot.username ? `@${data.bot.username}` : '—' }}</dd></div>
          <div>
            <dt>Token</dt>
            <dd class="token">
              <template v-if="data.bot.tail"><code>••••••••…{{ data.bot.tail }}</code></template>
              <span v-else>尚未設定</span>
              <span v-if="data.bot.source === 'env'" class="sub">由 .env 的 TELEGRAM_BOT_TOKEN 設定，請在主機上修改</span>
              <span v-else class="sub">加密存放，只能更換或移除，無法讀回</span>
            </dd>
            <dd v-if="data.bot.source !== 'env'" class="actions">
              <Button :label="data.bot.tail ? '更換…' : '設定 token…'" size="small" :outlined="Boolean(data.bot.tail)" @click="openToken(false)" />
              <Button v-if="data.bot.tail" label="移除…" size="small" text severity="danger" @click="openToken(true)" />
            </dd>
          </div>
          <div>
            <dt>messenger 服務</dt>
            <dd>
              <template v-if="data.messenger.online">執行中・最後回報 {{ data.messenger.seen_at ? shortDate(data.messenger.seen_at) : '' }}・待送 {{ data.messenger.pending }} 則</template>
              <span v-else class="warn-text">沒有回應<template v-if="data.messenger.seen_at">（最後回報 {{ longDateTime(data.messenger.seen_at) }}）</template>。請在主機上執行 <code>sudo ./start.sh</code>。</span>
            </dd>
          </div>
          <div><dt>未綁定的訊息</dt><dd>最近 24 小時忽略 {{ data.messenger.ignored }} 則（不下載、不回覆內容）</dd></div>
        </dl>
        <Message v-if="data.bot.state === 'undecryptable'" severity="warn" size="small">
          token 無法用這台主機的 MFA_ENCRYPTION_KEY 解密（可能是從別台主機的備份還原），通知已停用。請重新填入 token。
        </Message>
        <Message v-else-if="data.bot.state === 'invalid'" severity="warn" size="small">Telegram 不接受目前的 token（可能已在 @BotFather 撤銷），請更換。</Message>
        <Message v-else-if="data.bot.state === 'error' && data.bot.error" severity="warn" size="small">{{ data.bot.error }}</Message>
      </section>

      <section class="card" aria-labelledby="admins-h">
        <div>
          <h2 id="admins-h">管理員的 Telegram</h2>
          <p class="note">通知只私訊這裡已綁定的管理員。每位管理員綁定自己的帳號。</p>
        </div>
        <div class="table-wrap">
          <table class="table">
            <caption class="ui-visually-hidden">管理員與 Telegram 綁定</caption>
            <thead><tr><th scope="col">網站帳號</th><th scope="col">Telegram</th><th scope="col">綁定時間</th><th scope="col"><span class="ui-visually-hidden">操作</span></th></tr></thead>
            <tbody>
              <tr v-for="admin in data.admins" :key="admin.id">
                <td><strong>{{ admin.name }}</strong><span v-if="admin.me" class="sub inline">（你）</span></td>
                <td>{{ admin.link ? linkLabel(admin.link) : '未綁定' }}</td>
                <td>{{ admin.link ? longDateTime(admin.link.linked_at) : '—' }}</td>
                <td class="actions">
                  <template v-if="admin.me">
                    <template v-if="admin.link">
                      <Button label="送出測試通知" size="small" outlined :disabled="!ready" @click="sendTest" />
                      <Button label="解除綁定…" size="small" text severity="danger" @click="askUnlink" />
                    </template>
                    <Button v-else label="綁定我的 Telegram" size="small" :disabled="!ready" @click="openLink" />
                  </template>
                  <span v-else-if="!admin.link" class="sub inline">只有本人能綁定</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="!ready" class="note">先設定 Bot token，才能綁定。</p>
      </section>

      <section class="card" aria-labelledby="events-h">
        <div class="card-head">
          <div>
            <h2 id="events-h">要通知的事件</h2>
            <p class="note">套用到所有已綁定的管理員。同一個問題只在發生時和恢復時各通知一次。</p>
            <p class="note">「自己做的也通知我」關閉時，你自己公開文章、新增文件等「內容」與「成員」類的操作不會通知你。</p>
          </div>
          <label class="switch-line" for="include-own">
            <ToggleSwitch :model-value="data.include_own" input-id="include-own" :disabled="saving" @update:model-value="value => saveEvents({}, value)" />
            自己做的也通知我
          </label>
        </div>
        <div v-for="group in grouped" :key="group.key" class="group">
          <h3>{{ group.label }}</h3>
          <ul>
            <li v-for="event in group.events" :key="event.key">
              <label :for="`event-${event.key}`">
                <span class="event-text"><strong>{{ event.label }}</strong><span class="sub">{{ event.hint }}</span></span>
                <ToggleSwitch :model-value="event.enabled" :input-id="`event-${event.key}`" :disabled="saving"
                  @update:model-value="value => saveEvents({ [event.key]: value })" />
              </label>
            </li>
          </ul>
        </div>
      </section>

      <section class="card" aria-labelledby="uploads-h">
        <div class="card-head">
          <div>
            <h2 id="uploads-h">用 Telegram 上傳相片</h2>
            <p class="note">傳相片給 bot，就會加到相簿最後面（存成一個新版本）。在 Telegram 用 <code>/album</code> 切換要放進哪一本，或建立新相簿。</p>
            <p v-if="data.uploads.notebooks" class="note">要放進錯題本，用 <code>/mistake</code> 選一本：一張相片就是一題，說明文字會存成筆記。改回相簿再用 <code>/album</code>。</p>
          </div>
          <label class="switch-line" for="uploads-enabled">
            <ToggleSwitch :model-value="data.uploads.enabled" input-id="uploads-enabled" :disabled="saving" @update:model-value="value => saveUploads({ enabled: value })" />
            允許上傳
          </label>
        </div>
        <div class="fields">
          <div class="field">
            <label for="default-album" class="label">預設相簿</label>
            <Select :model-value="data.uploads.default_album" :options="albumOptions" option-label="title" option-value="id" input-id="default-album"
              placeholder="不設定（先用 /album 選）" show-clear filter :disabled="saving" @update:model-value="value => saveUploads({ default_album: value ?? null })" />
            <span class="sub">還沒用 /album 選過時，相片放進這本。只列出呈現方式是「相簿」的文件。</span>
          </div>
          <div class="field">
            <label for="new-album-category" class="label">新相簿放在</label>
            <Select :model-value="data.uploads.new_album_category" :options="categoryOptions" option-label="name" option-value="id" input-id="new-album-category"
              :placeholder="newCollection" show-clear filter :disabled="saving" @update:model-value="value => saveUploads({ new_album_category: value ?? null })" />
            <span class="sub">在 Telegram 選「新相簿…」時建立在這個集合。已建立的相簿之後可以再搬。</span>
          </div>
        </div>
        <ul class="facts-list">
          <li>只接受相片，影片不支援。以「相片」方式傳送會被 Telegram 壓縮；要原圖請用「檔案」方式傳送。</li>
          <li>每張上限 {{ data.uploads.max_mb }} MB（Telegram 的限制），同時套用網站的單檔上限與儲存空間檢查。</li>
          <li>一次傳多張，bot 只回覆一次；放進相簿時合併成一個版本。每天最多 {{ data.uploads.daily }} 張。</li>
        </ul>
      </section>

      <section class="card" aria-labelledby="recent-h">
        <h2 id="recent-h">最近的訊息</h2>
        <div v-if="data.recent.length" class="table-wrap">
          <table class="table">
            <caption class="ui-visually-hidden">最近送出的 Telegram 訊息</caption>
            <thead><tr><th scope="col">時間</th><th scope="col">內容</th><th scope="col">類別</th><th scope="col">收件人</th><th scope="col">狀態</th></tr></thead>
            <tbody>
              <tr v-for="row in data.recent" :key="row.id">
                <td class="nowrap"><time :datetime="row.created_at" :title="longDateTime(row.created_at)">{{ shortDate(row.created_at) }}</time></td>
                <td>{{ row.summary }}</td>
                <td class="nowrap">{{ row.label }}</td>
                <td class="nowrap">{{ row.to || '—' }}</td>
                <td class="nowrap"><span class="state" :class="STATUS[row.status].tone" :title="row.error || undefined">{{ statusText(row) }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="note">還沒有送出任何訊息。</p>
      </section>
    </template>

    <Dialog v-model:visible="tokenOpen" :header="tokenRemove ? '移除 Bot token' : (data?.bot.tail ? '更換 Bot token' : '設定 Bot token')" modal
      :closable="!saving" :style="{ width: 'min(94vw, 34rem)' }">
      <form class="dialog" @submit.prevent="submitToken">
        <template v-if="tokenRemove">
          <p class="note">移除後不會再送出或接收 Telegram 訊息。管理員的綁定會保留，之後填回同一個 bot 的 token 就能繼續使用。</p>
        </template>
        <template v-else>
          <label for="bot-token" class="label">Bot token</label>
          <InputText id="bot-token" v-model="tokenValue" type="password" autocomplete="off" spellcheck="false" class="mono" :disabled="saving" />
          <p class="note">儲存前會向 Telegram 確認 token 可用。換成另一個 bot 時，現有的綁定會解除，要重新綁定。</p>
        </template>
        <IdentityField v-model="tokenIdentity" :mfa="Boolean(data?.mfa)" :disabled="saving" :error="tokenIdentityError" />
        <Message v-if="tokenError" severity="error" size="small">{{ tokenError }}</Message>
        <div class="dialog-actions">
          <Button type="button" label="取消" text severity="secondary" :disabled="saving" @click="tokenOpen = false" />
          <Button type="submit" :label="tokenRemove ? '移除' : '確認並儲存'" :severity="tokenRemove ? 'danger' : undefined" :loading="saving"
            :disabled="!tokenIdentity || (!tokenRemove && !tokenValue.trim())" />
        </div>
      </form>
    </Dialog>

    <Dialog :visible="linkOpen" header="綁定我的 Telegram" modal :closable="!saving" :style="{ width: 'min(94vw, 34rem)' }"
      @update:visible="open => { if (!open) closeLink() }">
      <form v-if="linkStep === 'identity'" class="dialog" @submit.prevent="startLink">
        <p class="note">綁定後，這個 Telegram 帳號會收到網站的通知。請先確認是你本人。</p>
        <IdentityField v-model="linkIdentity" :mfa="Boolean(data?.mfa)" :disabled="saving" :error="linkIdentityError" />
        <Message severity="warn" size="small">建議先在 Telegram 開啟兩步驟驗證（設定 › 隱私與安全）。</Message>
        <div class="dialog-actions">
          <Button type="button" label="取消" text severity="secondary" :disabled="saving" @click="closeLink" />
          <Button type="submit" label="下一步" :loading="saving" :disabled="!linkIdentity" />
        </div>
      </form>
      <div v-else-if="linkStep === 'waiting' && started" class="dialog">
        <div class="qr-row">
          <img :src="started.qr" alt="綁定連結的 QR code" class="qr" width="164" height="164">
          <div class="qr-side">
            <a :href="started.url" target="_blank" rel="noopener" class="open-telegram">開啟 Telegram</a>
            <span class="note">手機掃描 QR code，或在這台電腦上點按鈕，然後在 Telegram 按「開始」。</span>
          </div>
        </div>
        <p class="waiting" role="status"><span class="pulse" aria-hidden="true" />等待你在 Telegram 按「開始」…連結 {{ countdown }} 後失效，只能用一次。</p>
        <div class="dialog-actions"><Button label="取消" text severity="secondary" @click="closeLink" /></div>
      </div>
      <div v-else-if="linkStep === 'linked'" class="dialog">
        <p class="done"><UiIcon name="check" :size="18" />已綁定 {{ linked ? linkLabel(linked) : '' }}</p>
        <p class="note">bot 已在 Telegram 傳來「綁定完成」。之後會收到這頁開啟的事件。</p>
        <div class="dialog-actions">
          <Button label="送出測試通知" outlined @click="sendTest" />
          <Button label="完成" @click="closeLink" />
        </div>
      </div>
      <div v-else class="dialog">
        <Message severity="warn" size="small">連結已失效或已用過，請重新開始。</Message>
        <div class="dialog-actions">
          <Button label="關閉" text severity="secondary" @click="closeLink" />
          <Button label="重新開始" @click="openLink" />
        </div>
      </div>
    </Dialog>
  </div>
</template>

<style scoped src="./systemPages.css"></style>
<style scoped>
.page { max-width: 72rem; }
.card-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: var(--ui-space-3); }
.card-head > div { flex: 1 1 24rem; display: grid; gap: var(--ui-space-1); }
.card > div:not(.card-head):not(.table-wrap):not(.group) { display: grid; gap: var(--ui-space-1); }
.pill { display: inline-flex; align-items: center; gap: .375rem; padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-pill); font-size: var(--ui-text-xs); font-weight: 600; white-space: nowrap; }
.pill .dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.pill.ok { background: var(--ui-public-bg); color: var(--ui-public-text); }
.pill.warn { background: var(--ui-danger-bg); color: var(--ui-danger); }
.pill.off { background: var(--ui-bg-muted); color: var(--ui-text-secondary); }
.rows { margin: 0; display: grid; gap: 0; }
.rows > div { display: grid; grid-template-columns: 9rem minmax(0, 1fr) auto; gap: var(--ui-space-2) var(--ui-space-4); align-items: center; padding: var(--ui-space-3) 0; border-top: 1px solid var(--ui-border-subtle); font-size: var(--ui-text-sm); }
.rows dt { color: var(--ui-text-muted); }
.rows dd { margin: 0; color: var(--ui-text); }
.token { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-1) var(--ui-space-3); }
.token code, .note code, .rows code { font-family: var(--ui-font-mono); font-size: .8125rem; }
.token > code { padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-sm); background: var(--ui-bg-muted); }
.sub { display: block; color: var(--ui-text-muted); font-size: var(--ui-text-xs); }
.sub.inline { display: inline; }
.actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--ui-space-2); white-space: nowrap; }
.warn-text { color: var(--ui-danger); }
.table-wrap { position: relative; overflow-x: auto; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); }
.table { width: 100%; min-width: 40rem; border-collapse: collapse; font-size: var(--ui-text-sm); }
.table th { padding: .5rem var(--ui-space-3); background: var(--ui-bg-subtle); border-bottom: 1px solid var(--ui-border); color: var(--ui-text-muted); font-size: var(--ui-text-xs); font-weight: 600; text-align: left; white-space: nowrap; }
.table td { padding: var(--ui-space-3); border-bottom: 1px solid var(--ui-border-subtle); color: var(--ui-text-secondary); vertical-align: middle; }
.table tbody tr:last-child td { border-bottom: 0; }
.table strong { color: var(--ui-text); }
.nowrap { white-space: nowrap; }
.switch-line { display: inline-flex; align-items: center; gap: var(--ui-space-2); font-size: var(--ui-text-sm); color: var(--ui-text-secondary); }
.group { border: 1px solid var(--ui-border-subtle); border-radius: var(--ui-radius-md); overflow: hidden; }
.group h3 { margin: 0; padding: var(--ui-space-2) var(--ui-space-4); background: var(--ui-bg-subtle); font-size: var(--ui-text-xs); font-weight: 700; color: var(--ui-text-secondary); }
.group ul { list-style: none; margin: 0; padding: 0; }
.group li + li { border-top: 1px solid var(--ui-border-subtle); }
.group label { display: flex; align-items: center; gap: var(--ui-space-4); padding: var(--ui-space-3) var(--ui-space-4); cursor: pointer; }
.event-text { flex: 1; min-width: 0; display: grid; gap: 2px; font-size: var(--ui-text-sm); color: var(--ui-text); }
.fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 18rem), 1fr)); gap: var(--ui-space-4); }
.field { display: grid; gap: var(--ui-space-1); align-content: start; }
.field .label { font-weight: 600; font-size: var(--ui-text-sm); }
.field :deep(.p-select) { width: 100%; }
.facts-list { margin: 0; padding: var(--ui-space-3) var(--ui-space-4) var(--ui-space-3) var(--ui-space-6); border-radius: var(--ui-radius-md); background: var(--ui-bg-subtle); display: grid; gap: var(--ui-space-1); color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.state { font-size: var(--ui-text-xs); font-weight: 600; }
.state.ok { color: var(--ui-public-text); }
.state.wait { color: var(--ui-text-secondary); }
.state.bad { color: var(--ui-danger); }
.dialog { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-3); }
.dialog .label { font-weight: 600; font-size: var(--ui-text-sm); }
.mono { font-family: var(--ui-font-mono); }
.dialog-actions { display: flex; justify-content: flex-end; gap: var(--ui-space-2); }
.qr-row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-4); }
.qr { flex: none; border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); background: #fff; }
.qr-side { flex: 1 1 12rem; display: grid; gap: var(--ui-space-2); }
.open-telegram { justify-self: start; padding: .5rem var(--ui-space-4); border-radius: var(--ui-radius-md); background: var(--ui-accent); color: #fff; font-weight: 600; text-decoration: none; }
.open-telegram:hover { background: var(--ui-accent-hover); }
.waiting { margin: 0; display: flex; align-items: center; gap: var(--ui-space-2); padding: var(--ui-space-2) var(--ui-space-3); border-radius: var(--ui-radius-md); background: var(--ui-bg-subtle); font-size: var(--ui-text-sm); color: var(--ui-text-secondary); }
.pulse { width: 8px; height: 8px; flex: none; border-radius: 50%; background: var(--ui-accent); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: .3; } }
@media (prefers-reduced-motion: reduce) { .pulse { animation: none; } }
.done { margin: 0; display: flex; align-items: center; gap: var(--ui-space-2); color: var(--ui-public-text); font-weight: 700; }
@media (max-width: 640px) {
  .rows > div { grid-template-columns: minmax(0, 1fr); }
  .actions { justify-content: flex-start; }
}
</style>
