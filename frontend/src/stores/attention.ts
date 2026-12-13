// P19 (E2＋): what in the management area needs attention — documents with broken links (Editors and Admins)
// and system warnings (Admins). Shown as marks on 管理, its groups and pages, and on the home page.
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api } from '../api'
import { useSession } from './session'

const FRESH_MS = 60_000

export const useAttention = defineStore('attention', () => {
  const session = useSession()
  const brokenDocuments = ref(0)
  const systemWarnings = ref(0)
  // M7a.2: the last backup failed, or the backup service stopped answering.
  const backupWarnings = ref(0)
  // C1.4: the messenger stopped answering, or the Telegram token cannot be used.
  const messengerWarnings = ref(0)
  // F3: the faces service stopped, or the ai service cannot be reached or has no model.
  const aiWarnings = ref(0)
  // Comments that wait for an admin. The review page and the article page keep it current after each action.
  const pendingComments = ref(0)
  let loadedAt = 0
  let pending: Promise<void> | undefined

  async function load(force = false) {
    if (!session.canEdit) return
    if (!force && Date.now() - loadedAt < FRESH_MS) return
    if (pending) return pending
    pending = (async () => {
      const broken = api<{ documents: { issues: { severity: string }[] }[] }>('/api/admin/broken-links/')
        .then(report => { brokenDocuments.value = report.documents.filter(row => row.issues.some(item => item.severity === 'broken')).length })
        .catch(() => undefined)
      const system = session.isAdmin
        ? api<{ warnings: { level: string; key: string }[] }>('/api/admin/system/')
          .then(report => {
            systemWarnings.value = report.warnings.filter(note => note.level !== 'info').length
            backupWarnings.value = report.warnings.filter(note => note.key.startsWith('backup_')).length
            messengerWarnings.value = report.warnings.filter(note => note.key.startsWith('messenger_')).length
            aiWarnings.value = report.warnings.filter(note => note.key === 'faces_stopped' || note.key.startsWith('ai_')).length
          })
          .catch(() => undefined)
        : Promise.resolve()
      const comments = session.isAdmin
        ? api<{ pending: number }>('/api/admin/comments/summary/').then(report => { pendingComments.value = report.pending }).catch(() => undefined)
        : Promise.resolve()
      await Promise.all([broken, system, comments])
      loadedAt = Date.now()
    })().finally(() => { pending = undefined })
    return pending
  }

  /** Marks for a page of the management area: a number, a dot, or nothing. */
  function markOf(page: string): number | 'dot' | undefined {
    if (page === 'app-broken-links' && brokenDocuments.value) return brokenDocuments.value
    if (page === 'app-comments' && pendingComments.value) return pendingComments.value
    if (page === 'app-system' && systemWarnings.value) return 'dot'
    if (page === 'app-maintenance' && backupWarnings.value) return 'dot'
    if (page === 'app-notifications' && messengerWarnings.value) return 'dot'
    if (page === 'app-ai' && aiWarnings.value) return 'dot'
    return undefined
  }
  /** What a number means, for screen readers. */
  const labelOf = (page: string) => page === 'app-comments' ? `${pendingComments.value} 則留言待審核` : `${brokenDocuments.value} 份文件有失效連結`
  const any = computed(() => brokenDocuments.value > 0 || pendingComments.value > 0 || systemWarnings.value > 0)
  return { brokenDocuments, systemWarnings, backupWarnings, messengerWarnings, aiWarnings, pendingComments, load, markOf, labelOf, any }
})
