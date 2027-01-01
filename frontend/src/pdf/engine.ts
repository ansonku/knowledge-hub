// PDF.js (Mozilla, Apache-2.0), loaded only when a PDF is opened. The legacy build: the other one needs a browser from
// this year. Its own stylesheet is not used: it styles names like .sidebar and :root for the whole site (see PdfView.vue).
import PdfWorker from 'pdfjs-dist/legacy/build/pdf.worker.mjs?worker'

declare const __PDFJS_FILES__: string

export async function loadEngine() {
  const core = await import('pdfjs-dist/legacy/build/pdf.mjs')
  // The viewer components take the library from here.
  ;(globalThis as { pdfjsLib?: unknown }).pdfjsLib = core
  const parts = await import('pdfjs-dist/legacy/web/pdf_viewer.mjs')
  return { core, parts }
}

/** A document of this site, fetched a part at a time as it is read. Call `close` when done with it. */
export function openPdf(core: Awaited<ReturnType<typeof loadEngine>>['core'], url: string) {
  const thread = new PdfWorker()
  const worker = core.PDFWorker.create({ port: thread as unknown as never })
  const task = core.getDocument({
    url, worker,
    // Character maps, the standard fonts and picture decoders come from this site (vite.config.ts).
    cMapUrl: `${__PDFJS_FILES__}cmaps/`, standardFontDataUrl: `${__PDFJS_FILES__}standard_fonts/`,
    wasmUrl: `${__PDFJS_FILES__}wasm/`, iccUrl: `${__PDFJS_FILES__}iccs/`,
    disableAutoFetch: true, disableStream: true, rangeChunkSize: 256 * 1024,
  })
  return {
    ready: task.promise,
    close: () => { void task.destroy().catch(() => undefined).finally(() => { worker.destroy(); thread.terminate() }) },
  }
}

/** Some datasheets draw the underscores of a name as lines, and their text has spaces there: look for both. */
export function spellings(query: string) {
  return [...new Set([query, query.replaceAll('_', ' ')])].filter(text => text.trim())
}
