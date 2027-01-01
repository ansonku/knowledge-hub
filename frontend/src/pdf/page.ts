/** ?page=312 in an address: the page of a PDF to open at. */
export function pageOf(value: unknown) {
  return typeof value === 'string' && /^[1-9]\d{0,5}$/.test(value) ? Number(value) : undefined
}
