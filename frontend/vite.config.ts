import vue from '@vitejs/plugin-vue'
import { createReadStream, readdirSync, readFileSync, statSync } from 'node:fs'
import { join, normalize } from 'node:path'
import { defineConfig, type Plugin } from 'vite'

// What PDF.js fetches while it draws: character maps, standard fonts, colour profiles and picture decoders. They are
// served from a folder with its version in the name, so a browser never mixes files of two versions.
const pdfjs = 'node_modules/pdfjs-dist'
const pdfFiles = `assets/pdfjs-${JSON.parse(readFileSync(`${pdfjs}/package.json`, 'utf8')).version}/`
function pdfjsFiles(): Plugin {
  const names = ['cmaps', 'standard_fonts', 'iccs', 'wasm']
    .flatMap(folder => readdirSync(join(pdfjs, folder)).map(name => `${folder}/${name}`))
    // QuickJS runs scripts inside PDFs, which this site never does.
    .filter(name => !/quickjs/i.test(name))
  return {
    name: 'pdfjs-files',
    generateBundle() {
      for (const name of [...names, 'LICENSE']) this.emitFile({ type: 'asset', fileName: pdfFiles + name, source: readFileSync(join(pdfjs, name)) })
    },
    configureServer(server) {
      server.middlewares.use(`/${pdfFiles}`, (request, response, next) => {
        const name = normalize((request.url ?? '').split('?')[0]).replace(/^\/+/, '')
        if (!names.includes(name)) return next()
        response.setHeader('Content-Type', name.endsWith('.wasm') ? 'application/wasm' : 'application/octet-stream')
        response.setHeader('Content-Length', statSync(join(pdfjs, name)).size)
        createReadStream(join(pdfjs, name)).pipe(response)
      })
    },
  }
}

export default defineConfig({
  plugins: [vue(), pdfjsFiles()],
  define: { __PDFJS_FILES__: JSON.stringify(`/${pdfFiles}`) },
  build: {
    rolldownOptions: {
      input: ['index.html', 'markdown-diagram.html'],
    },
  },
})
