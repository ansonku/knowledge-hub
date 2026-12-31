<script setup lang="ts">
// Downloading the extension and putting it into Chrome.
const site = window.location.origin
</script>

<template>
  <div class="install">
    <a class="download" href="/downloads/knowledge-hub-clipper.zip" download>下載擴充功能（zip）</a>
    <ol>
      <li>解壓縮下載的檔案，放在不會刪掉的地方。</li>
      <li>在 Chrome 打開 <code>chrome://extensions</code>，開啟右上角的「開發人員模式」。</li>
      <li>按「載入未封裝項目」，選解壓後的 <code>knowledge-hub-clipper</code> 資料夾。</li>
      <li>打開一篇文章，按擴充功能的圖示，KM 網址填 <code>{{ site }}</code>，再登入並允許。</li>
    </ol>
    <p>已經從另一個 KM 網站裝過的話，不用再裝：按擴充功能的圖示，在「收藏到」的選單選「連接另一個網站」，再填上面的網址。</p>
    <p>更新時用新檔案蓋掉原本的資料夾，再到 <code>chrome://extensions</code> 按重新載入，不用重新登入。</p>
  </div>
</template>

<style scoped>
.install { display: grid; justify-items: start; gap: var(--ui-space-3); color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.download { display: inline-flex; align-items: center; min-height: 2.25rem; padding: 0 var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); color: var(--ui-accent); font-weight: 600; text-decoration: none; }
.download:hover { background: var(--ui-bg-muted); }
ol { display: grid; gap: var(--ui-space-1); margin: 0; padding-left: 1.4em; }
p { margin: 0; }
code { font-family: var(--ui-font-mono); overflow-wrap: anywhere; }
</style>
