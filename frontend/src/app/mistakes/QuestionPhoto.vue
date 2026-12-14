<script setup lang="ts">
// A question's photo as it was turned. The stored file never changes; its box takes the turned shape.
import { computed } from 'vue'
import { photoSources, type MistakeItem } from './mistakes'

const props = withDefaults(defineProps<{
  item: MistakeItem
  /** Height limit in rem, and how wide the picture gets (for picking a copy of the right size). */
  tall?: number; sizes?: string
}>(), { tall: 36, sizes: '(max-width: 800px) 92vw, 600px' })

const shape = computed(() => {
  const { width, height } = props.item.image
  const turned = props.item.rotation % 180 !== 0
  const [w, h] = turned ? [height, width] : [width, height]
  return {
    box: { aspectRatio: `${w} / ${h}`, width: `min(100%, ${(props.tall * w / h).toFixed(3)}rem, ${w}px)` },
    // Percentages are of the box: before turning, the picture is as wide as the box is high.
    picture: {
      width: turned ? `${width / height * 100}%` : '100%', height: turned ? `${height / width * 100}%` : '100%',
      transform: `translate(-50%, -50%) rotate(${props.item.rotation}deg)`,
    },
  }
})
</script>

<template>
  <span class="box" :style="shape.box">
    <img :src="item.image.width > 480 ? item.image.thumb : item.image.url" :srcset="photoSources(item.image)" :sizes="sizes" :style="shape.picture"
      :alt="`第 ${item.number} 題的照片`" loading="lazy" decoding="async">
  </span>
</template>

<style scoped>
.box { position: relative; display: block; overflow: hidden; }
img { position: absolute; top: 50%; left: 50%; display: block; max-width: none; }
</style>
