/** Days on a chart: the whole window, so bars keep their place on the timeline. */

/** Every day of the window, quiet ones as zero, so the bars keep their place on the timeline (days are UTC). */
export function fillDays(rows, span, blank = { calls: 0, ok: 0, fallbacks: 0 }) {
  const n = Math.max(1, Math.min(90, Number(span) || rows.length || 1))
  const byDay = new Map(rows.map((r) => [r.day, r]))
  const last = rows.length ? new Date(`${rows.at(-1).day}T00:00:00Z`) : new Date()
  const end = Math.max(Date.UTC(last.getUTCFullYear(), last.getUTCMonth(), last.getUTCDate()), Date.UTC(new Date().getUTCFullYear(), new Date().getUTCMonth(), new Date().getUTCDate()))
  return Array.from({ length: n }, (_, i) => {
    const day = new Date(end - (n - 1 - i) * 86400000).toISOString().slice(0, 10)
    return byDay.get(day) ?? { day, ...blank }
  })
}

