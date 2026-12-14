<script setup lang="ts">
// Importance, one to five stars. The same star again clears it. Without `editable` it only shows.
import { starsLabel } from './mistakes'

const props = defineProps<{ label: string; editable?: boolean; disabled?: boolean }>()
const stars = defineModel<number>({ required: true })
const PATH = 'M12 3l2.8 5.8 6.2.8-4.6 4.4 1.2 6.2L12 17.2l-5.6 3 1.2-6.2L3 9.6l6.2-.8z'

function pick(value: number) {
  if (!props.disabled) stars.value = stars.value === value ? 0 : value
}
</script>

<template>
  <div class="rating" :role="editable ? 'group' : undefined" :aria-label="editable ? label : undefined">
    <span class="stars" :class="{ editable }">
      <component :is="editable ? 'button' : 'span'" v-for="value in 5" :key="value" class="star" :class="{ on: value <= stars }"
        v-bind="editable ? { type: 'button', disabled, 'aria-label': stars === value ? `${value} 顆星，再按一次取消` : `${value} 顆星`, 'aria-pressed': stars === value } : {}"
        @click="editable && pick(value)">
        <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true"><path :d="PATH" /></svg>
      </component>
    </span>
    <span class="word">{{ starsLabel(stars) }}</span>
  </div>
</template>

<style scoped>
.rating { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2); }
.stars { display: flex; }
.stars.editable { margin-left: -.375rem; }
.star { display: grid; place-items: center; padding: 0; border: 0; background: transparent; }
button.star { width: 2.125rem; height: var(--ui-target); border-radius: var(--ui-radius-sm); cursor: pointer; }
button.star:disabled { cursor: default; }
.star path { fill: transparent; stroke: #b26a00; stroke-width: 1.5; stroke-linejoin: round; }
.star.on path { fill: #f5b301; }
.hub-dark .star path { stroke: #d99a00; }
.word { color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
</style>
