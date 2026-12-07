// P28b: where a dragged collection would go. No DOM here: rows in, a place (or the reason why not) out.
export type DropRow = { id: string; name: string; parent: string | null; depth: number }
/** A place among the collections: under `parent` (null: the top level), in front of `before` (null: last). */
export type Place = { parent: string | null; before: string | null }
export type DropPlan =
  | { ok: false; reason: string }
  | (Place & { ok: true; text: string; /** Already there. */ same: boolean; depth: number; /** Goes into this row; otherwise between two rows. */ into?: string })

const find = (rows: DropRow[], id: string | null) => rows.find(row => row.id === id)
const children = (rows: DropRow[], parent: string | null, without?: string) =>
  rows.filter(row => row.parent === parent && row.id !== without)

export function isInside(rows: DropRow[], id: string, ancestor: string) {
  for (let row = find(rows, id); row; row = find(rows, row.parent)) if (row.id === ancestor) return true
  return false
}

/** Where a collection is now; moving it back there undoes a move. */
export function placeOf(rows: DropRow[], id: string): Place {
  const parent = find(rows, id)?.parent ?? null
  const siblings = children(rows, parent)
  return { parent, before: siblings[siblings.findIndex(row => row.id === id) + 1]?.id ?? null }
}

/** The server compares names without case too. */
export function clash(rows: DropRow[], id: string, parent: string | null) {
  const name = find(rows, id)?.name.toLowerCase()
  if (find(rows, id)?.parent === parent || !children(rows, parent, id).some(row => row.name.toLowerCase() === name)) return ''
  return `${parent ? `「${find(rows, parent)?.name}」裡` : '最上層'}已經有同名的集合`
}

/**
 * `over` is the row under the pointer and `at` how far down that row it is (0 to 1): the middle half means
 * "into it", the quarters above and below mean "between rows". `shift` is how many levels the pointer moved
 * sideways, which picks the level where the gap between two rows allows several.
 */
export function planDrop(rows: DropRow[], id: string, over: string, at: number, shift: number): DropPlan {
  const dragged = find(rows, id)
  const target = find(rows, over)
  if (!dragged || !target) return { ok: false, reason: '集合已經變更' }
  if (over !== id && isInside(rows, over, id)) return { ok: false, reason: '不能移到自己的子集合底下' }
  const rest = rows.filter(row => !isInside(rows, row.id, id))
  const now = placeOf(rows, id)
  const result = (place: Place, depth: number, text: string, into?: string): DropPlan => {
    const reason = clash(rows, id, place.parent)
    if (reason) return { ok: false, reason }
    const same = place.parent === now.parent && place.before === now.before
    return { ok: true, ...place, depth, same, into, text: same ? '放回原位' : text }
  }

  if (over !== id && at >= 0.25 && at <= 0.75) {
    return result({ parent: over, before: null }, target.depth + 1, `放進「${target.name}」`, over)
  }
  // Between `previous` and `next`, both without the dragged collection and what is in it.
  const index = over === id ? rest.findIndex(row => rows.indexOf(row) > rows.indexOf(dragged)) : rest.indexOf(target) + (at > 0.5 ? 1 : 0)
  const gap = index < 0 ? rest.length : index
  const previous: DropRow | undefined = rest[gap - 1]
  const lowest = rest[gap]?.depth ?? 0
  // Over its own row it may also stay (or become) the only child of the row above.
  const deepest = Math.max(lowest, previous ? previous.depth + (over === id ? 1 : 0) : 0)
  const depth = Math.min(deepest, Math.max(lowest, dragged.depth + shift))
  if (!previous || depth > previous.depth) {
    const parent = previous?.id ?? null
    return result({ parent, before: children(rows, parent, id)[0]?.id ?? null }, depth,
      `${previous ? `在「${previous.name}」裡` : '在最上層'}，排在最前面`)
  }
  let after = previous
  while (after.depth > depth) after = find(rows, after.parent)!
  const siblings = children(rows, after.parent, id)
  return result({ parent: after.parent, before: siblings[siblings.indexOf(after) + 1]?.id ?? null }, depth,
    `${after.parent ? `在「${find(rows, after.parent)?.name}」裡` : '在最上層'}，排在「${after.name}」後面`)
}

/** The arrow keys on a handle: up and down among its siblings, right into the one above, left out of its parent. */
export function planKey(rows: DropRow[], id: string, key: string): Place | undefined {
  const row = find(rows, id)
  if (!row) return undefined
  const siblings = children(rows, row.parent)
  const index = siblings.indexOf(row)
  if (key === 'ArrowUp' && index > 0) return { parent: row.parent, before: siblings[index - 1].id }
  if (key === 'ArrowDown' && index < siblings.length - 1) return { parent: row.parent, before: siblings[index + 2]?.id ?? null }
  if (key === 'ArrowRight' && index > 0) return { parent: siblings[index - 1].id, before: null }
  if (key === 'ArrowLeft' && row.parent) return placeOf(rows, row.parent) // right after its parent
  return undefined
}
