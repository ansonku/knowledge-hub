<script setup lang="ts">
import { ref } from 'vue'
import { commentTime, fullTime, type CommentRow } from './comments'
import { markOf } from './public'

defineProps<{ comment: CommentRow; canReply: boolean; busy: boolean; moderator: boolean }>()
const emit = defineEmits<{ reply: []; delete: []; approve: []; moderate: [] }>()
const confirming = ref(false)
</script>

<template>
  <div class="comment" :class="{ admin: comment.badge === 'admin' }" :data-comment="comment.id">
    <span class="avatar" :class="`tone-${comment.color}`" aria-hidden="true">{{ markOf(comment.name) }}</span>
    <div class="main">
      <div class="head">
        <strong>{{ comment.name }}</strong>
        <span v-if="comment.badge" class="badge" :class="comment.badge">{{ comment.badge === 'admin' ? '管理員' : '成員' }}</span>
        <span v-if="comment.pending" class="badge pending">{{ comment.mine ? '審核中，只有你看得到' : '待審核，訪客看不到' }}</span>
        <time :datetime="comment.created_at" :title="fullTime(comment.created_at)">{{ commentTime(comment.created_at) }}</time>
      </div>
      <p v-if="comment.reply_to" class="to">{{ comment.reply_to.name === null ? '回覆已刪除的留言' : `回覆 @${comment.reply_to.name}` }}</p>
      <!-- Plain text on purpose: never v-html, and addresses are not made into links. -->
      <p class="text">{{ comment.text }}</p>
      <div v-if="confirming" class="actions" role="group" aria-label="確認刪除">
        <span>要刪除這則留言嗎？</span>
        <button type="button" class="danger" :disabled="busy" @click="emit('delete')">刪除</button>
        <button type="button" :disabled="busy" @click="confirming = false">取消</button>
      </div>
      <div v-else-if="moderator && comment.pending" class="actions">
        <button type="button" :disabled="busy" @click="emit('approve')">核准</button>
        <button v-if="canReply" type="button" :disabled="busy" @click="emit('reply')">核准並回覆</button>
        <button type="button" class="danger" :disabled="busy" @click="emit('moderate')">刪除</button>
      </div>
      <div v-else-if="(canReply && !comment.pending) || comment.mine || moderator" class="actions">
        <button v-if="canReply && !comment.pending" type="button" :aria-label="`回覆 ${comment.name}`" @click="emit('reply')">回覆</button>
        <button v-if="comment.mine" type="button" class="danger" @click="confirming = true">刪除我的留言</button>
        <!-- An admin can undo this one, so it does not ask first. -->
        <button v-else-if="moderator" type="button" class="danger" :aria-label="`刪除 ${comment.name} 的留言`" :disabled="busy" @click="emit('moderate')">刪除</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.comment { display: flex; gap: var(--ui-space-3); min-width: 0; }
p { margin: 0; }
.avatar { flex: none; display: grid; place-items: center; width: 2.25rem; height: 2.25rem; border-radius: 50%; font-weight: 700; background: var(--ui-col-blue-bg); color: var(--ui-col-blue-fg); }
.tone-1 { background: var(--ui-col-teal-bg); color: var(--ui-col-teal-fg); }
.tone-2 { background: var(--ui-col-amber-bg); color: var(--ui-col-amber-fg); }
.tone-3 { background: var(--ui-col-purple-bg); color: var(--ui-col-purple-fg); }
.tone-4 { background: var(--ui-col-green-bg); color: var(--ui-col-green-fg); }
.tone-5 { background: var(--ui-col-gray-bg); color: var(--ui-col-gray-fg); }
.main { flex: 1; min-width: 0; display: grid; gap: .25rem; }
.head { display: flex; flex-wrap: wrap; align-items: center; gap: .25rem .5rem; }
.head strong { overflow-wrap: anywhere; }
time { color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.badge { padding: 1px .5rem; border-radius: var(--ui-radius-pill); background: var(--ui-accent-selected); color: var(--ui-accent-on-soft); font-size: var(--ui-text-xs); font-weight: 600; }
.badge.admin { background: var(--ui-accent); color: var(--ui-bg-surface); }
.badge.pending { background: var(--ui-lagging-bg); color: var(--ui-lagging-text); }
.to { color: var(--ui-accent-on-soft); font-size: var(--ui-text-sm); font-weight: 600; overflow-wrap: anywhere; }
.text { color: var(--ui-text-reading-color); font-size: .9375rem; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: 0 var(--ui-space-4); color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.actions button { min-height: 2.25rem; padding: 0; border: 0; background: none; color: var(--ui-accent); font: inherit; font-weight: 600; cursor: pointer; }
.actions button:hover { text-decoration: underline; }
.actions .danger { color: var(--ui-danger); }
@media (max-width: 560px) { .actions button { min-height: var(--ui-target); } }
</style>
