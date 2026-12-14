// Stars, 為什麼錯, 學會了 and rotation: shown at once, saved one after another, put back when refused.
import { useToast } from 'primevue/usetoast'
import { api } from '../../api'
import { problemOf, type MistakeItem } from './mistakes'

export type Part = Partial<Pick<MistakeItem, 'stars' | 'reason' | 'learned' | 'rotation'>>

export function useItemChanges() {
  const toast = useToast()
  const queues = new Map<string, Promise<void>>()
  const latest = new Map<string, number>()
  /** What the server is known to hold while a choice is on its way. */
  const confirmed = new Map<string, unknown>()
  let clicks = 0

  function failed(summary: string, cause: unknown) {
    toast.add({ severity: 'error', summary, detail: problemOf(cause), life: 6000 })
  }

  /** One field at a time. */
  function change(item: MistakeItem, part: Part) {
    const field = Object.keys(part)[0] as keyof Part
    const key = `${item.id}:${field}`
    if (!confirmed.has(key)) confirmed.set(key, item[field])
    const click = ++clicks
    latest.set(key, click)
    Object.assign(item, part)
    const url = `/api/mistakes/items/${item.id}/`
    const send = async () => {
      try {
        const saved = field === 'learned' ? await api<MistakeItem>(`${url}learned/`, 'PUT', part) : await api<MistakeItem>(url, 'PATCH', part)
        confirmed.set(key, saved[field])
      } catch (cause) {
        failed(`第 ${item.number} 題沒有存成功`, cause)
      }
      if (latest.get(key) !== click) return  // another choice for the same thing is waiting
      Object.assign(item, { [field]: confirmed.get(key) })
      confirmed.delete(key)
    }
    queues.set(item.id, (queues.get(item.id) ?? Promise.resolve()).then(send))
  }
  function noted(item: MistakeItem, saved: MistakeItem) {
    item.note = saved.note
    item.note_revision = saved.note_revision
  }
  return { change, noted, failed }
}
