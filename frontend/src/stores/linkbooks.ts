// Link books: whether this person may use them. Only admins are even asked about; nobody else hears of them.
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api } from '../api'
import { useSession } from './session'

type Overview = { enabled: boolean; statuses: { value: string; label: string }[]; max_items: number; max_import: number }

export const useLinkBooks = defineStore('linkbooks', () => {
  const session = useSession()
  const enabled = ref(false)
  const statuses = ref<Overview['statuses']>([])
  const maxImport = ref(200)
  const canCreate = computed(() => enabled.value && session.isAdmin)
  let pending: Promise<void> | undefined

  /** Asked once per visit; a failure is asked again by the next page that needs it. */
  function load(force = false) {
    if (!session.isAdmin || session.mfa?.required) return Promise.resolve()
    if (force) pending = undefined
    pending ??= api<Overview>('/api/linkbooks/').then(status => {
      enabled.value = status.enabled
      statuses.value = status.statuses
      maxImport.value = status.max_import
    }).catch(() => { pending = undefined })
    return pending
  }

  return { enabled, canCreate, statuses, maxImport, load }
})
