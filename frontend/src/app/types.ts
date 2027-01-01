import type { Limits } from '../fileLimits'
import type { SearchMatches } from '../searchTerms'
export type Format = 'html' | 'md' | 'pdf'
export type Presentation = 'article' | 'gallery' | 'mistakes' | 'links'
/** What a document is: albums, mistake notebooks and link books are Markdown files too. Every document is exactly one. */
export type Kind = Format | 'gallery' | 'mistakes' | 'links'
export type Label = { id: string; name: string }
/** A tag from /api/tags/, with the number of non-trashed documents carrying it. */
export type TagItem = Label & { document_count?: number }
export type CollectionColor = 'blue' | 'teal' | 'green' | 'amber' | 'orange' | 'red' | 'purple' | 'gray'
export type Category = Label & {
  parent: string | null
  description?: string
  color?: CollectionColor | ''
  /** Direct, non-trashed documents (not including sub-collections). */
  document_count?: number
}

export type DocumentRow = {
  id: string
  title: string
  format: Format
  category: string | null
  category_name: string | null
  tags: Label[]
  current_version: { number: number }
  /** 'mistakes' is a mistake notebook: a Markdown document whose questions live beside its versions. */
  presentation?: Presentation
  /** Questions in a mistake notebook (document list only). */
  question_count?: number
  /** Links in use in a link book (document list only; only admins ever see one). */
  link_count?: number
  is_public?: boolean
  is_favorite?: boolean
  /** Published version number, or null when the document is private. */
  published_version?: number | null
  updated_at: string
  /** P16: present when the list was searched. */
  matches?: SearchMatches
}

export type Visibility = 'public' | 'private' | 'lagging'

/** Public / lagging / private state derived from list or detail fields. */
export function visibilityOf(row: Pick<DocumentRow, 'published_version' | 'is_public' | 'current_version'>) {
  const published = row.published_version
  if (!published && !row.is_public) return { kind: 'private' as const, label: '私人' }
  if (published && published < row.current_version.number) {
    return { kind: 'lagging' as const, label: `公開 · 落後 ${row.current_version.number - published} 版` }
  }
  return { kind: 'public' as const, label: '公開' }
}

export type DocumentPage = {
  count: number
  page: number
  page_size: number
  results: DocumentRow[]
  limits: Limits
  /** The order the server used (relevance only when searching). */
  ordering?: string
}

export const isNotebook = (row?: { presentation?: Presentation }) => row?.presentation === 'mistakes'
/** A book of links, for admins only. */
export const isLinkBook = (row?: { presentation?: Presentation }) => row?.presentation === 'links'
/** What such a document holds lives beside its versions: nothing to edit as text, download, compare or publish. */
export const isCollectionOfItems = (row?: { presentation?: Presentation }) => isNotebook(row) || isLinkBook(row)
/** What goes to the trash along with it. */
export const contentsOf = (row: { presentation?: Presentation }) => isNotebook(row) ? '裡面的題目' : isLinkBook(row) ? '裡面的連結' : '所有版本'
/** The small mark in front of a document: its format, or that it is a mistake notebook or a link book. */
export function badgeOf(row: { format: Format; presentation?: Presentation }) {
  if (isNotebook(row)) return { kind: 'mistakes', icon: 'mistake' as const, text: '錯題本', title: '錯題本' }
  if (isLinkBook(row)) return { kind: 'links', icon: 'link' as const, text: '連結本', title: '連結本' }
  return { kind: row.format, icon: undefined, text: FORMATS[row.format].badge, title: formatLabel(row.format) }
}

const FORMATS: Record<Format, { label: string; badge: string }> = {
  html: { label: 'HTML', badge: 'HTML' }, md: { label: 'Markdown', badge: 'MD' }, pdf: { label: 'PDF', badge: 'PDF' },
}
/** In the order they are listed. */
export const KINDS: { id: Kind; name: string }[] = [
  { id: 'md', name: 'Markdown 文章' }, { id: 'html', name: 'HTML' }, { id: 'pdf', name: 'PDF' },
  { id: 'gallery', name: '相簿' }, { id: 'mistakes', name: '錯題本' }, { id: 'links', name: '連結本' },
]
export const formatLabel = (format: Format) => FORMATS[format].label

const timeOnly = new Intl.DateTimeFormat('zh-TW', { hour: '2-digit', minute: '2-digit', hour12: false })
const monthDay = new Intl.DateTimeFormat('zh-TW', { month: '2-digit', day: '2-digit' })
const fullDate = new Intl.DateTimeFormat('zh-TW', { dateStyle: 'medium' })
const fullDateTime = new Intl.DateTimeFormat('zh-TW', { dateStyle: 'medium', timeStyle: 'short' })

/** Compact timestamp for lists: 今天 14:32 · 昨天 09:10 · 11/18 · 2025/03/02 */
export function shortDate(value: string, now = new Date()) {
  const date = new Date(value)
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const day = 24 * 60 * 60 * 1000
  if (date.getTime() >= startOfToday) return `今天 ${timeOnly.format(date)}`
  if (date.getTime() >= startOfToday - day) return `昨天 ${timeOnly.format(date)}`
  if (date.getFullYear() === now.getFullYear()) return monthDay.format(date)
  return fullDate.format(date)
}

export const longDateTime = (value: string) => fullDateTime.format(new Date(value))
