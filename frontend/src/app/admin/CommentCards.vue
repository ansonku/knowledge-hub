<script setup lang="ts">
// 網站設定 › 留言 and 防垃圾留言: one record in the database, two cards that save their own fields.
import Button from 'primevue/button'
import Message from 'primevue/message'
import Textarea from 'primevue/textarea'
import ToggleSwitch from 'primevue/toggleswitch'
import { useToast } from 'primevue/usetoast'
import { computed, onMounted, reactive, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { loadCommentSettings, saveCommentSettings, type CommentSettings, type Review } from './comments'

const toast = useToast()
const saved = ref<CommentSettings>()
const error = ref('')
const MAIN = ['enabled', 'review', 'admin_name', 'telegram_notify'] as const
const SPAM = ['blocked_words', 'per_10_minutes', 'per_day', 'pending_limit'] as const
type Field = typeof MAIN[number] | typeof SPAM[number]
const form = reactive({ enabled: false, review: 'first' as Review, admin_name: 'name' as 'name' | 'site', telegram_notify: true, blocked_words: '', per_10_minutes: 3, per_day: 20, pending_limit: 200 })
const REVIEWS: { value: Review; label: string; note: string }[] = [
  { value: 'first', label: '第一次要審核（預設）', note: '核准時可以選擇讓這位訪客之後免審核。適合認識的人來留言的網站。' },
  { value: 'every', label: '每則都要審核', note: '不使用免審核，最嚴格。開放給陌生人留言的網站建議用這個。' },
  { value: 'none', label: '不審核，直接公開', note: '看到不適合的再刪除。含網址的留言仍然要審核。' },
]
const LIMITS = { per_10_minutes: [1, 100], per_day: [1, 1000], pending_limit: [10, 5000] } as const

function fill(fields: readonly Field[]) {
  if (saved.value) for (const field of fields) Object.assign(form, { [field]: saved.value[field] })
}
const changed = (fields: readonly Field[]) => saved.value !== undefined && fields.some(field => form[field] !== saved.value?.[field])
const valid = computed(() => (Object.keys(LIMITS) as (keyof typeof LIMITS)[]).every(field => {
  const value = form[field]
  return Number.isInteger(value) && value >= LIMITS[field][0] && value <= LIMITS[field][1]
}))

const saving = ref<'main' | 'spam'>()
const problems = reactive({ main: '', spam: '' })
async function save(card: 'main' | 'spam') {
  const fields: readonly Field[] = card === 'main' ? MAIN : SPAM
  if (saving.value || !changed(fields)) return
  const turnedOn = card === 'main' && form.enabled && !saved.value?.enabled
  saving.value = card
  problems[card] = ''
  try {
    saved.value = await saveCommentSettings(Object.fromEntries(fields.map(field => [field, form[field]])))
    fill(fields)
    toast.add({ severity: 'success', summary: turnedOn ? '已開放公開站留言' : '已儲存', life: 2500 })
  } catch (cause) {
    problems[card] = cause instanceof Error ? cause.message : '無法儲存。'
  } finally {
    saving.value = undefined
  }
}
function reset(card: 'main' | 'spam') {
  fill(card === 'main' ? MAIN : SPAM)
  problems[card] = ''
}
onMounted(async () => {
  try {
    saved.value = await loadCommentSettings()
    fill([...MAIN, ...SPAM])
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '無法載入留言設定。'
  }
})
</script>

<template>
  <section id="comments" class="card" aria-labelledby="comments-title">
    <div class="card-title-row">
      <h2 id="comments-title">留言</h2>
      <span v-if="saved" class="notice-state" :class="{ on: saved.enabled }">{{ saved.enabled ? '開放中' : '關閉' }}</span>
    </div>
    <Message v-if="error" severity="error" size="small">{{ error }}</Message>
    <form v-if="saved" class="site-form" @submit.prevent="save('main')">
      <label class="switch-row" for="comments-enabled">
        <ToggleSwitch v-model="form.enabled" input-id="comments-enabled" />
        <span>開放公開站留言</span>
      </label>
      <p class="note">關閉時，公開站完全不顯示留言區，已有的留言會保留。單篇文章或相簿可以在它的「公開」分頁關閉。</p>
      <fieldset class="field kinds">
        <legend>訪客留言的審核</legend>
        <label v-for="item in REVIEWS" :key="item.value" class="kind-option" :class="{ on: form.review === item.value }">
          <input v-model="form.review" type="radio" name="comment-review" :value="item.value">
          <span class="kind-text"><strong>{{ item.label }}</strong><span class="note">{{ item.note }}</span></span>
        </label>
      </fieldset>
      <fieldset class="field kinds">
        <legend>管理員留言與回覆時顯示</legend>
        <label class="kind-option" :class="{ on: form.admin_name === 'name' }">
          <input v-model="form.admin_name" type="radio" name="comment-admin-name" value="name">
          <span class="kind-text"><strong>管理員的名字</strong><span class="note">你會顯示「{{ saved.names.name }}」，並標「管理員」。</span></span>
        </label>
        <label class="kind-option" :class="{ on: form.admin_name === 'site' }">
          <input v-model="form.admin_name" type="radio" name="comment-admin-name" value="site">
          <span class="kind-text"><strong>網站名稱</strong><span class="note">顯示「{{ saved.names.site }}」，並標「管理員」，不露出名字。先前的回覆也會一起改。</span></span>
        </label>
      </fieldset>
      <label class="switch-row" for="comments-telegram">
        <ToggleSwitch v-model="form.telegram_notify" input-id="comments-telegram" />
        <span>有新留言時用 Telegram 通知管理員</span>
      </label>
      <p class="note">
        通知會附上留言內容，待審核的可以直接在 Telegram 按「核准」或「刪除」。和「通知」頁的開關是同一個。<template v-if="!saved.telegram_linked">你還沒有綁定 Telegram，所以不會收到。</template>
        <RouterLink :to="{ name: 'app-notifications' }">{{ saved.telegram_linked ? '通知設定' : '前往綁定' }}</RouterLink>
      </p>
      <p class="note">成員登入後留言一律免審核，會公開顯示他們的顯示名稱。訪客只填暱稱，網站不記錄 email，也不保存 IP。</p>
      <Message v-if="problems.main" severity="error" size="small">{{ problems.main }}</Message>
      <div class="form-actions">
        <Button type="submit" label="儲存" size="small" :loading="saving === 'main'" :disabled="!changed(MAIN)" />
        <Button type="button" label="還原" size="small" text severity="secondary" :disabled="!changed(MAIN) || !!saving" @click="reset('main')" />
        <RouterLink class="to-review" :to="{ name: 'app-comments' }">審核留言</RouterLink>
      </div>
    </form>
  </section>
  <section v-if="saved" id="comment-spam" class="card" aria-labelledby="spam-title">
    <h2 id="spam-title">防垃圾留言</h2>
    <form class="site-form" novalidate @submit.prevent="save('spam')">
      <p class="note">自動擋下機器人、重複的留言，以及超過 2 個網址的留言。含網址的留言一律要審核，免審核的訪客也一樣。成員不受這些限制。</p>
      <div class="field">
        <label for="comment-words">封鎖詞 <span class="optional">選填</span></label>
        <Textarea id="comment-words" v-model="form.blocked_words" rows="4" aria-describedby="comment-words-note" />
        <p id="comment-words-note" class="note">一行一個。內容或暱稱含有這些字的訪客留言不會收下。</p>
      </div>
      <div class="limits">
        <div class="field">
          <label for="comment-ten">每 10 分鐘最多幾則</label>
          <input id="comment-ten" v-model.number="form.per_10_minutes" type="number" min="1" max="100" class="number">
        </div>
        <div class="field">
          <label for="comment-day">每天最多幾則</label>
          <input id="comment-day" v-model.number="form.per_day" type="number" min="1" max="1000" class="number">
        </div>
      </div>
      <p class="note">以同一個 IP 計算。IP 只以加密後的值暫存，時間到就消失。</p>
      <div class="field">
        <label for="comment-pending">待審核上限</label>
        <input id="comment-pending" v-model.number="form.pending_limit" type="number" min="10" max="5000" class="number">
        <p class="note">達到上限時暫停接受訪客留言，審核後自動恢復。</p>
      </div>
      <p v-if="!valid" class="invalid" role="alert">請填整數：每 10 分鐘 1–100、每天 1–1000、待審核上限 10–5000。</p>
      <Message v-if="problems.spam" severity="error" size="small">{{ problems.spam }}</Message>
      <div class="form-actions">
        <Button type="submit" label="儲存" size="small" :loading="saving === 'spam'" :disabled="!changed(SPAM) || !valid" />
        <Button type="button" label="還原" size="small" text severity="secondary" :disabled="!changed(SPAM) || !!saving" @click="reset('spam')" />
      </div>
    </form>
  </section>
</template>

<style scoped src="./systemPages.css"></style>
<style scoped>
.kinds { display: grid; gap: var(--ui-space-2); margin: 0; padding: 0; border: 0; min-width: 0; }
.kinds legend { padding: 0 0 var(--ui-space-1); font-weight: 600; font-size: var(--ui-text-sm); }
.field .kind-option { font-weight: 400; }
.kind-option { display: flex; align-items: flex-start; gap: var(--ui-space-3); padding: var(--ui-space-2) var(--ui-space-3); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); cursor: pointer; }
.kind-option:hover { border-color: var(--ui-border-strong); }
.kind-option.on { border-color: var(--ui-accent); background: var(--ui-accent-soft); }
.kind-option input { flex: none; width: 1rem; height: 1rem; margin: .2rem 0 0; accent-color: var(--ui-accent); }
.kind-option:has(input:focus-visible) { outline: 2px solid var(--ui-accent); outline-offset: 2px; }
.kind-text { display: grid; gap: 2px; min-width: 0; overflow-wrap: anywhere; }
.limits { display: grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); gap: var(--ui-space-3); }
.number { box-sizing: border-box; width: 100%; min-height: 2.5rem; padding: 0 var(--ui-space-3); border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text); font: inherit; }
.invalid { margin: 0; color: var(--ui-danger); font-size: var(--ui-text-sm); font-weight: 600; }
.to-review { margin-left: auto; align-self: center; color: var(--ui-accent); font-size: var(--ui-text-sm); font-weight: 600; text-decoration: none; }
.to-review:hover { text-decoration: underline; }
.note a { color: var(--ui-accent); font-weight: 600; }
</style>
