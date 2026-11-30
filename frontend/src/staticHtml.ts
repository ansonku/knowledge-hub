/**
 * The script-free reading copy of an HTML document, as an iframe `srcdoc` (P26, shared with the public page).
 * The body comes from the server's readable_html (documents/public_html.py), which removes scripts, event
 * attributes and anything that loads from outside. The iframe must use sandbox="" and no-referrer; this CSP
 * blocks every request as a second layer, so the copy reads the same offline.
 */
export function staticHtmlDocument(body: string): string {
  return `<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer"><meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{font:1rem/1.7 system-ui,sans-serif;color:#1f2a3d;background:#fff;margin:clamp(.75rem,3vw,1.5rem);overflow-wrap:anywhere}
svg{display:block;max-width:100%;height:auto} svg[viewBox]{width:100%} pre{overflow-x:auto;background:#f2f4f7;padding:1rem;border-radius:8px} table{display:block;overflow-x:auto;max-width:100%;border-collapse:collapse} th,td{padding:.5rem;border:1px solid #d0d5dd}</style>
</head><body class="public-html-body">${body}</body></html>`
}
