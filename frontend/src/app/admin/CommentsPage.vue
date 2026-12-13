<script setup lang="ts">
// 內容 › 留言: what waits, what is public, and the visitors trusted or blocked. Everything can be undone for ten minutes.
import Button from 'primevue/button'
import Message from 'primevue/message'
import Skeleton from 'primevue/skeleton'
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { commentTime, fullTime } from '../../site/comments'
import { markOf } from '../../site/public'
import { useAttention } from '../../stores/attention'
import { useSession } from '../../stores/session'
import { useSite } from '../../stores/site'
import UiIcon from '../components/UiIcon.vue'
import { actionSummary, actOnComments, listComments, undoAction, undoSummary, type AdminComment, type AdminVisitor, type CommentAction,
  type CommentList, type CommentTab } from './comments'

const session = useSession()
const site = useSite()
const attention = useAttention()
const route = useRoute()
const router = useRouter()
site.setTitle('留言')

const TABS: { value: CommentTab; label: string; empty: string }[] = [
  { value: 'pending', label: '待審核', empty: '沒有待審核的留言。' },
  { value: 'approved', label: '已公開', empty: '還沒有公開的留言。' },
  { value: 'trusted', label: '免審核的訪客', empty: '目前沒有免審核的訪客。' },
  { value: 'blocked', label: '封鎖的訪客', empty: '目前沒有封鎖的訪客。' },
]
const tab = computed(() => TABS.find(item => item.value === route.query.tab) ?? TABS[0])
const people = computed(() => tab.value.value === 'trusted' || tab.value.value === 'blocked')

const head = ref<CommentList<unknown>>()
const comments = ref<AdminComment[]>([])
const visitors = ref<AdminVisitor[]>([])
const pages = ref(0)
const loading = ref(false)
const error = ref('')
const empty = computed(() => !loading.value && !error.value && !(people.value ? visitors.value : comments.value).length)
let request = 0

/** Reads the first `count` pages of the open tab; the old rows stay on screen until the new ones are here. */
async function load(count = 1, from = 1) {
  const current = ++request
  const wanted = tab.value.value
  loading.value = true
  error.value = ''
  const rows: (AdminComment | AdminVisitor)[] = from > 1 ? [...(people.value ? visitors.value : comments.value)] : []
  try {
    let last: CommentList<AdminComment | AdminVisitor> | undefined
    for (let page = from; page < from + count; page++) {
      last = await listComments<AdminComment | AdminVisitor>(wanted, page)
      if (current !== request) return
      // New ones push others onto the next page: keep each once.
      const known = new Set(rows.map(row => row.id))
      rows.push(...last.results.filter(row => !known.has(row.id)))
      pages.value = page
      if (!last.more) break
    }
    if (wanted === 'trusted' || wanted === 'blocked') visitors.value = rows as AdminVisitor[]
    else comments.value = rows as AdminComment[]
    head.value = last
    attention.pendingComments = last?.counts.pending ?? 0
    picked.value = picked.value.filter(id => comments.value.some(row => row.id === id))
  } catch (cause) {
    if (current === request) error.value = cause instanceof Error ? cause.message : '無法載入留言。'
  } finally {
    if (current === request) loading.value = false
  }
}

// ---- Picking ----
const MAX_PICKED = 200  // what one request may hold
const picked = ref<string[]>([])
const allPicked = computed(() => comments.value.length > 0 && picked.value.length === Math.min(comments.value.length, MAX_PICKED))
const linked = computed(() => comments.value.filter(row => row.has_link).slice(0, MAX_PICKED).map(row => row.id))
const pickAll = () => { picked.value = allPicked.value ? [] : comments.value.slice(0, MAX_PICKED).map(row => row.id) }

// ---- Acting ----
const busy = ref(false)
const notice = ref<{ text: string; undo?: string | null; bad?: boolean }>()
async function act(action: CommentAction, ids: (string | number)[], name?: string) {
  if (busy.value || !ids.length) return
  busy.value = true
  notice.value = undefined
  try {
    const result = await actOnComments(action, ids)
    if (ids.length > 1) picked.value = []
    // The list first, so the message and what it talks about change together.
    await load(Math.max(1, pages.value))
    notice.value = { text: actionSummary(action, result, name), undo: result.undo }
  } catch (cause) {
    notice.value = { text: cause instanceof Error ? cause.message : '無法完成操作。', bad: true }
  } finally {
    busy.value = false
  }
}
async function undo() {
  const code = notice.value?.undo
  if (!code || busy.value) return
  busy.value = true
  try {
    const result = await undoAction(code)
    await load(Math.max(1, pages.value))
    notice.value = { text: undoSummary(result) }
  } catch (cause) {
    notice.value = { text: cause instanceof Error ? cause.message : '無法復原。', bad: true }
  } finally {
    busy.value = false
  }
}

function open(value: CommentTab) {
  void router.replace({ query: value === 'pending' ? {} : { tab: value } })
}
watch(() => tab.value.value, () => {
  comments.value = []
  visitors.value = []
  picked.value = []
  notice.value = undefined
  if (session.isAdmin) void load()
}, { immediate: true })

const origin = (row: AdminComment) => `在${row.document.album ? '相簿' : '文章'}「${row.document.title}」`
const answered = (row: AdminComment) => !row.reply_to ? '' : row.reply_to.name === null ? '回覆已刪除的留言' : `回覆 @${row.reply_to.name}：「${row.reply_to.text}」`
</script>

<template>
  <div class="page">
    <header class="page-head">
      <h1>留言</h1>
      <p class="subtitle">公開文章與相簿的留言，只有 Admin 可以審核。<template v-if="head?.turned_away">過去 24 小時自動擋下 {{ head.turned_away }} 則。</template></p>
    </header>
    <Message v-if="!session.isAdmin" severity="error">留言只開放給 Admin。</Message>
    <template v-else>
      <p v-if="head && !head.enabled" class="info">公開站留言目前是關閉的，訪客看不到任何留言。可以到<RouterLink :to="{ name: 'app-site-settings', hash: '#comments' }">網站設定</RouterLink>開啟。</p>
      <nav class="tabs" aria-label="留言的狀態">
        <button v-for="item in TABS" :key="item.value" type="button" class="tab" :aria-pressed="tab.value === item.value" @click="open(item.value)">
          {{ item.label }}<span v-if="head" class="count">{{ head.counts[item.value] }}</span>
        </button>
      </nav>

      <div v-if="notice" class="notice" :class="{ bad: notice.bad }" role="status">
        <span>{{ notice.text }}</span>
        <button v-if="notice.undo" type="button" :disabled="busy" @click="undo">復原</button>
      </div>
      <p v-if="tab.value === 'trusted'" class="hint">這些訪客的新留言會直接公開，含網址的除外。取消信任後，新留言會回到待審核，已公開的留言不受影響。<template v-if="head && head.review !== 'first'">目前的審核設定不使用免審核，這份名單暫時沒有作用。</template></p>
      <p v-if="tab.value === 'blocked'" class="hint">封鎖記在訪客的瀏覽器，不記 IP。對方換瀏覽器後可以再留言，會當成新的訪客。</p>

      <Message v-if="error" severity="error">{{ error }} <button type="button" class="link" @click="load()">重試</button></Message>
      <div v-else-if="loading && !head" class="skeleton"><Skeleton height="5rem" /><Skeleton height="5rem" /></div>
      <div v-else-if="empty" class="empty"><UiIcon name="comment" :size="26" /><p>{{ tab.empty }}</p></div>

      <div v-if="tab.value === 'pending' && comments.length" class="bulk">
        <label><input type="checkbox" :checked="allPicked" :indeterminate="picked.length > 0 && !allPicked" @change="pickAll">全選</label>
        <button v-if="linked.length" type="button" class="link" @click="picked = linked">只選含網址的</button>
        <span class="muted" aria-live="polite">{{ picked.length ? `已選 ${picked.length} 則` : '勾選後可以一次處理' }}</span>
        <div v-if="picked.length" class="bulk-actions">
          <Button label="核准" size="small" outlined :disabled="busy" @click="act('approve', picked)" />
          <Button :label="`刪除 ${picked.length} 則`" size="small" severity="danger" outlined :disabled="busy" @click="act('delete', picked)" />
          <Button label="刪除並封鎖" size="small" severity="danger" outlined :disabled="busy" @click="act('delete_block', picked)" />
        </div>
      </div>

      <ul v-if="!people" class="rows" :aria-busy="loading">
        <li v-for="row in comments" :key="row.id" class="row" :class="{ picked: picked.includes(row.id) }" :data-comment="row.id">
          <input v-if="row.pending" v-model="picked" type="checkbox" :value="row.id" :aria-label="`選取「${row.name}」的留言`"
            :disabled="picked.length >= MAX_PICKED && !picked.includes(row.id)">
          <span class="ui-col-mark avatar" :class="row.color ? `tone-${row.color}` : 'tone-0'" aria-hidden="true">{{ markOf(row.name) }}</span>
          <div class="main">
            <div class="who">
              <strong>{{ row.name }}</strong>
              <span v-if="row.badge" class="badge" :class="row.badge">{{ row.badge === 'admin' ? '管理員' : '成員' }}</span>
              <span v-if="row.member && row.member.name !== row.name" class="muted">{{ row.member.name }}</span>
              <span v-if="row.visitor?.trusted" class="badge trusted">免審核</span>
              <span v-if="row.visitor?.blocked" class="badge blocked">已封鎖</span>
              <span v-if="row.has_link" class="badge linked">含網址</span>
              <time :datetime="row.created_at" :title="fullTime(row.created_at)">{{ commentTime(row.created_at) }}</time>
            </div>
            <p v-if="row.reply_to" class="to">{{ answered(row) }}</p>
            <!-- As typed: addresses are not links here either. -->
            <p class="text">{{ row.text }}</p>
            <p class="where">
              <a v-if="row.document.published && head?.enabled" :href="`/articles/${row.document.id}/#comments`" target="_blank" rel="noopener">{{ origin(row) }}</a>
              <template v-else>{{ origin(row) }}<template v-if="!row.document.published">（目前沒有公開）</template></template>
            </p>
          </div>
          <div class="actions">
            <template v-if="row.pending">
              <template v-if="head?.review === 'first' && row.visitor && !row.visitor.trusted && !row.visitor.blocked">
                <Button label="核准，之後免審核" size="small" :disabled="busy" @click="act('approve_trust', [row.id], row.name)" />
                <Button label="只核准這則" size="small" severity="secondary" outlined :disabled="busy" @click="act('approve', [row.id], row.name)" />
              </template>
              <Button v-else label="核准" size="small" :disabled="busy" @click="act('approve', [row.id], row.name)" />
            </template>
            <Button v-else-if="row.visitor?.trusted" label="取消信任" size="small" severity="secondary" outlined :disabled="busy" @click="act('untrust', [row.visitor.id], row.name)" />
            <Button label="刪除" size="small" severity="danger" outlined :disabled="busy" @click="act('delete', [row.id], row.name)" />
            <Button v-if="row.visitor && !row.visitor.blocked" label="刪除並封鎖" size="small" severity="danger" text :disabled="busy" @click="act('delete_block', [row.id], row.name)" />
          </div>
        </li>
      </ul>
      <ul v-else class="rows" :aria-busy="loading">
        <li v-for="person in visitors" :key="person.id" class="row">
          <span class="ui-col-mark avatar" :class="`tone-${person.color}`" aria-hidden="true">{{ markOf(person.name || '?') }}</span>
          <div class="main">
            <div class="who"><strong>{{ person.name || '（沒有暱稱）' }}</strong></div>
            <p class="where">已公開 {{ person.comments }} 則留言 · {{ tab.value === 'trusted' ? '信任' : '封鎖' }}於 {{ commentTime(person.since) }} · 最後一次留言 {{ commentTime(person.last_seen_at) }}</p>
          </div>
          <div class="actions">
            <Button v-if="tab.value === 'trusted'" label="取消信任" size="small" severity="secondary" outlined :disabled="busy" @click="act('untrust', [person.id], person.name)" />
            <Button v-else label="解除封鎖" size="small" severity="secondary" outlined :disabled="busy" @click="act('unblock', [person.id], person.name)" />
          </div>
        </li>
      </ul>
      <Button v-if="head?.more && !error" label="載入更多" size="small" outlined class="more" :loading="loading" @click="load(1, pages + 1)" />
    </template>
  </div>
</template>

<style scoped>
.page { box-sizing: border-box; max-width: 72rem; padding: var(--ui-space-6) var(--ui-gutter) var(--ui-space-7); display: grid; gap: var(--ui-space-4); }
p { margin: 0; }
h1 { margin: 0; font-size: var(--ui-text-title); line-height: var(--ui-leading-tight); }
.subtitle { margin-top: var(--ui-space-2); color: var(--ui-text-secondary); line-height: 1.6; }
.info { padding: var(--ui-space-3) var(--ui-space-4); border-radius: var(--ui-radius-md); background: var(--ui-bg-muted); color: var(--ui-text-secondary); }
.info a { color: var(--ui-accent); font-weight: 600; }
.hint, .muted { color: var(--ui-text-muted); font-size: var(--ui-text-sm); line-height: 1.6; }
.tabs { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.tab { display: inline-flex; align-items: center; gap: .4rem; min-height: 2.25rem; padding: 0 .875rem; border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-pill); background: var(--ui-bg-surface); color: var(--ui-text-secondary); font: inherit; font-size: var(--ui-text-sm); font-weight: 600; cursor: pointer; }
.tab:hover { color: var(--ui-text); }
.tab[aria-pressed='true'] { border-color: var(--ui-accent); background: var(--ui-accent-soft); color: var(--ui-accent-on-soft); }
.count { font-variant-numeric: tabular-nums; font-weight: 700; }
.notice { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--ui-space-2) var(--ui-space-4); padding: var(--ui-space-3) var(--ui-space-4); border-radius: var(--ui-radius-md); background: var(--ui-public-bg); color: var(--ui-public-text); font-weight: 600; overflow-wrap: anywhere; }
.notice.bad { background: var(--ui-danger-bg); color: var(--ui-danger); }
.notice button { min-height: 2rem; padding: 0 .875rem; border: 1px solid currentcolor; border-radius: var(--ui-radius-md); background: transparent; color: inherit; font: inherit; font-size: var(--ui-text-sm); cursor: pointer; }
.link { padding: 0; border: 0; background: none; color: var(--ui-accent); font: inherit; font-size: var(--ui-text-sm); font-weight: 600; cursor: pointer; }
.skeleton { display: grid; gap: var(--ui-space-3); }
.empty { display: grid; justify-items: center; gap: var(--ui-space-2); padding: var(--ui-space-7) var(--ui-space-4); border: 1px dashed var(--ui-border-strong); border-radius: var(--ui-radius-lg); color: var(--ui-text-muted); }
.bulk { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2) var(--ui-space-4); min-height: 2.25rem; padding: var(--ui-space-2) var(--ui-space-4); border-radius: var(--ui-radius-md); background: var(--ui-bg-subtle); }
.bulk label { display: inline-flex; align-items: center; gap: var(--ui-space-2); font-weight: 600; cursor: pointer; }
.bulk-actions { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); margin-left: auto; }
input[type='checkbox'] { flex: none; width: 1.05rem; height: 1.05rem; margin: 0; accent-color: var(--ui-accent); cursor: pointer; }
.rows { list-style: none; display: grid; gap: var(--ui-space-3); margin: 0; padding: 0; }
.row { display: flex; align-items: flex-start; gap: var(--ui-space-3); padding: var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); }
.row.picked { border-color: var(--ui-accent); background: var(--ui-accent-soft); }
.row > input { margin-top: .5rem; }
.avatar { flex: none; display: grid; place-items: center; width: 2.125rem; height: 2.125rem; border-radius: 50%; font-weight: 700; background: var(--ui-col-blue-bg); color: var(--ui-col-blue-fg); }
.tone-1 { background: var(--ui-col-teal-bg); color: var(--ui-col-teal-fg); }
.tone-2 { background: var(--ui-col-amber-bg); color: var(--ui-col-amber-fg); }
.tone-3 { background: var(--ui-col-purple-bg); color: var(--ui-col-purple-fg); }
.tone-4 { background: var(--ui-col-green-bg); color: var(--ui-col-green-fg); }
.tone-5 { background: var(--ui-col-gray-bg); color: var(--ui-col-gray-fg); }
.main { flex: 1; min-width: 0; display: grid; gap: .3rem; }
.who { display: flex; flex-wrap: wrap; align-items: center; gap: .25rem .5rem; overflow-wrap: anywhere; }
time, .where { color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.badge { padding: 1px .5rem; border-radius: var(--ui-radius-pill); background: var(--ui-accent-selected); color: var(--ui-accent-on-soft); font-size: var(--ui-text-xs); font-weight: 600; }
.badge.trusted { background: var(--ui-public-bg); color: var(--ui-public-text); }
.badge.linked { background: var(--ui-lagging-bg); color: var(--ui-lagging-text); }
.badge.blocked { background: var(--ui-danger-bg); color: var(--ui-danger); }
.to { color: var(--ui-text-muted); font-size: var(--ui-text-sm); overflow-wrap: anywhere; }
.text { line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.where a { color: inherit; }
.where a:hover { color: var(--ui-accent); }
.actions { flex: none; display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--ui-space-2); max-width: 27rem; }
.more { justify-self: center; }
@media (max-width: 1100px) {
  .row { flex-wrap: wrap; }
  .main { flex-basis: 60%; }
  .actions { flex: 1 1 100%; max-width: none; justify-content: flex-start; }
  .bulk-actions { flex: 1 1 100%; margin-left: 0; }
}
</style>
