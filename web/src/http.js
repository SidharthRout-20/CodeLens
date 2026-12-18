/** CodeLens's HTTP client: @appcore/web's helpers bound to this site's own /api (served by api/index.py). */
import { createClient } from '@appcore/web/http'
import { identityHeaders } from '@appcore/web/identity'

export { ApiError, download, errorText, sessionError } from '@appcore/web/http'
// Every call says who is calling (this browser, or the signed-in account), so each person's repositories stay theirs.
export const { http, get, post, put, patch, del, streamPost } = createClient('', { headers: identityHeaders })
