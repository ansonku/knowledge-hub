// What the mistake notebook's pages share (docs/docs/MISTAKES_PLAN.md).
import { ApiError } from '../../api'
import type { DocumentDetails } from '../composables/useDocument'

export type MistakeItem = {
  id: string
  document: string
  /** Its place in the notebook, from 1; null once removed. */
  number: number | null
  image: { id: string; url: string; thumb: string; width: number; height: number }
  rotation: 0 | 90 | 180 | 270
  stars: number
  learned: boolean
  reason: string
  note: string
  /** Goes up with every change of the note: a save names the one it started from. */
  note_revision: number
  created_at: string
  updated_at: string
}
export type RemovedItem = MistakeItem & { until: string }
export type Notebook = { document: DocumentDetails; items: MistakeItem[]; removed?: RemovedItem[] }

/** Why something was not saved: the server's words, or that it was never reached (browsers say that in English). */
export const problemOf = (cause: unknown) => cause instanceof ApiError ? cause.message : '連線中斷，請檢查網路後再試一次。'

export const starsLabel = (stars: number) => stars ? `${stars} 顆星` : '還沒評'

const THUMB_WIDTH = 480
/** The small copy where it is enough, the photo itself where it is not: a question has to stay readable. */
export const photoSources = (image: MistakeItem['image']) =>
  image.width > THUMB_WIDTH ? `${image.thumb} ${THUMB_WIDTH}w, ${image.url} ${image.width}w` : undefined

// ---- Choosing photos ------------------------------------------------------------------------------------------
/** No HEIC here: iPhones then hand over a JPEG by themselves. */
export const PHOTO_TYPES = 'image/png,image/jpeg,image/gif,image/webp'

export function photoProblem(file: File) {
  if (/\.(heic|heif)$/i.test(file.name) || /^image\/hei[cf]/.test(file.type)) {
    return '不支援 iPhone 的 HEIC 照片，請先轉成 JPEG。在 iPhone 的「設定 › 相機 › 格式」選「最相容」，之後拍的就是 JPEG。'
  }
  if (!PHOTO_TYPES.split(',').includes(file.type)) return '只接受 PNG、JPEG、GIF 或 WebP 圖片。'
  return file.size ? '' : '這是空白檔案。'
}

/** Files in a paste anywhere on the page. Empty when the paste belongs elsewhere: to an open window, or to a text field
 *  when there is text as well (a copy from Word carries both). */
export function pastedFiles(event: ClipboardEvent) {
  const data = event.clipboardData
  if (event.defaultPrevented || !data?.files.length || document.querySelector('.p-dialog, .pswp, .palette')) return []
  const typing = (event.target as Element | null)?.closest?.('input, textarea, [contenteditable]')
  return typing && data.types.includes('text/plain') ? [] : Array.from(data.files)
}

/** Photos dropped or pasted on the notebook, on their way to the page that adds them. */
let waiting: File[] = []
export function leavePhotos(files: File[]) { waiting = files }
export function takePhotos() {
  const files = waiting
  waiting = []
  return files
}
