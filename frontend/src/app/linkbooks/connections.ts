// AI tools connected to link books (docs/docs/LINK_CONNECT_PLAN.md): one connection is one tool on one computer.
export type Connection = {
  id: string
  name: string
  tool: string
  /** signed_out: stopped, signed out by the tool, or brought back by a restore. */
  state: 'active' | 'expired' | 'signed_out'
  books: { id: string; title: string }[]
  default_book: string | null
  links: number
  /** {book id: how many of its links are there}, books it may no longer use included. */
  links_in: Record<string, number>
  last_used_at: string | null
  expires_at: string
  created_at: string
}
export type Connections = { max: number; commands: { connect: string; login: string }; connections: Connection[] }

const date = new Intl.DateTimeFormat('zh-TW', { year: 'numeric', month: 'numeric', day: 'numeric' })
export const day = (value: string) => date.format(new Date(value))
