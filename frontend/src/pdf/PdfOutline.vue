<script setup lang="ts">
// The table of contents inside a PDF. Long ones open a level at a time.
import { ref } from 'vue'
import UiIcon from '../app/components/UiIcon.vue'

export type OutlineItem = { title: string; dest: string | unknown[] | null; items: OutlineItem[] }
const props = defineProps<{ items: OutlineItem[] }>()
defineEmits<{ go: [dest: NonNullable<OutlineItem['dest']>] }>()
const open = ref(new Set<number>(props.items.length === 1 ? [0] : []))
function toggle(index: number) {
  if (!open.value.delete(index)) open.value.add(index)
}
</script>

<template>
  <ul>
    <li v-for="(item, index) in items" :key="index">
      <div class="row">
        <button v-if="item.items.length" type="button" class="fold" :class="{ open: open.has(index) }" :aria-expanded="open.has(index)"
          :aria-label="`${open.has(index) ? '收合' : '展開'}「${item.title}」`" @click="toggle(index)">
          <UiIcon name="chevronRight" :size="14" />
        </button>
        <span v-else class="fold" />
        <button type="button" class="entry" :disabled="!item.dest" @click="item.dest && $emit('go', item.dest)">{{ item.title }}</button>
      </div>
      <PdfOutline v-if="item.items.length && open.has(index)" :items="item.items" @go="$emit('go', $event)" />
    </li>
  </ul>
</template>

<style scoped>
ul { margin: 0; padding: 0; list-style: none; }
ul ul { padding-left: .875rem; }
.row { display: flex; align-items: flex-start; }
.fold { flex: none; display: grid; place-items: center; width: 1.5rem; height: 1.75rem; padding: 0; border: 0; background: none; color: var(--ui-text-muted); }
button.fold { cursor: pointer; }
.fold.open :deep(svg) { transform: rotate(90deg); }
.entry { flex: 1; min-width: 0; padding: .25rem .375rem; border: 0; border-radius: var(--ui-radius-sm); background: none; color: var(--ui-text-secondary); font: inherit; font-size: var(--ui-text-sm); line-height: 1.4; text-align: left; overflow-wrap: anywhere; cursor: pointer; }
.entry:hover:not(:disabled) { background: var(--ui-bg-muted); color: var(--ui-text); }
.entry:disabled { cursor: default; }
</style>
