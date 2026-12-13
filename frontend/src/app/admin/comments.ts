// Reviewing comments; see backend/comments/admin_api.py and docs/docs/COMMENTS_PLAN.md.
import { api } from '../../api'

export type CommentTab = 'pending' | 'approved' | 'trusted' | 'blocked'
export type Review = 'first' | 'every' | 'none'
export type AdminComment = {
  id: string; name: string; badge: 'admin' | 'member' | ''; color: number; text: string
  has_link: boolean; created_at: string; pending: boolean
  /** The comment this one answers; a null name means it was deleted. */
  reply_to: { name: string | null; text: string | null } | null
  member: { id: string; name: string } | null
  visitor: { id: number; trusted: boolean; blocked: boolean } | null
  document: { id: string; title: string; album: boolean; published: boolean }
}
export type AdminVisitor = { id: number; name: string; color: number; comments: number; since: string; last_seen_at: string }
export type CommentCounts = Record<CommentTab, number>
export type CommentList<Row> = {
  tab: CommentTab; page: number; more: boolean; results: Row[]
  counts: CommentCounts; turned_away: number; enabled: boolean; review: Review
}
export type CommentAction = 'approve' | 'approve_trust' | 'delete' | 'delete_block' | 'untrust' | 'unblock'
export type ActionResult = { changed: number; skipped: number; visitors: number; undo: string | null; counts: CommentCounts }

const base = '/api/admin/comments/'
export const listComments = <Row>(tab: CommentTab, page: number) => api<CommentList<Row>>(`${base}?tab=${tab}&page=${page}`)
export const actOnComments = (action: CommentAction, ids: (string | number)[]) => api<ActionResult>(`${base}actions/`, 'POST', { action, ids })
export const undoAction = (undo: string) => api<Omit<ActionResult, 'undo' | 'visitors'>>(`${base}undo/`, 'POST', { undo })

/** What happened, in words. `name` when it was one person's. */
export function actionSummary(action: CommentAction, result: ActionResult, name?: string) {
  const { changed, skipped, visitors } = result
  const whose = name && changed === 1 ? `「${name}」的留言` : ` ${changed} 則留言`
  const others = skipped ? `${changed ? '，另外' : ''} ${skipped} 則已經有人處理過了` : ''
  if (!changed) return action === 'untrust' || action === 'unblock' ? '這位訪客的狀態已經改過了。' : '這些留言已經有人處理過了。'
  switch (action) {
    case 'approve': return `已公開${whose}${others}。`
    case 'approve_trust': return `已公開${whose}${visitors ? '，之後免審核' : ''}${others}。`
    case 'delete': return `已刪除${whose}${others}。`
    case 'delete_block': return `已刪除${whose}${visitors ? `，並封鎖 ${visitors} 位訪客` : ''}${others}。`
    case 'untrust': return `已取消信任${name ? `「${name}」` : ''}，新留言會回到待審核。`
    case 'unblock': return `已解除封鎖${name ? `「${name}」` : ''}。`
  }
}
export const undoSummary = ({ changed, skipped }: { changed: number; skipped: number }) =>
  !skipped ? '已復原。' : changed ? `已復原 ${changed} 項，另外 ${skipped} 項之後有變動，沒有復原。` : '之後已經有變動（例如有人回覆），沒有復原。'

// ---- The audit trail ----
export type AuditedComments = { count: number; visitors: number; documents: string[]; document_count: number; action?: string }
export function auditedComments(data: AuditedComments, label: (action: string) => string) {
  const parts = data.action ? [label(`comments_${data.action}`)] : []
  if (data.count) parts.push(`${data.count} 則`)
  if (data.visitors) parts.push(`${data.visitors} 位訪客`)
  if (data.document_count) parts.push(`在〈${data.documents.join('〉〈')}〉${data.document_count > data.documents.length ? ` 等 ${data.document_count} 份文件` : ''}`)
  return parts.join('；')
}
const SETTING_NAMES: Record<string, string> = {
  enabled: '開放留言', review: '審核', admin_name: '管理員顯示', blocked_words: '封鎖詞', per_10_minutes: '每 10 分鐘上限', per_day: '每天上限',
  pending_limit: '待審核上限',
}
const VALUES: Record<string, string> = { first: '第一次要審核', every: '每則都要審核', none: '不審核', name: '名字', site: '網站名稱' }
export function auditedSettings(changes: Record<string, { from: unknown; to: unknown }>) {
  const show = (key: string, value: unknown) => typeof value === 'boolean' ? (value ? '開' : '關')
    : key === 'blocked_words' ? `${value} 個` : VALUES[String(value)] ?? String(value)
  return Object.entries(changes).map(([key, change]) => `${SETTING_NAMES[key] ?? key}：${show(key, change.from)} → ${show(key, change.to)}`).join('；')
}

// ---- Settings ----
export type CommentSettings = {
  enabled: boolean; review: Review; admin_name: 'name' | 'site'; blocked_words: string
  per_10_minutes: number; per_day: number; pending_limit: number
  names: { name: string; site: string }; telegram_notify: boolean; telegram_linked: boolean; updated_at: string | null
}
export const loadCommentSettings = () => api<CommentSettings>(`${base}settings/`)
export const saveCommentSettings = (changes: Partial<CommentSettings>) => api<CommentSettings>(`${base}settings/`, 'PUT', changes)
