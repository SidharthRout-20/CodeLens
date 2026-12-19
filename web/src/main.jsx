import '@fontsource-variable/inter'
import { ShellProvider } from '@appcore/web/ui'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import CodeLensApp from './codelens/CodeLensApp'
import { startVisit } from './codelens/steps'
import './styles/app.css'

// The page's routes live under /codelens (the same file serves the portfolio site), so the bare address goes there.
// The query and hash stay: a tagged link (?ref=linkedin) to the bare address still says where the visit came from.
if (!window.location.pathname.startsWith('/codelens')) window.history.replaceState(null, '', `/codelens${window.location.search}${window.location.hash}`)
// The launch funnel starts before anything renders, so every screen's first step counts (steps.js: nothing personal).
startVisit()

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <ShellProvider>
      <CodeLensApp />
    </ShellProvider>
  </StrictMode>,
)
