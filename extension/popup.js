// The window under the icon: connect, look at what was found, save. The saving itself happens in background.js, which
// this window only asks and watches.
import MarkdownIt from './vendor/markdown-it.mjs'
import { fetchAll } from './pictures.js'

const ALL_SITES = {origins: ['https://*/*', 'http://*/*']}
const SCRIPTS = ['vendor/Readability.js', 'vendor/turndown.js', 'vendor/turndown-plugin-gfm.js', 'sites.js', 'drawings.js', 'capture.js']
const DRAWN_LIMIT = 3_000_000  // storage.session holds 10 MB in all
const $ = id => document.getElementById(id)
// The page's own HTML is never shown: only Markdown, drawn the way KM draws it.
const parser = new MarkdownIt({html: false, linkify: false})

async function ask(what, more = {}) {
  const {value, problem} = await chrome.runtime.sendMessage({do: what, ...more})
  if (problem) throw Object.assign(new Error(problem.message), problem)
  return value
}

let origin = ''  // the site chosen in the menu
let sites = []
const ANOTHER = 'another'
const pageOf = (site, id) => `${site}/app/docs/${id}/`
const labelOf = site => sites.find(one => one.origin === site)?.label ?? new URL(site).host
const day = value => new Date(value).toLocaleDateString('zh-TW')

/** Over everything: where the article goes, or the extension's name until a site is connected. */
function head(name) {
  $('heading').textContent = document.title = $('heading').title = name ? `收藏到 ${name}` : chrome.runtime.getManifest().name
  $('heading').hidden = false
  $('where').hidden = $('who').hidden = true
}

/** The same place with the menu of sites, and a way to leave the chosen one. `who`: this browser's name there. */
function menu(chosen, who = '') {
  const site = sites.find(one => one.origin === chosen)
  head(site?.signedIn && site.label)
  if (!sites.length) return
  $('hub').replaceChildren(...sites.map(one => new Option(one.label, one.origin)), new Option('＋ 連接另一個網站…', ANOTHER))
  $('hub').value = chosen
  $('hub').title = site?.label ?? ''
  $('heading').hidden = true
  $('where').hidden = false
  if (!site) return
  const leave = document.createElement('button')
  leave.type = 'button'
  leave.textContent = site.signedIn ? '登出' : '移除'
  leave.addEventListener('click', async () => {
    await ask('disconnect', {site: chosen})
    await start()
  })
  const name = document.createElement('span')
  name.textContent = who
  $('who').replaceChildren(name, leave)
  $('who').title = who
  $('who').hidden = false
}

let round = 0
function show(view) {
  for (const id of ['connect', 'job', 'clip']) $(id).hidden = id !== view
  if (view === 'clip') return
  round++  // whatever is still being read is for a view that is gone
  for (const id of ['preview', 'actions']) $(id).hidden = true
}

// ---- Connecting ----------------------------------------------------------------------------------------------------
/** `site`: the one to sign in to again; without it, a new one. `job`: for the article that waits, so no other site. */
function showConnect({why = '', site = '', job = false} = {}) {
  if (job) head()
  else menu(site || ANOTHER)
  if (site) $('site').value = site
  $('back').hidden = !job && (!sites.length || Boolean(site))
  complain(why)
  show('connect')
}

function complain(why) {
  $('connect-why').textContent = why
  $('connect-why').hidden = !why
}

$('back').addEventListener('click', () => start())
$('hub').addEventListener('change', async () => {
  const site = $('hub').value
  if (site === ANOTHER) {
    $('site').value = ''
    showConnect()
    $('site').focus()
    return
  }
  await ask('choose', {site})
  // The article stays as it is, with a changed title; only what belongs to the site is asked again.
  if ($('clip').hidden || !sites.find(one => one.origin === site).signedIn) return start()
  origin = site
  await Promise.all([lookUp(round), loadOptions()])
})

$('connect').addEventListener('submit', async event => {
  event.preventDefault()
  const typed = $('site').value
  // Chrome's own questions may close this window; what was typed is there the next time.
  void chrome.storage.local.set({typed})
  const button = event.submitter ?? $('connect').querySelector('button')
  button.disabled = true
  try {
    if (await chrome.permissions.request(ALL_SITES)) {
      await ask('connect', {typed})
      await start()
    } else {
      complain('沒有允許的話，就不能下載圖片和連接 KM。')
    }
  } catch (problem) {
    complain(problem.message)
  } finally {
    button.disabled = false
  }
})

// ---- The article ---------------------------------------------------------------------------------------------------
let clip
let asking = false  // why the right to read sites is asked for
let options
let tags = []
let again = false
let unread = ''  // why the page could not be read
let drawn = {}
let pictures = Promise.resolve()

function say(text) {
  $('message').textContent = text
  $('message').hidden = !text
}

function draw() {
  const page = new DOMParser().parseFromString(parser.render(clip.markdown), 'text/html').body
  // Pictures wait for their bytes: the preview must not fetch them itself, which would send different headers.
  for (const image of page.querySelectorAll('img')) {
    const index = /^km-image:(\d+)$/.exec(image.getAttribute('src'))?.[1]
    const box = document.createElement('div')
    box.className = 'lost'
    box.dataset.address = clip.images[index] ?? ''
    box.dataset.alt = image.alt
    box.textContent = '圖片下載中…'
    image.replaceWith(box)
  }
  for (const link of page.querySelectorAll('a')) {
    link.target = '_blank'
    link.rel = 'noopener noreferrer'
  }
  $('preview').replaceChildren(...page.childNodes)
  $('preview').scrollTop = 0
}

/** SVG cannot be stored and only a window can draw it, so it becomes a PNG here. */
async function drawVector(image, address) {
  await image.decode()
  const width = image.naturalWidth || 800, height = image.naturalHeight || 600
  const scale = Math.min(2, 1600 / width, 3200 / height)
  const canvas = new OffscreenCanvas(Math.max(1, Math.round(width * scale)), Math.max(1, Math.round(height * scale)))
  canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height)
  const reader = new FileReader()
  const read = new Promise((done, failed) => { reader.onload = done; reader.onerror = failed })
  reader.readAsDataURL(await canvas.convertToBlob({type: 'image/png'}))
  await read
  const used = Object.values(drawn).reduce((sum, value) => sum + value.length, 0)
  if (used + reader.result.length <= DRAWN_LIMIT) drawn[clip.images.indexOf(address)] = reader.result
}

const REASONS = {
  pictures: ['允許讀取網站資料後，才能下載放在其他網域的圖片。只有你按圖示時才會讀那一頁。', '允許下載圖片'],
  inside: ['這一頁的內容放在另一個內嵌的網頁裡。允許讀取網站資料後，才讀得到。只有你按圖示時才會讀那一頁。', '允許讀取內容'],
}
/** Ask for the right to read sites, saying why; `reason` is a key of REASONS, or false for not asking. */
function permission(reason) {
  asking = reason
  $('permission').hidden = !reason
  if (reason) [$('permission').querySelector('p').textContent, $('allow').textContent] = REASONS[reason]
}

async function drawPictures(mine) {
  const total = clip.images.length
  if (!total) {
    $('pictures').textContent = '沒有圖片'
    return
  }
  const allowed = await chrome.permissions.contains(ALL_SITES)
  if (mine !== round) return
  permission(!allowed && 'pictures')
  const boxes = address => [...$('preview').querySelectorAll('.lost')].filter(box => box.dataset.address === address)
  if (!allowed) {
    $('pictures').textContent = `${total} 張圖，允許後才會下載`
    for (const address of clip.images) for (const box of boxes(address)) box.textContent = '圖片還沒下載'
    return
  }
  let got = 0, lost = 0
  const tell = () => { $('pictures').textContent = got + lost < total ? `正在下載圖片，${total} 張中完成 ${got + lost} 張`
    : lost ? `${total} 張圖，有 ${lost} 張下載不到` : `${total} 張圖都下載得到` }
  tell()
  const vectors = []
  const arrived = (address, blob) => {
    if (mine !== round) return
    if (blob) got++
    else lost++
    const source = blob && URL.createObjectURL(blob)
    if (blob?.type.startsWith('image/svg')) {
      const image = new Image()
      image.src = source
      vectors.push(drawVector(image, address).catch(cause => console.warn('SVG not drawn:', address, String(cause))))
    }
    for (const box of boxes(address)) {
      if (source) {
        const image = new Image()
        image.src = source
        image.alt = box.dataset.alt
        box.replaceWith(image)
      } else {
        box.textContent = `圖片下載不到：${address}`
      }
    }
    tell()
  }
  const drawing = address => clip.drawings[address]
  for (const address of clip.images.filter(drawing)) arrived(address, new Blob([drawing(address)], {type: 'image/svg+xml'}))
  await fetchAll(clip.images.filter(address => !drawing(address)), clip.url, arrived)
  await Promise.all(vectors)
}

async function pageTab() {
  // The tests open this window as a page of its own and name the tab to read.
  const named = new URLSearchParams(location.search).get('tab')
  return named ? chrome.tabs.get(Number(named)) : (await chrome.tabs.query({active: true, currentWindow: true}))[0]
}

/** What a script says in the page, or in the pages inside it (`allFrames`) that have something to say. */
async function read(target, mode) {
  await chrome.scripting.executeScript({target, files: SCRIPTS})
  const said = await chrome.scripting.executeScript({target, func: wanted => globalThis.kmCapture?.(wanted), args: [mode]})
  return said.map(one => one.result).filter(Boolean)
}

/** An article may be in a page inside the page (iframe), as claude.ai shows its artifacts. */
async function readInside(tabId, mode, {url, site}) {
  const found = (await read({tabId, allFrames: true}, mode)).filter(one => !one.empty)
  const longest = found.sort((a, b) => b.characters - a.characters)[0]
  return longest && {...longest, url, site}
}

async function capture(mode) {
  const mine = ++round
  for (const id of ['article', 'selection']) $(id).setAttribute('aria-pressed', String(id === mode))
  say(unread = '')
  let found, readable = false, askFirst = false
  try {
    const tabId = (await pageTab()).id
    const target = {tabId}
    await chrome.scripting.executeScript({target, func: () => true})
    readable = true
    ;[found] = await read(target, mode)
    if (found?.empty && found.frames) {
      askFirst = !await chrome.permissions.contains(ALL_SITES)
      if (!askFirst) found = await readInside(tabId, mode, found) ?? found
    }
  } catch (cause) {
    console.warn(cause)
  }
  if (mine !== round) return
  const usable = Boolean(found && !found.empty)
  for (const id of ['result', 'preview', 'actions']) $(id).hidden = !usable
  permission(askFirst && 'inside')
  $('selection').disabled = !found?.canSelect
  if (!usable) {
    say(unread = askFirst ? ''
      : !found && readable ? '擷取這一頁時出錯了。可以重新整理網頁再試一次。'
      : !found ? 'Chrome 不讓擴充功能讀這一頁，例如設定頁、商店或 PDF。'
      : found.canSelect ? '這一頁找不到完整的文章，可以改用「只存選取的範圍」。'
        : '這一頁找不到完整的文章。可以先在網頁上選取要的段落，再按一次圖示。')
    return
  }
  clip = found
  drawn = {}
  $('title').value = clip.title
  $('facts').textContent = [`${clip.characters.toLocaleString('zh-TW')} 字`, clip.author && `作者：${clip.author}`,
    clip.published && `${clip.published} 發布`].filter(Boolean).join('，')
  draw()
  pictures = drawPictures(mine)
  void lookUp(mine)
  await pictures
}

$('article').addEventListener('click', () => capture('article'))
$('selection').addEventListener('click', () => capture('selection'))
$('allow').addEventListener('click', async () => {
  if (!await chrome.permissions.request(ALL_SITES)) return
  if (asking === 'inside') await capture($('selection').ariaPressed === 'true' ? 'selection' : 'article')
  else await (pictures = drawPictures(round))
})

// ---- Where to put it, and saving -----------------------------------------------------------------------------------
async function lookUp(mine) {
  $('before').hidden = true
  $('save').textContent = '收藏'
  again = false
  const site = origin
  if (!clip) return
  const {clipped} = await ask('check', {site, url: clip.url}).catch(() => ({}))
  if (mine !== round || site !== origin || !clipped) return
  $('before').querySelector('span').textContent = `${day(clipped.clipped_at)} 收藏過這篇${clipped.category_name ? `，放在「${clipped.category_name}」` : ''}。`
  $('before').querySelector('a').href = pageOf(site, clipped.id)
  $('before').hidden = false
  $('save').textContent = '再存一份'
  again = true
}

function drawTags() {
  $('chosen').replaceChildren(...tags.map(tag => {
    const chip = document.createElement('button')
    chip.type = 'button'
    chip.textContent = `${tag.name} ×`
    chip.ariaLabel = `移除標籤 ${tag.name}`
    chip.addEventListener('click', () => {
      tags = tags.filter(one => one !== tag)
      drawTags()
    })
    return chip
  }))
}

$('tag').addEventListener('input', () => {
  const tag = options?.tags.find(one => one.name === $('tag').value.trim())
  if (!tag) return
  if (!tags.includes(tag)) tags.push(tag)
  $('tag').value = ''
  drawTags()
})

const older = (mine, least) => mine.localeCompare(least, 'en', {numeric: true}) < 0

/** What the chosen site offers. Not used when another has been chosen meanwhile. */
async function loadOptions() {
  const site = origin
  options = undefined
  tags = []
  drawTags()
  $('category').replaceChildren()
  $('tags').replaceChildren()
  $('save').disabled = true
  say(unread)
  menu(site)
  let got
  try {
    got = await ask('options', {site})
    ;({sites} = await ask('sites'))  // it may have a new name
  } catch (problem) {
    if (site !== origin || $('clip').hidden) return
    if (problem.kind !== 'signin') return say(problem.message)
    ;({sites} = await ask('sites'))
    return showConnect({why: '需要重新登入。', site})
  }
  if (site !== origin || $('clip').hidden) return
  options = got
  menu(site, options.connection.name)
  if (older(chrome.runtime.getManifest().version, options.min_version)) {
    say('這個擴充功能的版本太舊了，請到 KM 的個人設定下載新版。')
    return
  }
  const byId = new Map(options.categories.map(one => [one.id, one]))
  const path = one => one ? [...path(byId.get(one.parent)), one.name] : []
  const rows = options.categories.map(one => [one.id, path(one).join(' › ')]).sort((a, b) => a[1].localeCompare(b[1], 'zh-TW'))
  $('category').replaceChildren(new Option('未分類', ''), ...rows.map(([id, name]) => new Option(name, id)))
  const {[`category:${site}`]: category} = await chrome.storage.local.get(`category:${site}`)
  if (site !== origin) return
  if (byId.has(category)) $('category').value = category
  $('tags').replaceChildren(...options.tags.map(one => new Option('', one.name)))
  $('save').disabled = false
}

$('save').addEventListener('click', async () => {
  const title = $('title').value.trim()
  if (!title) {
    say('請輸入標題。')
    $('title').focus()
    return
  }
  const site = origin, {image_bytes: limit, max_images: most} = options
  $('save').disabled = $('hub').disabled = true
  $('save').textContent = '正在準備圖片…'
  await pictures  // SVG is drawn here
  const category = $('category').value
  await chrome.storage.local.set({[`category:${site}`]: category})
  const {url, markdown, images, author, published} = clip
  try {
    await ask('save', {article: {site, url, title, markdown, images, author, published, drawn, again, category: category || null, tags: tags.map(tag => tag.id),
      limit, most}})
  } catch (problem) {
    say(problem.message)
  }
  $('save').disabled = $('hub').disabled = false
  $('save').textContent = again ? '再存一份' : '收藏'
})

// ---- The article being saved ---------------------------------------------------------------------------------------
function buttons(...list) {
  $('job-actions').replaceChildren(...list.map(([label, act, main]) => {
    const button = document.createElement('button')
    button.type = 'button'
    button.textContent = label
    button.className = main ? 'main' : ''
    button.addEventListener('click', act)
    return button
  }))
}

const open = (site, id) => () => chrome.tabs.create({url: pageOf(site, id)})
const drop = async () => {
  await ask('drop')
  await start()
}
const retry = changes => () => ask('retry', {changes})

function drawJob(job) {
  const total = job.images.length, tried = Object.keys(job.done).length + job.lost.length
  $('job-title').textContent = job.title
  $('job-progress').hidden = job.state !== 'saving'
  $('job-progress').max = total + 1
  $('job-progress').value = tried
  const views = {
    saving: () => [tried < total ? `正在存圖片，${total} 張中的第 ${tried + 1} 張。可以關掉這個視窗，會繼續存。` : '正在存文章…', ['取消', drop]],
    done: () => [`已收藏${job.document.category_name ? `到「${job.document.category_name}」` : ''}${job.lost.length ? `，有 ${job.lost.length} 張圖沒有存到。`
      : total ? `，${total} 張圖都存好了。` : '。'}`, ['關閉', drop], ['在 KM 打開', open(job.site, job.document.id), true]],
    lost: () => [`${total} 張圖有 ${job.lost.length} 張下載不到，文章還沒存。`, ['取消', drop], ['再試一次', retry()], ['先存文章', retry({without: true}), true]],
    already: () => [`${day(job.clipped.clipped_at)} 收藏過這篇，這次還沒存。`, ['取消', drop], ['再存一份', retry({again: true})],
      ['打開', open(job.site, job.clipped.id), true]],
    signin: () => ['需要重新登入，登入後會接著存。', ['取消', drop], ['重新登入', () => showConnect({site: job.site, job: true}), true]],
    failed: () => [job.problem, ['取消', drop], ['再試一次', retry(), true]],
  }
  const [text, ...actions] = views[job.state]()
  $('job-text').textContent = text
  buttons(...actions)
  head(labelOf(job.site))
  show('job')
}

chrome.storage.session.onChanged.addListener(changes => {
  if (changes.job?.newValue) drawJob(changes.job.newValue)
})

async function start() {
  const known = await ask('sites')
  sites = known.sites
  origin = known.current ?? ''
  const {job} = await chrome.storage.session.get('job')
  // A finished one has been told by the mark on the icon; it is only in the way on the next page.
  const over = job?.state === 'done' && job.url !== (await pageTab()).url
  if (over) await ask('drop')
  else if (job) return drawJob(job)
  if (!origin) {
    $('site').value = (await chrome.storage.local.get('typed')).typed || ''
    return showConnect()
  }
  if (!sites.find(one => one.origin === origin).signedIn) return showConnect({why: '需要重新登入。', site: origin})
  clip = undefined
  show('clip')
  await Promise.all([capture('article'), loadOptions()])
}
void start()
