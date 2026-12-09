// P29b: the part of a cover that cards show, in the site's card shape, in pixels of the original (the server has
// the same rules in cover_crop.py). No page in here: the dialog turns pointers and keys into these calls.
import { coverShape } from '../../coverFit'

export type CoverCrop = { x: number; y: number; width: number }
export type Size = { width: number; height: number }
export type Corner = { x: -1 | 1; y: -1 | 1 }

const SERVER_MIN = 320
const MAX_ZOOM = 4

/** Height per width of the card shape (3/4 for 4:3). */
const tall = () => coverShape.value.down / coverShape.value.across
export const cropHeight = (width: number) => Math.max(1, Math.floor(width * coverShape.value.down / coverShape.value.across))
export const largestWidth = (image: Size) => Math.min(image.width, Math.max(1, Math.floor(image.height * coverShape.value.across / coverShape.value.down)))
/** Small enough to pick out a face, large enough to stay sharp on a card and to grab on a phone. */
export function smallestWidth(image: Size) {
  const largest = largestWidth(image)
  return Math.min(largest, Math.max(SERVER_MIN, Math.ceil(largest / MAX_ZOOM)))
}

const between = (value: number, low: number, high: number) => Math.max(low, Math.min(high, value))

/** Whole pixels, inside the picture. */
export function fitted(crop: CoverCrop, image: Size): CoverCrop {
  const width = Math.round(between(crop.width, smallestWidth(image), largestWidth(image)))
  return {
    width,
    x: Math.round(between(crop.x, 0, image.width - width)),
    y: Math.round(between(crop.y, 0, image.height - cropHeight(width))),
  }
}

/** As much as fits: the top of a tall picture (where a face usually is), the middle of a wide one. */
export function startingCrop(image: Size) {
  const width = largestWidth(image)
  return fitted({ width, x: (image.width - width) / 2, y: 0 }, image)
}

export function moved(from: CoverCrop, dx: number, dy: number, image: Size) {
  return fitted({ ...from, x: from.x + dx, y: from.y + dy }, image)
}

/** Drag one corner; the opposite corner stays where it is. */
export function resized(from: CoverCrop, corner: Corner, dx: number, dy: number, image: Size) {
  const right = from.x + from.width
  const bottom = from.y + cropHeight(from.width)
  const roomX = corner.x > 0 ? image.width - from.x : right
  const roomY = corner.y > 0 ? image.height - from.y : bottom
  const wanted = from.width + (dx * corner.x + dy * corner.y / tall()) / 2
  const width = Math.round(between(Math.min(wanted, roomX, Math.floor(roomY / tall())), smallestWidth(image), largestWidth(image)))
  return fitted({ width, x: corner.x > 0 ? from.x : right - width, y: corner.y > 0 ? from.y : bottom - cropHeight(width) }, image)
}

/** 0: as much as fits. 100: as close as allowed. */
export function zoomOf(crop: CoverCrop, image: Size) {
  const range = largestWidth(image) - smallestWidth(image)
  return range ? Math.round((largestWidth(image) - crop.width) / range * 100) : 0
}
export function zoomed(from: CoverCrop, zoom: number, image: Size) {
  const width = largestWidth(image) - zoom / 100 * (largestWidth(image) - smallestWidth(image))
  return fitted({ width, x: from.x + (from.width - width) / 2, y: from.y + (from.width - width) * tall() / 2 }, image)
}
