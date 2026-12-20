import { createElement as h } from 'react'
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { __test__ as C } from './CodeLensApp'
import { __test__ as Router } from './RouterPage'
import { failure } from '@appcore/web/http'
import { __test__ as Metrics } from './MetricsPage'

const stages = [{ stage: 'download', detail: 'a/b', done: true }, { stage: 'read', detail: '0.1 MB', done: true }, { stage: 'chunk', detail: '13 files', done: false }]
const found = { repo: 'expressjs/morgan', event: 'preview', files: 13, lines: 2400, languages: [{ name: 'javascript', share: 80 }], folders: ['test', '(root)'], sample: ['index.js', 'test/a.js'], title: 'morgan' }

describe('CodeLens screens render with real-shaped data', () => {
  it('building, at every point of the stream', () => {
    for (const f of [{ repo: 'x/y' }, found, { ...found, embedded: 48, total: 174 }, { ...found, edges: 3, symbols: 40 }])
      for (const st of [[], stages, [...stages, { stage: 'embed', detail: '', done: false }]])
        expect(() => renderToString(h(C.Building, { stages: st, found: f }))).not.toThrow()
  })
  it('the start screen', () => {
    expect(() => renderToString(h(C.Start))).not.toThrow()
  })
})

describe('the onboarding pack chapters render', () => {
  const repo = { id: 'r1', owner: 'expressjs', name: 'morgan', url: 'https://github.com/expressjs/morgan', files: ['index.js'], languages: { javascript: 900, markdown: 100 } }
  const pack = {
    purpose: 'Logs HTTP requests.', architecture: 'One middleware.', run: [],
    areas: [{ name: 'Core', what: 'The middleware.', paths: ['index.js'] }],
    reading_path: [{ title: 'Start', path: 'index.js', explanation: 'Entry point.' }],
    week_plan: [{ day: 1, goal: 'Run it', tasks: [{ text: 'Install', paths: [] }], checkpoint: 'Tests pass' }],
    questions: ['Where are formats defined?'],
  }
  it.each(['Overview', 'Areas', 'ReadingPath', 'Week', 'Ask'])('%s', (name) => {
    expect(() => renderToString(h(C[name], { repo, pack, open: () => {} }))).not.toThrow()
  })
})

describe('the hand-over readiness chapter renders', () => {
  const repo = { id: 'r1', owner: 'acme', name: 'svc', url: 'https://github.com/acme/svc', files: ['app/main.py', 'app/db.py'], languages: { python: 100 } }
  const check = (id, status, evidence = []) => ({ id, title: id, weight: 1, status, detail: 'd', fix: status === 'pass' ? '' : 'f', evidence })
  const report = {
    score: 62, grade: 'Nearly there', unknown: 1, complete: false,
    checks: [check('run', 'pass'), check('config', 'warn', ['PAYMENT_API_KEY']), check('secrets', 'fail', ['app/main.py:6']), check('lock', 'unknown')],
    risks: { untested_critical: [{ path: 'app/db.py', used_by: 3, lines: 3 }], graph: true, large: [], debt: [{ path: 'app/main.py', line: 10, tag: 'TODO', text: 'retry' }], debt_total: 1, secrets: [{ path: 'app/main.py', line: 6, kind: 'AWS access key', confidence: 'high' }] },
    modules: { nodes: [{ id: 'app', files: 2 }, { id: 'tests', files: 1 }], edges: [{ from: 'tests', to: 'app', imports: 1 }], mermaid: 'graph LR' },
    sessions: [{ title: 'Run it together', minutes: 45, goal: 'g', open: ['app/main.py'], ask: ['q'] }],
    starter: { '.env.example': 'PAYMENT_API_KEY=', CODEOWNERS: '* @owner-to-fill' },
  }
  it('with gaps, risks and starter files', () => {
    const html = renderToString(h(C.ReadinessReport, { repo, report, open: () => {} }))
    expect(html).toContain('Nearly there')
    expect(html).toContain('AWS access key')
    expect(html).toContain('PAYMENT_API_KEY')
  })
  it('when everything passes and nothing is found', () => {
    const clean = { ...report, score: 100, grade: 'Ready to hand over', complete: true, checks: [check('run', 'pass')], risks: { untested_critical: [], graph: false, large: [], debt: [], debt_total: 0, secrets: [] }, modules: { nodes: [], edges: [], mermaid: '' }, starter: {} }
    expect(() => renderToString(h(C.ReadinessReport, { repo, report: clean, open: () => {} }))).not.toThrow()
  })
})

describe('the router page renders', async () => {
  const { __test__: R } = await import('./RouterPage')
  const total = { calls: 3, ok: 3, success_rate: 1, first_choice_rate: 0.667, fallback_rate: 0.333, quota_refusals: 0, failed: 0, p50_ms: 1800, p95_ms: 5200, input_tokens: 3600, output_tokens: 900, usd: 0.0018 }
  const call = { id: 'd1', at: '2026-12-18T17:00:00+00:00', task: 'codelens.pack', model: 'qwen/qwen3.8-27b', selected: 'openai/gpt-oss-120b', reason: 'complex text multi_document_analysis request; openai/gpt-oss-120b is the best eligible match (score 110.0)', complexity: 'COMPLEX', outcome: 'ok', error: null, fallback: true, attempts: 2, latency_ms: 2100, input_tokens: 1200, output_tokens: 300, usd: 0.0006 }
  const stats = {
    days: 7, kept_days: 30, total,
    models: [{ model: 'openai/gpt-oss-120b', calls: 2, share: 0.667, ok: 2, success_rate: 1, ranked_first: 3, served_as_fallback: 0, p50_ms: 1500, p95_ms: 2000, tokens: 3000, usd: 0.0012 }],
    tasks: [{ task: 'codelens.ask', calls: 1, models: { 'openai/gpt-oss-120b': 1 }, complexity: { STANDARD: 1 }, success_rate: 1, fallback_rate: 0, p50_ms: 900, p95_ms: 900, avg_input_tokens: 1200 }],
    ruled_out: [{ model: 'openai/gpt-oss-20b', reason: 'below the reasoning floor for a complex request', times: 2 }],
    fallback_chains: [{ chain: 'openai/gpt-oss-120b (rate_limit) → qwen/qwen3.8-27b', times: 1 }],
    quota: [{ model: 'openai/gpt-oss-120b', at: new Date().toISOString(), limit: 1000, remaining: 120, resets_in_s: 3600 }],
    per_day: [{ day: '2026-12-17', calls: 1, ok: 1, fallbacks: 0 }, { day: '2026-12-18', calls: 2, ok: 2, fallbacks: 1 }],
    recent: [call],
  }
  const policy = {
    provider: 'groq', routed: true, configured: true, safe_default: 'openai/gpt-oss-120b',
    tasks: [{ task: 'codelens.ask', complexity: 'STANDARD', category: 'rag_answer', structured: 'none', floor_tier: 2 }],
    models: [
      { id: 'openai/gpt-oss-120b', endpoint: 'chat', free_tier: true, available: true, availability: 'listed and active', general_purpose: true, roles: ['reasoning'], tier: 4, context_window: 131072, stage: 'production' },
      { id: 'llama-3.3-70b-versatile', endpoint: 'chat', free_tier: null, available: true, availability: 'listed and active', general_purpose: true, roles: [], tier: 0, context_window: 131072, stage: 'production' },
      { id: 'openai/gpt-oss-safeguard-20b', endpoint: 'chat', free_tier: true, available: true, availability: 'listed and active', general_purpose: false, roles: ['safety'], tier: 2, context_window: 131072, stage: 'preview' },
    ],
  }
  it('stats with calls, and with none', () => {
    expect(renderToString(h(R.Stats, { stats }))).toContain('Running low')
    const yesterday = { ...stats, quota: [{ ...stats.quota[0], at: new Date(Date.now() - 86_400_000).toISOString() }] }
    expect(renderToString(h(R.Stats, { stats: yesterday }))).toContain('full again') // the daily reset has happened since
    expect(renderToString(h(R.Stats, { stats: { ...stats, total: { ...total, calls: 0 } } }))).toContain('No model calls')
  })
  it('a decision, the dry run and the model table', () => {
    const d = { ...call, classification: { complexity: 'COMPLEX', modality: 'text', structured: 'json', est_input_tokens: 1200, priority: 3, reasons: ['task profile codelens.pack: complex multi_document_analysis'] },
      candidates: [{ model: 'openai/gpt-oss-120b', score: 110, notes: [] }, { model: 'qwen/qwen3.8-27b', score: 80, notes: ['preview'] }], rejected: [{ model: 'openai/gpt-oss-20b', reason: 'below the reasoning floor' }], attempts: [{ model: 'openai/gpt-oss-120b', ok: false, error: 'rate_limit' }, { model: 'qwen/qwen3.8-27b', ok: true, ms: 2100 }] }
    expect(renderToString(h(R.Decision, { d }))).toContain('chosen')
    expect(() => renderToString(h(R.Preview, { policy }))).not.toThrow()
    const table = renderToString(h(R.Models, { policy }))
    expect(table).toContain('Sales-only, not on the free tier')
    expect(table).toContain('Only for safety')
    expect(renderToString(h(R.Models, { policy: { provider: 'anthropic', routed: false } }))).toContain('anthropic')
  })
})

describe('ways around CodeLens', () => {
  it('the header always offers Home and the router page, marking where you are', () => {
    const home = renderToString(h(C.HeaderNav, { path: '/codelens' }))
    expect(home).toContain('href="/codelens"')
    expect(home).toContain('href="/codelens/router"')
    expect(home).toMatch(/aria-current="page"[^>]*>.*Home/s)
    expect(renderToString(h(C.HeaderNav, { path: '/codelens/abc123' }))).not.toContain('aria-current')
  })
  it('the pack says when its code was read', () => {
    expect(C.readOn(`${new Date().getFullYear()}-03-04T10:00:00+00:00`)).not.toMatch(/\d{4}/)
    expect(C.readOn('2020-03-04T10:00:00+00:00')).toContain('2020')
    expect(C.readOn(undefined)).toBe('')
    expect(C.readOn('nonsense')).toBe('')
  })
  it('a big-repo note only when source files were really left out', () => {
    expect(C.partial({ partial: true, source_files: 15, searchable_source: 15 })).toBe(false)
    expect(C.partial({ partial: true, source_files: 400, searchable_source: 250 })).toBe(true)
    expect(C.partial(null)).toBe(false)
  })
  it('calls per day covers the whole window, quiet days as zero', () => {
    const days = Router.fillDays([{ day: '2026-12-17', calls: 3, ok: 3, fallbacks: 0 }], 7)
    expect(days).toHaveLength(7)
    expect(days.find((d) => d.day === '2026-12-17').calls).toBe(3)
    expect(days.filter((d) => d.calls === 0)).toHaveLength(6)
    expect(new Set(days.map((d) => d.day)).size).toBe(7)
  })
})

describe('limits are a countdown, never a dead end', () => {
  it('says how long, in words', () => {
    expect([42, 60, 61, 720, 3600, 3660, 11_520].map(C.untilText)).toEqual(['42 s', '1 min', '2 min', '12 min', '1 h', '1 h 1 min', '3 h 12 min'])
  })
  it('the server\'s reason and wait reach the screen', async () => {
    const res = new Response(JSON.stringify({ detail: { message: 'Daily limit reached.', kind: 'daily_limit', retry_after: 3600 } }), { status: 429, headers: { 'Retry-After': '3600' } })
    const e = await failure(res)
    expect(C.failureOf(e)).toEqual({ text: 'Daily limit reached.', retryAfter: 3600, kind: 'daily_limit' })
    const plain = await failure(new Response(JSON.stringify({ detail: 'Busy.' }), { status: 503 }))
    expect(C.failureOf(plain)).toEqual({ text: 'Busy.', retryAfter: null, kind: null })
    const header = await failure(new Response(JSON.stringify({ detail: 'Slow down.' }), { status: 429, headers: { 'Retry-After': '30' } }))
    expect(header.retryAfter).toBe(30)
  })
  it('the note shows the wait and a way to try again', () => {
    const html = renderToString(h(C.LimitNote, { message: 'Out of free quota.', retryAfter: 125, onRetry: () => {} }))
    expect(html).toContain('Out of free quota.')
    expect(html).toContain('Opens again in')
    expect(html).toContain('3 min')
    expect(html).toContain('Try again')
  })
})

describe('the owner\'s funnel page', () => {
  const funnel = [['visit', 'Visited', 10, 1], ['tried', 'Tried it', 6, 0.6], ['pack_viewed', 'Saw a pack', 5, 0.5], ['read_on', 'Read on', 3, 0.3], ['question_asked', 'Asked', 2, 0.2], ['handover_downloaded', 'Hand-over', 1, 0.1]]
    .map(([step, label, count, of_visits]) => ({ step, label, count, of_visits }))
  const data = {
    days: 7, kept_days: 180, funnel,
    sources: [{ source: 'linkedin', visits: 8, funnel }, { source: 'direct', visits: 2, funnel }],
    per_day: [{ day: '2026-12-19', visits: 10, tried: 6, pack_viewed: 5, question_asked: 2 }],
    other: { example_opened: 4, share_copied: 1, answer_shown: 2 },
    details: { limit_shown: { daily_limit: 2 }, build_done: { new: 1, reused: 3 } },
    caps: { today: { used: 3, limit: 15 }, month: { used: 9, limit: 60 } },
  }
  it('shows the funnel, the sources, the limits met and the caps', () => {
    const html = renderToString(h(Metrics.Summary, { data }))
    for (const text of ['Tried it', '60%', 'LinkedIn', "Today&#x27;s cap<!-- --> reached", '3<!-- --> of <!-- -->15<!-- --> used', '3<!-- --> reused']) expect(html).toContain(text)
  })
  it('an empty window says so', () => {
    expect(renderToString(h(Metrics.Summary, { data: { ...data, funnel: funnel.map((x) => ({ ...x, count: 0, of_visits: null })) } }))).toContain('No visits counted')
  })
  it('asks for the key first', () => {
    expect(renderToString(h(Metrics.Unlock, { error: null, onKey: () => {} }))).toContain('Owner only')
  })
})

describe('the router page tells the truth about models', () => {
  it('each model that cannot be chosen gives its real reason', () => {
    const base = { listed: true, known: true, free_tier: true, general_purpose: true, roles: [], availability: 'listed and active' }
    expect(Router.notChosen({ ...base, listed: false, free_tier: null })).toBe('No longer offered by Groq')
    expect(Router.notChosen({ ...base, known: false, free_tier: null })).toBe('Not checked: capabilities unknown')
    expect(Router.notChosen({ ...base, free_tier: null })).toBe('Sales-only, not on the free tier')
    expect(Router.notChosen({ ...base, general_purpose: false, roles: ['safety'] })).toBe('Only for safety')
  })
  const paid = { on: true, has_key: true, cap_usd: 5, usd: 1.25, calls: 3, over_budget: 0, errors: 0,
    models: { 'claude-sonnet-5-5': { calls: 2, usd: 1 }, 'claude-haiku-5-5': { calls: 1, usd: 0.25 } },
    rule: [{ model: 'claude-haiku-5-5', name: 'Claude Haiku 5.5', when: 'up to 3,000 lines of code in one language' }] }
  it('the paid experiment shows the spend against the cap and how the model is picked', () => {
    const html = renderToString(h(Router.PaidExperiment, { paid }))
    for (const text of ['A little paid experiment', 'On standby', '$<!-- -->1.25<!-- --> of $<!-- -->5.00', 'Claude Sonnet 5.5 2', 'Claude Haiku 5.5', 'No investors were harmed']) expect(html).toContain(text)
  })
  it('without a key it says Claude is on the bench', () => {
    expect(renderToString(h(Router.PaidExperiment, { paid: { ...paid, on: false, has_key: false, calls: 0, models: {} } }))).toContain('still on the bench')
  })
})

describe('every answer names files and lines', () => {
  const sources = [1, 2, 3, 4, 5].map((n) => ({ n, path: `src/f${n}.js`, start: n * 10, end: n * 10 + 9 }))
  it('shows what the answer cites, or else the best-ranked excerpts it was given', () => {
    expect(C.keySources('Formatting lives in f4 [4] and f2 [2][4].', sources)).toEqual({ cited: true, list: [sources[1], sources[3]] })
    expect(C.keySources('Nothing cited here.', sources)).toEqual({ cited: false, list: sources.slice(0, 3) })
    // The morgan case: README and HISTORY ranked first, the answer is about index.js.
    const morgan = [{ n: 1, path: 'README.md', start: 1, end: 120 }, { n: 2, path: 'HISTORY.md', start: 181, end: 240 },
      { n: 3, path: 'test/morgan.js', start: 1, end: 60 }, { n: 4, path: 'index.js', start: 88, end: 131 }, { n: 5, path: 'index.js', start: 145, end: 215 }]
    expect(C.keySources('formatLine is chosen in index.js.', morgan).list.map((s) => s.n)).toEqual([4, 5, 3]) // named file, then code, then docs
    expect(C.keySources('Nothing found.', [])).toEqual({ cited: false, list: [] })
  })
})
