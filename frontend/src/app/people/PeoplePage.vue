<script setup lang="ts">
// F5: 人物 — everyone named, who appears together, and the faces nobody named yet (docs/docs/AI_SERVICE_PLAN.md,
// 畫面 4). Admins only. Naming happens here: the lightbox stays as it is.
import Button from 'primevue/button'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import Select from 'primevue/select'
import Skeleton from 'primevue/skeleton'
import ToggleSwitch from 'primevue/toggleswitch'
import { useToast } from 'primevue/usetoast'
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { api, ApiError } from '../../api'
import { useFaces } from '../../stores/faces'
import UiIcon from '../components/UiIcon.vue'
import NameDialog from './NameDialog.vue'
import { cropUrl, type Face, type PersonRow } from './people'

type Overview = { enabled: boolean; has_data: boolean; pending: number; unnamed: number; people: PersonRow[] }
const toast = useToast()
const router = useRouter()
const faces = useFaces()
const data = ref<Overview>()
const error = ref('')
const hidden = ref(false)
const query = ref('')

async function load() {
  try {
    data.value = await api<Overview>(`/api/faces/people/${hidden.value ? '?hidden=1' : ''}`)
    error.value = ''
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '無法載入人物。'
  }
}
watch(hidden, load)

const people = computed(() => {
  const text = query.value.trim().toLowerCase()
  const rows = data.value?.people ?? []
  return text ? rows.filter(person => person.name.toLowerCase().includes(text)) : rows
})

// ---- 一起出現 ------------------------------------------------------------------------------------------
const together = ref<PersonRow[]>([])
const togetherCount = ref<number>()
const addable = computed(() => (data.value?.people ?? []).filter(person => !together.value.some(chosen => chosen.id === person.id)))
function add(id: number | null) {
  const person = data.value?.people.find(row => row.id === id)
  if (person) together.value = [...together.value, person]
}
function remove(id: number) {
  together.value = together.value.filter(person => person.id !== id)
}
watch(together, async chosen => {
  togetherCount.value = undefined
  if (chosen.length < 2) return
  try {
    const result = await api<{ total: number }>(`/api/faces/together/?people=${chosen.map(person => person.id).join(',')}&limit=1`)
    togetherCount.value = result.total
  } catch { /* the link still works */ }
})
function openTogether() {
  const [first, ...others] = together.value
  void router.push({ name: 'app-person', params: { id: first.id }, query: { with: others.map(person => person.id).join(',') } })
}

// ---- 還沒命名的臉 -----------------------------------------------------------------------------------------
const unnamed = ref<Face[]>([])
const unnamedTotal = ref(0)
const loadingMore = ref(false)
async function loadUnnamed(more = false) {
  loadingMore.value = true
  try {
    const result = await api<{ total: number; faces: Face[] }>(`/api/faces/unnamed/?offset=${more ? unnamed.value.length : 0}&limit=60`)
    unnamed.value = more ? [...unnamed.value, ...result.faces] : result.faces
    unnamedTotal.value = result.total
  } catch (cause) {
    toast.add({ severity: 'error', summary: cause instanceof ApiError ? cause.message : '無法載入還沒命名的臉。', life: 5000 })
  } finally {
    loadingMore.value = false
  }
}
const naming = ref<Face>()
const nameOpen = ref(false)
function name(face: Face) {
  naming.value = face
  nameOpen.value = true
}
function named(message: string) {
  toast.add({ severity: 'success', summary: message, life: 2500 })
  const done = naming.value?.id
  unnamed.value = unnamed.value.filter(face => face.id !== done)
  unnamedTotal.value = Math.max(0, unnamedTotal.value - 1)
  void load()
  void faces.load(true)
}

onMounted(() => {
  void load()
  void loadUnnamed()
})
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div>
        <h1>人物 <span v-if="data" class="count">· {{ data.people.length }} 人</span></h1>
        <p class="subtitle">只有管理員看得到，不會出現在公開站。點還沒命名的臉來命名；之後系統會建議其他照片是誰，到人物的「待確認」確認。</p>
      </div>
      <div class="tools">
        <label for="people-search" class="ui-visually-hidden">搜尋人物</label>
        <InputText id="people-search" v-model="query" placeholder="搜尋人物" class="search" />
        <label class="switch-line" for="show-hidden"><ToggleSwitch v-model="hidden" input-id="show-hidden" />顯示隱藏的人</label>
      </div>
    </header>

    <Message v-if="error" severity="error">{{ error }}</Message>
    <Skeleton v-else-if="!data" height="16rem" />
    <template v-else>
      <Message v-if="!data.enabled" severity="info">
        人臉辨識已關閉，新的照片不會找臉。可以到 <RouterLink :to="{ name: 'app-ai' }">管理中心 › AI</RouterLink> 開啟。
      </Message>

      <section v-if="data.people.length > 1" class="together" aria-labelledby="together-h">
        <h2 id="together-h" class="together-title">一起出現</h2>
        <span v-for="person in together" :key="person.id" class="chip">
          <img v-if="person.cover" :src="cropUrl(person.cover)" alt="" class="chip-avatar">
          {{ person.name }}
          <button type="button" class="chip-remove" :aria-label="`移除${person.name}`" @click="remove(person.id)"><UiIcon name="close" :size="14" /></button>
        </span>
        <Select v-if="together.length < 5" :model-value="null" :options="addable" option-label="name" option-value="id" filter
          placeholder="＋ 加一個人" class="chip-add" aria-label="加一個人" @update:model-value="add" />
        <button v-if="together.length >= 2" type="button" class="together-link" :disabled="togetherCount === 0" @click="openTogether">
          <template v-if="togetherCount === undefined">找同時出現的照片…</template>
          <template v-else-if="togetherCount === 0">沒有同時出現的照片</template>
          <template v-else>{{ togetherCount }} 張照片同時有{{ together.map(person => person.name).join('、') }} →</template>
        </button>
      </section>

      <p v-if="!people.length" class="empty">{{ query ? '沒有符合的人。' : '還沒有命名任何人。從下面還沒命名的臉開始。' }}</p>
      <ul v-else class="people">
        <li v-for="person in people" :key="person.id">
          <RouterLink :to="{ name: 'app-person', params: { id: person.id } }" class="person" :class="{ hidden: person.hidden }">
            <img v-if="person.cover" :src="cropUrl(person.cover)" alt="" class="avatar" loading="lazy">
            <span v-else class="avatar blank" aria-hidden="true">{{ person.name.slice(0, 1) }}</span>
            <span class="name">{{ person.name }}</span>
            <span class="meta">{{ person.photos }} 張照片<template v-if="person.hidden">・已隱藏</template></span>
            <span v-if="person.pending" class="badge">{{ person.pending }} 待確認</span>
          </RouterLink>
        </li>
      </ul>

      <section class="unnamed" aria-labelledby="unnamed-h">
        <h2 id="unnamed-h">還沒命名的臉 <span class="count">· {{ unnamedTotal }} 張，清楚的排前面</span></h2>
        <p v-if="!unnamedTotal && !loadingMore" class="empty">沒有還沒命名的臉。</p>
        <ul v-else class="faces">
          <li v-for="face in unnamed" :key="face.id">
            <button type="button" class="face" :class="{ unclear: !face.usable }" :aria-label="`命名這張臉（${face.title}${face.reason ? `，${face.reason}` : ''}）`" @click="name(face)">
              <img :src="cropUrl(face.id)" alt="" loading="lazy">
              <span v-if="face.reason" class="reason">{{ face.reason }}</span>
            </button>
          </li>
        </ul>
        <Button v-if="unnamed.length < unnamedTotal" label="載入更多" size="small" outlined :loading="loadingMore" class="more" @click="loadUnnamed(true)" />
        <p class="note">「太小」「太模糊」「側臉」的臉仍可命名，但不會拿來自動比對。路人或海報上的臉可以忽略。</p>
      </section>
    </template>

    <NameDialog v-model="nameOpen" :faces="naming ? [naming] : []" :people="data?.people ?? []" ignore @done="named" />
  </div>
</template>

<style scoped>
.page { box-sizing: border-box; max-width: 100rem; padding: var(--ui-space-6) var(--ui-gutter) var(--ui-space-7); display: grid; gap: var(--ui-space-5); }
.page-head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: var(--ui-space-4); }
.page-head > div:first-child { flex: 1 1 28rem; }
h1 { margin: 0; font-size: var(--ui-text-title); line-height: var(--ui-leading-tight); font-weight: 700; }
h2 { margin: 0; font-size: 1.0625rem; }
.count { color: var(--ui-text-muted); font-size: var(--ui-text-sm); font-weight: 400; }
.subtitle { margin: var(--ui-space-1) 0 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.tools { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-3); }
.search { width: 14rem; }
.switch-line { display: inline-flex; align-items: center; gap: var(--ui-space-2); font-size: var(--ui-text-sm); color: var(--ui-text-secondary); }
.together { display: flex; flex-wrap: wrap; align-items: center; gap: var(--ui-space-2) var(--ui-space-3); padding: var(--ui-space-3) var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); }
.together-title { font-size: var(--ui-text-sm); }
.chip { display: inline-flex; align-items: center; gap: var(--ui-space-2); height: 2.125rem; padding: 0 .25rem; border-radius: var(--ui-radius-pill); background: var(--ui-accent-soft); color: var(--ui-accent-on-soft); font-size: var(--ui-text-sm); }
.chip-avatar { width: 1.625rem; height: 1.625rem; border-radius: 50%; object-fit: cover; }
.chip-remove { display: grid; place-items: center; width: 1.5rem; height: 1.5rem; border: 0; border-radius: 50%; background: transparent; color: inherit; cursor: pointer; }
.chip-remove:hover { background: rgb(0 0 0 / .08); }
.chip-add { min-width: 9rem; }
.together-link { margin-left: auto; border: 0; background: none; color: var(--ui-accent); font: inherit; font-size: var(--ui-text-sm); font-weight: 600; cursor: pointer; }
.together-link:disabled { color: var(--ui-text-muted); cursor: default; }
.people { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(10rem, 1fr)); gap: var(--ui-space-4); }
.person { position: relative; display: flex; flex-direction: column; align-items: center; gap: var(--ui-space-2); padding: var(--ui-space-4) var(--ui-space-2); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-lg); background: var(--ui-bg-surface); color: var(--ui-text); text-decoration: none; }
.person:hover { border-color: var(--ui-border-strong); }
.person.hidden { opacity: .6; }
.avatar { width: min(8rem, 70%); aspect-ratio: 1; border-radius: 50%; object-fit: cover; background: var(--ui-bg-muted); }
.avatar.blank { display: grid; place-items: center; color: var(--ui-text-secondary); font-size: 2rem; font-weight: 700; }
.name { font-weight: 600; text-align: center; overflow-wrap: anywhere; }
.meta { margin-top: -.25rem; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
.badge { position: absolute; top: var(--ui-space-2); right: var(--ui-space-2); padding: 2px var(--ui-space-2); border-radius: var(--ui-radius-pill); background: var(--ui-lagging-bg, #fef3c7); color: var(--ui-lagging-text, #92400e); font-size: var(--ui-text-xs); font-weight: 600; }
.unnamed { display: grid; gap: var(--ui-space-3); }
.faces { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(5.5rem, 1fr)); gap: var(--ui-space-3); }
.face { position: relative; display: block; width: 100%; aspect-ratio: 1; padding: 0; border: 2px solid transparent; border-radius: 50%; background: var(--ui-bg-muted); cursor: pointer; overflow: hidden; }
.face img { width: 100%; height: 100%; object-fit: cover; display: block; }
.face:hover, .face:focus-visible { border-color: var(--ui-accent); }
.face.unclear img { opacity: .55; }
.reason { position: absolute; left: 50%; bottom: 8%; transform: translateX(-50%); padding: 0 .375rem; border-radius: var(--ui-radius-pill); background: rgb(0 0 0 / .6); color: #fff; font-size: .6875rem; white-space: nowrap; }
.more { justify-self: start; }
.empty, .note { margin: 0; color: var(--ui-text-muted); font-size: var(--ui-text-sm); }
</style>
