import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'

const here = (p) => fileURLToPath(new URL(p, import.meta.url))

// The shared core (core/web-core, a pinned submodule) is used straight from source. `dedupe` makes its imports of
// React and friends resolve to this app's single copy in node_modules. In development, /api goes to the local API
// (api/: uvicorn codelens.main:create_app --factory --port 8200); deployed, the same address serves it (api/index.py).
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@appcore/web': here('../core/web-core/src') },
    dedupe: ['react', 'react-dom', 'lucide-react', 'motion', 'react-markdown', 'remark-gfm', '@fontsource-variable/inter', '@neon/auth'],
  },
  server: { port: 5176, fs: { allow: [here('..')] }, proxy: { '/api': 'http://127.0.0.1:8200' } },
  build: { sourcemap: false },
  test: { environment: 'node' },
})
