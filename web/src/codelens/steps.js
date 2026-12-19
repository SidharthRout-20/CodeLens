/**
 * The launch funnel, from the browser: each step of a visit, reported once per page load (api: codelens/metrics.py).
 *
 * Nothing personal and nothing kept: no visitor id, no cookie, nothing in storage. Only the step, where the visit came
 * from (a `?ref=` / `utm_source` tag, else the referring site's kind), the page it landed on, and a short detail.
 * Browsers that send Global Privacy Control report nothing. The tag is removed from the address bar, so a link copied
 * from the page doesn't credit the next visit to the same source.
 */

const KNOWN = [
  [/(^|\.)linkedin\.com$|(^|\.)lnkd\.in$/, 'linkedin'],
  [/(^|\.)github\.com$/, 'github'],
  [/(^|\.)(t\.co|x\.com|twitter\.com)$/, 'x'],
  [/(^|\.)reddit\.com$/, 'reddit'],
  [/(^|\.)news\.ycombinator\.com$/, 'hackernews'],
  [/(^|\.)(google|bing|duckduckgo|yahoo|ecosia|baidu|yandex)\./, 'search'],
]
const TAGS = ['ref', 'utm_source']

/** Where a visit came from: its tag when there is one, else the kind of site that sent it, else "direct". */
export function sourceOf(search, referrer, ownHost) {
  const params = new URLSearchParams(search)
  const tag = TAGS.map((t) => params.get(t)).find(Boolean)
  if (tag) return tag.toLowerCase().replace(/[^a-z0-9_-]+/g, '-').slice(0, 24)
  let host = ''
  try {
    host = referrer ? new URL(referrer).hostname.toLowerCase() : ''
  } catch {
    host = ''
  }
  if (!host || host === ownHost) return 'direct'
  return KNOWN.find(([re]) => re.test(host))?.[1] ?? 'other'
}

/** Which page a visit landed on. */
export const landingOf = (path) => (path.startsWith('/codelens/router') ? 'router' : /^\/codelens\/[\w-]+/.test(path) ? 'pack' : 'start')

let visit = null // { source, landing } for this page load
const sent = new Set()

const off = () => typeof navigator !== 'undefined' && navigator.globalPrivacyControl === true

function send(body) {
  try {
    void fetch('/api/code/steps', { method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).catch(() => {})
  } catch {
    /* counting must never break the page */
  }
}

/** Start counting this page load (once): work out the source, tidy the address bar, count the visit. */
export function startVisit() {
  if (visit || typeof window === 'undefined') return
  const { pathname, search, hash, host } = window.location
  if (pathname.startsWith('/codelens/metrics')) return // the owner reading the numbers isn't a visit
  visit = { source: sourceOf(search, document.referrer, host.split(':')[0]), landing: landingOf(pathname) }
  const params = new URLSearchParams(search)
  if (TAGS.some((t) => params.has(t))) {
    TAGS.forEach((t) => params.delete(t))
    const rest = params.toString()
    window.history.replaceState(window.history.state, '', `${pathname}${rest ? `?${rest}` : ''}${hash}`)
  }
  step('visit')
}

/** One step of this visit, at most once per page load (a step with a detail: once per detail). */
export function step(name, detail = '') {
  if (!visit || off()) return
  const key = `${name}:${detail}`
  if (sent.has(key)) return
  sent.add(key)
  send({ step: name, source: visit.source, landing: visit.landing, detail: String(detail).slice(0, 40) })
}

/** For tests: forget this page load. */
export function _reset() {
  visit = null
  sent.clear()
}
