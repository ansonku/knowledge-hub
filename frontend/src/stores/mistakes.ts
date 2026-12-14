// The mistake notebook: whether the site has it switched on, and the choices its pages need.
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api } from '../api'
import { useSession } from './session'

type Overview = { enabled: boolean; reasons: { value: string; label: string }[]; max_items: number; max_note: number }

export const useMistakes = defineStore('mistakes', () => {
  const session = useSession()
  const enabled = ref(false)
  const reasons = ref<Overview['reasons']>([])
  const maxItems = ref(500)
  const maxNote = ref(5000)
  const canCreate = computed(() => enabled.value && session.canEdit)
  let pending: Promise<void> | undefined

  /** Asked once per visit; a failure is asked again by the next page that needs it. */
  function load(force = false) {
    if (force) pending = undefined
    pending ??= api<Overview>('/api/mistakes/').then(status => {
      enabled.value = status.enabled
      reasons.value = status.reasons
      maxItems.value = status.max_items
      maxNote.value = status.max_note
    }).catch(() => { pending = undefined })
    return pending
  }
  const reasonLabel = (value: string) => reasons.value.find(item => item.value === value)?.label ?? ''

  return { enabled, canCreate, reasons, maxItems, maxNote, load, reasonLabel }
})
