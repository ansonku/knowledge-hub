// Fetching an article's pictures from the extension, so that they come without the reader's cookies and without saying
// which page they are for: several sites refuse pictures to other sites by that (CSDN does).
const LIMIT = 30 * 1024 * 1024
const TIMEOUT = 20_000

/** Addresses inside the reader's own network: a page on the internet has no business having them fetched. */
export function isPrivate(host) {
  const name = host.replace(/^\[|\]$/g, '').replace(/\.$/, '').toLowerCase()
  if (name === 'localhost' || /\.(localhost|local|internal|lan|home\.arpa)$/.test(name)) return true
  if (name.includes(':')) return /^(::|f[cd]|fe[89ab])/.test(name)
  const parts = /^(\d+)\.(\d+)\.\d+\.\d+$/.exec(name)?.slice(1).map(Number)
  if (!parts) return !name.includes('.')
  const [a, b] = parts
  return a === 0 || a === 10 || a === 127 || a >= 224 || (a === 100 && b >= 64 && b < 128) || (a === 169 && b === 254)
    || (a === 172 && b >= 16 && b < 32) || (a === 192 && b === 168)
}

export async function fetchPicture(address, page) {
  const url = new URL(address)
  if (isPrivate(url.hostname) && url.hostname !== new URL(page).hostname) throw new Error('private address')
  const response = await fetch(url, {credentials: 'omit', referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(TIMEOUT)})
  if (!response.ok) throw new Error(`status ${response.status}`)
  if (Number(response.headers.get('content-length')) > LIMIT) throw new Error('too big')
  const blob = await response.blob()
  if (blob.size > LIMIT || !blob.size) throw new Error('bad size')
  // Decoding is the proof that it is a picture; servers often name the type wrongly.
  if (blob.type.startsWith('image/svg')) return blob
  (await createImageBitmap(blob)).close()
  return blob
}

/** Calls `done(address, blob or null)` for each, a few at a time. */
export async function fetchAll(addresses, page, done) {
  const waiting = [...addresses]
  await Promise.all(Array.from({length: 4}, async () => {
    for (let address = waiting.shift(); address; address = waiting.shift()) {
      let blob = null
      try {
        blob = await fetchPicture(address, page)
      } catch (cause) {
        console.warn('Picture not fetched:', address, String(cause))
      }
      done(address, blob)
    }
  }))
}
