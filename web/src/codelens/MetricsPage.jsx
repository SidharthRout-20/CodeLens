/**
 * The launch funnel, for the site owner only (/codelens/metrics, not linked anywhere): how many visits turn into a pack
 * someone reads, a question, a hand-over, a shared link, by where the visit came from. Counted without cookies and
 * without anything personal (steps.js, api: codelens/metrics.py). The owner key is ADMIN_API_KEY, kept on this device.
 */
import { BarChart3, CircleAlert, KeyRound, Lock } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Card, ErrorNote, inputClass, Spinner } from '@appcore/web/ui'
import { errorText, http } from '../http'
import { fillDays } from './days'

const KEY = 'codelens-owner-key'
const RANGES = [1, 7, 30, 90]
const SOURCE = { linkedin: 'LinkedIn', github: 'GitHub', x: 'X', search: 'Search engines', reddit: 'Reddit', hackernews: 'Hacker News', other: 'Other sites', direct: 'Direct or unknown' }
const pct = (v) => (v == null ? '—' : `${Math.round(v * 1000) / 10}%`)
const num = (n) => (n ?? 0).toLocaleString()
const LIMITS = { daily_limit: "Today's cap", monthly_limit: "This month's cap", model_quota: 'Free model quota', model_busy: 'Models busy', limit: 'A limit' }

function saveKey(k) {
  try {
    if (k) localStorage.setItem(KEY, k)
    else localStorage.removeItem(KEY)
  } catch {
    /* private mode: the key lasts this visit only */
  }
}

function storedKey() {
  try {
    return localStorage.getItem(KEY) || ''
  } catch {
    return ''
  }
}

export default function MetricsPage() {
  const [key, setKey] = useState(storedKey)
  const [days, setDays] = useState(7)
  const [loaded, setLoaded] = useState(null)
  const [error, setError] = useState(null)
  const data = loaded?.days === days ? loaded : null

  useEffect(() => {
    if (!key) return undefined
    let live = true
    http('GET', `/api/code/steps/summary?days=${days}`, undefined, { 'X-Admin-Key': key })
      .then((d) => {
        if (!live) return
        setLoaded(d)
        setError(null)
      })
      .catch((e) => {
        if (!live) return
        if (e?.status === 401) {
          saveKey('')
          setKey('')
        }
        setError(e?.status === 401 ? "That key isn't right." : e?.status === 404 ? 'No owner key is set on this deployment (ADMIN_API_KEY).' : errorText(e))
      })
    return () => { live = false }
  }, [key, days])

  const forget = () => {
    saveKey('')
    setKey('')
    setLoaded(null)
  }

  if (!key) return <Unlock error={error} onKey={(k) => { saveKey(k); setError(null); setKey(k) }} />
  return (
    <div className="mx-auto max-w-5xl space-y-6 py-4">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="flex items-center gap-1.5 text-[12.5px] font-semibold text-amber-300"><BarChart3 className="size-3.5" /> For the owner</p>
          <h1 className="mt-1 text-[28px] leading-tight font-semibold text-white">How visits turn into use</h1>
          <p className="mt-1 max-w-2xl text-[14px] text-ink-400">Each step counts a page load at most once. No cookies, nothing personal: a visit is the step, where it came from and the day.</p>
        </div>
        <button type="button" className="chip" onClick={forget}><Lock className="size-3.5" /> Lock</button>
      </header>
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Time range">
        <span className="text-[12.5px] text-ink-500">Show the last</span>
        {RANGES.map((d) => (
          <button key={d} type="button" aria-pressed={d === days} onClick={() => setDays(d)} className={`rounded-full border px-3 py-1 text-[12.5px] ${d === days ? 'border-amber-400/60 bg-amber-400/10 text-white' : 'border-white/10 text-ink-300 hover:border-white/25'}`}>
            {d === 1 ? 'Today' : `${d} days`}
          </button>
        ))}
      </div>
      <ErrorNote message={error} />
      {!data && !error && <div className="flex justify-center py-10"><Spinner /></div>}
      {data && <Summary data={data} />}
    </div>
  )
}

function Unlock({ error, onKey }) {
  const [value, setValue] = useState('')
  return (
    <div className="mx-auto max-w-md py-12">
      <Card className="space-y-3">
        <p className="flex items-center gap-2 text-[16px] font-semibold text-white"><KeyRound className="size-4 text-amber-300" /> Owner only</p>
        <p className="text-[13px] text-ink-400">Enter the owner key (ADMIN_API_KEY) once; this browser keeps it until you lock the page.</p>
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (value.trim()) onKey(value.trim()) }}>
          <input type="password" autoComplete="current-password" className={`${inputClass} flex-1`} value={value} onChange={(e) => setValue(e.target.value)} aria-label="Owner key" placeholder="Owner key" />
          <button type="submit" className="chip" disabled={!value.trim()}>Open</button>
        </form>
        <ErrorNote message={error} />
      </Card>
    </div>
  )
}

function Summary({ data }) {
  const f = Object.fromEntries(data.funnel.map((x) => [x.step, x]))
  if (!f.visit?.count) {
    return (
      <Card className="text-center">
        <p className="text-[15px] font-semibold text-white">No visits counted in this window yet.</p>
        <p className="mt-1 text-[13.5px] text-ink-400">Open CodeLens in another tab (or share the tagged link), and the steps show up here.</p>
      </Card>
    )
  }
  return (
    <>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        {data.funnel.map((x) => (
          <div key={x.step} className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-3">
            <p className="text-[12px] leading-snug text-ink-400">{x.label}</p>
            <p className="mt-0.5 text-[22px] font-semibold text-white tabular-nums">{num(x.count)}</p>
            <p className="text-[11.5px] text-ink-500">{x.step === 'visit' ? 'page loads' : `${pct(x.of_visits)} of visits`}</p>
          </div>
        ))}
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="The funnel" lead="Each step as a share of the visits.">
          <Funnel steps={data.funnel} />
        </Section>
        <Section title="Visits per day" lead="Hover a bar for the day's steps (days are UTC).">
          <PerDay days={fillDays(data.per_day, data.days, { visits: 0, tried: 0, pack_viewed: 0, question_asked: 0 })} />
        </Section>
      </div>
      <Section title="By source" lead="Tag a link with ?ref=linkedin (or any short name) to see it here; untagged visits are grouped by the site that sent them.">
        <Sources sources={data.sources} />
      </Section>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Where visits got stuck" lead="Limits people met (with a countdown) and builds that failed.">
          <Stuck data={data} />
        </Section>
        <Section title="New repositories" lead="Repos read from GitHub against the caps. Reused ones and the examples don't count.">
          <Caps caps={data.caps} />
          <p className="mt-3 text-[12px] text-ink-500">
            Builds: {num(data.details.build_done?.new)} new · {num(data.details.build_done?.reused)} reused · examples opened {num(data.other.example_opened)} · links shared {num(data.other.share_copied)} · answers shown {num(data.other.answer_shown)}
          </p>
        </Section>
      </div>
      <p className="text-center text-[12px] text-ink-500">Kept for {data.kept_days} days. A step is counted once per page load, so a visitor who reloads counts twice.</p>
    </>
  )
}

function Section({ title, lead, children }) {
  return (
    <Card>
      <h2 className="text-[16px] font-semibold text-white">{title}</h2>
      {lead && <p className="mt-0.5 mb-3 text-[12.5px] text-ink-400">{lead}</p>}
      {children}
    </Card>
  )
}

function Funnel({ steps }) {
  return (
    <ol className="space-y-2.5" aria-label="Funnel">
      {steps.map((x) => (
        <li key={x.step}>
          <div className="flex items-baseline justify-between gap-2 text-[13px]">
            <span className="text-ink-100">{x.label}</span>
            <span className="shrink-0 text-ink-300 tabular-nums">{num(x.count)} · {x.step === 'visit' ? '100%' : pct(x.of_visits)}</span>
          </div>
          <div className="mt-1 h-2.5 rounded bg-white/[0.05]">
            <div className="h-full rounded bg-[var(--viz-1)]" style={{ width: `${Math.max(x.count ? 2 : 0, (x.step === 'visit' ? 1 : x.of_visits ?? 0) * 100)}%` }} />
          </div>
        </li>
      ))}
    </ol>
  )
}

function PerDay({ days }) {
  const max = Math.max(1, ...days.map((d) => d.visits))
  return (
    <div>
      <div className="flex h-28 items-end gap-[2px] border-b border-white/10" role="img" aria-label={`Visits per day: ${days.map((d) => `${d.day} ${d.visits}`).join(', ')}`}>
        {days.map((d) => (
          <div key={d.day} className="group relative flex h-full flex-1 items-end justify-center">
            {d.visits > 0 ? <div className="w-full max-w-10 rounded-t bg-[var(--viz-1)]" style={{ height: `${Math.max(3, (d.visits / max) * 100)}%` }} /> : <div className="h-px w-full max-w-10 bg-white/10" />}
            <span role="tooltip" className="pointer-events-none absolute bottom-full left-1/2 z-10 mb-1 hidden -translate-x-1/2 rounded-lg border border-white/10 bg-ink-800 px-2 py-1 text-[11.5px] whitespace-nowrap text-ink-100 shadow-lg group-hover:block">
              {d.day}: {d.visits} visits, {d.tried} tried, {d.pack_viewed} saw a pack, {d.question_asked} asked
            </span>
          </div>
        ))}
      </div>
      <div className="mt-1 flex justify-between text-[11.5px] text-ink-500 tabular-nums">
        <span>{days[0]?.day}</span>
        <span>most in a day: {max}</span>
        <span>{days.length > 1 ? days.at(-1).day : ''}</span>
      </div>
    </div>
  )
}

function Sources({ sources }) {
  const cols = ['tried', 'pack_viewed', 'read_on', 'question_asked', 'handover_downloaded']
  const head = { tried: 'Tried', pack_viewed: 'Saw a pack', read_on: 'Read on', question_asked: 'Asked', handover_downloaded: 'Hand-over' }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-[13px] whitespace-nowrap">
        <thead className="text-[12px] text-ink-500">
          <tr><th className="py-1.5 pr-3 font-medium">Source</th><th className="pr-3 font-medium">Visits</th>{cols.map((c) => <th key={c} className="pr-3 font-medium">{head[c]}</th>)}</tr>
        </thead>
        <tbody className="text-ink-200 tabular-nums">
          {sources.map((s) => {
            const by = Object.fromEntries(s.funnel.map((x) => [x.step, x]))
            return (
              <tr key={s.source} className="border-t border-white/[0.06]">
                <td className="py-2 pr-3 text-white">{SOURCE[s.source] ?? s.source}</td>
                <td className="pr-3">{num(s.visits)}</td>
                {cols.map((c) => <td key={c} className="pr-3">{num(by[c]?.count)} <span className="text-ink-500">({pct(by[c]?.of_visits)})</span></td>)}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function Stuck({ data }) {
  const limits = Object.entries(data.details.limit_shown ?? {})
  const failed = Object.entries(data.details.build_failed ?? {})
  if (!limits.length && !failed.length) return <p className="flex items-center gap-2 text-[13px] text-ink-300">Nobody met a limit or a failed build in this window.</p>
  return (
    <ul className="space-y-1.5 text-[13px]">
      {limits.map(([k, n]) => <li key={`l${k}`} className="flex justify-between gap-3"><span className="flex items-center gap-1.5 text-ink-100"><CircleAlert className="size-3.5 text-amber-300" /> {LIMITS[k] ?? k} reached</span><span className="text-ink-300 tabular-nums">{n}×</span></li>)}
      {failed.map(([k, n]) => <li key={`f${k}`} className="flex justify-between gap-3"><span className="flex items-center gap-1.5 text-ink-100"><CircleAlert className="size-3.5 text-rose-300" /> Build failed{k !== 'error' ? ` (${k})` : ''}</span><span className="text-ink-300 tabular-nums">{n}×</span></li>)}
    </ul>
  )
}

function Caps({ caps }) {
  return (
    <ul className="space-y-3">
      {[['today', 'Today'], ['month', 'This month']].map(([k, label]) => {
        const { used, limit } = caps[k]
        const share = limit ? Math.min(1, used / limit) : 1
        return (
          <li key={k}>
            <div className="flex justify-between text-[13px]"><span className="text-ink-100">{label}</span><span className="text-ink-300 tabular-nums">{used} of {limit} used</span></div>
            <div className="mt-1 h-2.5 rounded bg-white/[0.05]"><div className="h-full rounded bg-[var(--viz-1)]" style={{ width: `${Math.max(used ? 2 : 0, share * 100)}%` }} /></div>
          </li>
        )
      })}
    </ul>
  )
}

export const __test__ = { Summary, Unlock }
