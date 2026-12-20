/**
 * The router observatory: how CodeLens picks the AI model for each request, and how that is going.
 *
 * Every model call goes through the shared LLM router (core/py-core: appcore.llm). It classifies the request, rules
 * out every model that can't serve it, scores the rest and calls the best, falling back to the next on failure. The
 * API keeps each call's explanation (api/src/codelens/routerlog.py); this page shows the numbers and the reasons.
 * Metadata only: never a prompt, an answer or who asked.
 *
 * Charts: one series each (one blue, --viz-1, validated on both surfaces), values written beside every bar, status
 * colours only with an icon and a word.
 */
import { ArrowLeft, Check, ChevronDown, CircleAlert, CircleCheck, CircleX, Coffee, FlaskConical, Gauge, Route as RouteIcon, Scale, Search, Sparkles, Undo2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { navigate } from '@appcore/web/router'
import { Card, ErrorNote, inputClass, Spinner } from '@appcore/web/ui'
import { errorText, get, post } from '../http'
import { fillDays } from './days'
import { step as track } from './steps'

const BASE = '/codelens'
const RANGES = [1, 7, 30]
const SIZES = [
  { label: 'A short question (~2k characters)', chars: 2000 },
  { label: 'A few files (~30k characters)', chars: 30000 },
  { label: 'A big slice of a repo (~120k characters)', chars: 120000 },
]
const STEPS = [
  { icon: Search, title: 'Classify', text: 'What the request needs: how much reasoning, whether it must return JSON, how long it is. Worked out from the task and its size, never by asking a model.' },
  { icon: CircleX, title: 'Rule out', text: "Hard rules, never traded off: free-tier only, the right capabilities, enough context, quota left, and a minimum reasoning level for the task." },
  { icon: Scale, title: 'Score', text: 'The smallest model that is good enough wins, so the big one keeps its quota. Production models beat previews; faster and less-used ones get a small bonus.' },
  { icon: Undo2, title: 'Call, then fall back', text: 'If the chosen model is rate-limited or fails, the next eligible one takes over. Never a weaker model than the task needs, and nothing paid, except the little experiment further down.' },
]

// ── formatting ─────────────────────────────────────────────────────────────────
const pct = (x) => (x == null ? '—' : `${Math.round(x * 100)}%`)
const ms = (x) => (x == null ? '—' : x >= 1000 ? `${(x / 1000).toFixed(1)} s` : `${x} ms`)
const num = (n) => (n == null ? '—' : n >= 10000 ? `${(n / 1000).toFixed(n >= 100000 ? 0 : 1)}k` : n.toLocaleString())
const CLAUDE = { 'claude-haiku-5-5': 'Claude Haiku 5.5', 'claude-sonnet-5-5': 'Claude Sonnet 5.5', 'claude-opus-5-5': 'Claude Opus 5.5' }
const short = (model) => CLAUDE[model] ?? (model || '—').replace(/^openai\//, '').replace(/^qwen\//, '')
const when = (iso) => (iso ? new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '')
const taskName = (t) => ({ 'codelens.ask': 'Answer a question', 'codelens.pack': 'Write the onboarding pack', 'codelens.tour': 'Plan the reading tour' })[t] ?? t

export default function RouterPage() {
  useEffect(() => track('router_viewed'), [])
  const [days, setDays] = useState(7)
  const [loaded, setLoaded] = useState(null) // the last answer; shown only while it matches the chosen range
  const stats = loaded?.days === days ? loaded : null
  const [policy, setPolicy] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    let live = true
    get(`/api/router/stats?days=${days}`).then((s) => live && setLoaded(s)).catch((e) => live && setError(errorText(e)))
    return () => { live = false }
  }, [days])
  useEffect(() => void get('/api/router/policy').then(setPolicy).catch(() => setPolicy(false)), [])

  return (
    <div className="mx-auto max-w-5xl space-y-8 py-4">
      <button type="button" onClick={() => navigate(BASE)} className="inline-flex items-center gap-1 text-[12.5px] text-ink-400 hover:text-white"><ArrowLeft className="size-3.5" /> Back to CodeLens</button>
      <header>
        <p className="flex items-center gap-1.5 text-[12.5px] font-semibold text-amber-300"><RouteIcon className="size-3.5" /> The LLM router</p>
        <h1 className="mt-1 text-[28px] leading-tight font-semibold text-white sm:text-[34px]">How CodeLens picks its AI model</h1>
        <p className="mt-2 max-w-2xl text-[14.5px] text-ink-400">
          Each request is matched to a model by rules you can read, not by another model. Below: every call CodeLens made, which model served it, why that one, and how the free tier is holding up.
        </p>
      </header>
      <ol className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {STEPS.map((s, i) => (
          <li key={s.title} className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-3.5">
            <p className="flex items-center gap-2 text-[13.5px] font-semibold text-white"><s.icon className="size-4 text-amber-300" /> {i + 1}. {s.title}</p>
            <p className="mt-1 text-[12.5px] leading-relaxed text-ink-400">{s.text}</p>
          </li>
        ))}
      </ol>

      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Time range">
        <span className="text-[12.5px] text-ink-500">Show the last</span>
        {RANGES.map((d) => (
          <button key={d} type="button" aria-pressed={d === days} onClick={() => setDays(d)} className={`rounded-full border px-3 py-1 text-[12.5px] ${d === days ? 'border-amber-400/60 bg-amber-400/10 text-white' : 'border-white/10 text-ink-300 hover:border-white/25'}`}>
            {d === 1 ? '24 hours' : `${d} days`}
          </button>
        ))}
      </div>

      <ErrorNote message={error} />
      {!stats && !error && <div className="flex justify-center py-10"><Spinner /></div>}
      {stats && <Stats stats={stats} />}
      {policy && <Preview policy={policy} />}
      {policy && <Models policy={policy} />}
      <p className="text-center text-[12px] text-ink-500">
        Kept for {stats?.kept_days ?? 30} days. Metadata only: never the prompt, the answer, or who asked. Quota numbers are what Groq last reported. Cost is what the same calls would cost at list price. Groq's free tier bills nothing; only the paid experiment's Claude calls are billed.
      </p>
    </div>
  )
}

function Stats({ stats }) {
  const t = stats.total
  if (!t.calls)
    return (
      <>
        <Card className="text-center">
          <p className="text-[15px] font-semibold text-white">No model calls in this window yet.</p>
          <p className="mt-1 text-[13.5px] text-ink-400">Build an onboarding pack or ask a question, and each call shows up here with the reason its model was picked.</p>
        </Card>
        <PaidExperiment paid={stats.paid} />
      </>
    )
  return (
    <>
      <Tiles total={t} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Which models served the calls" lead="Share of all calls. 'Ranked first' is how often the router put it at the top.">
          <ModelBars models={stats.models} />
        </Section>
        <Section title="Calls per day" lead="Hover a bar for the day's numbers.">
          <PerDay days={fillDays(stats.per_day, stats.days)} />
        </Section>
      </div>
      <Section title="By feature" lead="Each CodeLens feature declares its task; the task sets how much reasoning the model needs.">
        <TaskTable tasks={stats.tasks} />
      </Section>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Why models were ruled out" lead="The rules that took a model out of the running for a call, and how often.">
          <RuledOut rows={stats.ruled_out} never={stats.never_eligible ?? []} />
        </Section>
        <Section title="Fallbacks" lead="When the first choice failed, which model took over.">
          {stats.fallback_chains.length ? (
            <ul className="space-y-1.5">
              {stats.fallback_chains.map((f) => (
                <li key={f.chain} className="flex items-start justify-between gap-3 text-[13px]"><span className="min-w-0 break-words text-ink-200">{f.chain}</span><span className="shrink-0 text-ink-400 tabular-nums">{f.times}×</span></li>
              ))}
            </ul>
          ) : (
            <p className="flex items-center gap-2 text-[13px] text-ink-300"><CircleCheck className="size-4 text-[var(--viz-good)]" /> None: every call was served by its first choice.</p>
          )}
        </Section>
      </div>
      <Section title="Free-tier quota left" lead="Daily requests each model still had, as Groq last reported it. Below 20% the router starts saving it for more important work.">
        <Quota rows={stats.quota} />
      </Section>
      <PaidExperiment paid={stats.paid} />
      <Section title="Recent decisions" lead="Open one to see every model's score and why the others lost.">
        <Recent calls={stats.recent} />
      </Section>
    </>
  )
}

function Tiles({ total: t }) {
  const tiles = [
    { label: 'Model calls', value: num(t.calls), note: t.failed ? `${t.failed} failed` : 'none failed' },
    { label: 'Succeeded', value: pct(t.success_rate), note: t.quota_refusals ? `${t.quota_refusals} hit the free-tier limit` : 'no free-tier refusals' },
    { label: 'First choice served it', value: pct(t.first_choice_rate), note: `fallback in ${pct(t.fallback_rate)} of calls` },
    { label: 'Response time', value: ms(t.p50_ms), note: `typical (p50) · slowest 5%: ${ms(t.p95_ms)}` },
    { label: 'Tokens', value: num(t.input_tokens + t.output_tokens), note: `${num(t.input_tokens)} in · ${num(t.output_tokens)} out` },
    { label: 'At list price', value: `$${(t.usd ?? 0).toFixed(t.usd >= 1 ? 2 : 4)}`, note: t.billed_usd ? `$${t.billed_usd.toFixed(2)} billed: the paid experiment` : '$0 billed on the free tier' },
  ]
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
      {tiles.map((x) => (
        <div key={x.label} className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-3">
          <p className="text-[12px] text-ink-400">{x.label}</p>
          <p className="mt-0.5 text-[22px] font-semibold text-white tabular-nums">{x.value}</p>
          <p className="text-[11.5px] text-ink-500">{x.note}</p>
        </div>
      ))}
    </div>
  )
}

/** A thin bar with its value written beside it; the hover tip repeats the detail for pointer users. */
function Bar({ share, tip, className = '' }) {
  return (
    <div className={`group relative h-2.5 flex-1 rounded bg-white/[0.05] ${className}`}>
      <div className="h-full rounded bg-[var(--viz-1)]" style={{ width: `${Math.max(2, Math.min(100, share * 100))}%` }} />
      {tip && <span role="tooltip" className="pointer-events-none absolute bottom-full left-0 z-10 mb-1.5 hidden rounded-lg border border-white/10 bg-ink-800 px-2 py-1 text-[11.5px] whitespace-nowrap text-ink-100 shadow-lg group-hover:block">{tip}</span>}
    </div>
  )
}

function ModelBars({ models }) {
  return (
    <ul className="space-y-3">
      {models.map((m) => (
        <li key={m.model}>
          <div className="flex items-baseline justify-between gap-2 text-[13px]">
            <span className="truncate text-white" title={m.model}>{short(m.model)}</span>
            <span className="shrink-0 text-ink-300 tabular-nums">{m.calls} · {pct(m.share)}</span>
          </div>
          <div className="mt-1 flex items-center"><Bar share={m.share ?? 0} tip={`${m.model}: ${m.calls} calls, ${pct(m.success_rate)} succeeded, p50 ${ms(m.p50_ms)}`} /></div>
          <p className="mt-0.5 text-[11.5px] text-ink-500">ranked first {m.ranked_first}× · as a fallback {m.served_as_fallback}× · {pct(m.success_rate)} succeeded · p50 {ms(m.p50_ms)} · {num(m.tokens)} tokens</p>
        </li>
      ))}
    </ul>
  )
}

function PerDay({ days }) {
  const max = Math.max(1, ...days.map((d) => d.calls))
  return (
    <div>
      <div className="flex h-28 items-end gap-[2px] border-b border-white/10" role="img" aria-label={`Calls per day: ${days.map((d) => `${d.day} ${d.calls}`).join(', ')}`}>
        {days.map((d) => (
          <div key={d.day} className="group relative flex h-full flex-1 items-end justify-center">
            {d.calls > 0 ? <div className="w-full max-w-10 rounded-t bg-[var(--viz-1)]" style={{ height: `${Math.max(3, (d.calls / max) * 100)}%` }} /> : <div className="h-px w-full max-w-10 bg-white/10" />}
            <span role="tooltip" className="pointer-events-none absolute bottom-full left-1/2 z-10 mb-1 hidden -translate-x-1/2 rounded-lg border border-white/10 bg-ink-800 px-2 py-1 text-[11.5px] whitespace-nowrap text-ink-100 shadow-lg group-hover:block">
              {d.day}: {d.calls} calls, {d.ok} ok{d.fallbacks ? `, ${d.fallbacks} fell back` : ''}
            </span>
          </div>
        ))}
      </div>
      <div className="mt-1 flex justify-between text-[11.5px] text-ink-500 tabular-nums">
        <span>{days[0]?.day}</span>
        <span>most in a day: {max}</span>
        <span>{days.length > 1 ? days[days.length - 1].day : ''}</span>
      </div>
    </div>
  )
}

function TaskTable({ tasks }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-[13px]">
        <thead className="text-[12px] text-ink-500">
          <tr><th className="py-1.5 pr-3 font-medium">Feature</th><th className="pr-3 font-medium">Calls</th><th className="pr-3 font-medium">Served by</th><th className="pr-3 font-medium">Needed</th><th className="pr-3 font-medium">p50</th><th className="font-medium">Fallbacks</th></tr>
        </thead>
        <tbody className="text-ink-200">
          {tasks.map((t) => (
            <tr key={t.task} className="border-t border-white/[0.06] align-top">
              <td className="py-2 pr-3"><span className="text-white">{taskName(t.task)}</span><span className="block text-[11.5px] text-ink-500">{t.task}</span></td>
              <td className="pr-3 tabular-nums">{t.calls}</td>
              <td className="pr-3">{Object.entries(t.models).map(([m, n]) => <span key={m} className="mr-1 mb-1 inline-block rounded-full border border-white/10 px-2 py-0.5 text-[11.5px]" title={m}>{short(m)} · {n}</span>)}</td>
              <td className="pr-3 text-[12px]">{Object.keys(t.complexity).map((c) => c.toLowerCase()).join(', ')} reasoning</td>
              <td className="pr-3 tabular-nums">{ms(t.p50_ms)}</td>
              <td className="tabular-nums">{pct(t.fallback_rate)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function RuledOut({ rows, never }) {
  return (
    <>
      {rows.length ? <RuleOutList rows={rows} /> : <p className="text-[13px] text-ink-400">Nothing beyond the standing rules below: every eligible model was available for every call.</p>}
      {never.length > 0 && (
        <details className="mt-3 border-t border-white/[0.06] pt-2 text-[12.5px]">
          <summary className="cursor-pointer text-ink-400 hover:text-white">{never.length} model{never.length === 1 ? '' : 's'} never eligible for CodeLens's requests, and why</summary>
          <ul className="mt-2 space-y-1">
            {never.map((n) => (
              <li key={n.model} className="flex items-start justify-between gap-3"><span className="shrink-0 text-ink-200" title={n.model}>{short(n.model)}</span><span className="min-w-0 text-right text-ink-500">{n.reason}</span></li>
            ))}
          </ul>
        </details>
      )}
    </>
  )
}

function RuleOutList({ rows }) {
  return (
    <ul className="space-y-1.5">
      {rows.map((r) => (
        <li key={`${r.model}|${r.reason}`} className="flex items-start justify-between gap-3 text-[13px]">
          <span className="min-w-0"><span className="text-white" title={r.model}>{short(r.model)}</span> <span className="text-ink-400">{r.reason}</span></span>
          <span className="shrink-0 text-ink-400 tabular-nums">{r.times}×</span>
        </li>
      ))}
    </ul>
  )
}

function Quota({ rows }) {
  const [now] = useState(() => Date.now())
  if (!rows.length) return <p className="text-[13px] text-ink-400">Groq hasn't reported quota numbers in this window.</p>
  return (
    <ul className="grid gap-3 sm:grid-cols-2">
      {rows.map((q) => {
        const resetAt = q.resets_in_s ? new Date(q.at).getTime() + q.resets_in_s * 1000 : null
        const reset = resetAt != null && resetAt <= now // Groq's daily window has rolled over since it last reported
        const share = q.limit ? (reset ? 1 : q.remaining / q.limit) : null
        const low = share != null && share < 0.2
        return (
          <li key={q.model}>
            <div className="flex items-baseline justify-between gap-2 text-[13px]">
              <span className="truncate text-white" title={q.model}>{short(q.model)}</span>
              <span className="shrink-0 text-ink-300 tabular-nums">{num(reset ? q.limit : q.remaining)} of {num(q.limit)} left</span>
            </div>
            <div className="mt-1 flex items-center"><Bar share={share ?? 0} tip={`as of ${when(q.at)}`} /></div>
            <p className="mt-0.5 flex items-center gap-1 text-[11.5px] text-ink-500">
              {reset ? <>reset at {when(new Date(resetAt).toISOString())}: full again</> : low ? <><CircleAlert className="size-3.5 text-[var(--viz-warn)]" /> Running low: saved for the most important requests.</> : <>as of {when(q.at)}{q.resets_in_s ? ` · resets in about ${Math.ceil(q.resets_in_s / 3600)} h` : ''}</>}
            </p>
          </li>
        )
      })}
    </ul>
  )
}

function Recent({ calls }) {
  const [open, setOpen] = useState(null)
  const [all, setAll] = useState(false)
  const shown = all ? calls : calls.slice(0, 10)
  return (
    <>
    <ul className="divide-y divide-white/[0.06]">
      {shown.map((c) => (
        <li key={c.id}>
          <button type="button" aria-expanded={open === c.id} onClick={() => setOpen(open === c.id ? null : c.id)} className="flex w-full items-center gap-3 py-2.5 text-left">
            <Outcome call={c} />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[13.5px] text-white">{taskName(c.task)} <span className="text-ink-400">→ {short(c.model)}</span>{c.fallback && <span className="ml-1.5 rounded-full border border-white/10 px-1.5 py-px text-[11px] text-ink-300">fallback</span>}</span>
              <span className="block truncate text-[11.5px] text-ink-500">{when(c.at)} · {ms(c.latency_ms)} · {num((c.input_tokens || 0) + (c.output_tokens || 0))} tokens · {(c.complexity || '').toLowerCase()}</span>
            </span>
            <ChevronDown className={`size-4 shrink-0 text-ink-500 transition ${open === c.id ? 'rotate-180' : ''}`} />
          </button>
          {open === c.id && <CallDetail id={c.id} />}
        </li>
      ))}
    </ul>
    {calls.length > shown.length && <button type="button" onClick={() => setAll(true)} className="mt-2 text-[12.5px] text-ink-400 hover:text-white">Show all {calls.length}</button>}
    </>
  )
}

function Outcome({ call }) {
  if (call.outcome === 'ok') return <CircleCheck className="size-4 shrink-0 text-[var(--viz-good)]" aria-label="succeeded" />
  return <CircleX className="size-4 shrink-0 text-[var(--viz-bad)]" aria-label={call.error === 'quota' ? 'free-tier limit reached' : 'failed'} />
}

function CallDetail({ id }) {
  const [d, setD] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => void get(`/api/router/calls/${id}`).then(setD).catch((e) => setError(errorText(e))), [id])
  if (error) return <ErrorNote message={error} />
  if (!d) return <div className="py-3"><Spinner /></div>
  return <div className="pb-4"><Decision d={{ ...d, selected: d.selected ?? d.model, attempts: d.attempt_log }} /></div>
}

/** One routing decision explained: how the request was read, every eligible model's score, and every rule-out. */
function Decision({ d }) {
  const cls = d.classification || {}
  const top = Math.max(1, ...(d.candidates || []).map((c) => c.score))
  return (
    <div className="space-y-3 rounded-2xl border border-white/[0.07] bg-white/[0.02] p-3.5 text-[13px]">
      {d.reason && <p className="text-ink-200"><Sparkles className="mr-1 inline size-3.5 text-amber-300" />{d.reason}</p>}
      {cls.reasons?.length > 0 && (
        <div>
          <p className="text-[12px] font-semibold text-ink-300">How the request was read</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-ink-400">{cls.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
          <p className="mt-1 text-[12px] text-ink-500">{(cls.complexity || '').toLowerCase()} · {cls.modality} · output {cls.structured} · ~{num(cls.est_input_tokens)} input tokens · priority {cls.priority}</p>
        </div>
      )}
      {d.candidates?.length > 0 && (
        <div>
          <p className="text-[12px] font-semibold text-ink-300">Eligible models, by score</p>
          <ul className="mt-1.5 space-y-2">
            {d.candidates.map((c) => (
              <li key={c.model}>
                <div className="flex items-baseline justify-between gap-2">
                  <span className="truncate text-white" title={c.model}>{c.model === d.selected && <Check className="mr-1 inline size-3.5 text-[var(--viz-good)]" aria-label="chosen" />}{short(c.model)}{c.model === d.selected && <span className="ml-1 text-[11.5px] text-ink-400">chosen</span>}</span>
                  <span className="shrink-0 text-ink-300 tabular-nums">{c.score}</span>
                </div>
                <div className="mt-1 flex items-center"><Bar share={c.score / top} /></div>
                {c.notes?.length > 0 && <p className="mt-0.5 text-[11.5px] text-ink-500">{c.notes.join(' · ')}</p>}
              </li>
            ))}
          </ul>
        </div>
      )}
      {d.rejected?.length > 0 && (
        <div>
          <p className="text-[12px] font-semibold text-ink-300">Ruled out</p>
          <ul className="mt-1 space-y-0.5">{d.rejected.map((r) => <li key={r.model}><span className="text-ink-200" title={r.model}>{short(r.model)}</span> <span className="text-ink-500">{r.reason}</span></li>)}</ul>
        </div>
      )}
      {d.attempts?.length > 0 && (
        <p className="text-[12px] text-ink-500">Attempts: {d.attempts.map((a) => `${short(a.model)} ${a.ok ? `ok (${ms(a.ms)})` : `failed: ${a.error}`}`).join(' → ')}</p>
      )}
    </div>
  )
}

/** Dry run: which model a request like this would get right now, and why. No model is called. */
function Preview({ policy }) {
  const tasks = (policy.tasks || []).filter((t) => t.task.startsWith('codelens.'))
  const [task, setTask] = useState(tasks[0]?.task ?? 'codelens.ask')
  const [chars, setChars] = useState(SIZES[0].chars)
  const [message, setMessage] = useState('')
  const [d, setD] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  if (!policy.routed) return null
  const run = async () => {
    setBusy(true)
    setError(null)
    try {
      setD(await post('/api/router/preview', { task, input_chars: chars, message }))
    } catch (e) {
      setError(errorText(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Section title="Try it: which model would a request get?" lead="A dry run of the same rules, right now. No model is called and no quota is used.">
      <form className="grid gap-2 sm:grid-cols-[1fr_1fr_auto]" onSubmit={(e) => { e.preventDefault(); void run() }}>
        <select className={inputClass} value={task} onChange={(e) => setTask(e.target.value)} aria-label="Feature">
          {tasks.map((t) => <option key={t.task} value={t.task}>{taskName(t.task)}</option>)}
        </select>
        <select className={inputClass} value={chars} onChange={(e) => setChars(Number(e.target.value))} aria-label="Request size">
          {SIZES.map((s) => <option key={s.chars} value={s.chars}>{s.label}</option>)}
        </select>
        <button type="submit" disabled={busy} className="inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-amber-500 via-orange-500 to-rose-500 px-4 py-2 text-[13.5px] font-semibold text-on-accent disabled:opacity-50">
          <Gauge className="size-4" /> {busy ? 'Working it out…' : 'Pick a model'}
        </button>
        <input className={`${inputClass} sm:col-span-3`} value={message} maxLength={2000} onChange={(e) => setMessage(e.target.value)} placeholder="Optional: the question's wording (words like 'compare' or 'why' can raise the reasoning needed)" aria-label="Question wording" />
      </form>
      <ErrorNote message={error} />
      {d && <div className="mt-3">{d.selected ? <Decision d={d} /> : <p className="text-[13px] text-ink-300"><CircleAlert className="mr-1 inline size-4 text-[var(--viz-warn)]" />No free-tier model can serve this request right now.</p>}</div>}
    </Section>
  )
}

// Why a model can't be chosen, most decisive reason first: gone from Groq, never checked, sales-only, specialised.
function notChosen(m) {
  if (m.listed === false) return 'No longer offered by Groq'
  if (m.known === false) return 'Not checked: capabilities unknown'
  if (m.free_tier !== true) return 'Sales-only, not on the free tier'
  if (!m.general_purpose) return `Only for ${(m.roles || []).join(', ')}`
  return m.availability
}

// The little paid experiment (api: paid.py): Claude as overflow when the free tier runs out, within a monthly cap.
function PaidExperiment({ paid }) {
  if (!paid) return null
  const share = paid.cap_usd ? Math.min(1, paid.usd / paid.cap_usd) : 0
  const models = Object.entries(paid.models || {}).sort((a, b) => b[1].calls - a[1].calls)
  return (
    <Section title="A little paid experiment" lead="When the free models run out of breath, Claude steps in, paid for out of pocket until CodeLens can pay its own way.">
      <p className="flex items-center gap-1.5 text-[13px] text-ink-200">
        {paid.on
          ? <><FlaskConical className="size-4 text-[var(--viz-good)]" aria-hidden="true" /> On standby: only when Groq's free tier says "come back later".</>
          : <><Coffee className="size-4 text-ink-400" aria-hidden="true" /> Off: {paid.has_key ? 'the budget is set to $0.' : 'no Anthropic key on this server yet, so Claude is still on the bench.'}</>}
      </p>
      <div className="mt-3 grid gap-4 lg:grid-cols-2">
        <div>
          <div className="flex items-baseline justify-between gap-2 text-[13px]">
            <span className="text-white">This month</span>
            <span className="text-ink-300 tabular-nums">${(paid.usd ?? 0).toFixed(2)} of ${(paid.cap_usd ?? 0).toFixed(2)}</span>
          </div>
          <div className="mt-1 flex items-center"><Bar share={share} tip={`${num(paid.calls)} calls this month`} /></div>
          <p className="mt-1 text-[12px] text-ink-500">
            {paid.calls ? `${num(paid.calls)} ${paid.calls === 1 ? 'call' : 'calls'} served` : 'No calls yet: the free tier has kept up so far'}
            {models.length ? ` · ${models.map(([m, x]) => `${short(m)} ${x.calls}`).join(' · ')}` : ''}
            {paid.over_budget ? ` · the budget said no ${num(paid.over_budget)}×` : ''}
            {paid.errors ? ` · Claude failed ${num(paid.errors)}× (those visitors got the countdown)` : ''}
          </p>
        </div>
        <div>
          <p className="text-[13px] text-white">Which Claude: picked by the repository</p>
          <ul className="mt-1 space-y-1 text-[12.5px]">
            {(paid.rule || []).map((r) => (
              <li key={r.model} className="flex justify-between gap-3"><span className="shrink-0 text-ink-200">{r.name}</span><span className="min-w-0 text-right text-ink-400">{r.when}</span></li>
            ))}
          </ul>
        </div>
      </div>
      <p className="mt-3 text-[12px] text-ink-500">Once the ${(paid.cap_usd ?? 0).toFixed(0)} is spent, Claude clocks out until next month and you get the usual countdown. Priced at Anthropic's list prices, metered per call. No investors were harmed in this experiment.</p>
    </Section>
  )
}

function Models({ policy }) {
  if (!policy.routed) return <Card><p className="text-[13.5px] text-ink-300">This server isn't using the router (its AI provider is {policy.provider}).</p></Card>
  const chat = (policy.models || []).filter((m) => m.endpoint === 'chat' || m.endpoint == null)
  const eligible = (m) => m.free_tier === true && m.available && m.general_purpose
  const rows = [...chat].sort((a, b) => eligible(b) - eligible(a) || b.tier - a.tier)
  return (
    <Section title="The models it can choose from" lead={`Groq's chat models, from a registry checked against Groq's documentation. The safe default is ${short(policy.safe_default)}.`}>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-[13px]">
          <thead className="text-[12px] text-ink-500">
            <tr><th className="py-1.5 pr-3 font-medium">Model</th><th className="pr-3 font-medium">Can be chosen?</th><th className="pr-3 font-medium">Reasoning level</th><th className="pr-3 font-medium">Context</th><th className="font-medium">Stage</th></tr>
          </thead>
          <tbody className="text-ink-200">
            {rows.map((m) => (
              <tr key={m.id} className="border-t border-white/[0.06] align-top">
                <td className="py-2 pr-3 text-white">{m.id}</td>
                <td className="pr-3">
                  {eligible(m) ? <span className="inline-flex items-center gap-1"><CircleCheck className="size-3.5 text-[var(--viz-good)]" /> Yes</span>
                    : <span className="inline-flex items-start gap-1 text-ink-400"><CircleX className="mt-0.5 size-3.5 shrink-0 text-ink-500" /> {notChosen(m)}</span>}
                </td>
                <td className="pr-3 tabular-nums">{m.tier ? `${m.tier} of 4` : '—'}</td>
                <td className="pr-3 tabular-nums">{m.context_window ? `${Math.round(m.context_window / 1024)}k` : '—'}</td>
                <td>{m.stage}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-[12px] text-ink-500">Minimum reasoning level per task: simple 1, standard 2, complex 3, advanced 4. A complex request is never handed to a weaker model, even as a fallback.</p>
    </Section>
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

export const __test__ = { Stats, Decision, Preview, Models, Tiles, PaidExperiment, notChosen, fillDays }
