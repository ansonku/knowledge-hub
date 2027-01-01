<script setup lang="ts">
// P19: what the system looks like right now (read only). Settings are on 網站設定, maintenance on 維護與備份.
import Button from 'primevue/button'
import Message from 'primevue/message'
import Skeleton from 'primevue/skeleton'
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { useLinkBooks } from '../../stores/linkbooks'
import { useMistakes } from '../../stores/mistakes'
import { useSession } from '../../stores/session'
import { useSite } from '../../stores/site'
import UiIcon, { type IconName } from '../components/UiIcon.vue'
import { KINDS, badgeOf, longDateTime, shortDate, type Kind } from '../types'
import StorageCard from './StorageCard.vue'
import { bytes, loadReport, type Report } from './system'

const site = useSite()
const session = useSession()
const mistakes = useMistakes()
const linkBooks = useLinkBooks()
const report = ref<Report>()
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [fresh] = await Promise.all([loadReport(), mistakes.load(), linkBooks.load()])
    report.value = fresh
  } catch (cause) {
    error.value = (cause as Error).message
  } finally {
    loading.value = false
  }
}

const number = new Intl.NumberFormat('zh-TW')
const severity = (level: Report['warnings'][number]['level']) => level === 'danger' ? 'error' : level === 'warning' ? 'warn' : 'info'

const flags = computed(() => {
  const config = report.value?.config
  if (!config) return []
  return [
    { label: 'HTTPS', on: config.https, onText: '已使用 HTTPS 對外', offText: '本機 HTTP（開發環境）' },
    { label: 'SMTP 郵件', on: config.smtp, onText: '已設定，會實際寄出', offText: '未設定，郵件只寫入伺服器檔案' },
    { label: 'Google 登入', on: config.google_login, onText: '已設定', offText: '未設定' },
    { label: 'MFA 加密金鑰', on: config.mfa_key, onText: '已設定專用金鑰', offText: '未設定，由 Django 密鑰衍生' },
    { label: 'HTML 互動預覽', on: config.html_preview, onText: '已開啟（僅限本機）', offText: '已關閉' },
  ]
})

type Stat = { label: string; value: string; icon: IconName; to?: object }
const contentStats = computed<Stat[]>(() => {
  const content = report.value?.content
  if (!content) return []
  return [
    { label: '文件', value: number.format(content.documents), icon: 'files', to: { name: 'app-library' } },
    { label: '公開文章', value: number.format(content.published), icon: 'globe', to: { name: 'app-published' } },
    { label: '圖片', value: number.format(content.images), icon: 'image' },
    { label: '影片', value: number.format(content.videos), icon: 'video' },
    { label: '版本', value: number.format(content.versions), icon: 'history' },
    { label: '集合', value: number.format(content.collections), icon: 'folder', to: { name: 'app-taxonomy' } },
    { label: '標籤', value: number.format(content.tags), icon: 'sliders', to: { name: 'app-taxonomy' } },
    { label: '回收桶', value: number.format(content.trashed), icon: 'trash', to: { name: 'app-trash' } },
  ]
})

/** Who sees the kinds that can never be public. */
const readers: Partial<Record<Kind, string>> = { pdf: '只給成員看', mistakes: '只給成員看', links: '只給管理員看' }
/** One tile per kind; each opens the document list with only that kind. Switched off, the lists do not show a kind, so its
 *  tile opens nothing, and with no documents either it is left out. */
const contentKinds = computed(() => {
  const kinds = report.value?.content.kinds
  if (!kinds) return []
  return KINDS.map(({ id, name }) => {
    const { documents, published } = kinds[id]
    const off = (id === 'mistakes' && !mistakes.enabled) || (id === 'links' && !linkBooks.enabled)
    const badge = id === 'gallery' ? { kind: 'gallery', icon: 'gallery' as const, text: '' }
      : badgeOf(id === 'mistakes' || id === 'links' ? { format: 'md', presentation: id } : { format: id })
    return {
      id, name, badge, documents, off, published: published > 0,
      note: off ? '功能已關閉' : readers[id] ?? (published ? `${number.format(published)} 份已公開` : documents ? '都沒有公開' : '還沒有文件'),
      to: off ? undefined : { name: 'app-library', query: { kind: id } },
    }
  }).filter(kind => !kind.off || kind.documents)
})

/** Where each warning is dealt with. */
const fixes: Record<string, { to: object; label: string }> = {
  pending_deletions: { to: { name: 'app-maintenance' }, label: '前往維護與備份' },
  unindexed: { to: { name: 'app-maintenance' }, label: '前往維護與備份' },
  missing_files: { to: { name: 'app-maintenance' }, label: '前往維護與備份' },
  single_admin: { to: { name: 'app-members' }, label: '前往成員管理' },
  storage_limit: { to: { name: 'app-system', hash: '#storage' }, label: '查看儲存空間' },
}

onMounted(() => {
  site.setTitle('系統狀態')
  if (!session.isAdmin) {
    loading.value = false
    error.value = '只有 Admin 可以查看系統狀態。'
    return
  }
  void load()
})
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div>
        <h1>系統狀態</h1>
        <p class="subtitle" aria-live="polite"><template v-if="report">更新於 <time :datetime="report.generated_at" :title="longDateTime(report.generated_at)">{{ shortDate(report.generated_at) }}</time> · </template>
          內容、儲存空間、成員與環境設定，只能查看。修改站名與公告請到<RouterLink :to="{ name: 'app-site-settings' }">網站設定</RouterLink>，執行維護請到<RouterLink :to="{ name: 'app-maintenance' }">維護與備份</RouterLink>。</p>
      </div>
      <Button v-if="session.isAdmin" outlined :loading="loading" class="refresh" @click="load">
        <UiIcon name="history" :size="16" /><span>重新整理</span>
      </Button>
    </header>

    <Message v-if="error" severity="error">{{ error }}</Message>
    <div v-else-if="loading && !report" class="grid"><Skeleton v-for="index in 4" :key="index" height="10rem" border-radius="12px" /></div>

    <template v-else-if="report">
      <section class="attention" aria-labelledby="attention-title">
        <h2 id="attention-title" class="ui-visually-hidden">需要注意</h2>
        <Message v-if="!report.warnings.length" severity="success">目前沒有需要處理的項目。</Message>
        <Message v-for="note in report.warnings" :key="note.key" :severity="severity(note.level)">
          {{ note.text }}<RouterLink v-if="fixes[note.key]" :to="fixes[note.key].to" class="fix-link">{{ fixes[note.key].label }}</RouterLink>
        </Message>
      </section>

      <div class="grid">
        <section id="content" class="card wide" aria-labelledby="content-title">
          <h2 id="content-title">內容</h2>
          <ul class="stats totals">
            <li v-for="stat in contentStats" :key="stat.label">
              <component :is="stat.to ? RouterLink : 'div'" :to="stat.to" class="stat" :class="{ link: stat.to }">
                <UiIcon :name="stat.icon" :size="16" />
                <span class="stat-value">{{ stat.value }}</span>
                <span class="stat-label">{{ stat.label }}</span>
              </component>
            </li>
          </ul>
          <div class="kinds-head">
            <h3 id="kinds-title">文件種類</h3>
            <p>不含回收桶。點一下到「全部文件」，只列出那一種。</p>
          </div>
          <ul class="kinds" aria-labelledby="kinds-title">
            <li v-for="kind in contentKinds" :key="kind.id">
              <component :is="kind.to ? RouterLink : 'div'" :to="kind.to" class="kind" :class="{ link: kind.to }">
                <span class="mark" :class="kind.badge.kind" aria-hidden="true">
                  <UiIcon v-if="kind.badge.icon" :name="kind.badge.icon" :size="17" /><template v-else>{{ kind.badge.text }}</template>
                </span>
                <span class="kind-text"><strong>{{ kind.name }}</strong>
                  <span class="kind-note" :class="{ public: kind.published }">{{ kind.note }}</span></span>
                <span class="kind-count">{{ number.format(kind.documents) }}</span>
                <UiIcon v-if="kind.to" name="chevronRight" :size="14" />
              </component>
            </li>
          </ul>
        </section>
        <StorageCard @changed="load" />
        <section id="members" class="card" aria-labelledby="members-title">
          <h2 id="members-title">成員</h2>
          <dl class="facts">
            <div><dt>使用中</dt><dd>{{ report.members.active }}</dd></div>
            <div><dt>待啟用</dt><dd>{{ report.members.pending }}</dd></div>
            <div><dt>已停用</dt><dd>{{ report.members.disabled }}</dd></div>
            <div><dt>Admin／Editor／Viewer</dt><dd>{{ report.members.by_role.admin }}／{{ report.members.by_role.editor }}／{{ report.members.by_role.viewer }}</dd></div>
            <div><dt>啟用雙因素驗證</dt><dd>{{ report.members.mfa_enabled }} / {{ report.members.total }}</dd></div>
          </dl>
          <RouterLink :to="{ name: 'app-members' }" class="more">管理成員 <UiIcon name="arrowRight" :size="14" /></RouterLink>
        </section>
        <section id="config" class="card" aria-labelledby="config-title">
          <h2 id="config-title">設定</h2>
          <ul class="flags">
            <li v-for="flag in flags" :key="flag.label" class="flag-row">
              <span class="flag" :class="{ on: flag.on }"><span class="dot" aria-hidden="true" />{{ flag.on ? '開啟' : '關閉' }}</span>
              <span class="flag-text"><strong>{{ flag.label }}</strong><span>{{ flag.on ? flag.onText : flag.offText }}</span></span>
            </li>
          </ul>
          <p class="note">
            單一檔案上限：Markdown {{ bytes(report.config.file_limits.markdown_bytes) }}、HTML {{ bytes(report.config.file_limits.html_bytes) }}、PDF {{ bytes(report.config.file_limits.pdf_bytes) }}、圖片 {{ bytes(report.config.file_limits.image_bytes) }}、影片 {{ bytes(report.config.file_limits.video_bytes) }}（在「儲存空間」調整）；每批 {{ report.config.max_batch }} 檔。
          </p>
        </section>
      </div>
    </template>
  </div>
</template>

<style scoped src="./systemPages.css"></style>
<style scoped>
#content { container-type: inline-size; }
/* Eight figures: one row of eight is too tight, so even rows of four, or of two on a phone. */
.totals { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.kinds-head { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: var(--ui-space-1) var(--ui-space-4); padding-top: var(--ui-space-4); border-top: 1px solid var(--ui-border); }
.kinds-head h3 { margin: 0; font-size: var(--ui-text-md); }
.kinds-head p { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.kinds { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--ui-space-3); }
.kind { display: flex; align-items: center; gap: var(--ui-space-3); padding: var(--ui-space-3) var(--ui-space-4); border: 1px solid var(--ui-border-subtle); border-radius: var(--ui-radius-md); background: var(--ui-bg-subtle); color: var(--ui-text-muted); text-decoration: none; }
.kind.link:hover { border-color: var(--ui-border-strong); }
.mark { flex: none; display: grid; place-items: center; width: 2.5rem; height: 2rem; border-radius: var(--ui-radius-md); font-size: .6875rem; font-weight: 700; }
.mark.md { background: var(--ui-accent-selected); color: var(--ui-accent-on-soft); }
.mark.html { background: var(--ui-format-html-bg); color: var(--ui-format-html-text); }
.mark.pdf { background: var(--ui-format-pdf-bg); color: var(--ui-format-pdf-text); }
.mark.gallery { background: var(--ui-col-purple-bg); color: var(--ui-col-purple-fg); }
.mark.mistakes { background: var(--ui-col-amber-bg); color: var(--ui-col-amber-fg); }
.mark.links { background: var(--ui-col-teal-bg); color: var(--ui-col-teal-fg); }
.kind-text { flex: 1; min-width: 0; display: grid; gap: 2px; }
.kind-text strong { color: var(--ui-text); font-weight: 600; }
.kind-note { display: flex; align-items: center; gap: .375rem; font-size: var(--ui-text-sm); }
.kind-note.public { color: var(--ui-public-text); }
.kind-note.public::before { content: ''; flex: none; width: 6px; height: 6px; border-radius: 50%; background: var(--ui-public-dot); }
.kind-count { color: var(--ui-text); font-size: 1.375rem; font-weight: 700; font-variant-numeric: tabular-nums; }
@container (max-width: 52rem) { .kinds { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@container (max-width: 34rem) { .totals { grid-template-columns: repeat(2, minmax(0, 1fr)); } .kinds { grid-template-columns: minmax(0, 1fr); } }
</style>
