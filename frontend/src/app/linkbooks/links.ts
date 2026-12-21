// What the link book's pages share (docs/docs/LINK_BOOKS_PLAN.md).
import { ApiError } from '../../api'
import type { DocumentDetails } from '../composables/useDocument'

export type LinkStatus = 'active' | 'old' | 'broken'
export type LinkItem = {
  id: string
  document: string
  group: string | null
  title: string
  purpose: string
  url: string
  status: LinkStatus
  starred: boolean
  created_at: string
  /** The title, the purpose or the address changed; stars, groups and states leave it alone. */
  updated_at: string
  /** Goes up with updated_at: a save names the one it started from. */
  revision: number
  previous: { url: string; used_until: string }[]
  /** The AI tool that may update it; none for a link given to nobody. */
  connection: { id: string; name: string; tool: string } | null
}
/** A link that may be in another book. */
export type PlacedLink = LinkItem & { book: string; group_name: string }
export type RemovedLink = LinkItem & { until: string }
export type LinkGroup = { id: string; name: string }
export type Book = { document: DocumentDetails; groups: LinkGroup[]; items: LinkItem[]; removed: RemovedLink[] }

/** Where an address is kept already. 'previous': it was the address of `item`, which now has another. */
export type Twin = { state: 'active' | 'trashed' | 'removed' | 'previous'; item: PlacedLink }

const bodyOf = (cause: unknown) => (cause instanceof ApiError && cause.body && typeof cause.body === 'object' ? cause.body : {}) as Record<string, unknown>

/** Why something was not saved: the server's words, or that it was never reached (browsers say that in English). */
export function problemOf(cause: unknown) {
  const detail = bodyOf(cause).detail  // the other parts of an answer are not for reading
  return typeof detail === 'string' ? detail : cause instanceof ApiError ? cause.message : '連線中斷，請檢查網路後再試一次。'
}
export function twinOf(cause: unknown): Twin | undefined {
  const body = bodyOf(cause)
  return body.code === 'duplicate_link' && body.item ? body as Twin : undefined
}
/** The link as somebody else left it, when a save was refused for that. */
export function changedMeanwhile(cause: unknown) {
  const body = bodyOf(cause)
  return body.code === 'link_changed' ? body.item as LinkItem : undefined
}

/** An address that may be put on a link: the server takes no others, and this makes sure once more. */
export function safeUrl(url: string) {
  try {
    return ['http:', 'https:'].includes(new URL(url).protocol) ? url : undefined
  } catch {
    return undefined
  }
}
/** An address as people read it. */
export const plainUrl = (url: string) => url.replace(/^https?:\/\//i, '').replace(/\/$/, '')

const sameYear = new Intl.DateTimeFormat('zh-TW', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
const otherYear = new Intl.DateTimeFormat('zh-TW', { year: 'numeric', month: '2-digit', day: '2-digit' })
/** 12/18 14:20, or 2025/03/02 for another year. */
export function moment(value: string, now = new Date()) {
  const date = new Date(value)
  return (date.getFullYear() === now.getFullYear() ? sameYear : otherYear).format(date)
}

export type Order = 'updated' | 'created' | 'title'
export const ORDERS: { value: Order; label: string }[] = [
  { value: 'updated', label: '最近更新' }, { value: 'created', label: '最近加入' }, { value: 'title', label: '標題' },
]
const titles = new Intl.Collator('zh-Hant', { numeric: true, sensitivity: 'base' })
export function sorted(items: LinkItem[], order: Order) {
  const newest = (field: 'updated_at' | 'created_at') => (a: LinkItem, b: LinkItem) => b[field].localeCompare(a[field]) || titles.compare(a.title, b.title)
  return [...items].sort(order === 'title' ? (a, b) => titles.compare(a.title, b.title) : newest(order === 'created' ? 'created_at' : 'updated_at'))
}

/** Links that have every word, wherever it stands. */
export function matching(items: LinkItem[], query: string) {
  const words = query.normalize('NFC').toLowerCase().split(/\s+/).filter(Boolean)
  return words.length ? items.filter(item => {
    const text = `${item.title}\n${item.purpose}\n${item.url}`.toLowerCase()
    return words.every(word => text.includes(word))
  }) : items
}

// ---- Many at once ------------------------------------------------------------------------------------------------
export type PastedLine = { text: string; url?: string; title: string; purpose: string }
/** One link per line: "title address", an address alone, [title](address), or a row of a table. What stands after the
 *  address becomes the purpose, so that nothing pasted is lost. */
export function pastedLinks(text: string): PastedLine[] {
  const tidy = (part: string) => part.replace(/[*`]+/g, '').replace(/^[\s|<([（「：:，,;；。、）」–—-]+|[\s|<([（「：:，,;；。、–—-]+$/g, '').replace(/\s+/g, ' ')
  return text.split(/\r?\n/).map(line => line.trim()).filter(line => /[^\s|:-]/.test(line)).map(line => {
    const row = line.replace(/^(?:[-*+•]|\d+[.)、])\s+/, '')
    const markdown = /\[([^\]]*)\]\(\s*<?(https?:\/\/[^\s>]+?)>?\s*\)(?!\))/i.exec(row)
    const plain = /https?:\/\/[^\s<>|"，。、；）」]+/i.exec(row)
    const found = markdown ?? plain
    if (!found) return { text: line, title: '', purpose: '' }
    let url = markdown ? markdown[2] : found[0].replace(/[.,;]+$/, '')
    // "(https://…)": the bracket belongs to the sentence unless the address opened one itself.
    if (!markdown && url.endsWith(')') && !url.includes('(')) url = url.slice(0, -1)
    const before = tidy(row.slice(0, found.index)), after = tidy(row.slice(found.index + (markdown ? markdown[0].length : url.length)).replace(/^[)>]/, ''))
    const title = markdown ? tidy(markdown[1]) || before : before
    const rest = markdown ? [title === before ? '' : before, after].filter(Boolean).join(' ') : after
    return { text: line, url, title: (title || rest).slice(0, 240), purpose: (title ? rest : '').slice(0, 300) }
  })
}
