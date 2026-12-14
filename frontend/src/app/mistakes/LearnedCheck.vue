<script setup lang="ts">
defineProps<{ learned: boolean; label: string }>()
const emit = defineEmits<{ change: [value: boolean] }>()
</script>

<template>
  <label class="learned">
    <input type="checkbox" :checked="learned" :aria-label="label" @change="emit('change', ($event.target as HTMLInputElement).checked)">學會了
  </label>
</template>

<style scoped>
.learned { display: inline-flex; align-items: center; gap: var(--ui-space-2); min-height: var(--ui-target); cursor: pointer; }
input { width: 1.25rem; height: 1.25rem; margin: 0; accent-color: var(--ui-public-text); cursor: pointer; }
</style>
