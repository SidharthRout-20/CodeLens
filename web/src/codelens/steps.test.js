import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { _reset, landingOf, sourceOf, startVisit, step } from './steps'

describe('where a visit came from', () => {
  it('a tag wins, then the kind of site that sent it', () => {
    expect(sourceOf('?ref=LinkedIn', 'https://www.google.com/', 'codelens.app')).toBe('linkedin')
    expect(sourceOf('?utm_source=newsletter&utm_medium=email', '', 'codelens.app')).toBe('newsletter')
    expect(sourceOf('', 'https://www.linkedin.com/feed/', 'codelens.app')).toBe('linkedin')
    expect(sourceOf('', 'https://lnkd.in/abc', 'codelens.app')).toBe('linkedin')
    expect(sourceOf('', 'https://t.co/xyz', 'codelens.app')).toBe('x')
    expect(sourceOf('', 'https://www.google.co.in/', 'codelens.app')).toBe('search')
    expect(sourceOf('', 'https://some.blog/post', 'codelens.app')).toBe('other')
    expect(sourceOf('', 'https://codelens.app/codelens', 'codelens.app')).toBe('direct') // moving around the site
    expect(sourceOf('', '', 'codelens.app')).toBe('direct')
    expect(sourceOf('', 'not a url', 'codelens.app')).toBe('direct')
  })
  it('which page it landed on', () => {
    expect(landingOf('/codelens')).toBe('start')
    expect(landingOf('/codelens/router')).toBe('router')
    expect(landingOf('/codelens/a2bbcab7ba42')).toBe('pack')
  })
})

describe('steps are sent once, with nothing personal', () => {
  let sent
  beforeEach(() => {
    _reset()
    sent = []
    vi.stubGlobal('fetch', vi.fn((url, init) => { sent.push({ url, body: JSON.parse(init.body), init }); return Promise.resolve(new Response(null, { status: 204 })) }))
    vi.stubGlobal('navigator', {})
    vi.stubGlobal('document', { referrer: 'https://www.linkedin.com/' })
    const history = { state: null, replaceState: vi.fn((_s, _t, url) => { window.location.search = url.includes('?') ? url.slice(url.indexOf('?')) : '' }) }
    vi.stubGlobal('window', { location: { pathname: '/codelens/abc123', search: '?ref=linkedin&x=1', hash: '#week', host: 'codelens.app' }, history })
  })
  afterEach(() => vi.unstubAllGlobals())

  it('a visit, then each step at most once per page load', () => {
    startVisit()
    startVisit() // React's strict mode, or a second call: still one visit
    step('pack_viewed')
    step('pack_viewed')
    step('chapter_opened', 'week')
    step('chapter_opened', 'ask')
    expect(sent.map((s) => `${s.body.step}:${s.body.detail}`)).toEqual(['visit:', 'pack_viewed:', 'chapter_opened:week', 'chapter_opened:ask'])
    expect(sent[0].body).toEqual({ step: 'visit', source: 'linkedin', landing: 'pack', detail: '' })
    expect(sent[0].url).toBe('/api/code/steps')
    expect(Object.keys(sent[0].init.headers)).toEqual(['Content-Type']) // no visitor id, no account, no owner key
    // The tag leaves the address bar (the rest stays), so a copied link doesn't credit the next visit to it.
    expect(window.history.replaceState).toHaveBeenCalledWith(null, '', '/codelens/abc123?x=1#week')
  })

  it('Global Privacy Control means nothing is sent', () => {
    vi.stubGlobal('navigator', { globalPrivacyControl: true })
    startVisit()
    step('tried')
    expect(sent).toEqual([])
  })

  it("the owner reading the numbers isn't a visit", () => {
    window.location.pathname = '/codelens/metrics'
    startVisit()
    step('pack_viewed')
    expect(sent).toEqual([])
  })
})
