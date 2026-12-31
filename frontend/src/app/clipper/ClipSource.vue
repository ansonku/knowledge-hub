<script setup lang="ts">
// Where a clipped article came from, under its title.
import UiIcon from '../components/UiIcon.vue'
import type { DocumentDetails } from '../composables/useDocument'
import { day } from '../linkbooks/connections'

defineProps<{ source: NonNullable<DocumentDetails['clipped']> }>()
</script>

<template>
  <p class="source">
    <span>來源：<a :href="source.url" target="_blank" rel="noopener noreferrer" :title="source.url">{{ source.site }}<UiIcon name="external" :size="13" /></a></span>
    <span v-if="source.author">作者：{{ source.author }}</span>
    <span v-if="source.published_on">{{ day(`${source.published_on}T00:00:00`) }} 發布</span>
    <span>{{ day(source.clipped_at) }} 收藏</span>
  </p>
</template>

<style scoped>
.source { display: flex; flex-wrap: wrap; gap: var(--ui-space-1) var(--ui-space-4); margin: var(--ui-space-2) 0 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); overflow-wrap: anywhere; }
a { display: inline-flex; align-items: center; gap: 4px; color: var(--ui-accent); font-weight: 600; }
</style>
