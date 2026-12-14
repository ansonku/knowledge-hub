<script setup lang="ts">
// One question in the notebook. Editors and Admins change it here; a Viewer only ticks 學會了.
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import UiIcon from '../components/UiIcon.vue'
import LearnedCheck from './LearnedCheck.vue'
import type { MistakeItem } from './mistakes'
import QuestionFields from './QuestionFields.vue'
import QuestionPhoto from './QuestionPhoto.vue'
import StarRating from './StarRating.vue'

const props = defineProps<{
  item: MistakeItem; editable: boolean
  /** Why a question cannot move right now, or '' when it can. */
  fixed: string; last: boolean
}>()
const emit = defineEmits<{
  change: [part: { stars: number } | { reason: string }]; learned: [value: boolean]; noted: [item: MistakeItem]
  open: []; move: [by: -1 | 1]; remove: []
}>()

const name = computed(() => `第 ${props.item.number} 題`)
</script>

<template>
  <article class="card" :aria-labelledby="`q-${item.id}`">
    <button type="button" class="photo" :aria-label="`放大${name}的照片`" @click="emit('open')">
      <QuestionPhoto :item="item" />
    </button>
    <div class="body">
      <div class="head">
        <h2 :id="`q-${item.id}`">{{ name }}</h2>
        <LearnedCheck :learned="item.learned" :label="`${name}學會了`" @change="value => emit('learned', value)" />
        <div v-if="editable" class="tools">
          <button type="button" class="tool" :aria-label="`${name}往上移`" :title="fixed || '往上移'" :disabled="Boolean(fixed) || item.number === 1" @click="emit('move', -1)">
            <UiIcon name="arrowUp" :size="18" />
          </button>
          <button type="button" class="tool" :aria-label="`${name}往下移`" :title="fixed || '往下移'" :disabled="Boolean(fixed) || last" @click="emit('move', 1)">
            <UiIcon name="arrowDown" :size="18" />
          </button>
          <button type="button" class="tool remove" :aria-label="`移除${name}`" title="移除這題" @click="emit('remove')">
            <UiIcon name="trash" :size="18" />
          </button>
        </div>
      </div>
      <StarRating :model-value="item.stars" :label="`${name}的重要性`" :editable="editable" @update:model-value="stars => emit('change', { stars })" />
      <QuestionFields :item="item" :editable="editable" @reason="reason => emit('change', { reason })" @noted="saved => emit('noted', saved)" />
      <div><h3>AI 分析</h3><p class="muted">還沒有分析</p></div>
      <RouterLink :to="{ name: 'app-question', params: { id: item.document, item: item.id } }" class="open" :aria-label="`打開${name}`">打開這題</RouterLink>
    </div>
  </article>
</template>

<style scoped>
.card { scroll-margin-top: calc(var(--ui-topbar-height) + var(--ui-space-3)); display: flex; flex-wrap: wrap; align-items: flex-start; gap: var(--ui-space-5); padding: var(--ui-space-5); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); }
.photo { flex: 1 1 20rem; min-width: 0; display: grid; justify-items: center; padding: 0; overflow: hidden; border: 1px solid var(--ui-border-subtle); border-radius: var(--ui-radius-md); background: var(--ui-bg-muted); cursor: zoom-in; }
.body { flex: 1 1 19rem; min-width: 0; display: grid; gap: var(--ui-space-3); }
.head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2); }
h2 { flex: 1; white-space: nowrap; margin: 0; font-size: 1.125rem; }
h3 { margin: 0 0 var(--ui-space-1); font-size: var(--ui-text-sm); font-weight: 600; }
p { margin: 0; line-height: 1.7; overflow-wrap: anywhere; }
.muted { color: var(--ui-text-muted); }
.open { justify-self: start; display: inline-flex; align-items: center; min-height: 2.5rem; padding: 0 var(--ui-space-4); border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); color: var(--ui-text-secondary); font-weight: 500; text-decoration: none; }
.open:hover { background: var(--ui-bg-subtle); }
.tools { display: flex; margin-right: -.625rem; }
.tool { display: grid; place-items: center; width: 2.5rem; height: var(--ui-target); padding: 0; border: 0; border-radius: var(--ui-radius-md); background: transparent; color: var(--ui-text-muted); cursor: pointer; }
.tool:hover:not(:disabled) { background: var(--ui-bg-muted); color: var(--ui-text); }
.tool.remove:hover { background: var(--ui-danger-bg); color: var(--ui-danger); }
.tool:disabled { opacity: .35; cursor: default; }
@media (max-width: 640px) {
  .card { gap: var(--ui-space-4); padding: var(--ui-space-4); }
  .photo, .body { flex-basis: 100%; }
  .open { min-height: var(--ui-target); }
}
</style>
