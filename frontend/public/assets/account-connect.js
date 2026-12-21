// The page that lets an AI tool connect (backend/linkbooks/templates/linkbooks/connect.html). It works without this;
// this only keeps the choices in step with each other.
(() => {
  const form = document.querySelector('.connect form')
  if (!form) return
  const all = (selector) => [...form.querySelectorAll(selector)]
  const connections = all('input[name=connection]'), books = all('input[name=books]'), defaults = all('input[name=default_book]')
  const name = form.querySelector('[data-new-name]'), allow = form.querySelector('.allow')

  // One of the ticked books is the default.
  function keepDefault() {
    const ticked = books.filter(book => book.checked).map(book => book.value)
    const current = defaults.find(option => option.checked)
    if (current && ticked.includes(current.value)) return
    for (const option of defaults) option.checked = option.value === ticked[0]
  }
  function follow(fill) {
    const chosen = connections.find(option => option.checked)
    if (name) name.hidden = Boolean(chosen && chosen.value)
    allow.disabled = !chosen
    if (!fill || !chosen || !chosen.value) return
    // Signing in again starts from the books it had.
    const had = chosen.dataset.books.split(' ')
    for (const book of books) book.checked = had.includes(book.value)
    for (const option of defaults) option.checked = option.value === chosen.dataset.default
    keepDefault()
  }
  for (const option of connections) option.addEventListener('change', () => follow(true))
  for (const book of books) book.addEventListener('change', keepDefault)
  follow(false)

  for (const option of form.querySelector('#id_days').options) {
    const day = new Date(Date.now() + Number(option.value) * 86400000)
    option.textContent += `（${day.getFullYear()}/${day.getMonth() + 1}/${day.getDate()}）`
  }
})()
