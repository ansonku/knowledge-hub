// The KM sites: signing in to them and calling their API. Only the background uses this, so that two windows never spend
// the same refresh token (each works once).
// storage.local has for each site `site:<origin>` (the tokens; none when it wants a new sign-in), `name:<origin>` and
// `category:<origin>` (the last one used there), and `current`, the origin articles go to. Separate keys, so that
// writing one never puts back an old copy of another.
const CLIENT = 'chrome-clipper'
const SCOPE = 'clip'

export class Problem extends Error {
  /** kind: "signin", "network" or "refused"; `data` is what the site answered. */
  constructor(kind, message, status = 0, data = null) {
    super(message)
    Object.assign(this, {kind, status, data})
  }
}

/** "hub.example.com/app/" → "https://hub.example.com". Plain http only on this computer. */
export function originOf(typed) {
  let url
  try {
    url = new URL(/^[a-z]+:\/\//i.test(typed.trim()) ? typed.trim() : `https://${typed.trim()}`)
  } catch {
    throw new Problem('refused', '這不是正確的網址。')
  }
  if (url.protocol !== 'https:' && !(url.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(url.hostname))) {
    throw new Problem('refused', '網址要用 https 開頭。')
  }
  return url.origin
}

const local = chrome.storage.local
let moving
/** Up to 0.2 there was one site, in `hub`, `name` and `category`. */
const moveOld = () => moving ??= (async () => {
  const {hub, name, category} = await local.get(['hub', 'name', 'category'])
  if (!hub) return
  await local.set(hub.refresh ? {[`site:${hub.origin}`]: hub, current: hub.origin, ...(name && {[`name:${hub.origin}`]: name}),
    ...(category && {[`category:${hub.origin}`]: category})} : {typed: hub.origin})
  await local.remove(['hub', 'name', 'category'])
})().finally(() => { moving = undefined })

async function load(origin) {
  await moveOld()
  return (await local.get(`site:${origin}`))[`site:${origin}`]
}
const keep = hub => local.set({[`site:${hub.origin}`]: hub})

/** Every site, by name: {origin, signedIn, label}, and which one articles go to. Sites with one name also show their address. */
export async function sites() {
  await moveOld()
  const all = await local.get(null)
  const list = Object.keys(all).filter(key => key.startsWith('site:')).map(key => {
    const {origin, refresh} = all[key], {host} = new URL(origin)
    return {origin, signedIn: Boolean(refresh), host, name: all[`name:${origin}`] || host}
  })
  const shown = list.map(({origin, signedIn, host, name}) => ({origin, signedIn,
    label: name !== host && list.some(one => one.origin !== origin && one.name === name) ? `${name}（${host}）` : name}))
    .sort((a, b) => a.label.localeCompare(b.label, 'zh-TW'))
  return {sites: shown, current: (shown.find(one => one.origin === all.current) ?? shown[0])?.origin}
}

export const choose = origin => local.set({current: origin})
export const named = (origin, name) => local.set({[`name:${origin}`]: name})

const text = bytes => btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const random = () => text(crypto.getRandomValues(new Uint8Array(32)))

async function send(address, options) {
  try {
    // A redirect would carry the token somewhere else; the API never makes one.
    return await fetch(address, {...options, credentials: 'omit', redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(120_000)})
  } catch (cause) {
    console.warn(cause)
    throw new Problem('network', '連不到你的 KM 網站，請確認網路後再試。')
  }
}

const tokens = (origin, fields) => send(`${origin}/identity/o/api/token`, {method: 'POST', body: new URLSearchParams({client_id: CLIENT, ...fields})})

async function store(origin, answer) {
  const got = await answer.json()
  // Renewed a minute early.
  await keep({origin, access: got.access_token, refresh: got.refresh_token, until: Date.now() + (got.expires_in - 60) * 1000})
}

export async function connect(origin) {
  if ((await load(origin))?.refresh) return choose(origin)
  const verifier = random(), state = random(), back = chrome.identity.getRedirectURL()
  const challenge = text(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier))))
  const query = new URLSearchParams({response_type: 'code', client_id: CLIENT, redirect_uri: back, scope: SCOPE, state,
    code_challenge: challenge, code_challenge_method: 'S256'})
  let landed
  try {
    landed = await chrome.identity.launchWebAuthFlow({url: `${origin}/identity/clip/authorize?${query}`, interactive: true})
  } catch (cause) {
    console.warn(cause)
    throw new Problem('refused', /could not be loaded/i.test(String(cause)) ? '打不開這個網站，請確認網址。' : '沒有完成登入。')
  }
  const answer = new URL(landed).searchParams
  if (answer.get('state') !== state) throw new Problem('refused', '登入沒有成功，請再試一次。')
  if (!answer.get('code')) throw new Problem('refused', answer.get('error') === 'access_denied' ? '你選了不允許，所以沒有連接。' : '登入沒有成功，請再試一次。')
  const given = await tokens(origin, {grant_type: 'authorization_code', code: answer.get('code'), redirect_uri: back, code_verifier: verifier})
  if (!given.ok) throw new Problem('refused', '登入沒有成功，請再試一次。')
  await store(origin, given)
  await choose(origin)
}

/** Forget the site. It is told too, without waiting: it may be gone for good. */
export async function disconnect(origin) {
  await renewing.get(origin)?.catch(() => {})
  const hub = await load(origin)
  await local.remove(['site', 'name', 'category'].map(key => `${key}:${origin}`))
  await local.set({typed: origin})
  if (hub?.refresh) {
    void send(`${origin}/identity/o/api/revoke`, {method: 'POST', body: new URLSearchParams({client_id: CLIENT, token: hub.refresh})}).catch(() => {})
  }
}

const renewing = new Map()
/** One at a time for each site: the second would spend a refresh token that is gone. */
function renew(origin, used) {
  if (!renewing.has(origin)) renewing.set(origin, (async () => {
    const hub = await load(origin)
    if (hub?.access && hub.access !== used) return
    if (!hub?.refresh) throw new Problem('signin', '需要重新登入。')
    const answer = await tokens(hub.origin, {grant_type: 'refresh_token', refresh_token: hub.refresh})
    if (answer.ok) return store(hub.origin, answer)
    if (answer.status !== 400) throw new Problem('network', 'KM 網站現在沒有正常回應，請稍後再試。')
    await keep({origin: hub.origin})
    throw new Problem('signin', '需要重新登入。')
  })().finally(() => renewing.delete(origin)))
  return renewing.get(origin)
}

function said(data) {
  if (typeof data === 'string') return data
  for (const value of Object.values(data ?? {})) {
    const found = said(value)
    if (found) return found
  }
  return ''
}

/** body: a FormData, or anything else as JSON. */
export async function call(origin, method, path, body) {
  let hub = await load(origin)
  if (!hub?.refresh) throw new Problem('signin', '需要重新登入。')
  if (hub.until < Date.now()) await renew(origin, hub.access)
  for (let attempt = 0; ; attempt++) {
    hub = await load(origin)
    if (!hub?.refresh) throw new Problem('signin', '需要重新登入。')
    const form = body instanceof FormData
    const answer = await send(`${hub.origin}/api/clipper/${path}`, {
      method, body: form ? body : body && JSON.stringify(body),
      headers: {Authorization: `Bearer ${hub.access}`, ...(body && !form && {'Content-Type': 'application/json'})}})
    if (answer.status === 401 && !attempt) {
      await renew(origin, hub.access)
      continue
    }
    if (answer.status === 401) throw new Problem('signin', '需要重新登入。')
    const data = await answer.json().catch(() => null)
    if (answer.ok) return data
    if (!data) throw new Problem(answer.status < 500 ? 'refused' : 'network', `KM 網站沒有正常回應（${answer.status}），請稍後再試。`, answer.status)
    throw new Problem('refused', said(data) || `KM 沒有接受（${answer.status}）。`, answer.status, data)
  }
}
