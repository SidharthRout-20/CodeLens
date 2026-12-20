/**
 * CodeLens: get a new joiner productive on a codebase in a week, without KT sessions.
 *
 * One story, one step at a time: paste a public GitHub repo → watch it being read → walk through the onboarding pack
 * chapter by chapter (what it is, how it's organised, what to read first, the week-one plan) → check it's ready to
 * hand over (a score with evidence, risks, a meeting plan, starter files) → ask anything, with answers that cite the
 * exact files and lines. A pack has its own link, so a team can hand it to every new joiner.
 */
import { ArrowLeft, ArrowRight, Building2, Check, ChevronDown, CircleAlert, CircleCheck, CircleHelp, CircleX, Code2, Copy, Download, ExternalLink, FileText, FolderGit2, House, KeyRound, Lock, MessageSquareCode, Printer, Route as RouteIcon, Send, ShieldCheck, Sparkles, Terminal, Trash2, Upload, X } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { Component, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Markdown from 'react-markdown'
import { Link, navigate, usePath } from '@appcore/web/router'
import { Card, ErrorNote, inputClass, ProductShell, Spinner } from '@appcore/web/ui'
import { del, errorText, get, keepPackKey, packKey, post, streamPost, uploadStream } from '../http'
import MetricsPage from './MetricsPage'
import RouterPage from './RouterPage'
import { step as track } from './steps'
import { compileRules, nameFromFile, trimZip } from './upload'

const ACCENT = 'from-amber-500 via-orange-500 to-rose-500'
const BASE = '/codelens'
// Small, public and active, so a first try finishes in well under a minute on the free server.
const EXAMPLES = [
  { url: 'https://github.com/pallets/itsdangerous', lang: 'Python', what: 'signing data safely' },
  { url: 'https://github.com/expressjs/morgan', lang: 'JavaScript', what: 'HTTP request logging' },
  { url: 'https://github.com/pallets/markupsafe', lang: 'Python', what: 'safe HTML strings' },
]
const STAGES = {
  prepare: 'Picking out the code files, in your browser',
  download: 'Downloading the code',
  read: 'Reading the files',
  chunk: 'Understanding the structure',
  embed: 'Building the search index',
  graph: 'Mapping how the files connect',
  pack: 'Writing the onboarding pack',
}
const CHAPTERS = [
  { id: 'overview', title: 'What it is', icon: Sparkles, blurb: 'What the project does and how the parts fit together.' },
  { id: 'areas', title: "How it's organised", icon: FolderGit2, blurb: 'The main parts of the code, and where each lives.' },
  { id: 'path', title: 'What to read first', icon: RouteIcon, blurb: 'An ordered reading path: entry points first.' },
  { id: 'week', title: 'Your first week', icon: Check, blurb: 'A five-day plan with checkpoints, from setup to first change.' },
  { id: 'ready', title: 'Ready to hand over?', icon: ShieldCheck, blurb: 'A score with evidence: secrets, untested files, missing docs, and how to close each gap.' },
  { id: 'ask', title: 'Ask anything', icon: MessageSquareCode, blurb: 'Answers with the exact files and lines.' },
]

// Private code (an upload, or a repo shared through GitHub sign-in) has its own guide for running CodeLens in-house.
const SELF_HOST = 'https://github.com/SidharthRout-20/CodeLens/blob/main/SELF-HOSTING.md'
const blobUrl = (r, path, start, end) => `${r.url}/blob/HEAD/${path}${start ? `#L${start}${end ? `-L${end}` : ''}` : ''}`
const ROUTER = `${BASE}/router` // the router observatory (RouterPage.jsx); repo ids are hex, so it never clashes
const METRICS = `${BASE}/metrics` // the launch funnel, owner only and linked from nowhere (MetricsPage.jsx)
const GITHUB = `${BASE}/github` // private repositories through GitHub sign-in (GithubPage below)
const chapterFromHash = () => {
  const h = typeof location === 'undefined' ? '' : location.hash.slice(1)
  return CHAPTERS.some((c) => c.id === h) ? h : CHAPTERS[0].id
}
/** "19 Dec", or "19 Dec 2025" for another year: when the code was read from GitHub (a reused index can be days old). */
const readOn = (iso) => {
  const d = iso ? new Date(iso) : null
  if (!d || Number.isNaN(d.getTime())) return ''
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', ...(d.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }) })
}
/** Say a big repo was only partly searched only when some source files really were left out. */
const partial = (c) => !!c?.partial && (c.searchable_source ?? c.searchable ?? 0) < (c.source_files ?? 0)
const repoIdFrom = (path) => (path.startsWith(`${BASE}/`) ? path.slice(BASE.length + 1).match(/^[\w-]+/)?.[0] ?? null : null)

export default function CodeLensApp() {
  const path = usePath()
  const router = path === ROUTER || path.startsWith(`${ROUTER}/`)
  const metrics = path === METRICS
  const github = path === GITHUB || path === `${GITHUB}/`
  const id = router || metrics || github ? null : repoIdFrom(path)
  return (
    <ProductShell name="CodeLens" tagline="Onboard onto any codebase in a week, without waiting for KT sessions" icon={Code2} right={<HeaderNav path={path} />}>
      <Boundary key={router ? 'router' : metrics ? 'metrics' : github ? 'github' : (id ?? 'start')}>{router ? <RouterPage /> : metrics ? <MetricsPage /> : github ? <GithubPage /> : id ? <PackView key={id} id={id} /> : <Start />}</Boundary>
    </ProductShell>
  )
}

/** Always a way home, from any pack, and to the router page. Labels give way to icons on small screens. */
function HeaderNav({ path }) {
  const items = [
    { to: BASE, label: 'Home', icon: House, active: path === BASE || path === `${BASE}/` },
    { to: ROUTER, label: 'Model router', icon: RouteIcon, active: path === ROUTER || path.startsWith(`${ROUTER}/`) },
  ]
  return (
    <nav aria-label="CodeLens" className="flex items-center gap-1">
      {items.map(({ to, label, icon: Icon, active }) => (
        <Link key={to} to={to} aria-label={label} aria-current={active ? 'page' : undefined} title={label}
          className={`flex h-8 items-center gap-1.5 rounded-lg border px-2 text-[12.5px] transition ${active ? 'border-white/15 bg-white/[0.06] text-white' : 'border-transparent text-ink-300 hover:border-white/10 hover:text-white'}`}>
          <Icon className="size-4" />
          <span className="hidden sm:inline">{label}</span>
        </Link>
      ))}
    </nav>
  )
}

/** "42 s", "12 min", "3 h 12 min": how long until something opens again. */
function untilText(seconds) {
  const s = Math.max(0, Math.ceil(seconds))
  if (s < 60) return `${s} s`
  const m = Math.ceil(s / 60)
  if (m < 60) return `${m} min`
  const h = Math.floor(m / 60)
  return m % 60 ? `${h} h ${m % 60} min` : `${h} h`
}

/** [seconds left, when it ends] for a wait that started now; ticks every second and stops at 0. */
function useCountdown(seconds) {
  const [end] = useState(() => Date.now() + (seconds ?? 0) * 1000)
  const [left, setLeft] = useState(seconds ?? 0)
  useEffect(() => {
    if (!seconds) return undefined
    const t = setInterval(() => {
      const l = Math.max(0, (end - Date.now()) / 1000)
      setLeft(l)
      if (l <= 0) clearInterval(t)
    }, 1000)
    return () => clearInterval(t)
  }, [end, seconds])
  return [left, end]
}

/** A limit or a used-up free quota: what happened, a live countdown, and a way on, never a dead end. */
function LimitNote({ message, retryAfter, onRetry, children }) {
  const [left, end] = useCountdown(retryAfter)
  const at = new Date(end).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
  return (
    <div role="status" className="mt-3 rounded-2xl border border-amber-400/25 bg-amber-400/[0.06] p-4 text-[13px]">
      <p className="text-ink-100">{message}</p>
      <p className="mt-1.5 flex flex-wrap items-center gap-2 text-ink-300">
        {left > 0 ? (
          <span>Opens again in <span className="font-semibold text-white tabular-nums">{untilText(left)}</span>{left >= 3600 ? ` (about ${at})` : ''}.</span>
        ) : (
          <span className="text-emerald-300">It should be open again now.</span>
        )}
        {onRetry && <button type="button" className="chip" disabled={left > 0} onClick={onRetry}>Try again</button>}
      </p>
      {children}
    </div>
  )
}

/** An error as the screen keeps it: the sentence, plus when to try again if the server said. */
const failureOf = (e) => ({ text: errorText(e), retryAfter: e?.retryAfter ?? null, kind: e?.kind ?? null })

/** A crash shows a way back, never a blank page. */
class Boundary extends Component {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    if (!this.state.failed) return this.props.children
    return (
      <div className="mx-auto max-w-md py-16 text-center">
        <p className="text-[18px] font-semibold text-white">Something went wrong on this screen.</p>
        <p className="mt-1 text-[14px] text-ink-400">Nothing was lost. Go back and try again.</p>
        <button type="button" onClick={() => { this.setState({ failed: false }); navigate(BASE) }} className={`mt-5 rounded-full bg-gradient-to-r ${ACCENT} px-5 py-2 text-[14px] font-semibold text-on-accent`}>Back to CodeLens</button>
      </div>
    )
  }
}

/**
 * Reading a repository into a pack, from any source (a GitHub link, an uploaded zip, a GitHub sign-in): the stages as
 * the server reports them, what it found so far, and the pack page at the end. `send(onEvent, step)` starts the read.
 */
function useBuild() {
  const [stages, setStages] = useState(null) // [{ stage, detail, done }] while building
  const [found, setFound] = useState({}) // what the repo turned out to contain, shown while it keeps working
  const [error, setError] = useState(null)
  const run = useCallback(async (first, send, kind = 'link') => {
    track('tried')
    track('build_started', kind)
    setError(null)
    setStages([])
    setFound(first)
    const step = (stage, detail = '') => setStages((s) => [...(s ?? []).map((x) => ({ ...x, done: true })), { stage, detail, done: false }])
    try {
      let repo = null
      let reused = false
      let failed = null
      await send((ev) => {
        if (ev.event === 'stage') step(String(ev.stage), String(ev.detail ?? ''))
        else if (ev.event === 'preview' || ev.event === 'found') setFound((f) => ({ ...f, ...ev }))
        else if (ev.event === 'progress') setFound((f) => ({ ...f, embedded: ev.done, total: ev.total }))
        else if (ev.event === 'done') {
          repo = ev.repo
          reused = !!ev.reused
        }
        // Kept, not thrown: the shared SSE parser swallows errors thrown in this callback, which turned every
        // failure into the "too big" message below.
        else if (ev.event === 'error') failed = ev
      }, step)
      if (failed) throw Object.assign(new Error(String(failed.message)), { retryAfter: failed.retry_after ?? null, kind: failed.kind ?? null })
      // The stream can end without a result when the server runs out of time or memory on a big repo.
      if (!repo) throw new Error('The server stopped before it finished reading this repository. It may be too big for the free server: try a smaller one, or one of the examples.')
      step('pack')
      await post(`/api/code/repos/${repo.id}/pack`).catch(() => null) // the pack page retries if this fails
      track('build_done', kind !== 'link' ? kind : reused ? 'reused' : 'new')
      navigate(`${BASE}/${repo.id}`)
    } catch (e) {
      setStages(null)
      setError(failureOf(e))
      if (e?.retryAfter) track('limit_shown', e.kind || 'limit')
      else track('build_failed', e?.kind || (kind !== 'link' ? kind : 'error'))
    }
  }, [])
  return { stages, found, error, setError, run }
}

// ── 1. Start: one input, examples, packs already built ─────────────────────────
function Start() {
  const [url, setUrl] = useState('')
  const [repos, setRepos] = useState(null)
  const { stages, found, error, run } = useBuild()
  const [ready, setReady] = useState({}) // example URL → id of a pack that's already written (opens instantly)
  useEffect(() => void get('/api/code/repos').then(setRepos).catch(() => setRepos([])), [])
  useEffect(() => void post('/api/code/lookup', { urls: EXAMPLES.map((x) => x.url) }).then(setReady).catch(() => {}), [])
  const tryExample = (x) => {
    track('tried')
    track('example_opened', x.url.split('/').pop())
    if (ready[x.url]) return navigate(`${BASE}/${ready[x.url]}`)
    setUrl(x.url)
    void build(x.url)
  }

  const build = (target) => run({ repo: target.trim().replace(/^https:\/\/github\.com\//, '') }, (onEvent) => streamPost('/api/code/repos', { url: target.trim() }, onEvent))

  /** A private repository as a zip: trimmed in the browser to the files CodeLens reads, then uploaded. */
  const upload = (file) => {
    const name = nameFromFile(file.name)
    return run({ repo: `private/${name}`, upload: true }, async (onEvent, step) => {
      step('prepare', file.name)
      const rules = compileRules(await get('/api/code/upload/rules'))
      const { bytes, kept, size } = trimZip(new Uint8Array(await file.arrayBuffer()), rules)
      if (!kept) throw new Error('That zip has no code files CodeLens reads (Python, JavaScript, TypeScript, Go, Java and more).')
      if (size > rules.max_upload_mb * 1024 * 1024) {
        throw new Error(`Even trimmed to its code, this repository is ${(size / 1048576).toFixed(1)} MB; the online version takes up to ${rules.max_upload_mb} MB. Zip a smaller part of it (one service or folder), or run CodeLens inside your company, where there is no such limit.`)
      }
      await uploadStream(`/api/code/upload?name=${encodeURIComponent(name)}`, bytes, onEvent)
    }, 'upload')
  }

  const readyExamples = EXAMPLES.filter((x) => ready[x.url])

  if (stages) return <Building stages={stages} found={found} />
  return (
    <div className="mx-auto max-w-3xl space-y-8 py-4">
      <header className="text-center">
        <h1 className="text-[30px] leading-tight font-semibold text-white sm:text-[40px]">New to a codebase? Skip the KT sessions.</h1>
        <p className="mx-auto mt-3 max-w-xl text-[15px] text-ink-400">
          Paste a public GitHub repository. CodeLens reads the code and gives you an onboarding pack: what it does, how it fits together, what to read first, a plan for your first week, and answers to any question with the exact files and lines.
        </p>
      </header>
      <Card className="!p-4 sm:!p-5">
        <form className="flex flex-col gap-2 sm:flex-row" onSubmit={(e) => { e.preventDefault(); if (url.trim()) void build(url) }}>
          <input className={`${inputClass} flex-1`} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://github.com/owner/repo" aria-label="GitHub repository URL" />
          <button type="submit" disabled={!url.trim()} className={`inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r ${ACCENT} px-5 py-2.5 text-[14px] font-semibold text-on-accent disabled:opacity-50`}>
            Build the onboarding pack <ArrowRight className="size-4" />
          </button>
        </form>
        <div className="mt-4">
          <p className="text-[12.5px] text-ink-500">No repo handy? Try one:</p>
          {/* Label on its own line, examples in equal columns: they never wrap unevenly (3 across, 1 per row on phones). */}
          <div className="mt-2 grid gap-2 sm:grid-cols-3">
            {EXAMPLES.map((x) => (
              <button key={x.url} type="button" className="chip w-full justify-center !py-1.5 !text-[12px]" title={`${x.lang}: ${x.what}${ready[x.url] ? ' · ready, opens instantly' : ''}`} onClick={() => tryExample(x)}>
                {ready[x.url] && <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-emerald-400" />}
                <span className="truncate">{x.url.replace('https://github.com/', '')}</span> <span className="shrink-0 text-ink-500">· {x.lang}</span>
                {ready[x.url] && <span className="sr-only">(ready)</span>}
              </button>
            ))}
          </div>
        </div>
        <PrivateRow onUpload={(f) => void upload(f)} />
        {error?.retryAfter ? (
          <LimitNote key={error.text} message={error.text} retryAfter={error.retryAfter} onRetry={url.trim() ? () => void build(url) : undefined}>
            {readyExamples.length > 0 && (
              <p className="mt-3 flex flex-wrap items-center gap-2 text-[12.5px] text-ink-300">
                Meanwhile, these open instantly:
                {readyExamples.map((x) => <button key={x.url} type="button" className="chip" onClick={() => tryExample(x)}>{x.url.replace('https://github.com/', '')}</button>)}
              </p>
            )}
          </LimitNote>
        ) : (
          <ErrorNote message={error?.text} />
        )}
      </Card>
      {repos?.length > 0 && (
        <section>
          <p className="mb-2 text-[13px] font-semibold text-ink-300">Onboarding packs already built</p>
          <ul className="grid gap-2 sm:grid-cols-2">
            {repos.map((r) => (
              <li key={r.id} className="min-w-0">
                <button type="button" onClick={() => navigate(`${BASE}/${r.id}`)} className="flex w-full items-center gap-3 rounded-2xl border border-white/[0.07] bg-white/[0.02] p-3 text-left hover:border-white/20">
                  <FolderGit2 className="size-4 shrink-0 text-amber-300" />
                  <span className="min-w-0 flex-1 truncate text-[14px] text-white">{r.owner}/{r.name}</span>
                  <span className="shrink-0 text-[12px] text-ink-500">{r.files.length} files</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      <WhatYouGet />
      <p className="text-center text-[12px] text-ink-500">
        Public repositories by link, up to 40 MB; private ones by upload, or inside your company. Nothing is pushed to the repo; CodeLens only reads it. Visits are counted without cookies or anything personal.
      </p>
      <p className="text-center text-[12.5px]">
        <button type="button" onClick={() => navigate(ROUTER)} className="inline-flex items-center gap-1 text-ink-400 hover:text-white"><RouteIcon className="size-3.5" /> How CodeLens picks its AI model, and how that's going <ArrowRight className="size-3.5" /></button>
      </p>
    </div>
  )
}

/**
 * Private code, three ways: upload a zip now (the pack is private: only you, and whoever you share its link with,
 * can open it), GitHub sign-in to pick private repos (once it's switched on), or CodeLens inside your company.
 */
function PrivateRow({ onUpload }) {
  const input = useRef(null)
  const [options, setOptions] = useState(null) // { github: { enabled, connected } } from the server
  useEffect(() => void get('/api/code/github/options').then((github) => setOptions({ github })).catch(() => setOptions(null)), [])
  return (
    <div className="mt-4 border-t border-white/[0.06] pt-4">
      <p className="flex items-start gap-1.5 text-[12.5px] text-ink-500"><Lock className="mt-[2px] size-3.5 shrink-0" /> Private repository? Its pack stays private: only you, and people you share its link with, can open it.</p>
      <div className="mt-2 grid gap-2 sm:grid-cols-3">
        <button type="button" className="chip w-full justify-center !py-1.5 !text-[12px]" onClick={() => input.current?.click()} title="A .zip of the repository: GitHub's Code → Download ZIP, or git archive. Only the code files leave your computer.">
          <Upload className="size-3.5 shrink-0" /> Upload a .zip
        </button>
        <input ref={input} type="file" accept=".zip,application/zip" className="hidden" aria-label="Upload a zip of a private repository" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) onUpload(f) }} />
        {options?.github?.enabled ? (
          <a href={options.github.connected ? GITHUB : '/api/code/github/start'} onClick={options.github.connected ? (e) => { e.preventDefault(); navigate(GITHUB) } : undefined} className="chip w-full justify-center !py-1.5 !text-[12px]" title="Sign in with GitHub and choose which private repositories CodeLens may read">
            <KeyRound className="size-3.5 shrink-0" /> {options.github.connected ? 'Your GitHub repos' : 'Sign in with GitHub'}
          </a>
        ) : (
          <span className="chip w-full cursor-default justify-center !py-1.5 !text-[12px] opacity-60" title="Coming soon: sign in with GitHub and choose which private repositories CodeLens may read">
            <KeyRound className="size-3.5 shrink-0" /> GitHub sign-in · soon
          </span>
        )}
        <a href={SELF_HOST} target="_blank" rel="noopener noreferrer" className="chip w-full justify-center !py-1.5 !text-[12px]" title="Run CodeLens on your own servers, with your own AI model: the code never leaves the company">
          <Building2 className="size-3.5 shrink-0" /> Run it in your company
        </a>
      </div>
    </div>
  )
}

const SIGNIN_PROBLEMS = {
  'signin-expired': 'That sign-in took too long, or started in another tab. Sign in again.',
  'signin-failed': "GitHub didn't confirm the sign-in. Try again.",
}

/** Private repositories through GitHub sign-in: the ones the person chose for CodeLens, each a click from a pack. */
function GithubPage() {
  const { stages, found, error, run } = useBuild()
  const [list, setList] = useState(null) // { repos, choose_url }
  const [status, setStatus] = useState('loading') // loading · off · signed-out · ready · failed
  const [problem, setProblem] = useState(() => SIGNIN_PROBLEMS[new URLSearchParams(location.search).get('problem')] ?? null)
  const [filter, setFilter] = useState('')
  const load = useCallback(() => {
    get('/api/code/github/repos')
      .then((r) => { setList(r); setStatus('ready') })
      .catch((e) => {
        if (e?.status === 404) setStatus('off')
        else if (e?.status === 401) setStatus('signed-out')
        else { setProblem(errorText(e)); setStatus('failed') }
      })
  }, [])
  useEffect(() => {
    if (location.search) window.history.replaceState(null, '', location.pathname)
    load()
  }, [load])
  const build = (full) => run({ repo: full }, (onEvent) => streamPost('/api/code/github/index', { full_name: full }, onEvent), 'github')
  const signOut = () => void post('/api/code/github/signout').finally(() => { setList(null); setStatus('signed-out') })

  if (stages) return <Building stages={stages} found={found} />
  const shown = (list?.repos ?? []).filter((r) => r.full_name.toLowerCase().includes(filter.trim().toLowerCase()))
  return (
    <div className="mx-auto max-w-3xl space-y-5 py-4">
      <BackLink />
      <header>
        <h1 className="flex items-center gap-2 text-[24px] font-semibold text-white"><Lock className="size-5 text-amber-300" /> Private repositories from GitHub</h1>
        <p className="mt-1.5 text-[14px] text-ink-400">
          CodeLens reads only the repositories you choose for it on GitHub, and only reads them. Each pack is private: only you, and people you share its link with, can open it. The sign-in lasts 8 hours and CodeLens doesn't store it.
        </p>
      </header>
      {problem && <ErrorNote message={problem} />}
      {error?.retryAfter ? <LimitNote key={error.text} message={error.text} retryAfter={error.retryAfter} /> : <ErrorNote message={error?.text} />}
      {status === 'loading' && <Spinner label="Asking GitHub for your repositories…" />}
      {status === 'off' && (
        <Card><p className="text-[14px] text-ink-300">GitHub sign-in isn't switched on yet. Meanwhile, <Link to={BASE} className="text-white underline">upload a zip</Link> of the repository from the start page: its pack is just as private.</p></Card>
      )}
      {status === 'signed-out' && (
        <Card className="py-8 text-center">
          <a href="/api/code/github/start" className={`inline-flex items-center gap-2 rounded-full bg-gradient-to-r ${ACCENT} px-5 py-2.5 text-[14px] font-semibold text-on-accent`}><KeyRound className="size-4" /> Sign in with GitHub</a>
          <p className="mt-3 text-[12.5px] text-ink-500">On GitHub you choose which repositories CodeLens may read. You can change that, or remove CodeLens, any time in your GitHub settings.</p>
        </Card>
      )}
      {status === 'ready' && list && (
        <Card className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <p className="flex-1 text-[13px] font-semibold text-ink-300">{list.repos.length} {list.repos.length === 1 ? 'repository' : 'repositories'} you chose for CodeLens</p>
            <a href={list.choose_url} className="chip" target="_blank" rel="noopener noreferrer"><ExternalLink className="size-3.5" /> Choose repositories</a>
            <button type="button" className="chip" onClick={signOut}>Sign out</button>
          </div>
          {list.repos.length > 6 && <input className={`${inputClass} w-full`} value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter by name" aria-label="Filter repositories" />}
          {list.repos.length === 0 ? (
            <p className="text-[13.5px] text-ink-400">None yet. <a href={list.choose_url} className="text-white underline" target="_blank" rel="noopener noreferrer">Choose which repositories CodeLens may read</a>, then <button type="button" className="text-white underline" onClick={() => { setStatus('loading'); load() }}>refresh this list</button>.</p>
          ) : (
            <ul className="divide-y divide-white/[0.06]">
              {shown.map((r) => (
                <li key={r.full_name} className="flex items-center gap-3 py-2.5">
                  <FolderGit2 className="size-4 shrink-0 text-amber-300" />
                  <span className="min-w-0 flex-1 truncate text-[14px] text-white">{r.full_name}</span>
                  {r.private && <span className="hidden shrink-0 items-center gap-1 text-[11.5px] text-ink-500 sm:inline-flex"><Lock className="size-3" /> private</span>}
                  <button type="button" className="chip shrink-0" onClick={() => build(r.full_name)}>Build pack <ArrowRight className="size-3.5" /></button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
    </div>
  )
}

/** The selling point, before anyone pastes a URL: what a new joiner gets out of it. */
function WhatYouGet() {
  return (
    <section>
      <p className="mb-3 text-center text-[13px] font-semibold text-ink-300">What a new joiner gets, in about a minute</p>
      <ol className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {CHAPTERS.map((c, i) => {
          const Icon = c.icon
          return (
            <li key={c.id} className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-3">
              <span className="flex items-center gap-2 text-[12px] text-ink-500"><span className={`grid size-6 place-items-center rounded-lg bg-gradient-to-br ${ACCENT} text-on-accent`}><Icon className="size-3.5" /></span> {i + 1}</span>
              <p className="mt-2 text-[13.5px] font-semibold text-white">{c.title}</p>
              <p className="mt-0.5 text-[12px] leading-snug text-ink-400">{c.blurb}</p>
            </li>
          )
        })}
      </ol>
      <p className="mt-3 text-center text-[12.5px] text-ink-500">One link per repo: share it with every new joiner. Leaving a project? Download it as a hand-over document.</p>
    </section>
  )
}

/** Count up to a number, so facts arrive with a bit of life. */
function CountUp({ to }) {
  const [n, setN] = useState(0)
  useEffect(() => {
    let raf = 0
    const t0 = performance.now()
    const tick = (t) => {
      const k = Math.min(1, (t - t0) / 900)
      setN(Math.round(to * (1 - (1 - k) ** 3)))
      if (k < 1) raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [to])
  return <>{n.toLocaleString()}</>
}

/**
 * While the repo is read: a lens scanning the repo's real file names, facts appearing as they're found, the checklist
 * of what's happening, and a reminder of what the pack will contain. Every number shown is real.
 */
function Building({ stages, found }) {
  const [seconds, setSeconds] = useState(0)
  const [tip, setTip] = useState(0)
  const [file, setFile] = useState(0)
  useEffect(() => {
    const t = setInterval(() => setSeconds((s) => s + 1), 1000)
    const u = setInterval(() => setTip((i) => (i + 1) % CHAPTERS.length), 4200)
    return () => { clearInterval(t); clearInterval(u) }
  }, [])
  const sample = found.sample ?? []
  useEffect(() => {
    if (!sample.length) return
    const t = setInterval(() => setFile((i) => (i + 1) % sample.length), 450)
    return () => clearInterval(t)
  }, [sample.length])
  // The browser-side step shows only for an upload, and an upload isn't a download.
  const keys = Object.keys(STAGES).filter((k) => k !== 'prepare' || found.upload)
  const label = (k) => (k === 'download' && found.upload ? 'Uploading the code, privately' : STAGES[k])
  const doneCount = stages.filter((s) => s.done).length
  // Steps, with the long embedding step filled in as its pieces are done.
  const current = stages.at(-1)
  const within = current?.stage === 'embed' && found.total ? found.embedded / found.total : 0.5
  const pct = Math.min(99, Math.round(((doneCount + within) / keys.length) * 100))
  const nextUp = CHAPTERS[tip]

  return (
    <div className="mx-auto grid max-w-5xl gap-6 py-4 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
      <div className="flex flex-col items-center">
        {/* The lens */}
        <div className="relative grid size-64 place-items-center sm:size-72">
          <motion.div aria-hidden className="absolute inset-0 rounded-full" style={{ background: 'conic-gradient(from 0deg, transparent 0 70%, rgb(251 146 60 / 0.55) 85%, transparent 100%)' }} animate={{ rotate: 360 }} transition={{ duration: 2.6, repeat: Infinity, ease: 'linear' }} />
          <div aria-hidden className="absolute inset-3 rounded-full border border-white/10 bg-ink-950" />
          <div aria-hidden className="absolute inset-10 rounded-full border border-dashed border-white/10" />
          <div className="relative w-[78%] text-center">
            <Code2 className="mx-auto size-7 text-amber-300" />
            <AnimatePresence mode="popLayout">
              <motion.p key={sample[file] ?? current?.stage ?? 'start'} initial={{ opacity: 0, y: 14, filter: 'blur(4px)' }} animate={{ opacity: 1, y: 0, filter: 'blur(0px)' }} exit={{ opacity: 0, y: -14, filter: 'blur(4px)' }} transition={{ duration: 0.3 }}
                className="mt-3 truncate font-mono text-[12.5px] text-amber-100">
                {sample[file] ?? found.repo ?? '…'}
              </motion.p>
            </AnimatePresence>
            <p className="mt-2 text-[12px] text-ink-500">
              {current?.stage === 'embed' && found.total ? `Indexed ${found.embedded} of ${found.total} pieces of code` : (current ? label(current.stage) : 'Starting…')}
            </p>
          </div>
        </div>
        <div className="mt-6 w-full max-w-sm">
          <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.06]"><motion.div className={`h-full bg-gradient-to-r ${ACCENT}`} animate={{ width: `${pct}%` }} transition={{ duration: 0.6 }} /></div>
          <p className="mt-2 flex justify-between text-[12px] text-ink-500"><span>{doneCount} of {keys.length} steps</span><span>{seconds}s</span></p>
        </div>
      </div>

      <div className="space-y-4">
        <div>
          <p className="text-[12px] font-semibold tracking-[0.14em] text-ink-500 uppercase">Reading</p>
          <p className="truncate text-[22px] font-semibold text-white">{found.title || found.repo}</p>
        </div>
        <AnimatePresence>
          {found.files && (
            <motion.div key="facts" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} className="grid grid-cols-2 gap-2">
              <Fact label="files to learn"><CountUp to={found.files} /></Fact>
              <Fact label="lines of code"><CountUp to={found.lines} /></Fact>
              {found.symbols != null && <Fact label="functions & classes"><CountUp to={found.symbols} /></Fact>}
              {found.edges != null && <Fact label="links between files"><CountUp to={found.edges} /></Fact>}
            </motion.div>
          )}
          {found.languages?.length > 0 && (
            <motion.div key="langs" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.15 }} className="space-y-1.5">
              {found.languages.map((l) => (
                <div key={l.name} className="flex items-center gap-2 text-[12.5px]">
                  <span className="w-20 shrink-0 text-ink-300">{l.name}</span>
                  <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-white/[0.05]"><motion.div className={`h-full bg-gradient-to-r ${ACCENT}`} initial={{ width: 0 }} animate={{ width: `${Math.max(2, l.share)}%` }} transition={{ duration: 0.8 }} /></div>
                  <span className="w-9 text-right text-ink-500">{l.share}%</span>
                </div>
              ))}
            </motion.div>
          )}
          {found.folders?.length > 0 && (
            <motion.p key="folders" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.3 }} className="flex flex-wrap gap-1.5">
              {found.folders.map((f) => <span key={f} className="rounded-lg bg-white/[0.05] px-2 py-0.5 font-mono text-[11.5px] text-ink-300">{f}/</span>)}
            </motion.p>
          )}
        </AnimatePresence>
        <ol className="space-y-1 border-t border-white/[0.06] pt-3">
          {keys.map((key) => {
            const s = stages.find((x) => x.stage === key)
            return (
              <li key={key} className={`flex items-center gap-2.5 text-[13px] ${s ? 'text-ink-100' : 'text-ink-600'}`}>
                <span className="grid size-5 place-items-center">{s?.done ? <Check className="size-3.5 text-emerald-300" /> : s ? <motion.span className="size-2 rounded-full bg-amber-300" animate={{ opacity: [1, 0.3, 1] }} transition={{ duration: 1, repeat: Infinity }} /> : <span className="size-1.5 rounded-full bg-ink-600" />}</span>
                {label(key)}
              </li>
            )
          })}
        </ol>
        <AnimatePresence mode="wait">
          <motion.div key={nextUp.id} initial={{ opacity: 0, x: 12 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -12 }} className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-3">
            <p className="text-[11.5px] text-ink-500">Coming up in your pack</p>
            <p className="mt-0.5 text-[14px] font-semibold text-white">{nextUp.title}</p>
            <p className="text-[12.5px] text-ink-400">{nextUp.blurb}</p>
          </motion.div>
        </AnimatePresence>
      </div>
    </div>
  )
}

function CopyButton({ text, inline = false }) {
  const [done, setDone] = useState(false)
  return (
    <button type="button" onClick={() => void navigator.clipboard.writeText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 1500) })}
      className={inline ? 'chip' : 'absolute top-2 right-2 inline-flex items-center gap-1 rounded-lg bg-white/[0.08] px-2 py-1 text-[11.5px] text-ink-200 hover:bg-white/[0.14]'}>
      {done ? <Check className="size-3" /> : <Copy className="size-3" />} {done ? 'Copied' : 'Copy'}
    </button>
  )
}

function Fact({ label, children }) {
  return (
    <div className="rounded-2xl border border-white/[0.07] bg-white/[0.02] px-3 py-2.5">
      <p className="text-[20px] font-semibold text-white tabular-nums">{children}</p>
      <p className="text-[11.5px] text-ink-500">{label}</p>
    </div>
  )
}

// ── 2. The pack, as a story in chapters ─────────────────────────────────────────
/** A private pack's share link ends in #key=…: keep the key in this browser and tidy the address (runs before loading). */
function takeKeyFromLink(id) {
  const key = typeof location === 'undefined' ? null : location.hash.match(/^#key=([\w-]{20,64})$/)?.[1]
  if (!key) return
  keepPackKey(id, key)
  window.history.replaceState(null, '', location.pathname)
}

function PackView({ id }) {
  useState(() => takeKeyFromLink(id))
  const [repo, setRepo] = useState(null)
  const [pack, setPack] = useState(null)
  const [error, setError] = useState(null)
  // The open chapter lives in the URL (#ready), so a refresh keeps it and a shared link opens on it.
  const [chapter, setChapter] = useState(() => chapterFromHash())
  const [file, setFile] = useState(null) // { path, start, end } open in the code viewer
  const [copied, setCopied] = useState(false)

  const loadPack = useCallback(() => {
    setError(null)
    post(`/api/code/repos/${id}/pack`).then(setPack).catch((e) => {
      setError(failureOf(e))
      if (e?.retryAfter) track('limit_shown', e.kind || 'limit')
    })
  }, [id])
  // Bumped when a share link's key arrives in a tab already on this pack: only the # changed, so nothing reloaded.
  const [keyArrived, setKeyArrived] = useState(0)
  useEffect(() => {
    get(`/api/code/repos/${id}`).then((r) => { setRepo(r); track('pack_viewed'); loadPack() }).catch((e) => setError(failureOf(e)))
  }, [id, loadPack, keyArrived])

  const tabs = useRef(null)
  // On narrow screens the chapter bar scrolls: keep the open chapter in view (a deep link may open on the last one).
  // Braces matter: newer browsers return a Promise from scrollIntoView, and React must not get it back as a clean-up.
  useEffect(() => {
    tabs.current?.querySelector('[aria-current="step"]')?.scrollIntoView({ block: 'nearest', inline: 'center' })
  }, [chapter, repo])
  useEffect(() => {
    const sync = () => {
      if (/^#key=/.test(location.hash)) {
        takeKeyFromLink(id)
        setError(null)
        setKeyArrived((n) => n + 1)
      }
      setChapter(chapterFromHash())
    }
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [id])
  const go = (c) => {
    track('chapter_opened', c)
    if (c !== CHAPTERS[0].id) track('read_on')
    setChapter(c)
    window.history.replaceState(null, '', c === CHAPTERS[0].id ? location.pathname : `#${c}`)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }
  // A private pack's link carries its key after a # (browsers never send that part to a server).
  const shareKey = repo?.private ? repo.share_key || packKey(id) : ''
  const link = shareKey ? `${location.origin}${BASE}/${id}#key=${shareKey}` : location.href
  const share = () => void navigator.clipboard.writeText(link).then(() => { track('share_copied', repo?.private ? 'private' : 'public'); setCopied(true); setTimeout(() => setCopied(false), 1800) })

  if (error && !repo) return <div className="mx-auto max-w-md py-10"><ErrorNote message={error.text} /><BackLink /></div>
  if (!repo) return <Spinner label="Opening the onboarding pack…" />
  const index = CHAPTERS.findIndex((c) => c.id === chapter)
  const prev = CHAPTERS[index - 1]
  const next = CHAPTERS[index + 1]
  const open = (path, start, end) => setFile({ path, start, end })

  return (
    <div className="space-y-5">
      <div className="space-y-2">
        <BackLink />
        <div className="flex flex-wrap items-center gap-3">
          <div className="min-w-0 basis-full sm:basis-0 sm:flex-1">
            <h1 className="flex items-center gap-2 text-[22px] font-semibold text-white">
              <span className="truncate">{repo.owner}/{repo.name}</span>
              {repo.private && <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-white/10 px-2 py-0.5 text-[11px] font-medium text-ink-300" title="Only you, and people you share its link with, can open this pack"><Lock className="size-3" /> Private</span>}
            </h1>
            <p className="text-[12.5px] text-ink-400">
              Onboarding pack · {repo.files.length} files · {Object.keys(repo.languages).slice(0, 3).join(', ')}
              {readOn(repo.created_at) && <span title={repo.url ? 'When CodeLens read the code from GitHub' : 'When the code was uploaded'}> · read {readOn(repo.created_at)}</span>}
            </p>
            {partial(repo.coverage) && (
              <p className="mt-1 text-[12.5px] text-amber-300">
                Big repository: answers search {repo.coverage.searchable_source ?? repo.coverage.searchable} of at least {repo.coverage.source_files} source files, source code before tests and docs.
              </p>
            )}
          </div>
          <button type="button" onClick={share} className="chip" title={repo.private ? 'The link includes the key that opens this private pack: share it only with people who may read the code' : undefined}>{copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />} {copied ? 'Link copied' : 'Share with a new joiner'}</button>
          <HandoverButton id={id} />
          {repo.url && <a href={repo.url} target="_blank" rel="noopener noreferrer" className="chip"><ExternalLink className="size-3.5" /> GitHub</a>}
          {repo.private && repo.share_key && <DeleteButton id={id} />}
        </div>
      </div>

      <nav ref={tabs} aria-label="Chapters" className="flex gap-1 overflow-x-auto rounded-2xl border border-white/[0.07] bg-ink-900/60 p-1">
        {CHAPTERS.map((c, i) => (
          <button key={c.id} type="button" onClick={() => go(c.id)} aria-current={chapter === c.id ? 'step' : undefined}
            className={`flex shrink-0 items-center gap-2 rounded-xl px-3 py-2 text-[13px] font-medium transition ${chapter === c.id ? 'bg-white/[0.08] text-white' : 'text-ink-400 hover:text-white'}`}>
            <span className={`grid size-5 place-items-center rounded-full text-[11px] ${i < index ? 'bg-emerald-400/20 text-emerald-300' : chapter === c.id ? `bg-gradient-to-br ${ACCENT} text-on-accent` : 'bg-white/[0.06]'}`}>{i < index ? <Check className="size-3" /> : i + 1}</span>
            {c.title}
          </button>
        ))}
      </nav>

      {!pack && chapter !== 'ask' && chapter !== 'ready' ? (
        error ? (
          <Card>
            {error.retryAfter ? (
              <LimitNote key={error.text} message={`${error.text} Every other chapter works meanwhile: the readiness check and questions don't need it.`} retryAfter={error.retryAfter} onRetry={loadPack} />
            ) : (
              <><ErrorNote message={error.text} /><button type="button" className="chip mt-3" onClick={loadPack}>Try again</button></>
            )}
          </Card>
        ) : (
          <Card className="py-10 text-center"><Spinner label="Writing the onboarding pack from the code…" /></Card>
        )
      ) : (
        <AnimatePresence mode="wait">
          <motion.div key={chapter} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.2 }}>
            {chapter === 'overview' && <Overview repo={repo} pack={pack} />}
            {chapter === 'areas' && <Areas pack={pack} open={open} />}
            {chapter === 'path' && <ReadingPath pack={pack} open={open} />}
            {chapter === 'week' && <Week repo={repo} pack={pack} open={open} />}
            {chapter === 'ready' && <Readiness repo={repo} open={open} />}
            {chapter === 'ask' && <Ask repo={repo} pack={pack} open={open} />}
          </motion.div>
        </AnimatePresence>
      )}

      {(pack || chapter === 'ask' || chapter === 'ready') && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          {prev ? (
            <button type="button" onClick={() => go(prev.id)} className="inline-flex items-center gap-1.5 rounded-full px-3 py-2 text-[13px] text-ink-400 hover:text-white">
              <ArrowLeft className="size-4" /> {prev.title}
            </button>
          ) : <span />}
          {next && (
            <button type="button" onClick={() => go(next.id)} className={`inline-flex items-center gap-2 rounded-full bg-gradient-to-r ${ACCENT} px-5 py-2.5 text-[14px] font-semibold text-on-accent shadow-lg`}>
              Next: {next.title} <ArrowRight className="size-4" />
            </button>
          )}
        </div>
      )}
      {file && <CodeViewer repo={repo} file={file} onClose={() => setFile(null)} />}
    </div>
  )
}

/** The owner of a private pack can remove it, with its code, from CodeLens: one click to ask, a second to confirm. */
function DeleteButton({ id }) {
  const [state, setState] = useState('idle') // idle → confirm → deleting; an error goes back to confirm
  const [error, setError] = useState(null)
  const remove = () => {
    setState('deleting')
    del(`/api/code/repos/${id}`).then(() => navigate(BASE)).catch((e) => { setError(errorText(e)); setState('confirm') })
  }
  if (state === 'idle') return <button type="button" className="chip" onClick={() => setState('confirm')}><Trash2 className="size-3.5" /> Delete</button>
  return (
    <span className="inline-flex items-center gap-1.5" role="group" aria-label="Delete this private pack">
      <button type="button" className="chip !border-rose-400/40 !text-rose-200" disabled={state === 'deleting'} onClick={remove} title={error || 'Deletes the pack and the stored code. Links to it stop working.'}>
        <Trash2 className="size-3.5" /> {state === 'deleting' ? 'Deleting…' : 'Delete the pack and its code'}
      </button>
      <button type="button" className="chip" onClick={() => { setState('idle'); setError(null) }} aria-label="Keep it"><X className="size-3.5" /></button>
      {error && <span role="alert" className="text-[12px] text-rose-300">{error}</span>}
    </span>
  )
}

/** Save a file the browser made (no server round trip for the download itself). */
function saveFile(name, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type }))
  const a = Object.assign(document.createElement('a'), { href: url, download: name })
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 2000)
}

/**
 * The hand-over document: everything in the pack plus facts read from the code (stack, dependencies, the environment
 * variable names it reads, tests, CI, key files), with a checklist for what only the outgoing owner knows. Markdown for
 * wikis and repos; HTML to print or save as PDF.
 */
function HandoverButton({ id }) {
  const [open, setOpen] = useState(false)
  const [doc, setDoc] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const box = useRef(null)
  // Closes on Escape and on a tap or click anywhere outside it (on phones it's a sheet over the page).
  useEffect(() => {
    if (!open) return undefined
    const key = (e) => e.key === 'Escape' && setOpen(false)
    const away = (e) => box.current && !box.current.contains(e.target) && setOpen(false)
    window.addEventListener('keydown', key)
    document.addEventListener('pointerdown', away)
    return () => {
      window.removeEventListener('keydown', key)
      document.removeEventListener('pointerdown', away)
    }
  }, [open])
  const load = async () => {
    if (doc || busy) return doc
    setBusy(true)
    setError(null)
    try {
      const d = await post(`/api/code/repos/${id}/handover`)
      setDoc(d)
      return d
    } catch (e) {
      setError(errorText(e))
      return null
    } finally {
      setBusy(false)
    }
  }
  const toggle = () => {
    setOpen((o) => !o)
    void load()
  }
  const print = () => {
    const w = window.open('', '_blank')
    if (!w) return setError('Allow pop-ups for this site to print, or download the HTML and open it.')
    w.document.open()
    w.document.write(doc.html)
    w.document.close()
    w.focus()
    setTimeout(() => w.print(), 300)
  }
  const item = 'flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-left text-[13px] text-ink-200 hover:bg-white/[0.06] hover:text-white disabled:opacity-50'
  return (
    <div className="relative" ref={box}>
      <button type="button" onClick={toggle} aria-expanded={open} className="chip"><FileText className="size-3.5" /> Hand-over document</button>
      {open && (
        <div role="dialog" aria-label="Hand-over document" className="fixed inset-x-3 bottom-3 z-50 rounded-2xl border border-white/10 bg-ink-900 p-2 shadow-2xl shadow-black/40 sm:absolute sm:inset-x-auto sm:bottom-auto sm:right-0 sm:z-30 sm:mt-2 sm:w-[300px]">
          <p className="px-3 pt-1 pb-2 text-[12px] text-ink-400">A file to hand to the next owner: the pack, the readiness check and its risks, the stack, settings, tests and CI read from the code, a meeting plan, and a checklist for what only you know.</p>
          {busy && <div className="px-3 py-2"><Spinner label="Putting it together…" /></div>}
          {error && <div className="px-1"><ErrorNote message={error} /></div>}
          <button type="button" className={item} disabled={!doc} onClick={() => { track('handover_downloaded', 'md'); saveFile(doc.filename, doc.markdown, 'text/markdown;charset=utf-8') }}><Download className="size-4" /> Markdown (.md) <span className="ml-auto text-[11px] text-ink-500">wikis, GitHub</span></button>
          <button type="button" className={item} disabled={!doc} onClick={() => { track('handover_downloaded', 'html'); saveFile(doc.html_filename, doc.html, 'text/html;charset=utf-8') }}><Download className="size-4" /> Web page (.html) <span className="ml-auto text-[11px] text-ink-500">opens anywhere</span></button>
          <button type="button" className={item} disabled={!doc} onClick={() => { track('handover_downloaded', 'print'); print() }}><Printer className="size-4" /> Print or save as PDF</button>
          <button type="button" className="mt-1 w-full rounded-xl px-3 py-1.5 text-[12px] text-ink-500 hover:text-white" onClick={() => setOpen(false)}>Close</button>
        </div>
      )}
    </div>
  )
}

// ── Hand-over readiness ─────────────────────────────────────────────────────────
const STATUS_UI = {
  pass: { label: 'Done', icon: CircleCheck, cls: 'text-emerald-300' },
  warn: { label: 'Partly', icon: CircleAlert, cls: 'text-amber-300' },
  fail: { label: 'Missing', icon: CircleX, cls: 'text-rose-300' },
  unknown: { label: 'Not checked', icon: CircleHelp, cls: 'text-ink-500' },
}

/** Is it ready to hand over? Fetched once per visit; every finding is read from the code (no model involved). */
function Readiness({ repo, open }) {
  const [report, setReport] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => {
    get(`/api/code/repos/${repo.id}/readiness`).then(setReport).catch((e) => setError(errorText(e)))
  }, [repo.id])
  if (error) return <Card><ErrorNote message={error} /></Card>
  if (!report) return <Card className="py-10 text-center"><Spinner label="Checking the code for the hand-over…" /></Card>
  return <ReadinessReport repo={repo} report={report} open={open} />
}

function ReadinessReport({ repo, report, open }) {
  const known = new Set(repo.files)
  const at = (x) => `${x.path}${x.line ? `:${x.line}` : ''}`
  const r = report.risks
  const tone = report.score >= 80 ? 'text-emerald-300' : report.score >= 55 ? 'text-amber-300' : 'text-rose-300'
  const gaps = report.checks.filter((c) => c.status === 'fail' || c.status === 'warn')
  return (
    <div className="space-y-4">
      <Section title="Ready to hand over?" lead="What a new owner needs, checked against the code and the file list. Nothing here is estimated: every finding names its files.">
        <div className="flex flex-wrap items-end gap-x-6 gap-y-2">
          <p className={`text-[56px] leading-none font-semibold tabular-nums ${tone}`}>{report.score}<span className="text-[20px] text-ink-500">/100</span></p>
          <div className="pb-1.5">
            <p className="text-[17px] font-semibold text-white">{report.grade}</p>
            <p className="text-[12.5px] text-ink-400">{gaps.length ? `${gaps.length} thing${gaps.length === 1 ? '' : 's'} to close before the hand-over` : 'Nothing left to close'}</p>
          </div>
        </div>
        {!report.complete && <p className="rounded-xl bg-white/[0.04] px-3 py-2 text-[12.5px] text-ink-300">This repo was indexed before these checks existed, so lockfiles, licence and ownership aren't checked. Index it again for the full report.</p>}
        <ul className="divide-y divide-white/[0.06]">
          {report.checks.map((c) => {
            const s = STATUS_UI[c.status]
            const Icon = s.icon
            return (
              <li key={c.id} className="grid grid-cols-[22px_1fr] gap-x-3 py-3">
                <Icon className={`mt-0.5 size-[18px] ${s.cls}`} aria-hidden />
                <div className="min-w-0">
                  <p className="text-[14px] font-semibold text-white">{c.title} <span className={`ml-1 text-[11.5px] font-medium ${s.cls}`}>{s.label}</span></p>
                  <p className="mt-0.5 text-[13px] text-ink-300">{c.detail}</p>
                  {c.fix && <p className="mt-1 text-[12.5px] text-ink-400"><span className="font-semibold text-ink-200">To do:</span> {c.fix}</p>}
                  {c.evidence.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {c.evidence.map((e) => (known.has(e.split(':')[0]) ? <PathChip key={e} path={e.split(':')[0]} open={open} /> : <code key={e} className="rounded-lg bg-white/[0.05] px-2 py-1 font-mono text-[11.5px] text-ink-200">{e}</code>))}
                    </div>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      </Section>

      <Section title="Risks to know" lead="Where the new owner is most likely to get hurt, so you cover it together.">
        <div className="grid gap-3 lg:grid-cols-2">
          <RiskList title="Many files depend on these, and no test touches them" empty={r.graph ? 'None: every widely used file has a test.' : 'No imports between the indexed files were found (they’re mapped for Python, JavaScript/TypeScript, Go and Java/Kotlin).'}>
            {r.untested_critical.map((x) => <li key={x.path} className="flex items-center gap-2"><PathChip path={x.path} open={open} /><span className="text-[12px] text-ink-400">used by {x.used_by}</span></li>)}
          </RiskList>
          <RiskList title="Biggest files" empty="No file over 400 lines.">
            {r.large.map((x) => <li key={x.path} className="flex items-center gap-2"><PathChip path={x.path} open={open} /><span className="text-[12px] text-ink-400">{x.lines.toLocaleString()} lines</span></li>)}
          </RiskList>
          <RiskList title={`Possible secrets in the code${r.secrets.length ? ` (${r.secrets.length})` : ''}`} empty="None found." note={r.secrets.length ? 'Where, never what: the value isn’t stored or shown. Rotate anything real, then remove it from the history.' : null}>
            {r.secrets.map((x) => <li key={at(x) + x.kind} className="flex flex-wrap items-center gap-2"><button type="button" onClick={() => open(x.path, x.line ? Math.max(1, x.line - 3) : undefined, x.line ? x.line + 3 : undefined)} className="font-mono text-[12px] text-rose-200 hover:underline">{at(x)}</button><span className="text-[12px] text-ink-400">{x.kind}{x.confidence === 'possible' ? ' (possible)' : ''}</span></li>)}
          </RiskList>
          <RiskList title={`TODO / FIXME / HACK notes${r.debt_total ? ` (${r.debt_total})` : ''}`} empty="None in the indexed code.">
            {r.debt.slice(0, 8).map((x) => <li key={at(x)} className="text-[12.5px]"><button type="button" onClick={() => open(x.path, x.line ? Math.max(1, x.line - 3) : undefined, x.line ? x.line + 6 : undefined)} className="font-mono text-[12px] text-amber-200 hover:underline">{at(x)}</button> <span className="text-ink-300">{x.tag}: {x.text || '(no note)'}</span></li>)}
          </RiskList>
        </div>
      </Section>

      {report.modules.edges.length > 0 && (
        <Section title="Which part uses which" lead="Folder to folder, from the imports. Changes in a folder many others use need the most care.">
          <ModuleMap modules={report.modules} />
          <details className="text-[12.5px] text-ink-400">
            <summary className="cursor-pointer hover:text-white">As a Mermaid diagram (renders on GitHub, GitLab and most wikis)</summary>
            <div className="relative mt-2"><pre className="overflow-x-auto rounded-xl bg-black/30 p-3 pr-20 font-mono text-[12px] text-ink-200">{report.modules.mermaid}</pre><CopyButton text={'```mermaid\n' + report.modules.mermaid + '\n```'} /></div>
          </details>
        </Section>
      )}

      <Section title="Hand-over sessions" lead="A plan for the meetings with the outgoing owner, built from everything above.">
        <ol className="grid gap-3 md:grid-cols-2">
          {report.sessions.map((m, i) => (
            <li key={m.title + i} className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4">
              <p className="text-[12px] text-ink-500">Session {i + 1} · {m.minutes} min</p>
              <p className="text-[15px] font-semibold text-white">{m.title}</p>
              {m.goal && <p className="mt-1 text-[13px] text-ink-300">{m.goal}</p>}
              {m.open.length > 0 && <div className="mt-2 flex flex-wrap gap-1.5">{m.open.filter((p) => known.has(p)).map((p) => <PathChip key={p} path={p} open={open} />)}</div>}
              <ul className="mt-2 list-disc space-y-1 pl-4 text-[12.5px] text-ink-300">{m.ask.map((q) => <li key={q}>{q}</li>)}</ul>
            </li>
          ))}
        </ol>
      </Section>

      {Object.keys(report.starter).length > 0 && (
        <Section title="Starter files" lead="Drafted from the code to close the gaps above. Names and paths only, never a value.">
          <div className="grid gap-3 md:grid-cols-2">
            {Object.entries(report.starter).map(([name, text]) => (
              <div key={name} className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-3">
                <div className="flex items-center gap-2">
                  <p className="flex-1 font-mono text-[13px] text-white">{name}</p>
                  <CopyButton text={text} inline />
                  <button type="button" className="chip" onClick={() => saveFile(name.startsWith('.') ? name.slice(1) : name, text, 'text/plain;charset=utf-8')}><Download className="size-3.5" /> Download</button>
                </div>
                <pre className="mt-2 max-h-48 overflow-auto rounded-xl bg-black/30 p-3 font-mono text-[11.5px] text-ink-200">{text}</pre>
              </div>
            ))}
          </div>
          <p className="text-[11.5px] text-ink-500">The .env.example downloads as “env.example” (browsers drop a leading dot); rename it when you add it.</p>
        </Section>
      )}
    </div>
  )
}

function RiskList({ title, empty, note, children }) {
  const items = [children].flat().filter(Boolean)
  return (
    <div className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4">
      <p className="text-[13.5px] font-semibold text-white">{title}</p>
      {items.length ? <ul className="mt-2 space-y-1.5">{items}</ul> : <p className="mt-1 text-[12.5px] text-ink-400">{empty}</p>}
      {note && <p className="mt-2 text-[11.5px] text-ink-500">{note}</p>}
    </div>
  )
}

/** Folder-to-folder imports as labelled bars: the longest bar is the busiest link. */
function ModuleMap({ modules }) {
  const max = Math.max(...modules.edges.map((e) => e.imports), 1)
  return (
    <ul className="space-y-1.5" aria-label="Imports between folders">
      {modules.edges.slice(0, 12).map((e) => (
        <li key={`${e.from}>${e.to}`} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)] items-center gap-3 text-[12.5px] sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)]">
          <span className="truncate font-mono text-ink-200" title={`${e.from} uses ${e.to}`}>{e.from} <span className="text-ink-500">→</span> {e.to}</span>
          <span className="flex items-center gap-2">
            <span className="h-2 rounded-full bg-amber-400/80" style={{ width: `${Math.max(4, (e.imports / max) * 100)}%` }} />
            <span className="shrink-0 text-ink-400 tabular-nums">{e.imports}</span>
          </span>
        </li>
      ))}
    </ul>
  )
}

function BackLink() {
  return <button type="button" onClick={() => navigate(BASE)} className="inline-flex items-center gap-1 text-[12.5px] text-ink-400 hover:text-white"><ArrowLeft className="size-3.5" /> All onboarding packs</button>
}

function Section({ title, lead, children }) {
  return (
    <Card className="space-y-4 !p-5 sm:!p-6">
      <div>
        <h2 className="text-[20px] font-semibold text-white">{title}</h2>
        {lead && <p className="mt-1 text-[14px] text-ink-400">{lead}</p>}
      </div>
      {children}
    </Card>
  )
}

function PathChip({ path, open }) {
  return (
    <button type="button" onClick={() => open(path)} className="inline-flex max-w-full items-center gap-1 rounded-lg bg-white/[0.05] px-2 py-1 font-mono text-[11.5px] text-amber-200 hover:bg-white/[0.1]">
      <Code2 className="size-3 shrink-0" /> <span className="truncate">{path}</span>
    </button>
  )
}

function Overview({ repo, pack }) {
  const total = Object.values(repo.languages).reduce((a, b) => a + b, 0) || 1
  return (
    <Section title="What this project is" lead="The short version, before you open a single file.">
      <p className="text-[15.5px] leading-relaxed text-ink-100">{pack.purpose}</p>
      <div>
        <p className="text-[13px] font-semibold text-ink-300">How it fits together</p>
        <p className="mt-1 text-[14px] leading-relaxed text-ink-300">{pack.architecture}</p>
      </div>
      <div>
        <p className="text-[13px] font-semibold text-ink-300">Languages</p>
        <div className="mt-2 flex h-2 overflow-hidden rounded-full bg-white/[0.05]">
          {Object.entries(repo.languages).slice(0, 6).map(([lang, n], i) => (
            <span key={lang} title={lang} style={{ width: `${(n / total) * 100}%`, opacity: 1 - i * 0.13 }} className={`bg-gradient-to-r ${ACCENT}`} />
          ))}
        </div>
        <p className="mt-1.5 text-[12px] text-ink-500">{Object.entries(repo.languages).slice(0, 4).map(([l, n]) => `${l} ${Math.round((n / total) * 100)}%`).join(' · ')}</p>
      </div>
      <div>
        <p className="flex items-center gap-1.5 text-[13px] font-semibold text-ink-300"><Terminal className="size-3.5" /> Get it running</p>
        {pack.run.length ? (
          <div className="relative mt-2">
            <pre className="overflow-x-auto rounded-xl bg-black/30 p-3 pr-20 font-mono text-[12.5px] text-emerald-200">{pack.run.join('\n')}</pre>
            <CopyButton text={pack.run.join('\n')} />
          </div>
        ) : (
          <p className="mt-1 text-[13px] text-ink-400">The README doesn't list setup commands. Ask “How do I run this locally?” in the last chapter.</p>
        )}
        <p className="mt-1 text-[11.5px] text-ink-500">Copied from the README, never made up.</p>
      </div>
    </Section>
  )
}

function Areas({ pack, open }) {
  return (
    <Section title="How it's organised" lead="The main parts of the code, and where each one lives.">
      <ul className="grid gap-3 sm:grid-cols-2">
        {pack.areas.map((a) => (
          <li key={a.name} className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4">
            <p className="text-[15px] font-semibold text-white">{a.name}</p>
            <p className="mt-1 text-[13px] text-ink-300">{a.what}</p>
            {a.paths.length > 0 && <div className="mt-2 flex flex-wrap gap-1.5">{a.paths.map((p) => <PathChip key={p} path={p} open={open} />)}</div>}
          </li>
        ))}
      </ul>
    </Section>
  )
}

function ReadingPath({ pack, open }) {
  return (
    <Section title="What to read first" lead="Read these in order: entry points first, then the core, then the supporting code.">
      <ol className="space-y-3">
        {pack.reading_path.map((s, i) => (
          <li key={s.path + i} className="flex gap-3">
            <span className={`grid size-7 shrink-0 place-items-center rounded-full bg-gradient-to-br ${ACCENT} text-[12px] font-bold text-on-accent`}>{i + 1}</span>
            <div className="min-w-0">
              <p className="text-[14.5px] font-semibold text-white">{s.title}</p>
              <p className="mt-0.5 text-[13px] text-ink-300">{s.explanation}</p>
              <div className="mt-1.5"><PathChip path={s.path} open={open} /></div>
            </div>
          </li>
        ))}
      </ol>
    </Section>
  )
}

/** The week-one plan, one day open at a time, with ticks saved on this device so a new joiner can track progress. */
function Week({ repo, pack, open }) {
  const key = `codelens-week-${repo.id}`
  const [done, setDone] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem(key) ?? '{}')
    } catch {
      return {}
    }
  })
  const [day, setDay] = useState(() => pack.week_plan.find((d) => d.tasks.some((_, i) => !done[`${d.day}-${i}`]))?.day ?? 1)
  const toggle = (k) =>
    setDone((cur) => {
      const nxt = { ...cur, [k]: !cur[k] }
      try {
        localStorage.setItem(key, JSON.stringify(nxt))
      } catch {
        /* private mode */
      }
      return nxt
    })
  const total = pack.week_plan.reduce((n, d) => n + d.tasks.length, 0)
  const ticked = Object.values(done).filter(Boolean).length
  return (
    <Section title="Your first week" lead={`A day-by-day plan to go from zero to your first change. ${ticked} of ${total} done.`}>
      <ul className="space-y-2">
        {pack.week_plan.map((d) => {
          const isOpen = day === d.day
          const left = d.tasks.filter((_, i) => !done[`${d.day}-${i}`]).length
          return (
            <li key={d.day} className="overflow-hidden rounded-2xl border border-white/[0.07]">
              <button type="button" onClick={() => setDay(isOpen ? 0 : d.day)} aria-expanded={isOpen} className="flex w-full items-center gap-3 bg-white/[0.02] px-4 py-3 text-left">
                <span className={`grid size-8 shrink-0 place-items-center rounded-full text-[12px] font-bold ${left === 0 ? 'bg-emerald-400/20 text-emerald-300' : 'bg-white/[0.06] text-white'}`}>{left === 0 ? <Check className="size-4" /> : `D${d.day}`}</span>
                <span className="min-w-0 flex-1"><span className="block text-[14.5px] font-semibold text-white">Day {d.day}: {d.goal}</span></span>
                <ChevronDown className={`size-4 text-ink-400 transition ${isOpen ? 'rotate-180' : ''}`} />
              </button>
              {isOpen && (
                <div className="space-y-2 px-4 pt-1 pb-4">
                  {d.tasks.map((t, i) => {
                    const k = `${d.day}-${i}`
                    return (
                      <label key={k} className="flex gap-3 rounded-xl p-2 hover:bg-white/[0.02]">
                        <input type="checkbox" className="mt-1" checked={!!done[k]} onChange={() => toggle(k)} />
                        <span className="min-w-0">
                          <span className={`block text-[13.5px] ${done[k] ? 'text-ink-500 line-through' : 'text-ink-100'}`}>{t.text}</span>
                          {t.paths.length > 0 && <span className="mt-1 flex flex-wrap gap-1.5">{t.paths.map((p) => <PathChip key={p} path={p} open={open} />)}</span>}
                        </span>
                      </label>
                    )
                  })}
                  {d.checkpoint && <p className="rounded-xl bg-emerald-400/[0.06] px-3 py-2 text-[12.5px] text-emerald-200">You're on track if: {d.checkpoint}</p>}
                </div>
              )}
            </li>
          )
        })}
      </ul>
      <p className="text-[11.5px] text-ink-500">Ticks are kept on this device only.</p>
    </Section>
  )
}

function Ask({ repo, pack, open }) {
  const [q, setQ] = useState('')
  const [thread, setThread] = useState([]) // [{ q, answer, sources, error }]
  const [busy, setBusy] = useState(false)
  const ask = async (question) => {
    const text = question.trim()
    if (text.length < 3 || busy) return
    setBusy(true)
    setQ('')
    setThread((t) => [...t, { q: text }])
    track('question_asked')
    try {
      const res = await post(`/api/code/repos/${repo.id}/ask`, { question: text })
      setThread((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, ...res } : x)))
      track('answer_shown')
    } catch (e) {
      setThread((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, error: failureOf(e) } : x)))
      if (e?.retryAfter) track('limit_shown', e.kind || 'limit')
    } finally {
      setBusy(false)
    }
  }
  const starters = useMemo(() => (pack?.questions?.length ? pack.questions : ['How do I run this locally?', 'Where is the main entry point?', 'How are errors handled?']), [pack])
  return (
    <Section title="Ask anything" lead="Like asking a senior teammate, except every answer points at the exact files and lines.">
      {thread.length === 0 && (
        <div className="flex flex-wrap gap-2">{starters.map((s) => <button key={s} type="button" className="chip" onClick={() => void ask(s)}>{s}</button>)}</div>
      )}
      <div className="space-y-5">
        {thread.map((t, i) => (
          <div key={i} className="space-y-2">
            <p className="ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-white/[0.08] px-3 py-2 text-[14px] text-white">{t.q}</p>
            {t.error ? (t.error.retryAfter ? <LimitNote message={t.error.text} retryAfter={t.error.retryAfter} onRetry={() => void ask(t.q)} /> : <ErrorNote message={t.error.text} />) : !t.answer ? <Spinner label="Reading the relevant code…" /> : <AnswerBlock repo={repo} t={t} open={open} />}
          </div>
        ))}
      </div>
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void ask(q) }}>
        <input className={`${inputClass} flex-1`} value={q} onChange={(e) => setQ(e.target.value.slice(0, 600))} placeholder="e.g. Where is authentication handled?" aria-label="Your question" />
        <button type="submit" disabled={busy || q.trim().length < 3} aria-label="Ask" className={`grid size-10 place-items-center rounded-xl bg-gradient-to-r ${ACCENT} text-on-accent disabled:opacity-50`}><Send className="size-4" /></button>
      </form>
    </Section>
  )
}

// The excerpts to show under an answer without a click, so every answer names files and lines even when the model
// forgot to cite: the ones it cites ([n]); else excerpts of files the answer names, then code before docs.
const DOC = /\.(md|mdx|rst|txt|adoc)$|(^|\/)(LICENSE|CHANGELOG|HISTORY)[^/]*$/i
function keySources(answer, sources = [], max = 3) {
  const text = String(answer || '')
  const cited = new Set([...text.matchAll(/\[(\d+)\]/g)].map((m) => Number(m[1])))
  const pick = sources.filter((s) => cited.has(s.n))
  if (pick.length) return { cited: true, list: pick.slice(0, max) }
  const named = (s) => text.includes(s.path) || text.includes(s.path.split('/').pop())
  const rank = (s) => (named(s) ? 0 : DOC.test(s.path) ? 2 : 1)
  return { cited: false, list: [...sources].sort((x, y) => rank(x) - rank(y) || x.n - y.n).slice(0, max) }
}

function AnswerBlock({ repo, t, open }) {
  const [showSources, setShowSources] = useState(false)
  const key = keySources(t.answer, t.sources)
  return (
    <div className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4">
      <div className="space-y-2 text-[14px] leading-relaxed text-ink-100 [&_code]:rounded [&_code]:bg-black/30 [&_code]:px-1 [&_li]:ml-4 [&_li]:list-disc [&_pre]:overflow-x-auto [&_pre]:rounded-lg [&_pre]:bg-black/30 [&_pre]:p-3 [&_strong]:text-white">
        <Markdown>{t.answer}</Markdown>
      </div>
      {key.list.length > 0 && (
        <p className="mt-3 flex flex-wrap items-center gap-1.5 text-[12px] text-ink-500">
          {key.cited ? 'Cites' : 'Read from'}
          {key.list.map((s) => (
            <button key={s.n} type="button" onClick={() => open(s.path, s.start, s.end)} className="max-w-full truncate rounded-full border border-white/10 px-2 py-0.5 font-mono text-[11.5px] text-amber-200 hover:border-white/25" title={`Open ${s.path} at lines ${s.start}-${s.end}`}>
              {s.path}:{s.start}-{s.end}
            </button>
          ))}
        </p>
      )}
      {t.sources?.length > 0 && (
        <div className="mt-2">
          <button type="button" onClick={() => setShowSources((s) => !s)} aria-expanded={showSources} className="text-[12.5px] text-ink-400 hover:text-white">
            {showSources ? 'Hide' : 'Show'} the {t.sources.length} code excerpts this is based on
          </button>
          {showSources && (
            <ul className="mt-2 space-y-1">
              {t.sources.map((s) => (
                <li key={s.n} className="flex items-center gap-2 text-[12.5px]">
                  <span className="w-6 text-ink-500">[{s.n}]</span>
                  <button type="button" onClick={() => open(s.path, s.start, s.end)} className="truncate font-mono text-amber-200 hover:underline">{s.path}:{s.start}-{s.end}</button>
                  {repo.url && <a href={blobUrl(repo, s.path, s.start, s.end)} target="_blank" rel="noopener noreferrer" aria-label="Open on GitHub" className="text-ink-500 hover:text-white"><ExternalLink className="size-3" /></a>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

function CodeViewer({ repo, file, onClose }) {
  const [snip, setSnip] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => {
    const start = file.start ?? 1
    const end = file.end ?? start + 120
    get(`/api/code/repos/${repo.id}/file?${new URLSearchParams({ path: file.path, start: String(start), end: String(end) })}`).then(setSnip).catch((e) => setError(errorText(e)))
    const close = (e) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [repo.id, file, onClose])
  return (
    <div className="fixed inset-0 z-50 grid place-items-end bg-black/50 backdrop-blur-sm sm:place-items-center sm:p-6" role="dialog" aria-modal="true" aria-label={file.path} onClick={onClose}>
      <div className="flex max-h-[85vh] w-full max-w-3xl flex-col overflow-hidden rounded-t-3xl border border-white/10 bg-ink-900 shadow-2xl sm:rounded-3xl" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2 border-b border-white/[0.07] px-4 py-3">
          <Code2 className="size-4 text-amber-300" />
          <p className="min-w-0 flex-1 truncate font-mono text-[13px] text-white">{file.path}</p>
          {repo.url && <a href={blobUrl(repo, file.path, file.start, file.end)} target="_blank" rel="noopener noreferrer" className="chip"><ExternalLink className="size-3" /> GitHub</a>}
          <button type="button" aria-label="Close" onClick={onClose} className="grid size-7 place-items-center rounded-full text-ink-400 hover:text-white"><X className="size-4" /></button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto">
          {error ? <div className="p-4"><ErrorNote message={error} /></div> : !snip ? <div className="p-6"><Spinner label="Loading the code…" /></div> : (
            <pre className="p-4 font-mono text-[12px] leading-relaxed text-ink-100">{snip.text || 'This part of the file is empty.'}</pre>
          )}
        </div>
      </div>
    </div>
  )
}

export const __test__ = { Building, Start, Overview, Areas, ReadingPath, Week, Ask, ReadinessReport, HeaderNav, partial, readOn, LimitNote, failureOf, untilText, keySources }
