// Runs in the page when the icon is pressed (docs/docs/WEB_CLIPPER_PLAN.md): finds the article and turns it into
// Markdown. It works on a copy, so the page itself never changes.
globalThis.kmCapture = (() => {
  'use strict'
  const LAZY = ['data-original-src', 'data-original', 'data-actualsrc', 'data-lazy-src', 'data-src']
  const NUMBERS = /^[\s\d]+$/
  const words = value => (value || '').replace(/\s+/g, ' ').trim()

  // ---- The copy: real picture addresses, clean code ------------------------------------------------------------------
  function address(value) {
    try {
      const url = new URL(value, document.baseURI)
      return /^https?:$/.test(url.protocol) ? url.href : ''
    } catch {
      return ''
    }
  }

  /** What a picture shows, or will show once it is scrolled to: until then `src` is often only a placeholder. */
  function pictureOf(image, shown) {
    for (const name of LAZY) {
      const value = image.getAttribute(name)
      if (value && address(value)) return address(value)
    }
    // The page picks one that fits the window; keep the largest instead.
    const sizes = [...(image.getAttribute('data-srcset') || image.getAttribute('srcset') || '').matchAll(/(\S+)\s+(\d+)w\s*(?:,|$)/g)]
      .map(([, url, width]) => ({url: address(url), width: Number(width)})).filter(one => one.url && one.width <= 2560)
    if (sizes.length) return sizes.reduce((best, one) => one.width > best.width ? one : best).url
    return address(shown || image.getAttribute('src') || '') || address((image.getAttribute('srcset') || '').trim().split(/\s/)[0])
  }

  function fixPictures(root, originals) {
    root.querySelectorAll('img').forEach((image, index) => {
      const src = pictureOf(image, originals?.[index]?.naturalWidth ? originals[index].currentSrc : '')
      for (const name of [...LAZY, 'data-srcset', 'srcset', 'sizes', 'loading']) image.removeAttribute(name)
      if (src) image.setAttribute('src', src)
      else image.remove()
    })
    // Left in place, a <source> could win over the address chosen above.
    root.querySelectorAll('picture > source').forEach(source => source.remove())
  }

  // ---- Small titles that only look like one ----------------------------------------------------------------------------
  /** A card's own line above its text, made with styles alone, becomes a real heading under the one before it. */
  function fixLabels(copy) {
    const places = [...copy.querySelectorAll('*')]
    let level = 1
    ;[...document.querySelectorAll('*')].forEach((node, index) => {
      if (/^H[1-6]$/.test(node.nodeName)) level = Number(node.nodeName[1])
      const text = words(node.textContent), next = node.nextElementSibling
      if (!/^(SPAN|DIV|STRONG|B)$/.test(node.nodeName) || !text || text.length > 40 || /[。.!?！？,，;；]$/.test(text)) return
      if (node.previousElementSibling || next?.nodeName !== 'P' || words(next.textContent).length <= text.length) return
      if (node.querySelector('img, svg, a, button, input, p, div')) return
      const looks = getComputedStyle(node), body = getComputedStyle(next), card = getComputedStyle(node.parentElement)
      const framed = parseFloat(card.borderTopWidth) + parseFloat(card.borderLeftWidth) > 0 || !/^rgba\(.*, 0\)$/.test(card.backgroundColor)
      const differs = ['fontFamily', 'fontSize', 'fontWeight', 'color'].some(name => looks[name] !== body[name])
      if (looks.display.startsWith('inline') || !framed || !differs || node.parentElement === document.body) return
      const heading = copy.createElement(`h${Math.min(level + 1, 6)}`)
      heading.textContent = text
      places[index].replaceWith(heading)
    })
  }

  const languageOf = (...nodes) => {
    for (const node of nodes) {
      const found = /\b(?:language|lang|highlight-source)-([\w+#-]+)/.exec(node?.getAttribute('class') || '')
      if (found) return found[1].toLowerCase()
    }
    return ''
  }

  /** Code as plain text without the line numbers sites draw beside it. */
  function fixCode(root) {
    // Two columns, the numbers in one and the code in the other.
    for (const table of root.querySelectorAll('table')) {
      const blocks = [...table.querySelectorAll('pre')]
      const code = blocks.filter(block => !NUMBERS.test(block.textContent))
      if (blocks.length === 2 && code.length === 1 && table.rows.length === 1) table.replaceWith(code[0])
    }
    for (const pre of root.querySelectorAll('pre')) {
      const language = languageOf(pre.querySelector('code'), pre, pre.parentElement)
      for (const list of pre.querySelectorAll('ul, ol')) if (NUMBERS.test(list.textContent)) list.remove()
      for (const node of pre.querySelectorAll('span, td')) {
        const marked = /(^|\s)(ln|lnt|lineno|linenos|line-numbers?|hljs-ln-numbers|gutter)(\s|$)/.test(node.className)
          || node.hasAttribute('data-line-number') || /user-select:\s*none/.test(node.getAttribute('style') || '')
        if (marked && (NUMBERS.test(node.textContent) || !node.textContent.trim())) node.remove()
      }
      for (const br of pre.querySelectorAll('br')) br.replaceWith('\n')
      // One line per row or block, where the page relies on layout instead of line breaks.
      for (const line of pre.querySelectorAll('tr, li, div, p')) if (!line.textContent.endsWith('\n')) line.append('\n')
      const code = pre.ownerDocument.createElement('code')
      code.textContent = pre.textContent.replace(/\u00a0/g, ' ').replace(/^\n+|\s+$/g, '') + '\n'
      if (language) code.className = `language-${language}`
      pre.replaceChildren(code)
    }
  }

  // ---- What is left of the article -----------------------------------------------------------------------------------
  /** Drop the site's name from "Title - Site" when the page itself also shows the title alone. */
  function titleOf(full) {
    const title = words(full || document.title)
    for (const heading of document.querySelectorAll('h1, h2, [class*=title]')) {
      const short = words(heading.textContent)
      if (short.length > 3 && title.startsWith(short) && /^\s*[-_|–—·:]/.test(title.slice(short.length))) return short
    }
    return title
  }

  function dayIn(value) {
    const found = /(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})/.exec(value || '')
    return found ? `${found[1]}-${found[2].padStart(2, '0')}-${found[3].padStart(2, '0')}` : ''
  }

  const blank = node => node && ((node.nodeType === 3 && !node.textContent.trim()) || node.nodeName === 'BR')

  function tidy(root, title) {
    const make = name => root.ownerDocument.createElement(name)
    // `**words\n**` is not bold in Markdown: spaces and line breaks go outside.
    for (const node of [...root.querySelectorAll('strong, b, em, i')].reverse()) {
      while (blank(node.lastChild)) node.after(node.lastChild)
      while (blank(node.firstChild)) node.before(node.firstChild)
      const nested = /^(STRONG|B)$/.test(node.nodeName) ? node.parentElement?.closest('strong, b') : null
      if (nested || !node.firstChild) node.replaceWith(...node.childNodes)
    }
    for (const caption of root.querySelectorAll('figcaption')) {
      const line = make('p'), slanted = make('em')
      slanted.textContent = words(caption.textContent)
      if (slanted.textContent) line.append(slanted)
      caption.replaceWith(line)
    }
    // Paragraphs indented with spaces that never collapse.
    for (const block of root.querySelectorAll('p, li, blockquote, h1, h2, h3, h4, h5, h6')) {
      const walker = root.ownerDocument.createTreeWalker(block, NodeFilter.SHOW_TEXT)
      for (let text = walker.nextNode(); text; text = walker.nextNode()) {
        text.data = text.data.replace(/^[\s\u00a0\u3000]+/, '')
        if (text.data) break
      }
    }
    const first = root.querySelector('h1, h2, h3, h4, h5, h6')
    if (first && words(first.textContent) === title) {
      const before = root.ownerDocument.createRange()
      before.setStart(root, 0)
      before.setEndBefore(first)
      if (words(before.toString()).length < 200) first.remove()
    }
    for (const link of root.querySelectorAll('a')) {
      const href = address(link.getAttribute('href') || '')
      if (href && link.textContent.trim() + (link.querySelector('img') ? 'x' : '')) link.setAttribute('href', href)
      else link.replaceWith(...link.childNodes)
    }
    for (const image of root.querySelectorAll('img')) {
      image.alt = words(image.alt.replace(/[[\]]/g, ' ')).slice(0, 200)
      image.removeAttribute('title')
    }
    for (const rule of globalThis.kmSites) if (rule.host.test(location.hostname)) rule.clean(root)
  }

  function markdownOf(root) {
    const service = new TurndownService({headingStyle: 'atx', codeBlockStyle: 'fenced', bulletListMarker: '-', emDelimiter: '*'})
    service.use(turndownPluginGfm.gfm)
    // KM reads $…$ as a formula.
    const escape = service.escape.bind(service)
    service.escape = text => escape(text).replace(/\$/g, '\\$')
    service.remove(['script', 'style', 'noscript', 'button', 'form', 'svg'])
    return service.turndown(root).replace(/\n{3,}/g, '\n\n').trim()
  }

  function selected(copy) {
    const selection = getSelection()
    const root = copy.createElement('div')
    for (let index = 0; index < selection.rangeCount; index++) root.append(copy.importNode(selection.getRangeAt(index).cloneContents(), true))
    return root
  }

  /** mode: "article" or "selection". */
  return mode => {
    const canSelect = !getSelection().isCollapsed && Boolean(getSelection().toString().trim())
    const base = {url: location.href, site: location.hostname, canSelect}
    const copy = document.cloneNode(true)
    let root, article, drawings = {}
    if (mode === 'selection') {
      root = canSelect ? selected(copy) : null
      if (root) {
        fixPictures(root)
        fixCode(root)
      }
    } else {
      fixLabels(copy)
      fixPictures(copy, document.images)
      drawings = globalThis.kmDrawings(copy)
      fixCode(copy)
      article = new Readability(copy, {keepClasses: true}).parse()
      if (article?.content) {
        root = new DOMParser().parseFromString(article.content, 'text/html').body
        // A front page or a list of links always gives something, but not an article.
        const size = node => words(node.textContent).length
        if (size(root) < 100 || [...root.querySelectorAll('a')].reduce((sum, link) => sum + size(link), 0) > size(root) * 0.6) root = null
      }
    }
    if (!root || !words(root.textContent) && !root.querySelector('img')) return {...base, empty: true, title: titleOf(), frames: Boolean(document.querySelector('iframe'))}
    const title = titleOf(article?.title)
    tidy(root, title)
    const byline = words(article?.byline)
    // Pictures are numbered in the text: they get their final addresses only once KM has them.
    const images = [...new Set([...root.querySelectorAll('img')].map(image => image.src))]
    const characters = words(root.textContent).replace(/\s/g, '').length
    for (const image of root.querySelectorAll('img')) image.setAttribute('src', `km-image:${images.indexOf(image.src)}`)
    const markdown = markdownOf(root)
    return {
      ...base, title, markdown,
      // "Name 发表于 2022/07/05 00:02:50"
      author: words(byline.replace(/(发表于|發表於|发布于|發布於)?\s*\d{4}[-/.年]\d.*$/, '').replace(/^(by|作者)\s*[:：]?\s+/i, '')).slice(0, 100),
      published: dayIn(article?.publishedTime) || dayIn(byline) || dayIn(document.querySelector('time[datetime]')?.getAttribute('datetime')),
      characters, images, drawings,
    }
  }
})()
