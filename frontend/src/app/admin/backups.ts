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
}

export type BackupOverview = {
  backups: Backup[]
  job: BackupJob | null
  last_job: BackupJob | null
  failures: BackupJob[]
  state: { scanned_at: string | null; used_bytes: number; disk_total_bytes: number | null; disk_free_bytes: number | null; worker_online: boolean }
  keep: { full: number; pre_restore: number; pre_reset: number }
  revision: string
}

export const sourceLabels: Record<Backup['source'], string> = { admin: '管理中心', command: '指令', pre_restore: '還原前自動', pre_reset: '重設前自動' }

export const steps: { key: BackupJob['step']; label: string }[] = [
  { key: 'queued', label: '排隊中' },
  { key: 'dump', label: '匯出資料庫' },
  { key: 'snapshot', label: '建立檔案快照' },
  { key: 'finish', label: '檢查並完成' },
]

export const restoreCommand = (name: string) => `sudo ./start.sh backup-restore ${name}`

const stamp = new Intl.DateTimeFormat('zh-TW', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
/** "12/01 15:30" */
export const backupTime = (value: string) => stamp.format(new Date(value))
