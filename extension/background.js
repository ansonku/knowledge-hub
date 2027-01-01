// Saving goes on here after the window under the icon is closed. There is one article at a time, `job`, kept in
// storage.session with the `site` it goes to: Chrome may stop this script at any moment, and it then carries on from what is written there.
//   state: saving → done, or one that waits for the person: lost (pictures), already (clipped before), signin, failed
import { call, choose, connect, disconnect, named, originOf, Problem, sites } from './hub.js'
import { fetchPicture, fit } from './pictures.js'

const WAKE = 'carry-on'
// Web pages cannot read this storage anyway; where Chrome has the setting, scripts put into a page cannot either.
void chrome.storage.local.setAccessLevel?.({accessLevel: 'TRUSTED_CONTEXTS'})

/** The words over the icon: the name of the site articles go to, once there is one. */
async function label() {
  const {sites: list, current} = await sites()
  const site = list.find(one => one.origin === current)
  await chrome.action.setTitle({title: site?.signedIn ? `收藏到 ${site.label}` : chrome.runtime.getManifest().name})
}
chrome.storage.local.onChanged.addListener(changes => {
  if (Object.keys(changes).some(key => /^(current$|site:|name:)/.test(key))) void label()
})
chrome.runtime.onStartup.addListener(label)
void label()

let job
let running = false
const ready = chrome.storage.session.get('job').then(kept => { job = kept.job })

async function change(changes) {
  job = changes && {...job, ...changes}
  if (job) await chrome.storage.session.set({job})
  else await chrome.storage.session.remove('job')
  const mark = {done: '✓', lost: '!', already: '!', signin: '!', failed: '!'}[job?.state] ?? ''
  await chrome.action.setBadgeBackgroundColor({color: mark === '✓' ? '#0f6b62' : '#b42318'})
  await chrome.action.setBadgeText({text: mark})
  if (job?.state === 'saving') await chrome.alarms.create(WAKE, {periodInMinutes: 0.5})
  else await chrome.alarms.clear(WAKE)
}

// ---- One article ---------------------------------------------------------------------------------------------------
const PICTURE = /!\[([^\]]*)\]\(km-image:(\d+)\)/g
const LINKED = /\[!\[([^\]]*)\]\(km-image:(\d+)\)\]\([^)\s]*(?: "[^"]*")?\)/g

/** The text with the pictures' places in KM; for a lost one, a line with its address. */
function finished(text, images, done) {
  // A drawing of the page has no address of its own to go to.
  const lost = (alt, index) => /^https:\/\/drawing\.invalid\//.test(images[index]) ? `*（圖片沒有存到：${alt || '原圖'}）*` : `*（圖片沒有存到：[${alt || '原圖'}](${images[index].replace(/[()]/g, escape)})）*`
  return text.replace(LINKED, (whole, alt, index) => done[index] ? whole : lost(alt, index))
    .replace(PICTURE, (whole, alt, index) => done[index] ? `![${alt}](clip-image:${done[index]})` : lost(alt, index))
}

async function sendPicture(index, mine) {
  let blob
  try {
    blob = job.drawn[index] ? await (await fetch(job.drawn[index])).blob() : await fetchPicture(job.images[index], job.url)
    blob = await fit(blob, job.limit)
  } catch (cause) {
    console.warn('Picture not fetched:', job?.images[index], String(cause))
  }
  if (job?.id !== mine) return
  let id
  if (blob) {
    const form = new FormData()
    form.append('file', blob, 'picture')
    try {
      id = (await call(job.site, 'POST', `drafts/${job.draft}/images/`, form)).id
    } catch (problem) {
      if (problem.status !== 400 && problem.status !== 413) throw problem  // only this picture was refused
      console.warn('Picture refused:', job?.images[index], problem.message)
    }
  }
  if (job?.id !== mine) return
  await change(id ? {done: {...job.done, [index]: id}} : {lost: [...job.lost, index]})
}

async function save(mine) {
  if (!job.draft) {
    const {id} = await call(job.site, 'POST', 'drafts/', {})
    if (job?.id !== mine) return
    await change({draft: id})
  }
  for (let index = 0; index < job.images.length; index++) {
    if (job.done[index] || job.lost.includes(index)) continue
    if (index >= job.most) await change({lost: [...job.lost, index]})
    else await sendPicture(index, mine)
    if (job?.id !== mine) return
  }
  if (job.lost.length && !job.without) return change({state: 'lost'})
  const document = await call(job.site, 'POST', `drafts/${job.draft}/finish/`, {
    url: job.url, title: job.title, markdown: finished(job.markdown, job.images, job.done), category: job.category, tags: job.tags,
    author: job.author, published_on: job.published || null, again: job.again})
  if (job?.id === mine) await change({state: 'done', document, markdown: '', drawn: {}})
}

async function run() {
  await ready
  if (running || job?.state !== 'saving') return
  running = true
  const mine = job.id
  try {
    await save(mine)
  } catch (problem) {
    if (job?.id !== mine) return
    console.warn(problem)
    if (problem.data?.clipped) await change({state: 'already', clipped: problem.data.clipped})
    // The draft is kept a day on the site; after that everything is sent again, once.
    else if (problem.status === 404 && !job.restarted) await change({draft: null, done: {}, lost: [], restarted: true})
    else if (problem.kind === 'signin') await change({state: 'signin'})
    else await change({state: 'failed', problem: problem instanceof Problem ? problem.message : '收藏時出錯了，請再試一次。'})
  } finally {
    running = false
    if (job?.state === 'saving') void run()  // started over, or another article meanwhile
  }
}

async function drop() {
  const old = job
  await change(null)
  if (old?.draft && old.state !== 'done') await call(old.site, 'DELETE', `drafts/${old.draft}/`).catch(() => {})
}

// ---- What the window asks for --------------------------------------------------------------------------------------
const ACTIONS = {
  async connect({typed}) {
    const origin = originOf(typed)
    await connect(origin)
    if (job?.state === 'signin' && job.site === origin) await ACTIONS.retry({})
  },
  disconnect: ({site}) => disconnect(site),
  sites,
  choose: ({site}) => choose(site),
  async options({site}) {
    const options = await call(site, 'GET', 'options/')
    if (options.site_name) await named(site, options.site_name)
    return options
  },
  check: ({site, url}) => call(site, 'POST', 'check/', {url}),
  async save({article}) {
    if (job?.state === 'saving') throw new Problem('refused', '上一篇還在收藏，請等它完成。')
    if (job) await drop()
    await change({id: crypto.randomUUID(), state: 'saving', draft: null, done: {}, lost: [], ...article})
    void run()
  },
  /** changes: {without: true} to do without the lost pictures, {again: true} for another copy. */
  async retry({changes = {}}) {
    if (!job || job.state === 'saving' || job.state === 'done') return
    await change({state: 'saving', restarted: false, ...(!changes.without && !job.without && {lost: []}), ...changes})
    void run()
  },
  drop,
}

chrome.runtime.onMessage.addListener((message, sender, answer) => {
  // Only the extension's own window, never a script inside a page.
  if (sender.id !== chrome.runtime.id || !sender.url?.startsWith(chrome.runtime.getURL('')) || !Object.hasOwn(ACTIONS, message.do)) return
  ready.then(() => ACTIONS[message.do](message)).then(
    value => answer({value}),
    problem => {
      if (!(problem instanceof Problem)) console.error(problem)
      answer({problem: {kind: problem.kind ?? 'failed', message: problem instanceof Problem ? problem.message : '出錯了，請再試一次。'}})
    })
  return true  // the answer comes later
})
chrome.alarms.onAlarm.addListener(() => run())
void run()
