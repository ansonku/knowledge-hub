// M7a.2: types and labels for the backup section of 維護與備份 (docs/docs/BACKUP_PLAN.md).
export type BackupJob = {
  id: number
  kind: 'create' | 'delete'
  status: 'queued' | 'running' | 'done' | 'failed'
  step: 'queued' | 'dump' | 'snapshot' | 'finish'
  name: string
  error: string
  requested_by: string | null
  created_at: string
  finished_at: string | null
}

export type Backup = {
  name: string
  kind: 'full' | 'pre-restore' | 'pre-reset'
  source: 'admin' | 'command' | 'pre_restore' | 'pre_reset'
  actor: string
  created_at: string
  revision: string
  hub_version: string
  db_bytes: number
  file_count: number
  file_bytes: number
  frees_bytes: number
  mode: 'link' | 'copy'
  counts: { members: number; admins: number; documents: number } | null
  /** Brought in by start.sh backup-import: kept until deleted by hand, outside the retention count. */
  imported: { at: string; file: string } | null
}

/** M7c: how the last restore or reset ended (state/last-operation.json). */
export type LastOperation = {
  operation: 'restore' | 'reset'
  status: 'done' | 'failed'
  backup: string
  actor: string
  pre: string | null
  started_at: string
  finished_at: string
  error?: string
  missing?: number
  extra?: number
  undone?: 'rolled_back' | 'finished_reset' | 'files_put_back' | 'nothing_changed' | 'failed'
}

/** M7c: what the reset dialog needs. */
export type SiteInfo = {
  site_name: string
  mfa: boolean
  worker_online: boolean
  space: { free_bytes: number; need_bytes: number; enough: boolean } | null
}

export type BackupOverview = {
  backups: Backup[]
  job: BackupJob | null
  last_job: BackupJob | null
  failures: BackupJob[]
  state: { scanned_at: string | null; used_bytes: number; disk_total_bytes: number | null; disk_free_bytes: number | null; worker_online: boolean }
  keep: { full: number; pre_restore: number; pre_reset: number }
  revision: string
  last_operation: LastOperation | null
}

export const sourceLabels: Record<Backup['source'], string> = { admin: '管理中心', command: '指令', pre_restore: '還原前自動', pre_reset: '重設前自動' }

export const steps: { key: BackupJob['step']; label: string }[] = [
  { key: 'queued', label: '排隊中' },
  { key: 'dump', label: '匯出資料庫' },
  { key: 'snapshot', label: '建立檔案快照' },
  { key: 'finish', label: '檢查並完成' },
]

export const restoreCommand = (name: string) => `sudo ./start.sh backup-restore ${name}`
export const EXPORT_FOLDER = '/目的資料夾'
export const exportCommand = (name: string) => `sudo ./start.sh backup-export ${name} ${EXPORT_FOLDER}`

const stamp = new Intl.DateTimeFormat('zh-TW', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
/** "12/01 15:30" */
export const backupTime = (value: string) => stamp.format(new Date(value))

type MaintenanceStatus = { active: boolean; finished_at?: string | null }
const maintenanceStatus = () => fetch('/api/maintenance', { cache: 'no-store' }).then(r => r.json() as Promise<MaintenanceStatus>).catch(() => null)

/** M7c: when the last restore or reset finished, read before asking for a new one. */
export async function lastFinished() {
  return (await maintenanceStatus())?.finished_at ?? null
}

/** M7c: after a restore or reset is queued, follow it: to the maintenance page while it runs, or straight on once
 * it has finished (a small site takes about a second, so it may never be seen running). Sign-ins are cleared by
 * then, so "straight on" is the site's front door. */
export async function followOperation(before: string | null, timeoutMs = 60_000) {
  const until = Date.now() + timeoutMs
  while (Date.now() < until) {
    const status = await maintenanceStatus()
    if (status?.active) {
      window.location.assign('/maintenance/')
      return true
    }
    if (status && status.finished_at && status.finished_at !== before) {
      window.location.assign('/')
      return true
    }
    await new Promise(resolve => setTimeout(resolve, 700))
  }
  return false
}
