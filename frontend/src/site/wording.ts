import { computed } from 'vue'
import { useSite, type ShownKind } from '../stores/site'
import type { AlbumCover, PortalMode, PublicNav } from './public'

/**
 * What the public site calls its content (site settings › 公開站用詞): articles, albums, or both ("內容").
 * The member reading portal keeps its own words (文件); only the album badge and the kind filter apply there.
 */
export type Words = { noun: string; measure: string; eyebrow: string }
export const WORDS: Record<ShownKind, Words> = {
  article: { noun: '文章', measure: '篇', eyebrow: '公開知識庫' },
  album: { noun: '相簿', measure: '本', eyebrow: '公開相簿' },
  mixed: { noun: '內容', measure: '項', eyebrow: '' },
}
/** The list filter: every item, articles only or albums only. */
export type KindFilter = 'article' | 'album'
export const KIND_FILTERS: KindFilter[] = ['article', 'album']

/** Albums are the only cards whose cover carries a picture count (P21b). */
export const isAlbum = (item: { cover?: AlbumCover }) => item.cover?.count != null

export function kindCounts(nav: PublicNav) {
  const albums = nav.articles.filter(isAlbum).length
  const notebooks = nav.articles.filter(item => item.questions !== undefined).length
  return { articles: nav.articles.length - albums - notebooks, albums }
}

/** "8 篇文章、4 本相簿" when both are there, else "12 篇公開文章" (the words of whichever there is). */
export function countLine(counts: { articles: number; albums: number }, fallback: Words) {
  if (counts.articles && counts.albums) return `${counts.articles} 篇文章、${counts.albums} 本相簿`
  const only = counts.albums ? WORDS.album : counts.articles ? WORDS.article : fallback
  return `${counts.albums || counts.articles} ${only.measure}公開${only.noun}`
}

/** The public site's words, and the line above the site name (blank = none). */
export function usePortalWords(mode: PortalMode) {
  const site = useSite()
  const words = computed(() => WORDS[site.wording.shown] ?? WORDS.article)
  const eyebrow = computed(() => {
    if (mode === 'member') return '成員閱讀入口'
    if (!site.loaded || site.wording.eyebrow_hidden) return ''  // no default flashing before the settings arrive
    return site.wording.eyebrow.trim() || words.value.eyebrow
  })
  return { words, eyebrow }
}
