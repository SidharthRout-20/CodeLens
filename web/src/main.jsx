import '@fontsource-variable/inter'
import { ShellProvider } from '@appcore/web/ui'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import CodeLensApp from './codelens/CodeLensApp'
import './styles/app.css'

// The page's routes live under /codelens (the same file serves the portfolio site), so the bare address goes there.
if (!window.location.pathname.startsWith('/codelens')) window.history.replaceState(null, '', '/codelens')

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <ShellProvider>
      <CodeLensApp />
    </ShellProvider>
  </StrictMode>,
)
