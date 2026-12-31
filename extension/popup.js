// The window under the icon. For now it only shows what would be saved (stage W1 of docs/docs/WEB_CLIPPER_PLAN.md).
import MarkdownIt from './vendor/markdown-it.mjs'
import { fetchAll } from './pictures.js'

const ALL_SITES = {origins: ['https://*/*', 'http://*/*']}
const SCRIPTS = ['vendor/Readability.js', 'vendor/turndown.js', 'vendor/turndown-plugin-gfm.js', 'sites.js', 'capture.js']
const $ = id => document.getElementById(id)
// The page's own HTML is never shown: only Markdown, drawn the way KM draws it.
const parser = new MarkdownIt({html: false, linkify: false})

let clip
let round = 0

function say(text) {
  $('message').textContent = text
  $('message').hidden = !text
}

function draw() {
  const drawn = new DOMParser().parseFromString(parser.render(clip.markdown), 'text/html').body
  // Pictures wait for their bytes: the preview must not fetch them itself, which would send different headers.
  for (const image of drawn.querySelectorAll('img')) {
    const box = document.createElement('div')
    box.className = 'lost'
    box.dataset.address = image.getAttribute('src')
    box.dataset.alt = image.alt
    box.textContent = '圖片下載中…'
    image.replaceWith(box)
  }
  for (const link of drawn.querySelectorAll('a')) {
    link.target = '_blank'
    link.rel = 'noopener noreferrer'
  }
  $('preview').replaceChildren(...drawn.childNodes)
  $('preview').scrollTop = 0
}

async function drawPictures(mine) {
  const total = clip.images.length
  if (!total) {
    $('pictures').textContent = '沒有圖片'
    return
  }
  const allowed = await chrome.permissions.contains(ALL_SITES)
  if (mine !== round) return
  $('permission').hidden = allowed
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
  await fetchAll(clip.images, clip.url, (address, blob) => {
    if (mine !== round) return
    if (blob) got++
    else lost++
    const source = blob && URL.createObjectURL(blob)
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
  })
}

async function pageTab() {
  // The tests open this window as a page of its own and name the tab to read.
  const named = new URLSearchParams(location.search).get('tab')
  return named ? Number(named) : (await chrome.tabs.query({active: true, currentWindow: true}))[0].id
}

async function capture(mode) {
  const mine = ++round
  for (const id of ['article', 'selection']) $(id).setAttribute('aria-pressed', String(id === mode))
  say('')
  let found, readable = false
  try {
    const target = {tabId: await pageTab()}
    await chrome.scripting.executeScript({target, files: SCRIPTS})
    readable = true
    ;[{result: found}] = await chrome.scripting.executeScript({target, func: wanted => globalThis.kmCapture(wanted), args: [mode]})
  } catch (cause) {
    console.warn(cause)
  }
  if (mine !== round) return
  const usable = Boolean(found && !found.empty)
  for (const id of ['result', 'preview', 'actions']) $(id).hidden = !usable
  $('permission').hidden = true
  $('selection').disabled = !found?.canSelect
  if (!usable) {
    say(!found && readable ? '擷取這一頁時出錯了。可以重新整理網頁再試一次。'
      : !found ? 'Chrome 不讓擴充功能讀這一頁，例如設定頁、商店或 PDF。'
      : found.canSelect ? '這一頁找不到完整的文章，可以改用「只存選取的範圍」。'
        : '這一頁找不到完整的文章。可以先在網頁上選取要的段落，再按一次圖示。')
    return
  }
  clip = found
  $('title').value = clip.title
  $('facts').textContent = [`${clip.characters.toLocaleString('zh-TW')} 字`, clip.author && `作者：${clip.author}`,
    clip.published && `${clip.published} 發布`].filter(Boolean).join('，')
  draw()
  await drawPictures(mine)
}

$('article').addEventListener('click', () => capture('article'))
$('selection').addEventListener('click', () => capture('selection'))
$('allow').addEventListener('click', async () => {
  if (await chrome.permissions.request(ALL_SITES)) await drawPictures(round)
})
$('copy').addEventListener('click', async () => {
  await navigator.clipboard.writeText(`# ${$('title').value.trim()}\n\n${clip.markdown}\n`)
  $('copy').textContent = '已複製'
  setTimeout(() => { $('copy').textContent = '複製 Markdown' }, 2000)
})
void capture('article')
