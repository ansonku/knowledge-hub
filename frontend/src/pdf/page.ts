import type { SearchMatches } from '../searchTerms'

/** ?page=312 in an address: the page of a PDF to open at. */
export function pageOf(value: unknown) {
  return typeof value === 'string' && /^[1-9]\d{0,5}$/.test(value) ? Number(value) : undefined
}

/** Some datasheets draw the underscores of a name as lines, and their text has spaces there: look for both, as the
 *  site's search does (backend/documents/search.py). */
export function spellings(query: string) {
  return [...new Set([query, query.replace(/_+/g, ' ')])].filter(text => text.trim())
}

/** The words to mark in a search result of this format. */
export function markedTerms(format: string, terms: string[]) {
  return format === 'pdf' ? terms.flatMap(spellings) : terms
}

/** What the address of a search result carries: the words to mark and, for a PDF, the page of one of its snippets. */
export function resultQuery(format: string, terms: string[], matches?: SearchMatches, snippet = 0): Record<string, string> {
  if (!terms.length) return {}
  if (format !== 'pdf') return { hl: terms.join(' ') }
  const page = matches?.pages?.[snippet]
  // Found by its title or tags only: there is nothing to look for inside.
  return page ? { page: String(page), hl: terms.join(' ') } : {}
}
