// Drawings written into the page itself, as SVG: they have no address to fetch, and cleaning the article would lose them.
// Each becomes a file of its own, which the window turns into a PNG (popup.js). Runs in the page, before capture.js.
globalThis.kmDrawings = (() => {
  'use strict'
  const MOST = 5000  // parts; reading the looks of more would make the page wait
  const words = value => (value || '').replace(/\s+/g, ' ').trim()
  const LOOKS = ['fill', 'fill-opacity', 'fill-rule', 'stroke', 'stroke-width', 'stroke-dasharray', 'stroke-dashoffset', 'stroke-linecap',
    'stroke-linejoin', 'stroke-opacity', 'opacity', 'color', 'display', 'visibility', 'font-family', 'font-size', 'font-weight', 'font-style',
    'letter-spacing', 'text-anchor', 'dominant-baseline', 'stop-color', 'stop-opacity', 'marker-start', 'marker-mid', 'marker-end', 'paint-order']

  function behind(node) {
    for (let at = node; at; at = at.parentElement) {
      const color = getComputedStyle(at).backgroundColor
      if (!/^(transparent|rgba\(.*, 0\))$/.test(color)) return color
    }
    return '#fff'
  }

  /** A copy that no longer needs the page's styles: each part gets its own. */
  function standalone(svg, box) {
    const file = svg.cloneNode(true)
    const from = [svg, ...svg.querySelectorAll('*')], to = [file, ...file.querySelectorAll('*')]
    from.forEach((node, index) => {
      const looks = getComputedStyle(node)
      to[index].setAttribute('style', LOOKS.map(name => `${name}:${looks.getPropertyValue(name)}`).join(';'))
    })
    for (const node of file.querySelectorAll('script')) node.remove()
    file.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
    if (!file.hasAttribute('viewBox')) file.setAttribute('viewBox', `0 0 ${box.width} ${box.height}`)
    file.setAttribute('width', Math.round(box.width))
    file.setAttribute('height', Math.round(box.height))
    return file
  }

  const SVG = 'http://www.w3.org/2000/svg'
  const written = node => new XMLSerializer().serializeToString(node)

  /** One line of text at a time, where the page shows it. */
  function* linesOf(node) {
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT)
    for (let part = walker.nextNode(); part; part = walker.nextNode()) {
      if (part.parentElement.closest('svg')) continue
      const range = document.createRange()
      let line = null
      for (let at = 0; at < part.data.length; at++) {
        range.setStart(part, at)
        range.setEnd(part, at + 1)
        const box = range.getBoundingClientRect()
        if (!box.width) continue
        if (line && Math.abs(line.top - box.top) < 3) {
          line.words += part.data[at]
          line.right = box.right
        } else {
          if (line) yield line
          line = {words: part.data[at], left: box.left, right: box.right, top: box.top, middle: box.top + box.height / 2, looks: getComputedStyle(part.parentElement)}
        }
      }
      if (line) yield line
    }
  }

  /** The small coloured mark an entry of a legend starts with. */
  function markOf(entry) {
    const mark = entry.querySelector('svg, span, i, div, b')
    if (!mark || words(mark.textContent) || words(entry.textContent).length > 60 || !words(entry.textContent)) return null
    const box = mark.getBoundingClientRect(), looks = getComputedStyle(mark)
    if (box.width < 4 || box.height < 2 || box.width > 40 || box.height > 30) return null
    return mark.nodeName.toLowerCase() === 'svg' || !/^rgba\(.*, 0\)$/.test(looks.backgroundColor) || parseFloat(looks.borderTopWidth) ? mark : null
  }

  /** A legend says nothing without its colours, which a list in Markdown cannot have: it becomes a picture too. */
  function fixLegends(copy, drawings) {
    const places = [...copy.querySelectorAll('ul, ol')]
    ;[...document.querySelectorAll('ul, ol')].forEach((list, index) => {
      const entries = [...list.children], marks = entries.map(markOf), all = list.getBoundingClientRect()
      if (entries.length < 2 || entries.length > 40 || !all.width || marks.includes(null) || list.querySelector('a, ul, ol')) return
      // All alike is a list with its own bullets.
      if (new Set(marks.map(mark => mark.innerHTML + getComputedStyle(mark).backgroundColor + getComputedStyle(mark).borderTopColor)).size < 2) return
      const make = (name, values, parent) => {
        const node = document.createElementNS(SVG, name)
        for (const [key, value] of Object.entries(values)) node.setAttribute(key, value)
        parent?.append(node)
        return node
      }
      const edge = 8, file = make('svg', {width: Math.round(all.width + 2 * edge), height: Math.round(all.height + 2 * edge)})
      make('rect', {width: '100%', height: '100%', fill: behind(list)}, file)
      for (const mark of marks) {
        const box = mark.getBoundingClientRect(), looks = getComputedStyle(mark)
        const x = box.left - all.left + edge, y = box.top - all.top + edge
        if (mark.nodeName.toLowerCase() === 'svg') {
          const drawn = standalone(mark, box)
          drawn.setAttribute('x', x)
          drawn.setAttribute('y', y)
          file.append(drawn)
        } else {
          make('rect', {x, y, width: box.width, height: box.height, rx: parseFloat(looks.borderTopLeftRadius) || 0, fill: looks.backgroundColor,
            stroke: looks.borderTopColor, 'stroke-width': parseFloat(looks.borderTopWidth) || 0}, file)
        }
      }
      for (const entry of entries) {
        for (const line of linesOf(entry)) {
          // The page's own font may be missing in the picture: the text still takes the same room.
          make('text', {x: line.left - all.left + edge, y: line.middle - all.top + edge, 'dominant-baseline': 'central', textLength: line.right - line.left,
            lengthAdjust: 'spacingAndGlyphs', fill: line.looks.color, 'font-family': line.looks.fontFamily, 'font-size': line.looks.fontSize,
            'font-weight': line.looks.fontWeight}, file).textContent = line.words
        }
      }
      const image = copy.createElement('img')
      image.src = `https://drawing.invalid/legend-${index}.svg`
      image.alt = `圖例：${entries.map(entry => words(entry.textContent)).join('；')}`
      drawings[image.src] = written(file)
      const line = copy.createElement('p')
      line.append(image)
      places[index].replaceWith(line)
    })
  }

  /** Puts a picture where each drawing is in the copy; small ones are icons. */
  function fixDrawings(copy) {
    const drawings = {}
    const places = [...copy.querySelectorAll('svg')]
    ;[...document.querySelectorAll('svg')].forEach((svg, index) => {
      const box = svg.getBoundingClientRect()
      if (box.width < 150 || box.height < 60 || svg.parentElement?.closest('svg, button')) return
      if (svg.getElementsByTagName('*').length > MOST) return
      const image = copy.createElement('img')
      image.src = `https://drawing.invalid/${index}.svg`
      image.alt = svg.getAttribute('aria-label') || svg.querySelector(':scope > title')?.textContent || ''
      const file = standalone(svg, box)
      file.style.backgroundColor = behind(svg)
      drawings[image.src] = written(file)
      places[index].replaceWith(image)
    })
    return drawings
  }

  /** Changes the copy; returns {address: SVG as text} for the pictures it put there. The addresses lead nowhere. */
  return copy => {
    const drawings = fixDrawings(copy)
    fixLegends(copy, drawings)
    return drawings
  }
})()
