<script setup lang="ts">
// P29: a cover in its card frame (the site's shape: 4:3, 3:2 or 16:10) — cards on the public site and the portal, and the preview in the info tab.
import { computed } from 'vue'
import { coverAspect, coverFit } from './coverFit'

const props = withDefaults(defineProps<{ src: string; width?: number | null; height?: number | null; alt?: string }>(), { alt: '' })
const fit = computed(() => coverFit(props.width, props.height))
</script>

<template>
  <span class="cover-picture" :class="`cover-${fit}`" :style="{ aspectRatio: coverAspect }">
    <img v-if="fit !== 'fill'" class="cover-blur" :src="src" alt="" aria-hidden="true" loading="lazy" decoding="async">
    <img class="cover-main" :src="src" :alt="alt" :width="width ?? undefined" :height="height ?? undefined" loading="lazy" decoding="async">
  </span>
</template>

<style scoped>
.cover-picture { position: relative; display: block; overflow: hidden; background: var(--ui-bg-muted); }
.cover-picture img { position: absolute; display: block; max-width: none; }
.cover-fill .cover-main { inset: 0; width: 100%; height: 100%; object-fit: cover; }
/* The element is exactly as large as the picture, so its background shows only through transparent parts. */
.cover-tall .cover-main, .cover-wide .cover-main { inset: 0; margin: auto; background: var(--ui-bg-surface); }
.cover-tall .cover-main { width: auto; height: 100%; }
.cover-wide .cover-main { width: 100%; height: auto; }
/* Larger than the frame, so the blur has no pale edge. */
.cover-blur { inset: -10%; width: 120%; height: 120%; object-fit: cover; filter: blur(16px) brightness(.85); }
</style>
