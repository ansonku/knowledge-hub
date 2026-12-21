<script setup lang="ts">
import UiIcon from '../components/UiIcon.vue'
import { longDateTime } from '../types'
import { moment, safeUrl, type LinkItem } from './links'

defineProps<{ item: LinkItem; statusLabel?: string; found?: boolean }>()
defineEmits<{ star: []; edit: [] }>()
</script>

<template>
  <li class="link" :class="{ found }" :data-link="item.id">
    <button type="button" class="star" :class="{ on: item.starred }" :aria-pressed="item.starred" :aria-label="`星號：${item.title}`" @click="$emit('star')">
      <UiIcon name="star" :size="20" :filled="item.starred" />
    </button>
    <div class="text">
      <a :href="safeUrl(item.url)" target="_blank" rel="noopener noreferrer" class="title">{{ item.title }}<UiIcon name="external" :size="14" /><span class="ui-visually-hidden">（在新分頁打開）</span></a>
      <span v-if="statusLabel" class="status">{{ statusLabel }}</span>
      <p v-if="item.purpose" class="purpose">{{ item.purpose }}</p>
      <p v-if="item.connection" class="by">由「{{ item.connection.name }}」更新</p>
    </div>
    <p class="times">
      <time :datetime="item.updated_at" :title="longDateTime(item.updated_at)">更新 {{ moment(item.updated_at) }}</time>
      <time class="added" :datetime="item.created_at" :title="longDateTime(item.created_at)">加入 {{ moment(item.created_at) }}</time>
    </p>
    <button type="button" class="edit" :aria-label="`編輯：${item.title}`" @click="$emit('edit')"><span>編輯</span><UiIcon name="edit" :size="18" /></button>
  </li>
</template>

<style scoped>
.link { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto; align-items: center; gap: var(--ui-space-2) var(--ui-space-4); padding: var(--ui-space-3) var(--ui-space-4) var(--ui-space-3) var(--ui-space-2); }
.link + .link { border-top: 1px solid var(--ui-border); }
.link.found { background: var(--ui-accent-soft); }
.star { display: grid; place-items: center; width: var(--ui-target); height: var(--ui-target); border: 0; border-radius: var(--ui-radius-md); background: none; color: var(--ui-text-muted); cursor: pointer; }
.star:hover { background: var(--ui-bg-muted); }
.star.on { color: #d99a00; }
.text { min-width: 0; }
.title { color: var(--ui-accent); font-weight: 600; text-decoration: none; overflow-wrap: anywhere; }
.title:hover { text-decoration: underline; text-underline-offset: .18em; }
.title :deep(svg) { margin-left: .4rem; vertical-align: -.1em; }
.status { margin-left: var(--ui-space-2); padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-sm); background: var(--ui-bg-muted); color: var(--ui-text-secondary); font-size: var(--ui-text-sm); white-space: nowrap; }
.purpose { margin: 2px 0 0; color: var(--ui-text-secondary); font-size: var(--ui-text-sm); overflow-wrap: anywhere; }
.by { margin: 2px 0 0; color: var(--ui-text-muted); font-size: var(--ui-text-xs); overflow-wrap: anywhere; }
.times { display: grid; gap: 2px; margin: 0; color: var(--ui-text-secondary); font-size: var(--ui-text-sm); font-variant-numeric: tabular-nums; white-space: nowrap; }
.added { color: var(--ui-text-muted); }
.edit { display: inline-flex; align-items: center; min-height: 2.5rem; padding: 0 var(--ui-space-3); border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); color: var(--ui-text); font: inherit; font-size: var(--ui-text-sm); font-weight: 600; cursor: pointer; }
.edit:hover { background: var(--ui-bg-subtle); }
.edit :deep(svg) { display: none; }
@container book (max-width: 40rem) {
  .link { grid-template-columns: minmax(0, 1fr) auto; padding-left: var(--ui-space-4); }
  .star, .added, .edit span { display: none; }
  .times { grid-column: 1; }
  .edit { grid-column: 2; grid-row: 1 / span 2; justify-content: center; width: var(--ui-target); height: var(--ui-target); padding: 0; border: 0; background: none; color: var(--ui-text-secondary); }
  .edit :deep(svg) { display: block; }
}
</style>
