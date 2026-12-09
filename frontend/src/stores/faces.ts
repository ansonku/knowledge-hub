// F5: whether 人物 shows in the sidebar, and how many suggested faces wait for an admin. Admins only.
import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api } from '../api'
import { useSession } from './session'

const FRESH_MS = 60_000
type Status = { enabled: boolean; has_data: boolean; pending: number; unnamed: number }

export const useFaces = defineStore('faces', () => {
  const session = useSession()
  const visible = ref(false)
  const enabled = ref(false)
  const pending = ref(0)
  const unnamed = ref(0)
  let loadedAt = 0

  async function load(force = false) {
    if (!session.isAdmin) { visible.value = false; return }
    if (!force && Date.now() - loadedAt < FRESH_MS) return
    loadedAt = Date.now()
    try {
      const status = await api<Status>('/api/faces/status/')
      enabled.value = status.enabled
      visible.value = status.enabled || status.has_data
      pending.value = status.pending
      unnamed.value = status.unnamed
    } catch {
      visible.value = false
    }
  }
  return { visible, enabled, pending, unnamed, load }
})
