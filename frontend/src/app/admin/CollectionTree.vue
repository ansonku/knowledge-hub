<script setup lang="ts">
// P28b: the collections on 集合與標籤, dragged by their handle into another order or another collection.
// The rules are in collectionDrop.ts; this draws them and follows the pointer. Touch screens have no handle:
// there the edit button changes the parent.
import { nextTick, onBeforeUnmount, ref, useTemplateRef, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { useTaxonomy, type CategoryNode } from '../../stores/taxonomy'
import { clash, isInside, placeOf, planDrop, planKey, type DropPlan, type Place } from '../collectionDrop'
import UiIcon from '../components/UiIcon.vue'

const props = defineProps<{ /** A collection to point out (just created). */ fresh?: string; deleteBlocker: (node: CategoryNode) => string }>()
const emit = defineEmits<{ create: [parent: string]; edit: [node: CategoryNode]; remove: [node: CategoryNode] }>()

const taxonomy = useTaxonomy()
const list = useTemplateRef<HTMLElement>('list')
const markOf = (name: string) => Array.from(name)[0]?.toUpperCase() ?? '?'

// ---- Moving, the message about it and undo ---------------------------------------------------------
const UNDO_FOR = 8000
const notice = ref<{ text: string; error?: boolean; undo?: { id: string; place: Place } }>()
const moved = ref<string>()
let noticeTimer = 0
let movedTimer = 0
function say(next: NonNullable<typeof notice.value>) {
  notice.value = next
  window.clearTimeout(noticeTimer)
  noticeTimer = window.setTimeout(() => { notice.value = undefined }, UNDO_FOR)
}
async function move(id: string, to: Place, undoing = false) {
  const node = taxonomy.byId(id)
  if (!node) return say({ text: '沒有移動：集合已經變更。', error: true })
  const reason = clash(taxonomy.tree, id, to.parent)
  if (reason) return say({ text: `沒有移動：${reason}。`, error: true })
  const from = placeOf(taxonomy.tree, id)
  const parent = taxonomy.byId(to.parent)?.name
  const request = taxonomy.move(id, to.parent, to.before)
  moved.value = id
  window.clearTimeout(movedTimer)
  movedTimer = window.setTimeout(() => { moved.value = undefined }, 2600)
  say(undoing ? { text: '已復原。' } : {
    text: from.parent === to.parent ? `已調整「${node.name}」的順序` : parent ? `已把「${node.name}」移到「${parent}」底下` : `已把「${node.name}」移到最上層`,
    undo: { id, place: from },
  })
  try {
    await request
  } catch (cause) {
    say({ text: `沒有移動：${cause instanceof Error && cause.message ? cause.message : '無法儲存，請再試一次。'}`, error: true })
  }
}
function undo() {
  const last = notice.value?.undo
  if (last) void move(last.id, last.place, true)
}
async function onKey(event: KeyboardEvent, id: string) {
  if (!event.key.startsWith('Arrow') || event.altKey || event.ctrlKey || event.metaKey) return
  event.preventDefault()
  if (drag) return
  const place = planKey(taxonomy.tree, id, event.key)
  if (!place) return
  void move(id, place)
  // The row moved in the page, which drops the focus.
  await nextTick()
  const handle = rowOf(id)?.querySelector<HTMLElement>('.grip')
  handle?.focus()
  handle?.scrollIntoView({ block: 'nearest' })
}

// ---- Dragging -----------------------------------------------------------------------------------------
// px from the edges of the window where the page starts to scroll; the management menu covers the top.
const EDGE_TOP = 130
const EDGE_BOTTOM = 70
let drag: { id: string; startX: number; startY: number; x: number; y: number } | undefined
const dragging = ref<string>()
const plan = ref<DropPlan>()
const line = ref(0)
const ghost = useTemplateRef<HTMLElement>('ghost')
const ghostAt = ref({ x: 0, y: 0 })
const rowOf = (id: string) => list.value?.querySelector<HTMLElement>(`[data-collection="${id}"]`)
const isLifted = (id: string) => Boolean(dragging.value && isInside(taxonomy.tree, id, dragging.value))

function onDown(event: PointerEvent, id: string) {
  if (event.button || event.pointerType === 'touch' || drag) return
  ;(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId)
  drag = { id, startX: event.clientX, startY: event.clientY, x: event.clientX, y: event.clientY }
}
function onMove(event: PointerEvent) {
  if (!drag) return
  drag.x = event.clientX
  drag.y = event.clientY
  if (!dragging.value) {
    if (Math.hypot(drag.x - drag.startX, drag.y - drag.startY) < 4) return
    dragging.value = drag.id
    notice.value = undefined
    document.documentElement.classList.add('collection-dragging')
    requestAnimationFrame(scroll)
  }
  aim()
}
function aim() {
  if (!drag || !list.value) return
  const rows = Array.from(list.value.querySelectorAll<HTMLElement>('[data-collection]'),
    element => ({ id: element.dataset.collection!, box: element.getBoundingClientRect() }))
  if (!rows.length) return
  const y = drag.y
  const over = rows.find(row => y < row.box.bottom) ?? rows[rows.length - 1]
  const at = Math.min(1, Math.max(0, (y - over.box.top) / over.box.height))
  const step = parseFloat(getComputedStyle(list.value).getPropertyValue('--step')) * parseFloat(getComputedStyle(document.documentElement).fontSize)
  plan.value = planDrop(taxonomy.tree, drag.id, over.id, at, Math.round((drag.x - drag.startX) / step))
  line.value = (at > 0.5 && over.id !== drag.id ? over.box.bottom : over.box.top) - list.value.getBoundingClientRect().top
  ghostAt.value = {
    x: Math.max(8, Math.min(drag.x + 16, window.innerWidth - (ghost.value?.offsetWidth ?? 240) - 8)),
    y: Math.min(drag.y + 14, window.innerHeight - (ghost.value?.offsetHeight ?? 60) - 8),
  }
}
function scroll() {
  if (!drag || !dragging.value) return
  const by = drag.y < EDGE_TOP ? -9 : drag.y > window.innerHeight - EDGE_BOTTOM ? 9 : 0
  if (by) {
    window.scrollBy(0, by)
    aim()
  }
  requestAnimationFrame(scroll)
}
function finish(drop: boolean) {
  const id = dragging.value
  const result = plan.value
  drag = undefined
  dragging.value = undefined
  plan.value = undefined
  document.documentElement.classList.remove('collection-dragging')
  if (!drop || !id || !result) return
  if (!result.ok) say({ text: `沒有移動：${result.reason}。`, error: true })
  else if (!result.same) void move(id, { parent: result.parent, before: result.before })
}
function onEscape(event: KeyboardEvent) {
  if (event.key !== 'Escape' || !drag) return
  event.preventDefault()
  finish(false)
}
window.addEventListener('keydown', onEscape)
// The collections changed under the pointer (reloaded elsewhere): what is being aimed at may be gone.
watch(() => taxonomy.categories, () => { if (drag) finish(false) })
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onEscape)
  window.clearTimeout(noticeTimer)
  window.clearTimeout(movedTimer)
  finish(false)
})
</script>

<template>
  <div>
    <ul ref="list" class="tree">
      <li v-for="node in taxonomy.tree" :key="node.id" class="node" :data-collection="node.id" :style="{ '--depth': node.depth }"
        :class="{ fresh: props.fresh === node.id || moved === node.id, lifted: isLifted(node.id), into: plan?.ok && plan.into === node.id }">
        <button type="button" class="grip" :aria-label="`移動「${node.name}」`" aria-describedby="collection-move-help" title="拖拉移動"
          @pointerdown="onDown($event, node.id)" @pointermove="onMove" @pointerup="finish(true)" @pointercancel="finish(false)"
          @keydown="onKey($event, node.id)">
          <UiIcon name="grip" :size="18" />
        </button>
        <span class="ui-col-mark mark" :class="`ui-col-${node.color || 'gray'}`" aria-hidden="true">{{ markOf(node.name) }}</span>
        <div class="node-text">
          <RouterLink :to="{ name: 'app-collection', params: { id: node.id } }" class="node-name">{{ node.name }}</RouterLink>
          <span v-if="node.description" class="node-desc">{{ node.description }}</span>
        </div>
        <span class="count" :title="`直接收錄 ${node.document_count ?? 0} 份，含子集合共 ${taxonomy.totalOf(node.id)} 份`">
          {{ taxonomy.totalOf(node.id) }} 份
        </span>
        <div class="row-actions">
          <button type="button" class="icon-button" :aria-label="`在「${node.name}」下新增子集合`" title="新增子集合" @click="emit('create', node.id)">
            <UiIcon name="plus" :size="16" />
          </button>
          <button type="button" class="icon-button" :aria-label="`編輯「${node.name}」`" title="編輯" @click="emit('edit', node)">
            <UiIcon name="edit" :size="16" />
          </button>
          <button type="button" class="icon-button danger" :aria-label="`刪除「${node.name}」`"
            :title="deleteBlocker(node) || '刪除'" :disabled="Boolean(deleteBlocker(node))" @click="emit('remove', node)">
            <UiIcon name="trash" :size="16" />
          </button>
        </div>
      </li>
      <li v-if="plan?.ok && !plan.into" class="line" aria-hidden="true" :style="{ top: `${line}px`, '--depth': plan.depth }" />
    </ul>
    <p class="help">
      <span class="with-mouse">按住左邊的把手拖拉：放在兩列中間是排序，放在某一列上是變成它的子集合。按 Esc 取消。公開站也照這個順序。</span>
      <span class="with-touch">要移到其他集合，按鉛筆修改「上層集合」。調整順序請用電腦。</span>
    </p>
    <span id="collection-move-help" class="ui-visually-hidden">用上下鍵調整順序，右鍵放進前一個集合，左鍵移到上一層。</span>

    <Teleport to="body">
      <div v-if="dragging && plan" ref="ghost" class="collection-ghost" :class="{ bad: !plan.ok }" aria-hidden="true"
        :style="{ transform: `translate(${ghostAt.x}px, ${ghostAt.y}px)` }">
        <strong>{{ taxonomy.byId(dragging)?.name }}</strong>
        <span>{{ plan.ok ? plan.text : plan.reason }}</span>
      </div>
      <div class="collection-notice-area" role="status">
        <div v-if="notice" class="collection-notice" :class="{ error: notice.error }">
          <span>{{ notice.text }}</span>
          <button v-if="notice.undo" type="button" @click="undo">復原</button>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.tree { --step: 1.5rem; --start: var(--ui-space-2); position: relative; list-style: none; margin: 0; padding: var(--ui-space-2) 0; }
.node { display: flex; align-items: center; gap: var(--ui-space-3); padding: var(--ui-space-2) var(--ui-space-4) var(--ui-space-2) calc(var(--start) + var(--depth) * var(--step)); }
.node:hover { background: var(--ui-bg-subtle); }
.node.fresh { animation: fresh-row 2.6s ease-out; }
@keyframes fresh-row { from, 40% { background: var(--ui-accent-soft); } to { background: transparent; } }
@media (prefers-reduced-motion: reduce) { .node.fresh { animation: none; background: var(--ui-accent-soft); } }
.node.lifted { opacity: .35; }
.node.into { background: var(--ui-accent-soft); box-shadow: inset 0 0 0 2px var(--ui-accent); }
.grip { flex: none; display: grid; place-items: center; width: 1.75rem; height: 2.25rem; margin-right: calc(-1 * var(--ui-space-1)); padding: 0; border: 0; border-radius: var(--ui-radius-sm); background: transparent; color: var(--ui-text-muted); cursor: grab; }
.grip:hover { background: var(--ui-bg-muted); color: var(--ui-text); }
.mark { width: 1.75rem; height: 1.75rem; font-size: .8125rem; }
.node-text { flex: 1; min-width: 0; display: grid; gap: 1px; }
.node-name { color: var(--ui-text); font-weight: 600; text-decoration: none; overflow-wrap: anywhere; }
.node-name:hover { color: var(--ui-accent); text-decoration: underline; }
.node-desc { color: var(--ui-text-muted); font-size: var(--ui-text-xs); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.count { flex: none; color: var(--ui-text-muted); font-size: var(--ui-text-sm); white-space: nowrap; }
.row-actions { flex: none; display: flex; gap: 2px; }
.icon-button { display: grid; place-items: center; width: 2rem; height: 2rem; border: 0; border-radius: var(--ui-radius-md); background: transparent; color: var(--ui-text-muted); cursor: pointer; }
.icon-button:hover:not(:disabled) { background: var(--ui-bg-muted); color: var(--ui-text); }
.icon-button.danger:hover:not(:disabled) { color: var(--ui-danger); }
.icon-button:disabled { opacity: .35; cursor: default; }
.line { position: absolute; left: calc(var(--start) + 2.25rem + var(--depth) * var(--step)); right: var(--ui-space-3); height: 3px; margin-top: -1.5px; border-radius: 2px; background: var(--ui-accent); pointer-events: none; }
.line::before { content: ''; position: absolute; left: -5px; top: -4px; box-sizing: border-box; width: 11px; height: 11px; border: 3px solid var(--ui-accent); border-radius: 50%; background: var(--ui-bg-surface); }
.help { margin: 0; padding: var(--ui-space-3) var(--ui-space-5); border-top: 1px solid var(--ui-border-subtle); color: var(--ui-text-muted); font-size: var(--ui-text-xs); }
.with-touch { display: none; }

.collection-ghost { position: fixed; z-index: 1000; top: 0; left: 0; display: grid; box-sizing: border-box; max-width: 18rem; padding: var(--ui-space-2) var(--ui-space-3); border: 1px solid var(--ui-border-strong); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); box-shadow: var(--ui-shadow-lg); color: var(--ui-text); font-size: var(--ui-text-md); pointer-events: none; overflow-wrap: anywhere; }
.collection-ghost span { color: var(--ui-accent); font-size: var(--ui-text-sm); }
.collection-ghost.bad { border-color: var(--ui-danger); }
.collection-ghost.bad span { color: var(--ui-danger); }
.collection-notice-area { position: fixed; z-index: 60; left: 0; right: 0; bottom: var(--ui-space-5); display: flex; justify-content: center; padding: 0 var(--ui-space-4); pointer-events: none; }
.collection-notice { display: flex; align-items: center; gap: var(--ui-space-4); min-height: 2.25rem; padding: var(--ui-space-2) var(--ui-space-2) var(--ui-space-2) var(--ui-space-4); border-radius: var(--ui-radius-lg); background: var(--ui-bg-inverse); box-shadow: var(--ui-shadow-lg); color: var(--ui-text-inverse); font-size: var(--ui-text-md); pointer-events: auto; overflow-wrap: anywhere; }
.collection-notice:not(:has(button)) { padding-right: var(--ui-space-4); }
.collection-notice button { flex: none; min-height: 2.25rem; padding: 0 var(--ui-space-4); border: 0; border-radius: var(--ui-radius-md); background: rgb(128 140 160 / .3); color: inherit; font: inherit; font-weight: 600; cursor: pointer; }
.collection-notice button:hover { background: rgb(128 140 160 / .45); }
.collection-notice button:focus-visible { outline: 2px solid currentColor; outline-offset: 2px; }

@media (max-width: 560px) {
  .tree { --step: 1rem; }
  .node { gap: var(--ui-space-2); padding-right: var(--ui-space-2); }
  .node-desc { display: none; }
  .help { padding-inline: var(--ui-space-4); }
}
@media (pointer: coarse) {
  .tree { --start: var(--ui-space-4); }
  .grip, .with-mouse { display: none; }
  .with-touch { display: inline; }
}
</style>
<style>
.collection-dragging, .collection-dragging * { cursor: grabbing !important; user-select: none; }
</style>
