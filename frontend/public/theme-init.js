// Sets the theme before first paint so light mode doesn't flash dark. Loaded by a blocking <script src> in the <head>
// of index.html: a same-origin file, because the production CSP (script-src 'self') blocks inline scripts.
// Keep in step with resolveTheme() in src/lib/theme.ts.
;(function () {
  var d = document.documentElement
  try {
    var t = localStorage.getItem('ab-theme')
    if (t !== 'light' && t !== 'dark') t = window.matchMedia && matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'
    d.dataset.theme = t
  } catch (e) {
    d.dataset.theme = 'dark'
  }
})()
