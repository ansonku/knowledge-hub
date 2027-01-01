// P23c: per-file limits set by admins (Markdown, HTML, PDF, images, videos). The browser checks before sending so an
// oversized file never leaves the machine; the server checks again.
export type FileKind = 'markdown' | 'html' | 'pdf' | 'image' | 'video'
export type Limits = { markdown_bytes: number; html_bytes: number; pdf_bytes: number; image_bytes: number; video_bytes: number; batch: number }

const MB = 1024 * 1024
export const DEFAULT_LIMITS: Limits = { markdown_bytes: 50 * MB, html_bytes: 50 * MB, pdf_bytes: 50 * MB, image_bytes: 10 * MB, video_bytes: 200 * MB, batch: 20 }
const LABELS: Record<FileKind, string> = { markdown: 'Markdown 文件', html: 'HTML 文件', pdf: 'PDF 文件', image: '圖片', video: '影片' }

export function sizeLabel(bytes: number) {
  if (bytes >= 1024 * MB) return `${+(bytes / 1024 / MB).toFixed(1)} GB`
  if (bytes >= MB) return `${+(bytes / MB).toFixed(bytes >= 10 * MB ? 0 : 1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

export function limitOf(kind: FileKind, limits: Limits) {
  return limits[`${kind}_bytes`]
}

export const documentKind = (format: string): FileKind => format === 'md' ? 'markdown' : format === 'pdf' ? 'pdf' : 'html'

/** 「影片超過上限 50 MB（這個檔案 120 MB）。」, or '' when the file fits. */
export function overLimit(kind: FileKind, size: number, limits: Limits) {
  const limit = limitOf(kind, limits)
  return size > limit ? `${LABELS[kind]}超過上限 ${sizeLabel(limit)}（這個檔案 ${sizeLabel(size)}）。` : ''
}

/** P27a: only admins add HTML documents or versions; the server answers 403 with the same text. */
export const HTML_ADMIN_ONLY = 'HTML 文件只限管理員上傳。'
export const PDF_ADMIN_ONLY = 'PDF 文件只限管理員上傳。'

/** The format a file name stands for, or undefined for files the site does not take. */
export function formatOfName(name: string) {
  return /\.(md|html|pdf)$/i.exec(name)?.[1].toLowerCase() as 'md' | 'html' | 'pdf' | undefined
}
/** Why this member may not upload the format, or ''. */
export function adminOnly(format: string, isAdmin: boolean) {
  return isAdmin || format === 'md' ? '' : format === 'pdf' ? PDF_ADMIN_ONLY : HTML_ADMIN_ONLY
}
