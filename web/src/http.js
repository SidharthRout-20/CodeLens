/** CodeLens's HTTP client: @appcore/web's helpers bound to this site's own /api (served by api/index.py). */
import { createClient, failure } from '@appcore/web/http'
import { identityHeaders } from '@appcore/web/identity'
import { createSSEParser } from '@appcore/web/sse'

export { ApiError, download, errorText, sessionError } from '@appcore/web/http'

// A private pack opens with its key: the owner's share link carries it after a # (never sent to a server), and this
// browser keeps it, per pack, so a refresh or a later visit still opens it.
const PACK_KEY = 'codelens-pack-key:'
export function packKey(id) {
  try {
    return localStorage.getItem(PACK_KEY + id) || ''
  } catch {
    return ''
  }
}
export function keepPackKey(id, key) {
  try {
    localStorage.setItem(PACK_KEY + id, key)
  } catch {
    /* storage blocked: the key works for this page only */
  }
}
/** The key for the pack this page shows, if this browser has one. */
function packKeyHeader() {
  const id = typeof location === 'undefined' ? null : location.pathname.match(/^\/codelens\/([0-9a-f]{12})(?:\/|$)/)?.[1]
  const key = id && packKey(id)
  return key ? { 'X-Pack-Key': key } : {}
}

// Every call says who is calling (this browser, or the signed-in account), so each person's repositories stay theirs.
const headers = async () => ({ ...(await identityHeaders()), ...packKeyHeader() })
export const { http, get, post, put, patch, del, streamPost } = createClient('', { headers })

/** POST raw bytes (a zip) and read the Server-Sent Events that come back, like streamPost. */
export async function uploadStream(path, bytes, onEvent) {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/zip', Accept: 'text/event-stream', ...(await headers()) },
    body: bytes,
  })
  if (!res.ok || !res.body) throw await failure(res)
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  const feed = createSSEParser(onEvent)
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    feed(value)
  }
}
