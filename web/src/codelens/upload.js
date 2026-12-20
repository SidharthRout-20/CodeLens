/**
 * A private repository, uploaded as a zip. The online version takes one request of at most ~4 MB (Vercel's limit is
 * 4.5 MB), so the browser keeps only what CodeLens reads, by the server's own rules (GET /api/code/upload/rules):
 *
 *   - code, docs and config files CodeLens indexes, whole;
 *   - the few small files the hand-over checks read whole (.env.example, CODEOWNERS, Dockerfile, requirements…);
 *   - every other path as an empty entry, so the checks still see that tests, CI or a lockfile exist.
 *
 * Everything else (images, builds, node_modules, .git) never leaves the computer. Files keep their paths under one
 * "upload/" folder, the shape of a GitHub archive (the server drops the first folder of every path).
 */
import { unzipSync, zipSync } from 'fflate'

const extOf = (path) => {
  const base = path.slice(path.lastIndexOf('/') + 1)
  const dot = base.lastIndexOf('.')
  return dot > 0 ? base.slice(dot).toLowerCase() : '' // like Python's Path.suffix: ".env" has none
}

/** The folder every file sits in ("repo-main/"), or "" when they don't share one. */
export function sharedRoot(names) {
  const first = names[0]?.split('/')[0]
  if (!first || names.some((n) => !n.startsWith(`${first}/`))) return ''
  return `${first}/`
}

/** What to send for each path: 'whole', 'name' (an empty entry) or nothing (left out). */
export function planFor(path, size, rules) {
  const parts = path.split('/')
  const dirs = parts.slice(0, -1)
  if (!path || dirs.some((p) => rules.skipParts.has(p))) return null
  if (rules.meta.test(path) && size <= rules.max_meta_kb * 1024) return 'whole'
  const indexed = !dirs.some((p) => rules.skipDirs.has(p) || (p.startsWith('.') && p !== '.github'))
  const code = rules.codeExt.has(extOf(path)) && !rules.skipFiles.test(path)
  if (indexed && code) return size <= rules.max_file_kb * 1024 ? 'whole' : null // an empty stand-in would read as empty code
  return 'name'
}

/** The server's rules, ready to test paths against. */
export function compileRules(raw) {
  return {
    ...raw,
    codeExt: new Set(raw.code_ext),
    skipDirs: new Set(raw.skip_dirs),
    skipParts: new Set(raw.skip_parts),
    skipFiles: new RegExp(raw.skip_files),
    meta: new RegExp(raw.meta_file, 'i'),
  }
}

/**
 * The trimmed zip, from the bytes of the one the person chose. Only the kept files are decompressed.
 * → { bytes, kept, named, size } (kept: files sent whole; named: paths sent as names only).
 */
export function trimZip(data, rules) {
  const seen = []
  unzipSync(data, { filter: (f) => { if (!f.name.endsWith('/')) seen.push({ name: f.name, size: f.originalSize }); return false } })
  const root = sharedRoot(seen.map((f) => f.name))
  const plan = new Map()
  let named = 0
  for (const { name, size } of seen) {
    const path = name.slice(root.length)
    const how = planFor(path, size, rules)
    if (how === 'name' && named >= rules.max_paths) continue
    if (how) plan.set(name, how)
    if (how === 'name') named += 1
  }
  const whole = unzipSync(data, { filter: (f) => plan.get(f.name) === 'whole' })
  const out = {}
  for (const [name, how] of plan) out[`upload/${name.slice(root.length)}`] = how === 'whole' ? whole[name] : new Uint8Array(0)
  const bytes = zipSync(out, { level: 6 })
  return { bytes, kept: plan.size - named, named, size: bytes.length }
}

/** A name for the pack from the zip's file name: "payments-main.zip" → "payments-main". */
export const nameFromFile = (filename) =>
  filename.replace(/\.zip$/i, '').replace(/[^\w.-]+/g, '-').replace(/^[^A-Za-z0-9]+/, '').slice(0, 100) || 'repository'
