<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useId } from 'vue'
import { approveAndReply, FormToken, saveName, savedName, sendComment, sendErrors, type CommentPage, type SentComment } from './comments'

const props = defineProps<{
  documentId: string
  me: CommentPage['me']
  review: boolean
  /** Answering this comment. */
  answer?: { id: string; name: string; pending?: boolean }
}>()
const emit = defineEmits<{ sent: [result: SentComment]; cancel: [] }>()

const MAX_TEXT = 500
const id = useId()
const text = ref('')
const name = ref(savedName())
const subject = ref('')
const sending = ref(false)
const errors = ref<ReturnType<typeof sendErrors>>({})
const textField = ref<HTMLTextAreaElement>()
const nameField = ref<HTMLInputElement>()
const token = new FormToken(props.documentId)

const hint = computed(() => props.answer?.pending ? '這則還沒公開。送出後會先核准它，再公開你的回覆。' : props.me
  ? `會以「${props.me.name}」公開顯示，並標「${props.me.badge === 'admin' ? '管理員' : '成員'}」。`
  : props.review ? '管理員確認後才會公開。' : '送出後直接公開；含有網址時要等管理員確認。')

/** Visitors only. A failure here shows up when sending, which asks again. */
function prepare() {
  if (!props.me) void token.prepare().catch(() => undefined)
}
async function send() {
  if (sending.value) return
  errors.value = {}
  if (!props.me && !name.value.trim()) errors.value.name = '請先填暱稱。'
  if (!text.value.trim()) errors.value.text = '請先寫留言內容。'
  if (!errors.value.name && !errors.value.text) {
    sending.value = true
    try {
      const result = props.answer?.pending ? await approveAndReply(props.answer.id, text.value) : await sendComment(props.documentId,
        { text: text.value, name: name.value, reply_to: props.answer?.id, subject: subject.value }, props.me ? undefined : token)
      if (!props.me) saveName(name.value.trim())
      text.value = ''
      emit('sent', result)
      return
    } catch (cause) {
      errors.value = sendErrors(cause)
    } finally {
      sending.value = false
    }
  }
  await nextTick()
  if (errors.value.name) nameField.value?.focus()
  else if (errors.value.text) textField.value?.focus()
}
onMounted(() => {
  if (!props.answer) return
  const field = props.me || name.value ? textField.value : nameField.value
  field?.focus({ preventScroll: true })
  field?.scrollIntoView({ block: 'center' })
})
</script>

<template>
  <form class="comment-form" :aria-label="answer ? `回覆 ${answer.name}` : '寫留言'" novalidate @submit.prevent="send" @focusin.once="prepare">
    <p v-if="answer" class="answering">回覆 @{{ answer.name }}</p>
    <div v-if="!me" class="field name">
      <label :for="`${id}-name`">暱稱</label>
      <input :id="`${id}-name`" ref="nameField" v-model="name" type="text" maxlength="20" autocomplete="nickname" placeholder="怎麼稱呼你"
        :aria-invalid="Boolean(errors.name)" :aria-describedby="errors.name ? `${id}-name-error` : undefined">
      <p v-if="errors.name" :id="`${id}-name-error`" class="error" role="alert">{{ errors.name }}</p>
    </div>
    <div class="field">
      <label :for="`${id}-text`">{{ answer ? '回覆內容' : '留言' }}</label>
      <textarea :id="`${id}-text`" ref="textField" v-model="text" :maxlength="MAX_TEXT" rows="3" placeholder="寫下你想說的話"
        :aria-invalid="Boolean(errors.text)" :aria-describedby="`${id}-hint${errors.text ? ` ${id}-text-error` : ''}`" />
      <p v-if="errors.text" :id="`${id}-text-error`" class="error" role="alert">{{ errors.text }}</p>
    </div>
    <!-- People never see this one; a program that fills in every field gives itself away. -->
    <div class="trap" aria-hidden="true">
      <label :for="`${id}-subject`">這一格請留空</label>
      <input :id="`${id}-subject`" v-model="subject" type="text" tabindex="-1" autocomplete="off">
    </div>
    <p v-if="errors.detail" class="error" role="alert">{{ errors.detail }}</p>
    <div class="foot">
      <p :id="`${id}-hint`" class="hint">{{ hint }}<span class="count">{{ text.length }} / {{ MAX_TEXT }}</span></p>
      <div class="buttons">
        <button v-if="answer" type="button" class="secondary" :disabled="sending" @click="emit('cancel')">取消</button>
        <button type="submit" class="primary" :disabled="sending">{{ sending ? '送出中…' : answer?.pending ? '核准並送出' : answer ? '送出回覆' : '送出留言' }}</button>
      </div>
    </div>
  </form>
</template>

<style scoped>
.comment-form { position: relative; display: grid; gap: var(--ui-space-3); padding: var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-subtle); }
p { margin: 0; }
.answering { color: var(--ui-text-secondary); font-weight: 600; overflow-wrap: anywhere; }
.field { display: grid; gap: .375rem; }
.field.name { max-width: 18rem; }
label { color: var(--ui-text-secondary); font-weight: 600; }
input, textarea { box-sizing: border-box; width: 100%; padding: .625rem .75rem; border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text); font: inherit; }
input { min-height: var(--ui-target); }
textarea { min-height: 5.5rem; line-height: 1.6; resize: vertical; }
input::placeholder, textarea::placeholder { color: var(--ui-text-muted); }
input:focus-visible, textarea:focus-visible { border-color: var(--ui-accent); }
[aria-invalid='true'] { border-color: var(--ui-danger); }
.trap { position: absolute; left: -10000px; width: 1px; height: 1px; overflow: hidden; }
.error { color: var(--ui-danger); font-size: var(--ui-text-sm); font-weight: 600; }
.foot { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--ui-space-3); }
.hint { flex: 1 1 14rem; color: var(--ui-text-muted); font-size: var(--ui-text-sm); line-height: 1.6; }
.count { margin-left: .75em; white-space: nowrap; font-variant-numeric: tabular-nums; }
.buttons { display: flex; gap: var(--ui-space-2); }
.buttons button { min-height: 2.5rem; padding: 0 1.125rem; border-radius: var(--ui-radius-md); font: inherit; font-weight: 600; cursor: pointer; }
.primary { border: 1px solid var(--ui-accent); background: var(--ui-accent); color: var(--ui-bg-surface); }
.primary:hover:not(:disabled) { background: var(--ui-accent-hover); }
.secondary { border: 1px solid var(--ui-border-strong); background: var(--ui-bg-surface); color: var(--ui-text-secondary); }
button:disabled { opacity: .6; cursor: progress; }
@media (max-width: 560px) {
  /* 16px keeps iOS from zooming in on the field. */
  input, textarea { font-size: 1rem; }
  .buttons { flex: 1 1 100%; }
  .buttons button { flex: 1; min-height: var(--ui-target); }
}
</style>
