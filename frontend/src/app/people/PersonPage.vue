<script setup lang="ts">
// F5: one person — their photos (with whom, by month or album), 待確認 (faces suggested for them, confirmed or
// rejected in a batch, 找出更多 below the usual threshold) and 已確認的臉; rename, merge, hide, delete
// (docs/docs/AI_SERVICE_PLAN.md, 畫面 2 and 5). Admins only.
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import Select from 'primevue/select'
import Skeleton from 'primevue/skeleton'
import { useConfirm } from 'primevue/useconfirm'
import { useToast } from 'primevue/usetoast'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '../../api'
import { useFaces } from '../../stores/faces'
import { useSite } from '../../stores/site'
import UiIcon from '../components/UiIcon.vue'
import NameDialog from './NameDialog.vue'
import { cropUrl, monthOf, openPhotos, score, thumbUrl, type Brief, type Face, type Person, type PersonRow, type Photo } from './people'

type Tab = 'photos' | 'pending' | 'confirmed'
const route = useRoute()
const router = useRouter()
const toast = useToast()
const confirm = useConfirm()
const site = useSite()
const facesStore = useFaces()

const id = computed(() => Number(route.params.id))
const tab = computed<Tab>(() => (['pending', 'confirmed'].includes(String(route.query.tab)) ? route.query.tab : 'photos') as Tab)
const withIds = computed(() => String(route.query.with ?? '').split(',').map(Number).filter(Boolean))
const person = ref<Person>()
const error = ref('')
const people = ref<PersonRow[]>([])
const working = ref(false)

function failed(cause: unknown, fallback: string) {
  toast.add({ severity: 'error', summary: cause instanceof ApiError ? cause.message : fallback, life: 6000 })
}
async function loadPerson() {
  try {
    person.value = await api<Person>(`/api/faces/people/${id.value}/`)
    error.value = ''
  } catch (cause) {
    error.value = cause instanceof ApiError && cause.status === 404 ? '找不到這個人，可能已經合併或刪除。' : '無法載入人物。'
  }
}
async function loadPeople() {
  try {
    people.value = (await api<{ people: PersonRow[] }>('/api/faces/people/?hidden=1')).people
  } catch { /* only the pickers need it */ }
}
const others = computed(() => people.value.filter(row => row.id !== id.value))
function goTab(next: Tab) {
  void router.replace({ query: { ...route.query, tab: next === 'photos' ? undefined : next } })
}
async function refreshAll() {
  await Promise.all([loadPerson(), loadPeople(), facesStore.load(true)])
}

// ---- 照片 ----------------------------------------------------------------------------------------------------
const photos = ref<Photo[]>([])
const photoTotal = ref(0)
const company = ref<(Brief & { count: number })[]>([])
const photosLoading = ref(false)
const grouping = ref<'month' | 'album'>('month')
const GROUPINGS = [{ value: 'month', label: '依月份分組' }, { value: 'album', label: '依相簿分組' }]
async function loadPhotos(more = false) {
  photosLoading.value = true
  try {
    const offset = more ? photos.value.length : 0
    const result = await api<{ total: number; photos: Photo[]; together: (Brief & { count: number })[] }>(
      `/api/faces/people/${id.value}/photos/?offset=${offset}&limit=120${withIds.value.length ? `&with=${withIds.value.join(',')}` : ''}`)
    photos.value = more ? [...photos.value, ...result.photos] : result.photos
    photoTotal.value = result.total
    company.value = result.together
  } catch (cause) {
    failed(cause, '無法載入照片。')
  } finally {
    photosLoading.value = false
  }
}
const groups = computed(() => {
  const found = new Map<string, { key: string; label: string; document?: string; photos: { photo: Photo; index: number }[] }>()
  photos.value.forEach((photo, index) => {
    const head = grouping.value === 'album' ? { key: photo.document, label: photo.title || '（未命名）', document: photo.document } : monthOf(photo)
    const group = found.get(head.key) ?? { ...head, photos: [] }
    group.photos.push({ photo, index })
    found.set(head.key, group)
  })
  return [...found.values()]
})
function toggleWith(other: number) {
  const next = withIds.value.includes(other) ? withIds.value.filter(value => value !== other) : [...withIds.value, other]
  void router.replace({ query: { ...route.query, with: next.length ? next.join(',') : undefined } })
}
const withNames = computed(() => withIds.value.map(other => people.value.find(row => row.id === other)?.name ?? company.value.find(row => row.id === other)?.name).filter(Boolean))

// ---- 待確認 and 已確認的臉 ------------------------------------------------------------------------------------------
const faces = ref<Face[]>([])
const facesTotal = ref(0)
const threshold = ref(0.5)
const facesLoading = ref(false)
const selected = ref(new Set<number>())
async function loadFaces() {
  facesLoading.value = true
  try {
    const state = tab.value === 'confirmed' ? 'confirmed' : 'suggested'
    const result = await api<{ total: number; threshold: number; faces: Face[] }>(`/api/faces/people/${id.value}/faces/?state=${state}&limit=200`)
    faces.value = result.faces
    facesTotal.value = result.total
    threshold.value = result.threshold
    // 待確認: the clearly similar ones start selected.
    selected.value = new Set(tab.value === 'pending' ? result.faces.filter(face => (face.score ?? 0) >= result.threshold + 0.05).map(face => face.id) : [])
  } catch (cause) {
    failed(cause, '無法載入臉。')
  } finally {
    facesLoading.value = false
  }
}
function toggle(face: number) {
  const next = new Set(selected.value)
  if (next.has(face)) next.delete(face)
  else next.add(face)
  selected.value = next
}
const candidates = computed(() => [...faces.value, ...found.value.filter(face => !faces.value.some(row => row.id === face.id))])
const listed = computed(() => tab.value === 'pending' ? candidates.value : faces.value)
const allSelected = computed(() => listed.value.length > 0 && listed.value.every(face => selected.value.has(face.id)))
function selectAll() {
  selected.value = allSelected.value ? new Set() : new Set(listed.value.map(face => face.id))
}
async function act(action: string, message: string, extra: Record<string, unknown> = {}) {
  const ids = [...selected.value]
  if (!ids.length) return
  working.value = true
  try {
    await api('/api/faces/faces/', 'POST', { action, faces: ids, ...extra })
    toast.add({ severity: 'success', summary: message, life: 2500 })
    found.value = found.value.filter(face => !selected.value.has(face.id))
    await Promise.all([loadFaces(), refreshAll()])
  } catch (cause) {
    failed(cause, '無法儲存，請稍後再試。')
  } finally {
    working.value = false
  }
}
const confirmSelected = () => act('confirm', `已確認 ${selected.value.size} 張是${person.value?.name}`, { person: id.value })
const rejectSelected = () => act('reject', `已標記 ${selected.value.size} 張不是${person.value?.name}`, { person: id.value })
function unassignSelected() {
  confirm.require({
    header: `移出${person.value?.name}`,
    message: `${selected.value.size} 張臉會回到「還沒命名」。之後可能又被建議成${person.value?.name}；確定不是的話，請改用「不是${person.value?.name}」。`,
    acceptProps: { label: '移出' }, rejectProps: { label: '取消', text: true, severity: 'secondary' },
    accept: () => void act('unassign', `已移出 ${selected.value.size} 張臉`),
  })
}
const reassignOpen = ref(false)
const reassigning = computed(() => listed.value.filter(face => selected.value.has(face.id)))
async function reassigned(message: string) {
  toast.add({ severity: 'success', summary: message, life: 2500 })
  await Promise.all([loadFaces(), refreshAll()])
}
async function setCover() {
  const [face] = selected.value
  working.value = true
  try {
    person.value = await api<Person>(`/api/faces/people/${id.value}/`, 'PATCH', { cover: face })
    toast.add({ severity: 'success', summary: '已換大頭照', life: 2500 })
    selected.value = new Set()
  } catch (cause) {
    failed(cause, '無法換大頭照。')
  } finally {
    working.value = false
  }
}
async function openFace(face: Face) {
  await openPhotos([{ image: face.image, document: face.document, title: face.title, width: 0, height: 0, date: '', taken: false }], 0, site.lightboxLook)
}

// 找出更多: the faces service compares every face with this person, down to a lower similarity.
const found = ref<Face[]>([])
const lower = ref(0.4)
const searching = ref(false)
const searched = ref(false)
let poll: number | undefined
onBeforeUnmount(() => window.clearTimeout(poll))
async function findMore() {
  searching.value = true
  window.clearTimeout(poll)
  try {
    let job = await api<{ id: number; status: string; error: string; faces: Face[] }>(`/api/faces/people/${id.value}/similar/`, 'POST', { threshold: lower.value })
    const started = Date.now()
    while (job.status === 'pending' && Date.now() - started < 60_000) {
      await new Promise(resolve => { poll = window.setTimeout(resolve, 1500) })
      job = await api(`/api/faces/jobs/${job.id}/`)
    }
    if (job.status === 'pending') throw new Error('faces 服務沒有回應，請稍後再試。')
    if (job.status === 'failed') throw new Error(job.error || '無法找出更多。')
    found.value = job.faces.filter(face => !faces.value.some(row => row.id === face.id))
    searched.value = true
  } catch (cause) {
    toast.add({ severity: 'error', summary: cause instanceof Error ? cause.message : '無法找出更多。', life: 6000 })
  } finally {
    searching.value = false
  }
}

// ---- The person ---------------------------------------------------------------------------------------------
const renameOpen = ref(false)
const renameText = ref('')
const renameError = ref('')
function openRename() {
  renameText.value = person.value?.name ?? ''
  renameError.value = ''
  renameOpen.value = true
}
async function saveRename() {
  working.value = true
  renameError.value = ''
  try {
    person.value = await api<Person>(`/api/faces/people/${id.value}/`, 'PATCH', { name: renameText.value })
    renameOpen.value = false
    void loadPeople()
  } catch (cause) {
    renameError.value = cause instanceof ApiError ? cause.message : '無法改名。'
  } finally {
    working.value = false
  }
}
async function toggleHidden() {
  if (!person.value) return
  try {
    person.value = await api<Person>(`/api/faces/people/${id.value}/`, 'PATCH', { hidden: !person.value.hidden })
    toast.add({ severity: 'success', life: 2500, summary: person.value.hidden ? '已隱藏，人物總覽預設不顯示' : '已取消隱藏' })
  } catch (cause) {
    failed(cause, '無法儲存。')
  }
}
const mergeOpen = ref(false)
const mergeInto = ref<number | null>(null)
const mergeTarget = computed(() => people.value.find(row => row.id === mergeInto.value))
async function saveMerge() {
  if (!mergeTarget.value) return
  working.value = true
  try {
    await api(`/api/faces/people/${id.value}/merge/`, 'POST', { into: mergeTarget.value.id })
    mergeOpen.value = false
    toast.add({ severity: 'success', life: 3000, summary: `已合併到${mergeTarget.value.name}` })
    void facesStore.load(true)
    await router.replace({ name: 'app-person', params: { id: mergeTarget.value.id } })
  } catch (cause) {
    failed(cause, '無法合併。')
  } finally {
    working.value = false
  }
}
function askDelete() {
  confirm.require({
    header: `刪除${person.value?.name}`,
    message: `這個人的 ${person.value?.confirmed ?? 0} 張臉會回到「還沒命名」，照片和文件不受影響。`,
    acceptProps: { label: '刪除', severity: 'danger' }, rejectProps: { label: '取消', text: true, severity: 'secondary' },
    accept: async () => {
      try {
        await api(`/api/faces/people/${id.value}/`, 'DELETE')
        toast.add({ severity: 'success', life: 3000, summary: `已刪除${person.value?.name}` })
        void facesStore.load(true)
        await router.push({ name: 'app-people' })
      } catch (cause) {
        failed(cause, '無法刪除。')
      }
    },
  })
}

const sinceYear = computed(() => person.value?.since ? new Date(person.value.since).getFullYear() : undefined)

watch(id, () => {
  person.value = undefined
  found.value = []
  searched.value = false
  void loadPerson()
  void loadPeople()
}, { immediate: true })
watch([id, tab, withIds], () => {
  if (tab.value === 'photos') void loadPhotos()
  else void loadFaces()
}, { immediate: true })
// Suggestions arrive from the faces service in the background: counts are read again on every tab.
watch(tab, () => { found.value = []; searched.value = false; void loadPerson() })
</script>

<template>
  <div class="page">
    <RouterLink :to="{ name: 'app-people' }" class="back">← 人物</RouterLink>
    <Message v-if="error" severity="error">{{ error }}</Message>
    <Skeleton v-else-if="!person" height="6rem" />
    <template v-else>
      <header class="person-head">
        <img v-if="person.cover" :src="cropUrl(person.cover)" alt="" class="avatar">
        <span v-else class="avatar blank" aria-hidden="true">{{ person.name.slice(0, 1) }}</span>
        <div class="title">
          <h1>{{ person.name }}<span v-if="person.hidden" class="tag">已隱藏</span></h1>
          <p class="subtitle">{{ person.photos }} 張照片・{{ person.albums }} 份文件<template v-if="sinceYear">・{{ sinceYear }} 年起</template></p>
        </div>
        <div class="actions">
          <Button label="改名" size="small" outlined @click="openRename" />
          <Button label="合併到…" size="small" outlined :disabled="!others.length" @click="mergeInto = null; mergeOpen = true" />
          <Button :label="person.hidden ? '取消隱藏' : '隱藏'" size="small" outlined @click="toggleHidden" />
          <Button label="刪除…" size="small" text severity="danger" @click="askDelete" />
        </div>
      </header>

      <nav class="tabs" aria-label="檢視">
        <button type="button" class="tab" :class="{ current: tab === 'photos' }" :aria-current="tab === 'photos' ? 'page' : undefined" @click="goTab('photos')">照片 {{ person.photos }}</button>
        <button type="button" class="tab" :class="{ current: tab === 'pending' }" :aria-current="tab === 'pending' ? 'page' : undefined" @click="goTab('pending')">
          待確認 <span v-if="person.pending" class="tab-badge">{{ person.pending }}</span><template v-else>0</template>
        </button>
        <button type="button" class="tab" :class="{ current: tab === 'confirmed' }" :aria-current="tab === 'confirmed' ? 'page' : undefined" @click="goTab('confirmed')">已確認的臉 {{ person.confirmed }}</button>
      </nav>

      <!-- 照片 -->
      <section v-if="tab === 'photos'" class="panel" aria-label="照片">
        <div v-if="photos.length || withIds.length" class="with">
          <span v-if="company.length" class="with-label">和誰一起</span>
          <button v-for="other in company" :key="other.id" type="button" class="with-chip" :class="{ on: withIds.includes(other.id) }"
            :aria-pressed="withIds.includes(other.id)" @click="toggleWith(other.id)">{{ other.name }} <span class="n">{{ other.count }}</span></button>
          <Select v-model="grouping" :options="GROUPINGS" option-label="label" option-value="value" aria-label="分組" class="grouping" />
        </div>
        <p v-if="withIds.length" class="note">只顯示同時有{{ [person.name, ...withNames].join('、') }}的照片：{{ photoTotal }} 張。</p>
        <Skeleton v-if="photosLoading && !photos.length" height="12rem" />
        <p v-else-if="!photos.length" class="note">還沒有照片。到「待確認」確認建議的臉，照片就會出現在這裡。</p>
        <section v-for="group in groups" :key="group.key" class="group">
          <div class="group-head">
            <h2>{{ group.label }}</h2><span class="note">{{ group.photos.length }} 張</span>
            <RouterLink v-if="group.document" :to="{ name: 'app-document', params: { id: group.document } }" class="open">開啟文件</RouterLink>
          </div>
          <ul class="photos">
            <li v-for="item in group.photos" :key="item.photo.image">
              <button type="button" class="photo" :aria-label="`開啟照片（${item.photo.title}）`" @click="openPhotos(photos, item.index, site.lightboxLook)">
                <img :src="thumbUrl(item.photo.image)" alt="" loading="lazy">
              </button>
            </li>
          </ul>
        </section>
        <Button v-if="photos.length < photoTotal" label="載入更多" size="small" outlined :loading="photosLoading" class="more" @click="loadPhotos(true)" />
      </section>

      <!-- 待確認 and 已確認的臉 -->
      <section v-else class="panel" :aria-label="tab === 'pending' ? '待確認' : '已確認的臉'">
        <p class="note">
          <template v-if="tab === 'pending'">系統覺得可能是{{ person.name }}的臉（相似度 {{ score(threshold) }} 以上），高於 {{ score(threshold + 0.05) }} 的預先勾選。點臉可以看整張照片。</template>
          <template v-else>用來代表{{ person.name }}的臉：越多、越多樣，建議越準。選錯的請移出或改成別人。</template>
        </p>
        <Skeleton v-if="facesLoading && !faces.length" height="10rem" />
        <p v-else-if="!listed.length" class="note empty">{{ tab === 'pending' ? '目前沒有待確認的臉。' : '還沒有確認的臉。' }}</p>
        <ul v-else class="faces">
          <li v-for="face in listed" :key="face.id" class="face" :class="{ on: selected.has(face.id), extra: !faces.includes(face) }">
            <button type="button" class="face-image" :aria-label="`看整張照片（${face.title}）`" @click="openFace(face)">
              <img :src="cropUrl(face.id)" alt="" loading="lazy">
            </button>
            <label class="face-meta">
              <input type="checkbox" :checked="selected.has(face.id)" :aria-label="`選取（${face.title}）`" @change="toggle(face.id)">
              <span class="face-title">{{ face.title || '（未命名）' }}</span>
              <span v-if="tab === 'pending' && face.score != null" class="face-score" :class="{ high: face.score >= threshold + 0.05 }">{{ score(face.score) }}</span>
              <span v-else-if="person.cover === face.id" class="face-score">大頭照</span>
            </label>
            <span v-if="tab === 'pending' && face.state === 'suggested' && face.suggested && face.suggested.id !== person.id" class="face-other">建議：{{ face.suggested.name }}</span>
            <span v-else-if="tab === 'pending' && face.person" class="face-other">已是：{{ face.person.name }}</span>
          </li>
        </ul>

        <div v-if="listed.length" class="bar" role="toolbar" aria-label="批次操作">
          <button type="button" class="link" @click="selectAll">{{ allSelected ? '全不選' : '全選' }}</button>
          <span class="note">已選 {{ selected.size }} 張</span>
          <span class="spacer" />
          <template v-if="tab === 'pending'">
            <Button :label="`選取的不是${person.name}`" size="small" outlined :disabled="!selected.size || working" @click="rejectSelected" />
            <Button :label="`確認是${person.name}`" size="small" :disabled="!selected.size || working" :loading="working" @click="confirmSelected" />
          </template>
          <template v-else>
            <Button label="設為大頭照" size="small" text :disabled="selected.size !== 1 || working" @click="setCover" />
            <Button label="改成別人…" size="small" outlined :disabled="!selected.size || working" @click="reassignOpen = true" />
            <Button :label="`不是${person.name}`" size="small" outlined :disabled="!selected.size || working" @click="rejectSelected" />
            <Button label="移出…" size="small" outlined severity="secondary" :disabled="!selected.size || working" @click="unassignSelected" />
          </template>
        </div>

        <div v-if="tab === 'pending'" class="find">
          <div>
            <h2>找出更多</h2>
            <p class="note">用{{ person.name }}已確認的 {{ person.confirmed }} 張臉，比對所有照片裡還沒確認的臉，包括不清楚的。門檻放低會多找到一些，也會多一些不是的。</p>
          </div>
          <label for="lower" class="note">至少相似</label>
          <input id="lower" v-model.number="lower" type="range" min="0.3" :max="threshold" step="0.01" class="range">
          <span class="value">{{ score(lower) }}</span>
          <Button label="找出更多" size="small" outlined :loading="searching" :disabled="!person.confirmed" @click="findMore" />
          <p v-if="searched" class="note found" role="status">{{ found.length ? `多找到 ${found.length} 張，已加在上面（沒有預先勾選）。` : '沒有找到更多。' }}</p>
        </div>
      </section>
    </template>

    <NameDialog v-model="reassignOpen" :faces="reassigning" :people="others" title="改成別人" @done="reassigned" />

    <Dialog v-model:visible="renameOpen" header="改名" modal :closable="!working" :style="{ width: 'min(94vw, 28rem)' }">
      <form class="dialog" @submit.prevent="saveRename">
        <label for="rename" class="label">名字</label>
        <InputText id="rename" v-model="renameText" maxlength="60" autocomplete="off" :disabled="working" :invalid="Boolean(renameError)" autofocus />
        <Message v-if="renameError" severity="error" size="small">{{ renameError }}</Message>
        <div class="dialog-actions">
          <Button type="button" label="取消" text severity="secondary" :disabled="working" @click="renameOpen = false" />
          <Button type="submit" label="儲存" :loading="working" :disabled="!renameText.trim() || renameText.trim() === person?.name" />
        </div>
      </form>
    </Dialog>

    <Dialog v-model:visible="mergeOpen" :header="`把${person?.name ?? ''}合併到…`" modal :closable="!working" :style="{ width: 'min(94vw, 30rem)' }">
      <form class="dialog" @submit.prevent="saveMerge">
        <p class="note">同一個人被命名成兩個人時使用。{{ person?.name }}的臉都會移到選的人，{{ person?.name }}這個名字會刪除。</p>
        <label for="merge-into" class="label">合併到</label>
        <Select v-model="mergeInto" :options="others" option-label="name" option-value="id" input-id="merge-into" filter placeholder="選一個人" />
        <div class="dialog-actions">
          <Button type="button" label="取消" text severity="secondary" :disabled="working" @click="mergeOpen = false" />
          <Button type="submit" :label="mergeTarget ? `合併到${mergeTarget.name}` : '合併'" :loading="working" :disabled="!mergeTarget" />
        </div>
      </form>
    </Dialog>
  </div>
</template>

<style scoped>
.page { box-sizing: border-box; max-width: 100rem; padding: var(--ui-space-5) var(--ui-gutter) var(--ui-space-7); display: grid; gap: var(--ui-space-4); }
.back { justify-self: start; color: var(--ui-accent); font-size: var(--ui-text-sm); text-decoration: none; }
.back:hover { text-decoration: underline; }
.person-head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-4); }
.avatar { width: 5.5rem; height: 5.5rem; border-radius: 50%; object-fit: cover; background: var(--ui-bg-muted); flex: none; }
.avatar.blank { display: grid; place-items: center; color: var(--ui-text-secondary); font-size: 2rem; font-weight: 700; }
.title { flex: 1 1 14rem; min-width: 0; }
h1 { margin: 0; font-size: var(--ui-text-title); line-height: var(--ui-leading-tight); font-weight: 700; overflow-wrap: anywhere; }
h2 { margin: 0; font-size: 1rem; }
.tag { margin-left: var(--ui-space-2); padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-pill); background: var(--ui-bg-muted); color: var(--ui-text-secondary); font-size: var(--ui-text-xs); font-weight: 600; vertical-align: middle; }
.subtitle { margin: var(--ui-space-1) 0 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.actions { display: flex; flex-wrap: wrap; gap: var(--ui-space-2); }
.tabs { display: flex; gap: var(--ui-space-1); border-bottom: 1px solid var(--ui-border); overflow-x: auto; }
.tab { height: 2.625rem; padding: 0 var(--ui-space-4); border: 0; border-bottom: 2px solid transparent; background: none; color: var(--ui-text-secondary); font: inherit; font-size: var(--ui-text-sm); white-space: nowrap; cursor: pointer; }
.tab:hover { color: var(--ui-text); }
.tab.current { border-bottom-color: var(--ui-accent); color: var(--ui-accent); font-weight: 600; }
.tab-badge { padding: 1px var(--ui-space-2); border-radius: var(--ui-radius-pill); background: var(--ui-lagging-bg, #fef3c7); color: var(--ui-lagging-text, #92400e); font-size: var(--ui-text-xs); font-weight: 700; }
.panel { display: grid; gap: var(--ui-space-4); }
.with { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2); }
.with-label { color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.with-chip { height: 2rem; padding: 0 var(--ui-space-3); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-pill); background: var(--ui-bg-surface); color: var(--ui-text-secondary); font: inherit; font-size: var(--ui-text-sm); cursor: pointer; }
.with-chip .n { color: var(--ui-text-muted); }
.with-chip.on { border-color: var(--ui-accent); background: var(--ui-accent-soft); color: var(--ui-accent-on-soft); font-weight: 600; }
.grouping { margin-left: auto; }
.group { display: grid; gap: var(--ui-space-2); }
.group-head { display: flex; align-items: baseline; gap: var(--ui-space-3); }
.open { margin-left: auto; color: var(--ui-accent); font-size: var(--ui-text-sm); text-decoration: none; }
.open:hover { text-decoration: underline; }
.photos { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(8.5rem, 1fr)); gap: var(--ui-space-2); }
.photo { display: block; width: 100%; aspect-ratio: 1; padding: 0; border: 0; border-radius: var(--ui-radius-md); background: var(--ui-bg-muted); overflow: hidden; cursor: zoom-in; }
.photo img { width: 100%; height: 100%; object-fit: cover; display: block; transition: transform .2s; }
.photo:hover img { transform: scale(1.03); }
.faces { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(9rem, 1fr)); gap: var(--ui-space-3); }
.face { display: grid; gap: var(--ui-space-1); padding: var(--ui-space-1); border: 2px solid var(--ui-border-subtle); border-radius: var(--ui-radius-md); background: var(--ui-bg-surface); }
.face.on { border-color: var(--ui-accent); }
.face.extra:not(.on) { border-style: dashed; }
.face-image { display: block; width: 100%; aspect-ratio: 1; padding: 0; border: 0; border-radius: var(--ui-radius-sm); background: var(--ui-bg-muted); overflow: hidden; cursor: zoom-in; }
.face-image img { width: 100%; height: 100%; object-fit: cover; display: block; }
.face-meta { display: flex; align-items: center; gap: var(--ui-space-1); min-width: 0; font-size: var(--ui-text-xs); cursor: pointer; }
.face-meta input { width: 1rem; height: 1rem; margin: 0; flex: none; accent-color: var(--ui-accent); }
.face-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ui-text-muted); }
.face-score { font-weight: 700; font-variant-numeric: tabular-nums; color: var(--ui-lagging-text, #92400e); }
.face-score.high { color: var(--ui-public-text); }
.face-other { color: var(--ui-text-muted); font-size: var(--ui-text-xs); }
.bar { position: sticky; bottom: 0; z-index: 2; display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2); padding: var(--ui-space-3) var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); box-shadow: 0 -6px 16px -12px rgb(16 24 40 / .3); }
.spacer { flex: 1; }
.link { border: 0; background: none; padding: 0; color: var(--ui-accent); font: inherit; font-size: var(--ui-text-sm); font-weight: 600; cursor: pointer; }
.find { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-3); padding: var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-subtle); }
.find > div { flex: 1 1 100%; display: grid; gap: var(--ui-space-1); }
.range { width: 10rem; accent-color: var(--ui-accent); }
.value { font-variant-numeric: tabular-nums; font-size: var(--ui-text-sm); font-weight: 600; }
.found { flex: 1 1 100%; }
.more { justify-self: start; }
.note { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); line-height: 1.6; }
.dialog { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--ui-space-3); }
.label { font-weight: 600; font-size: var(--ui-text-sm); }
.dialog-actions { display: flex; justify-content: flex-end; gap: var(--ui-space-2); }
@media (max-width: 640px) {
  .faces { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .photos { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .grouping { margin-left: 0; }
}
</style>
