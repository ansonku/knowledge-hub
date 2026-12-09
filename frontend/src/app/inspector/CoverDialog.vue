<script setup lang="ts">
// P29b: choose how the cover shows on cards — automatic, or a part in the site's card shape picked by dragging. Only the position is
// saved; the original picture stays whole.
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import { computed, ref, watch } from 'vue'
import CoverPicture from '../../CoverPicture.vue'
import { coverAspect, coverFit, coverRatio } from '../../coverFit'
import { cropHeight, fitted, largestWidth, moved, resized, smallestWidth, startingCrop, zoomed, zoomOf, type Corner, type CoverCrop } from './coverCrop'

const props = defineProps<{
  visible: boolean
  image: { id: string; url: string; width: number; height: number; crop: CoverCrop | null } | null
  saving: boolean
}>()
const emit = defineEmits<{ close: []; apply: [crop: CoverCrop | null] }>()

const corners: (Corner & { name: string })[] = [
  { x: -1, y: -1, name: 'nw' }, { x: 1, y: -1, name: 'ne' }, { x: -1, y: 1, name: 'sw' }, { x: 1, y: 1, name: 'se' },
]
const modes = [{ value: 'auto', label: '自動' }, { value: 'custom', label: '自訂範圍' }] as const
const mode = ref<'auto' | 'custom'>('custom')
const crop = ref<CoverCrop>({ x: 0, y: 0, width: 1 })
const stage = ref<HTMLElement>()

watch(() => props.visible, open => {
  if (!open || !props.image) return
  mode.value = 'custom'
  crop.value = props.image.crop ? fitted(props.image.crop, props.image) : startingCrop(props.image)
}, { immediate: true })

const thumb = computed(() => props.image ? `/api/images/${props.image.id}/thumb/` : '')
const canZoom = computed(() => Boolean(props.image) && largestWidth(props.image!) > smallestWidth(props.image!))
const zoom = computed(() => props.image ? zoomOf(crop.value, props.image) : 0)
const percent = (value: number) => `${value * 100}%`
/** The frame over the picture. */
const box = computed(() => {
  const image = props.image!
  return {
    left: percent(crop.value.x / image.width), top: percent(crop.value.y / image.height),
    width: percent(crop.value.width / image.width), height: percent(cropHeight(crop.value.width) / image.height),
  }
})
const handle = (corner: Corner) => ({
  left: percent((crop.value.x + (corner.x > 0 ? crop.value.width : 0)) / props.image!.width),
  top: percent((crop.value.y + (corner.y > 0 ? cropHeight(crop.value.width) : 0)) / props.image!.height),
})
/** The whole picture, placed so that a window of this size shows exactly the part `view`. */
function placed(view: { x: number; y: number; width: number; height: number }) {
  const image = props.image!
  return {
    left: percent(-view.x / view.width), top: percent(-view.y / view.height),
    width: percent(image.width / view.width), height: percent(image.height / view.height),
  }
}
const cardView = computed(() => placed({ ...crop.value, height: cropHeight(crop.value.width) }))
const squareView = computed(() => {
  const side = cropHeight(crop.value.width)
  return placed({ x: crop.value.x + (crop.value.width - side) / 2, y: crop.value.y, width: side, height: side })
})
const help = computed(() => {
  if (mode.value === 'custom') return `拖曳白框移動位置，拉四個角調整大小。比例固定 ${coverRatio.value}，和網站設定的卡片封面相同。`
  const fit = coverFit(props.image?.width, props.image?.height)
  if (fit === 'fill') return '圖片和卡片的比例接近，直接填滿，只裁掉少許邊緣。'
  return `顯示整張圖片，${fit === 'tall' ? '左右' : '上下'}用同一張圖片的模糊版填滿。`
})

let drag: { pointer: number; corner: Corner | null; x: number; y: number; scale: number; from: CoverCrop } | null = null
function grab(event: PointerEvent, corner: Corner | null) {
  if (event.button !== 0 || drag || !stage.value || !props.image) return
  const target = event.currentTarget as HTMLElement
  target.setPointerCapture(event.pointerId)
  drag = {
    pointer: event.pointerId, corner, x: event.clientX, y: event.clientY,
    scale: props.image.width / stage.value.getBoundingClientRect().width, from: { ...crop.value },
  }
}
function follow(event: PointerEvent) {
  if (!drag || event.pointerId !== drag.pointer || !props.image) return
  const dx = (event.clientX - drag.x) * drag.scale
  const dy = (event.clientY - drag.y) * drag.scale
  crop.value = drag.corner ? resized(drag.from, drag.corner, dx, dy, props.image) : moved(drag.from, dx, dy, props.image)
}
function release(event: PointerEvent) {
  if (drag?.pointer === event.pointerId) drag = null
}
function nudge(event: KeyboardEvent) {
  const direction = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key]
  if (!direction || !props.image) return
  event.preventDefault()
  const step = Math.max(1, Math.round(props.image.width / 50))
  crop.value = moved(crop.value, direction[0] * step, direction[1] * step, props.image)
}
function setZoom(event: Event) {
  if (props.image) crop.value = zoomed(crop.value, Number((event.target as HTMLInputElement).value), props.image)
}
function reset() {
  if (props.image) crop.value = startingCrop(props.image)
}
function close() {
  drag = null
  if (!props.saving) emit('close')
}
</script>

<template>
  <Dialog :visible="visible" header="調整封面" modal :closable="!saving" :style="{ width: 'min(96vw, 56rem)' }"
    @update:visible="open => { if (!open) close() }">
    <div v-if="image" class="cover-dialog">
      <div class="work">
        <div class="table">
          <div ref="stage" class="stage" :style="{ '--ratio': image.width / image.height, aspectRatio: `${image.width} / ${image.height}` }">
            <div class="clip">
              <img :src="image.url" alt="" draggable="false">
              <div v-if="mode === 'custom'" class="shade" :style="box" />
            </div>
            <template v-if="mode === 'custom'">
              <button type="button" class="frame" :style="box" aria-label="顯示範圍：拖曳或用方向鍵移動" @keydown="nudge"
                @pointerdown="grab($event, null)" @pointermove="follow" @pointerup="release" @pointercancel="release" />
              <span v-for="corner in corners" :key="corner.name" class="corner" :class="corner.name" :style="handle(corner)" aria-hidden="true"
                @pointerdown="grab($event, corner)" @pointermove="follow" @pointerup="release" @pointercancel="release" />
            </template>
          </div>
        </div>
        <div v-if="mode === 'custom'" class="zoom">
          <label for="cover-zoom">放大</label>
          <input id="cover-zoom" type="range" min="0" max="100" step="1" :value="zoom" :disabled="!canZoom" @input="setZoom">
          <Button type="button" label="重設" size="small" severity="secondary" outlined @click="reset" />
        </div>
      </div>
      <div class="side">
        <div class="modes" role="radiogroup" aria-label="顯示方式">
          <label v-for="item in modes" :key="item.value" :class="{ on: mode === item.value }">
            <input v-model="mode" type="radio" name="cover-dialog-mode" :value="item.value" class="ui-visually-hidden">{{ item.label }}
          </label>
        </div>
        <p class="help">{{ help }}</p>
        <h3>卡片預覽</h3>
        <div class="card-view" :style="{ aspectRatio: coverAspect }">
          <CoverPicture v-if="mode === 'auto'" :src="thumb" :width="image.width" :height="image.height" />
          <img v-else :src="image.url" alt="" :style="cardView">
        </div>
        <div class="small">
          <span class="square-view">
            <img v-if="mode === 'auto'" :src="thumb" alt="" class="square-auto">
            <img v-else :src="image.url" alt="" :style="squareView">
          </span>
          清單裡的小縮圖
        </div>
      </div>
      <div class="actions">
        <Button type="button" label="取消" text severity="secondary" :disabled="saving" @click="close" />
        <Button type="button" label="套用" :loading="saving" @click="emit('apply', mode === 'custom' ? crop : null)" />
      </div>
    </div>
  </Dialog>
</template>

<style scoped>
.cover-dialog { display: grid; grid-template-columns: minmax(0, 1fr) 18rem; gap: var(--ui-space-5); align-items: start; }
.work, .side { display: grid; gap: var(--ui-space-3); min-width: 0; }
.table { --room: min(28rem, 55vh); display: grid; place-items: center; min-height: var(--room); padding: 1rem; border-radius: var(--ui-radius-md); background: #1d2738; }
.stage { position: relative; width: min(100%, calc(var(--room) * var(--ratio))); user-select: none; }
.clip { position: absolute; inset: 0; overflow: hidden; }
.clip img { display: block; width: 100%; height: 100%; }
.shade { position: absolute; box-shadow: 0 0 0 100vmax rgb(16 24 40 / .6); }
.frame { position: absolute; box-sizing: border-box; padding: 0; border: 2px solid #fff; background: none; cursor: move; touch-action: none; }
.frame:focus-visible { outline: 3px solid var(--ui-accent); outline-offset: 1px; }
.corner { position: absolute; display: grid; place-items: center; width: 2.25rem; height: 2.25rem; margin: -1.125rem 0 0 -1.125rem; touch-action: none; }
.corner::before { content: ''; width: .875rem; height: .875rem; box-sizing: border-box; border: 2px solid #1d4ed8; border-radius: .25rem; background: #fff; }
.nw, .se { cursor: nwse-resize; }
.ne, .sw { cursor: nesw-resize; }
.zoom { display: flex; align-items: center; gap: var(--ui-space-3); }
.zoom label { flex: none; font-weight: 600; }
.zoom input { flex: 1; min-width: 0; height: 2.5rem; margin: 0; accent-color: var(--ui-accent); }
.modes { display: grid; grid-template-columns: 1fr 1fr; gap: .25rem; padding: .25rem; border-radius: var(--ui-radius-md); background: var(--ui-bg-muted); }
.modes label { display: grid; place-items: center; min-height: 2.25rem; border-radius: var(--ui-radius-sm); color: var(--ui-text-secondary); font-weight: 600; cursor: pointer; }
.modes label.on { background: var(--ui-bg-surface); color: var(--ui-text); box-shadow: var(--ui-shadow-sm); }
.modes label:has(input:focus-visible) { box-shadow: var(--ui-focus-ring); }
.help { min-height: 3.2em; margin: 0; color: var(--ui-text-secondary); font-size: var(--ui-text-sm); line-height: 1.6; }
h3 { margin: 0; font-size: var(--ui-text-sm); }
.card-view { position: relative; overflow: hidden; border: 1px solid var(--ui-border); border-radius: .875rem; }
.card-view > img, .square-view > img { position: absolute; max-width: none; }
.small { display: flex; align-items: center; gap: var(--ui-space-3); color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.square-view { position: relative; flex: none; width: 3rem; height: 3rem; overflow: hidden; border-radius: .5rem; background: var(--ui-bg-muted); }
.square-view > .square-auto { inset: 0; width: 100%; height: 100%; object-fit: cover; object-position: 50% 0; }
.actions { grid-column: 1 / -1; display: flex; justify-content: flex-end; gap: var(--ui-space-2); }
@media (max-width: 700px) {
  .cover-dialog { grid-template-columns: minmax(0, 1fr); }
  .table { --room: min(22rem, 45vh); }
  .card-view { width: min(100%, 14rem); }
  .help { min-height: 0; }
}
</style>
