<script setup lang="ts">
// The comments under a public article or album. Loaded when the reader comes near, so the article is not held up;
// the section stays empty while the site has comments off.
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import CommentForm from './CommentForm.vue'
import CommentItem from './CommentItem.vue'
import { actionSummary, actOnComments, undoAction, undoSummary, type CommentAction } from '../app/admin/comments'
import { useAttention } from '../stores/attention'
import { deleteOwnComment, fetchComments, type CommentPage, type CommentRow, type CommentThread, type SentComment } from './comments'

const props = defineProps<{ documentId: string; album: boolean; portal?: boolean }>()
const attention = useAttention()
const root = ref<HTMLElement>()
const heading = ref<HTMLElement>()
const page = ref<CommentPage>()
const threads = ref<CommentThread[]>([])
const total = ref(0)
const loadedPages = ref(0)
const loading = ref(false)
const failed = ref(false)
const busy = ref(false)
/** The thread being answered and the comment in it. */
const answering = ref<{ thread: string; id: string; name: string; pending: boolean }>()
const notice = ref<{ at: string; text: string; bad?: boolean; undo?: string | null }>()

const shown = computed(() => page.value && (page.value.open || threads.value.length > 0))

async function load(next = 1) {
  if (loading.value) return
  loading.value = true
  failed.value = false
  try {
    const result = await fetchComments(props.documentId, next)
    if (!result.enabled) return
    // Comments added meanwhile push older ones onto the next page: skip the ones already here.
    const known = new Set(next === 1 ? [] : threads.value.map(thread => thread.id))
    threads.value = [...(next === 1 ? [] : threads.value), ...result.threads.filter(thread => !known.has(thread.id))]
    page.value = result
    total.value = result.total
    loadedPages.value = next
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

/** After an admin changed something. The change is made even when reading it back fails. */
const refresh = () => reload().catch(() => { failed.value = true })
/** All the pages shown so far again. */
async function reload() {
  const count = Math.max(1, loadedPages.value)
  const rows: CommentThread[] = []
  for (let next = 1; next <= count; next++) {
    const result = await fetchComments(props.documentId, next)
    if (!result.enabled) { page.value = undefined; return }
    rows.push(...result.threads.filter(thread => !rows.some(row => row.id === thread.id)))
    page.value = result
    total.value = result.total
    loadedPages.value = next
    if (!result.more) break
  }
  threads.value = rows
}

let observer: IntersectionObserver | undefined
onMounted(async () => {
  if (window.location.hash === '#comments') {
    await load()
    await nextTick()
    root.value?.scrollIntoView()
    return
  }
  observer = new IntersectionObserver(entries => {
    if (!entries.some(entry => entry.isIntersecting)) return
    observer?.disconnect()
    void load()
  }, { rootMargin: '600px 0px' })
  if (root.value) observer.observe(root.value)
})
onBeforeUnmount(() => observer?.disconnect())

function answer(thread: string, comment: CommentRow) {
  notice.value = undefined
  answering.value = { thread, id: comment.id, name: comment.name, pending: comment.pending }
}
async function sent({ comment, parent }: SentComment) {
  if (answering.value?.pending) {
    const { name } = answering.value
    attention.pendingComments = Math.max(0, attention.pendingComments - 1)
    await refresh()
    answering.value = undefined
    notice.value = { at: parent ?? '', text: `已核准「${name}」的留言，並公開你的回覆。` }
    return
  }
  if (parent) threads.value.find(thread => thread.id === parent)?.replies.push(comment)
  else threads.value.unshift({ ...comment, replies: [] })
  if (!comment.pending) total.value++
  const waiting = page.value?.review ? '已送出，管理員確認後就會公開。' : '留言含有網址，管理員確認後才會公開。'
  notice.value = { at: parent ?? '', text: comment.pending ? waiting : parent ? '回覆已公開。' : '留言已公開。' }
  answering.value = undefined
}

// ---- For admins ----
async function moderate(action: CommentAction, comment: CommentRow) {
  if (busy.value) return
  busy.value = true
  notice.value = undefined
  if (answering.value?.id === comment.id) answering.value = undefined
  try {
    const result = await actOnComments(action, [comment.id])
    attention.pendingComments = result.counts.pending
    await refresh()
    notice.value = { at: '', text: actionSummary(action, result, comment.name), undo: result.undo }
  } catch (cause) {
    notice.value = { at: '', text: cause instanceof Error ? cause.message : '無法完成操作。', bad: true }
  } finally {
    busy.value = false
  }
}
async function undo(code: string) {
  if (busy.value) return
  busy.value = true
  try {
    const result = await undoAction(code)
    attention.pendingComments = result.counts.pending
    await refresh()
    notice.value = { at: '', text: undoSummary(result) }
  } catch (cause) {
    notice.value = { at: '', text: cause instanceof Error ? cause.message : '無法復原。', bad: true }
  } finally {
    busy.value = false
  }
}

async function remove(thread: CommentThread, comment: CommentRow) {
  if (busy.value) return
  busy.value = true
  notice.value = undefined
  try {
    await deleteOwnComment(comment.id)
    if (!comment.pending) total.value--
    if (answering.value?.id === comment.id) answering.value = undefined
    if (thread.id === comment.id) {
      threads.value = threads.value.flatMap(item => item.id !== thread.id ? [item]
        : item.replies.length ? [{ id: item.id, deleted: true as const, replies: item.replies }] : [])
    } else {
      thread.replies = thread.replies.filter(reply => reply.id !== comment.id)
        .map(reply => reply.reply_to?.id === comment.id ? { ...reply, reply_to: { id: null, name: null } } : reply)
      if (thread.deleted && !thread.replies.length) threads.value = threads.value.filter(item => item.id !== thread.id)
    }
    notice.value = { at: '', text: '已刪除你的留言。' }
    await nextTick()
    heading.value?.focus()
  } catch {
    notice.value = { at: thread.id, text: '暫時無法刪除，請稍後再試。', bad: true }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section id="comments" ref="root" class="comments" :class="{ shown }" :aria-labelledby="shown ? 'comments-title' : undefined">
    <template v-if="page && shown">
      <h2 id="comments-title" ref="heading" tabindex="-1">留言 <span class="total">{{ total }} 則</span><span v-if="page.waiting" class="waiting">{{ page.waiting }} 則待審核</span></h2>
      <p v-if="portal" class="public-note">這裡的留言會公開顯示在公開站，沒有登入的訪客也看得到。</p>
      <CommentForm v-if="page.open" :document-id="documentId" :me="page.me" :review="page.review" @sent="sent" />
      <p v-else class="closed">這{{ album ? '本相簿' : '篇文章' }}已關閉留言，先前的留言仍會顯示。</p>
      <p v-if="notice && !notice.at" class="notice" :class="{ bad: notice.bad, sticky: notice.undo }" role="status">{{ notice.text }}
        <button v-if="notice.undo" type="button" :disabled="busy" @click="undo(notice.undo)">復原</button></p>

      <ol v-if="threads.length" class="threads">
        <li v-for="thread in threads" :key="thread.id" class="thread">
          <p v-if="thread.deleted" class="deleted">此留言已刪除</p>
          <CommentItem v-else :comment="thread" :can-reply="page.open" :busy="busy" :moderator="page.moderator"
            @approve="moderate('approve_trust', thread)" @moderate="moderate('delete', thread)" @reply="answer(thread.id, thread)" @delete="remove(thread, thread)" />
          <ol v-if="thread.replies.length" class="replies">
            <li v-for="reply in thread.replies" :key="reply.id" :class="{ admin: reply.badge === 'admin' }">
              <CommentItem :comment="reply" :can-reply="page.open" :busy="busy" :moderator="page.moderator"
                @approve="moderate('approve_trust', reply)" @moderate="moderate('delete', reply)" @reply="answer(thread.id, reply)" @delete="remove(thread, reply)" />
            </li>
          </ol>
          <p v-if="notice?.at === thread.id" class="notice inner" :class="{ bad: notice.bad }" role="status">{{ notice.text }}</p>
          <CommentForm v-if="page.open && answering?.thread === thread.id" :key="answering.id" class="inner" :document-id="documentId"
            :me="page.me" :review="page.review" :answer="answering" @sent="sent" @cancel="answering = undefined" />
        </li>
      </ol>
      <p v-else class="empty">還沒有留言，來留第一則吧。</p>
      <button v-if="page.more && !failed" type="button" class="more" :disabled="loading" @click="load(loadedPages + 1)">{{ loading ? '載入中…' : '載入更多留言' }}</button>
    </template>
    <p v-if="failed" class="failed" role="alert">暫時無法載入留言。<button type="button" @click="load(loadedPages + 1)">重試</button></p>
  </section>
</template>

<style scoped>
/* Keeps the last line of the article in view when linked to, under the sticky bar. */
.comments { min-height: 1px; scroll-margin-top: 5rem; max-width: 48rem; }
.comments.shown { display: grid; gap: var(--ui-space-4); margin-top: var(--ui-space-7); padding-top: var(--ui-space-5); border-top: 1px solid var(--ui-border-subtle); }
p { margin: 0; }
h2 { margin: 0; font-size: 1.375rem; line-height: 1.35; }
h2:focus { outline: none; box-shadow: none; }
.total { color: var(--ui-text-muted); font-size: .9375rem; font-weight: 400; }
.public-note { color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.closed { padding: var(--ui-space-3) var(--ui-space-4); border-radius: var(--ui-radius-md); background: var(--ui-bg-muted); color: var(--ui-text-secondary); }
.notice { padding: var(--ui-space-3) var(--ui-space-4); border-radius: var(--ui-radius-md); background: var(--ui-public-bg); color: var(--ui-public-text); font-weight: 600; }
.waiting { margin-left: var(--ui-space-3); padding: 2px .625rem; border-radius: var(--ui-radius-pill); background: var(--ui-lagging-bg); color: var(--ui-lagging-text); font-size: var(--ui-text-sm); font-weight: 600; vertical-align: middle; }
.notice button { margin-left: var(--ui-space-3); min-height: 2rem; padding: 0 .75rem; border: 1px solid currentcolor; border-radius: var(--ui-radius-md); background: transparent; color: inherit; font: inherit; font-size: var(--ui-text-sm); cursor: pointer; }
/* Within reach wherever in the list the admin pressed the button. */
.notice.sticky { position: sticky; bottom: var(--ui-space-4); z-index: 2; order: 1; box-shadow: 0 6px 16px rgb(16 24 40 / .16); }
.notice.bad { background: var(--ui-danger-bg); color: var(--ui-danger); }
ol { list-style: none; margin: 0; padding: 0; }
.thread { display: grid; gap: var(--ui-space-3); padding: 1.125rem 0; border-top: 1px solid var(--ui-border-subtle); }
.threads > .thread:first-child { border-top: 0; padding-top: 0; }
.replies, .inner { margin-left: 3rem; }
.replies { display: grid; gap: var(--ui-space-2); }
.replies > li { padding: .875rem; border-radius: .625rem; background: var(--ui-bg-subtle); }
.replies > li.admin { background: var(--ui-accent-soft); }
.deleted, .empty { color: var(--ui-text-muted); }
.more { justify-self: start; min-height: 2.5rem; padding: 0 1rem; border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text-secondary); font: inherit; font-weight: 600; cursor: pointer; }
.more:hover:not(:disabled) { border-color: var(--ui-text-muted); color: var(--ui-text); }
.failed { margin-top: var(--ui-space-5); color: var(--ui-text-muted); }
.failed button { margin-left: .5rem; padding: 0; border: 0; background: none; color: var(--ui-accent); font: inherit; font-weight: 600; cursor: pointer; }
@media (max-width: 560px) { .replies, .inner { margin-left: 1rem; } }
</style>
