// F5: what the people pages share (docs/docs/AI_SERVICE_PLAN.md, 畫面 4–5).
export type Brief = { id: number; name: string }
export type Face = {
  id: number; image: string; document: string; title: string
  state: 'unnamed' | 'suggested' | 'confirmed' | 'ignored'; usable: boolean; reason: string
  person: Brief | null; suggested: Brief | null; score: number | null; second_score: number | null
}
export type PersonRow = { id: number; name: string; hidden: boolean; photos: number; pending: number; cover: number | null }
export type Photo = { image: string; document: string; title: string; width: number; height: number; date: string; taken: boolean }
export type Person = {
  id: number; name: string; hidden: boolean; cover: number | null
  confirmed: number; photos: number; albums: number; pending: number; since: string | null
}

export const cropUrl = (face: number) => `/api/faces/faces/${face}/crop/`
export const imageUrl = (image: string) => `/api/images/${image}/`
export const thumbUrl = (image: string) => `/api/images/${image}/thumb/`
export const score = (value: number | null) => value == null ? '' : value.toFixed(2)

/** Year and month a picture belongs to: a taken date is the camera's clock (stored as UTC), an upload a real moment. */
export function monthOf(photo: Photo) {
  const date = new Date(photo.date)
  const year = photo.taken ? date.getUTCFullYear() : date.getFullYear()
  const month = (photo.taken ? date.getUTCMonth() : date.getMonth()) + 1
  return { key: `${year}-${String(month).padStart(2, '0')}`, label: `${year} 年 ${month} 月` }
}

/** Opens these pictures in the lightbox, starting at index (the lightbox itself is unchanged). */
export async function openPhotos(photos: Photo[], index: number, look?: import('../../lightbox').LightboxLook) {
  const images = photos.map(photo => {
    const element = new Image()
    element.alt = photo.title
    element.referrerPolicy = 'no-referrer'
    element.src = imageUrl(photo.image)
    return element
  })
  const { openLightbox } = await import('../../lightbox')
  await openLightbox(images, index, { download: true, look })
}
