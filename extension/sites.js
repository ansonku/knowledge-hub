// What single sites leave in an article that the general rules cannot know about. One entry per site.
globalThis.kmSites = [
  {
    // The site's own notice under reposted articles. The author's line above it, with the original's address, stays.
    host: /(^|\.)bbs\.huaweicloud\.com$/,
    clean(root) {
      const notes = [...root.querySelectorAll('p, div')].filter(node => node.textContent.trim().startsWith('【版权声明】'))
      for (const note of notes) if (note.textContent.length < 400) note.remove()
    },
  },
]
