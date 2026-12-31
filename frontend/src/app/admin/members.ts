import type { Role } from '../../stores/session'

/** Shapes from /api/users/ (admin only); mutations go through the Django form endpoints. */
export type MemberRow = {
  id: string
  username: string
  email: string
  display_name: string
  role: Role
  is_active: boolean
  pending_activation: boolean
  last_login: string | null
  date_joined: string
}
/** Django messages from the last form submission. */
export type Notice = { text: string; warning: boolean }
export type MemberContext = { csrf_token: string; roles: [Role, string][]; notices: Notice[] }
export type MemberListing = MemberContext & { results: MemberRow[]; count: number; page: number; page_count: number }
export type MemberDetail = MemberContext & {
  account: MemberRow & { mfa_enabled: boolean; google_linked: boolean; is_self: boolean }
  actions: [string, string][]
  audit: { id: number; action: string; created_at: string; actor: string | null; reason: string | null }[]
}

export const FORM_LIST = '/accounts/manage/'
export const formFor = (id: string) => `/accounts/manage/${encodeURIComponent(id)}/`

export const roleLabels: Record<Role, string> = { admin: 'Admin', editor: 'Editor', viewer: 'Viewer' }
export const roleHints: Record<Role, string> = {
  admin: '管理成員、集合與標籤、公開文章，可永久刪除文件',
  editor: '上傳與編輯文件、管理集合與標籤',
  viewer: '閱讀、搜尋、下載與比較版本',
}

export type MemberStatus = 'active' | 'pending' | 'disabled'
export function statusOf(member: Pick<MemberRow, 'is_active' | 'pending_activation'>): MemberStatus {
  if (member.pending_activation) return 'pending'
  return member.is_active ? 'active' : 'disabled'
}
export const statusLabels: Record<MemberStatus, string> = { active: '使用中', pending: '待啟用', disabled: '已停用' }

const auditLabels: Record<string, string> = {
  invited: '建立帳號並寄出邀請',
  activated: '完成帳號啟用',
  activation_resent: '重寄啟用信',
  role_changed: '變更角色',
  enabled: '重新啟用帳號',
  disabled: '停用帳號',
  password_reset_requested: '寄送密碼重設信',
  password_changed: '變更密碼',
  password_reset: '重設密碼',
  mfa_enabled: '啟用雙因素驗證',
  mfa_disabled: '停用雙因素驗證',
  mfa_admin_reset: '管理員重設雙因素驗證',
  display_name_changed: '變更顯示名稱',
  google_linked: '綁定 Google 帳號',
  google_unlinked: '解除 Google 綁定',
  login: '登入',
  logout: '登出',
  site_notice_enabled: '開啟公告橫幅',
  site_notice_updated: '更新公告橫幅',
  site_notice_disabled: '關閉公告橫幅',
  maintenance_run: '執行系統維護',
  backup_create: '建立備份',
  backup_create_failed: '備份失敗',
  backup_schedule_updated: '更改自動備份',
  backup_delete: '刪除備份',
  backup_delete_failed: '刪除備份失敗',
  site_restore: '從管理中心還原網站',
  site_restore_failed: '還原網站失敗',
  setup_takeover: '從備份還原後接手管理員',
  site_gallery_updated: '更新相簿與燈箱設定',
  site_cover_ratio_updated: '更改卡片封面比例',
  site_wording_updated: '更改公開站用詞',
  comment_settings_updated: '更改留言設定',
  mistake_settings_updated: '更改錯題本設定',
  linkbook_settings_updated: '更改連結本設定',
  link_connection_added: '新增 AI 工具連線',
  link_connection_signed_in: '重新登入 AI 工具連線',
  link_connection_changed: '更改 AI 工具連線設定',
  link_connection_stopped: '停用 AI 工具連線',
  link_connection_removed: '刪除 AI 工具連線',
  clipper_settings_updated: '更改網頁剪藏設定',
  clip_connection_added: '新增網頁剪藏連線',
  clip_connection_signed_in: '重新登入網頁剪藏連線',
  clip_connection_stopped: '停用網頁剪藏連線',
  clip_connection_removed: '刪除網頁剪藏連線',
  notifications_updated: '更改通知設定',
  comments_approve: '核准留言',
  comments_approve_trust: '核准留言，之後免審核',
  comments_delete: '刪除留言',
  comments_delete_block: '刪除留言並封鎖訪客',
  comments_untrust: '取消訪客的免審核',
  comments_unblock: '解除封鎖訪客',
  comments_undone: '復原留言的處理',
}
export const auditLabel = (action: string) => auditLabels[action] ?? action
export const memberName = (member: Pick<MemberRow, 'display_name' | 'username'>) => member.display_name || member.username
export const initialOf = (name: string) => Array.from(name)[0]?.toUpperCase() ?? '?'
