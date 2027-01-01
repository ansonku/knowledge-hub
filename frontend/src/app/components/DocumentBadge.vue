<script setup lang="ts">
// The small mark in front of a document in lists: its format, or that it is a mistake notebook or a link book.
import { computed } from 'vue'
import { badgeOf, type Format, type Presentation } from '../types'
import UiIcon from './UiIcon.vue'

const props = defineProps<{ document: { format: Format; presentation?: Presentation }; small?: boolean }>()
const badge = computed(() => badgeOf(props.document))
</script>

<template>
  <span class="format" :class="[badge.kind, { small }]" :title="badge.title">
    <template v-if="badge.icon"><UiIcon :name="badge.icon" :size="small ? 15 : 17" /><span class="ui-visually-hidden">{{ badge.text }}</span></template>
    <template v-else>{{ badge.text }}</template>
  </span>
</template>

<style scoped>
.format { flex: none; display: grid; place-items: center; min-width: 2.25rem; height: 2rem; padding: 0 .25rem; box-sizing: border-box; border-radius: var(--ui-radius-md); font-size: .65625rem; font-weight: 700; letter-spacing: .02em; }
.format.small { height: 1.75rem; border-radius: var(--ui-radius-sm); }
.format.md { background: var(--ui-accent-selected); color: var(--ui-accent-on-soft); }
.format.pdf { background: var(--ui-format-pdf-bg); color: var(--ui-format-pdf-text); }
.format.html { background: var(--ui-format-html-bg); color: var(--ui-format-html-text); }
.format.mistakes { background: var(--ui-col-amber-bg); color: var(--ui-col-amber-fg); }
.format.links { background: var(--ui-col-teal-bg); color: var(--ui-col-teal-fg); }
</style>
