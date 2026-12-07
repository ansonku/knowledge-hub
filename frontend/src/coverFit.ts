// P29: how a cover fills its 4:3 frame. A picture close to the frame's shape fills it; one that would lose more
// than 15 % is shown whole, over a blurred copy of itself.
export const COVER_RATIO = 4 / 3
const MAX_CROP = 0.15

export type CoverFit = 'fill' | 'tall' | 'wide'

/** `tall`: whole, with blur at the sides. `wide`: whole, with blur above and below. */
export function coverFit(width?: number | null, height?: number | null): CoverFit {
  if (!width || !height) return 'fill'
  const ratio = width / height
  const cropped = 1 - Math.min(ratio / COVER_RATIO, COVER_RATIO / ratio)
  if (cropped <= MAX_CROP) return 'fill'
  return ratio < COVER_RATIO ? 'tall' : 'wide'
}
