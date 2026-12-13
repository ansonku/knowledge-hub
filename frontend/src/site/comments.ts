// Comments on public articles and albums; see backend/comments/api.py and docs/docs/COMMENTS_PLAN.md.
import { ApiError, api } from '../api'

export type CommentBadge = 'admin' | 'member' | ''
type Shown = {
  id: string
  deleted: false
  name: string
  badge: CommentBadge
  /** 1–5 for visitors (tells two with one nickname apart), 0 for members. */
  color: number
  created_at: string
  text: string
  /** Whom a reply answers; null when it answers the comment above. A null name: that reply was deleted. */
  reply_to: { id: string | null; name: string | null } | null
  mine: boolean
  pending: boolean
}
export type CommentRow = Shown
/** A deleted comment keeps its place while it has replies. */
export type CommentThread = (Shown | { id: string; deleted: true }) & { replies: CommentRow[] }
export type CommentPage = {
  enabled: true
  open: boolean
  total: number
  waiting: number
  moderator: boolean
  me: { name: string; badge: CommentBadge } | null
  /** Whether this reader's next comment waits for an admin. */
  review: boolean
  threads: CommentThread[]
  more: boolean
}
export type SentComment = { comment: CommentRow; parent: string | null }

const base = (documentId: string) => `/api/public/articles/${encodeURIComponent(documentId)}/comments/`
export const fetchComments = (documentId: string, page = 1) => api<CommentPage | { enabled: false }>(`${base(documentId)}?page=${page}`)
export const deleteOwnComment = (id: string) => api(`/api/public/comments/${encodeURIComponent(id)}/`, 'DELETE')

/** An admin's answer to a comment that waits: approves it and answers, or neither. */
export const approveAndReply = (id: string, text: string) =>
  api<SentComment & { approved: boolean }>(`/api/admin/comments/${encodeURIComponent(id)}/reply/`, 'POST', { text, trust: true })

// ---- Sending ---------------------------------------------------------------------------------------------
/** What a visitor's form is sent with: asked for when they start to write, good once, and not before a few seconds. */
export class FormToken {
  private value?: Promise<{ token: string; ready: number }>
  constructor(private documentId: string) {}

  prepare() {
    this.value ??= api<{ token: string; least_seconds: number }>(`${base(this.documentId)}token/`, 'POST', {})
      .then(({ token, least_seconds }) => ({ token, ready: Date.now() + least_seconds * 1000 + 300 }))
      .catch(cause => { this.value = undefined; throw cause })
    return this.value
  }
  forget() { this.value = undefined }
  async ready() {
    const { token, ready } = await this.prepare()
    const wait = ready - Date.now()
    if (wait > 0) await new Promise(resolve => setTimeout(resolve, wait))
    return token
  }
}

type Draft = { text: string; name: string; reply_to?: string; subject: string }
export async function sendComment(documentId: string, draft: Draft, token?: FormToken): Promise<SentComment> {
  const { name, subject, ...rest } = draft
  if (!token) return api<SentComment>(base(documentId), 'POST', rest)
  for (let attempt = 0; ; attempt++) {
    try {
      const sent = await api<SentComment>(base(documentId), 'POST', { ...rest, name, subject, token: await token.ready() })
      token.forget()
      return sent
    } catch (cause) {
      const body = cause instanceof ApiError ? cause.body as Record<string, unknown> | null : null
      // A mistake in the name or the text leaves the token good; anything else gets a new one.
      if (!body || !('text' in body || 'name' in body)) token.forget()
      // The page was open too long: once more, with a new token.
      if (attempt || !String(body?.code ?? '').includes('token_expired')) throw cause
    }
  }
}

/** The server's answer by field; `detail` is for the form as a whole. */
export function sendErrors(cause: unknown): { text?: string; name?: string; detail?: string } {
  const body = cause instanceof ApiError && cause.body && typeof cause.body === 'object' ? cause.body as Record<string, unknown> : {}
  const first = (value: unknown) => (Array.isArray(value) ? String(value[0] ?? '') : typeof value === 'string' ? value : '') || undefined
  const errors = { text: first(body.text), name: first(body.name), detail: first(body.detail) ?? first(body.reply_to) }
  return errors.text || errors.name || errors.detail ? errors : { detail: '暫時無法送出，請稍後再試。' }
}

// ---- Showing ---------------------------------------------------------------------------------------------
const clock = new Intl.DateTimeFormat('zh-TW', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
const sameYear = new Intl.DateTimeFormat('zh-TW', { month: 'long', day: 'numeric' })
const otherYear = new Intl.DateTimeFormat('zh-TW', { year: 'numeric', month: 'long', day: 'numeric' })
const full = new Intl.DateTimeFormat('zh-TW', { dateStyle: 'long', timeStyle: 'short', hourCycle: 'h23' })
export const fullTime = (value: string) => full.format(new Date(value))
export function commentTime(value: string, now = new Date()) {
  const then = new Date(value)
  const minutes = Math.floor((now.getTime() - then.getTime()) / 60_000)
  if (minutes < 1) return '剛剛'
  if (minutes < 60) return `${minutes} 分鐘前`
  const day = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
  const days = Math.round((day(now) - day(then)) / 86_400_000)
  if (days === 0) return `今天 ${clock.format(then)}`
  if (days === 1) return `昨天 ${clock.format(then)}`
  return (then.getFullYear() === now.getFullYear() ? sameYear : otherYear).format(then)
}

const NAME_KEY = 'knowledge-hub.comment-name'
export function savedName() {
  try { return localStorage.getItem(NAME_KEY) ?? '' } catch { return '' }
}
export function saveName(name: string) {
  try { localStorage.setItem(NAME_KEY, name) } catch { /* storage may be disabled */ }
}
