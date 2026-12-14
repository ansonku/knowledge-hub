<script setup lang="ts">
// One question in the notebook. Editors and Admins change it here; a Viewer only ticks 學會了.
import { computed } from 'vue'
import { useMistakes } from '../../stores/mistakes'
import UiIcon from '../components/UiIcon.vue'
import { photoSources, type MistakeItem } from './mistakes'
import NoteField from './NoteField.vue'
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
const mistakes = useMistakes()

const name = computed(() => `第 ${props.item.number} 題`)
</script>

<template>
  <article class="card" :aria-labelledby="`q-${item.id}`">
    <button type="button" class="photo" :aria-label="`放大${name}的照片`" @click="emit('open')">
      <img :src="item.image.width > 480 ? item.image.thumb : item.image.url" :srcset="photoSources(item.image)" sizes="(max-width: 800px) 92vw, 600px"
        :width="item.image.width" :height="item.image.height" :alt="`${name}的照片`" loading="lazy" decoding="async">
    </button>
    <div class="body">
      <div class="head">
        <h2 :id="`q-${item.id}`">{{ name }}</h2>
        <label class="learned">
          <input type="checkbox" :checked="item.learned" @change="emit('learned', ($event.target as HTMLInputElement).checked)">學會了
        </label>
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
      <template v-if="editable">
        <div class="reason">
          <label :for="`why-${item.id}`">為什麼錯</label>
          <select :id="`why-${item.id}`" :value="item.reason" @change="emit('change', { reason: ($event.target as HTMLSelectElement).value })">
            <option value="">還沒選</option>
            <option v-for="reason in mistakes.reasons" :key="reason.value" :value="reason.value">{{ reason.label }}</option>
          </select>
        </div>
        <NoteField :item="item" @saved="saved => emit('noted', saved)" />
      </template>
      <template v-else>
        <div><h3>為什麼錯</h3><p :class="{ muted: !item.reason }">{{ mistakes.reasonLabel(item.reason) || '還沒選' }}</p></div>
        <div><h3>筆記</h3><p class="text" :class="{ muted: !item.note }">{{ item.note || '還沒寫' }}</p></div>
      </template>
      <div><h3>AI 分析</h3><p class="muted">還沒有分析</p></div>
    </div>
  </article>
</template>

<style scoped>
.card { display: flex; flex-wrap: wrap; align-items: flex-start; gap: var(--ui-space-5); padding: var(--ui-space-5); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); }
.photo { flex: 1 1 20rem; min-width: 0; display: grid; place-items: center; padding: 0; overflow: hidden; border: 1px solid var(--ui-border-subtle); border-radius: var(--ui-radius-md); background: var(--ui-bg-muted); cursor: zoom-in; }
.photo img { display: block; max-width: 100%; width: auto; height: auto; max-height: 36rem; }
.body { flex: 1 1 19rem; min-width: 0; display: grid; gap: var(--ui-space-3); }
.head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2); }
h2 { flex: 1; white-space: nowrap; margin: 0; font-size: 1.125rem; }
h3 { margin: 0 0 var(--ui-space-1); font-size: var(--ui-text-sm); font-weight: 600; }
p { margin: 0; line-height: 1.7; overflow-wrap: anywhere; }
.text { white-space: pre-wrap; }
.muted { color: var(--ui-text-muted); }
.learned { display: inline-flex; align-items: center; gap: var(--ui-space-2); min-height: var(--ui-target); cursor: pointer; }
.learned input { width: 1.25rem; height: 1.25rem; margin: 0; accent-color: var(--ui-public-text); cursor: pointer; }
.tools { display: flex; margin-right: -.625rem; }
.tool { display: grid; place-items: center; width: 2.5rem; height: var(--ui-target); padding: 0; border: 0; border-radius: var(--ui-radius-md); background: transparent; color: var(--ui-text-muted); cursor: pointer; }
.tool:hover:not(:disabled) { background: var(--ui-bg-muted); color: var(--ui-text); }
.tool.remove:hover { background: var(--ui-danger-bg); color: var(--ui-danger); }
.tool:disabled { opacity: .35; cursor: default; }
.reason { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-1) var(--ui-space-3); }
.reason label { font-size: var(--ui-text-sm); font-weight: 600; }
select { flex: 0 1 12rem; min-height: 2.5rem; padding: 0 var(--ui-space-3); border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text); font: inherit; }
@media (max-width: 640px) {
  .card { gap: var(--ui-space-4); padding: var(--ui-space-4); }
  .photo, .body { flex-basis: 100%; }
  select { min-height: var(--ui-target); font-size: 1rem; }
}
</style>
