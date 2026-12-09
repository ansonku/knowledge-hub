// P29: how a cover fills its card frame. A picture close to the frame's shape fills it; one that would lose more
// than 15 % is shown whole, over a blurred copy of itself. The frame's shape is a site setting (4:3, 3:2 or 16:10),
// loaded with the site settings (stores/site.ts); everything that draws or cuts a cover reads it from here.
import { computed, ref } from 'vue'

export type CoverRatio = '4:3' | '3:2' | '16:10'
export const COVER_RATIOS: CoverRatio[] = ['4:3', '3:2', '16:10']
const SHAPES: Record<CoverRatio, { across: number; down: number }> = { '4:3': { across: 4, down: 3 }, '3:2': { across: 3, down: 2 }, '16:10': { across: 16, down: 10 } }

export const coverRatio = ref<CoverRatio>('4:3')
export const coverShape = computed(() => SHAPES[coverRatio.value] ?? SHAPES['4:3'])
/** For `aspect-ratio` in a style binding. */
export const coverAspect = computed(() => `${coverShape.value.across} / ${coverShape.value.down}`)
export function setCoverRatio(value: string | undefined) {
  if (value && value in SHAPES) coverRatio.value = value as CoverRatio
}

const MAX_CROP = 0.15

export type CoverFit = 'fill' | 'tall' | 'wide'

/** `tall`: whole, with blur at the sides. `wide`: whole, with blur above and below. */
export function coverFit(width?: number | null, height?: number | null, frame = coverShape.value.across / coverShape.value.down): CoverFit {
  if (!width || !height) return 'fill'
  const ratio = width / height
  const cropped = 1 - Math.min(ratio / frame, frame / ratio)
  if (cropped <= MAX_CROP) return 'fill'
  return ratio < frame ? 'tall' : 'wide'
}
