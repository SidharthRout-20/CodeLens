import { strToU8, unzipSync, zipSync } from 'fflate'
import { describe, expect, it } from 'vitest'
import { compileRules, nameFromFile, sharedRoot, trimZip } from './upload'

// The shape GET /api/code/upload/rules returns (a subset of the real lists).
const rules = compileRules({
  max_upload_mb: 4,
  code_ext: ['.py', '.ts', '.md', '.json'],
  skip_dirs: ['node_modules', 'dist', 'coverage', '.git'],
  skip_parts: ['node_modules', '.git', 'dist'],
  skip_files: '(package-lock\\.json|yarn\\.lock|\\.min\\.(js|css)|\\.map)$',
  meta_file: '^(\\.env\\.(example|sample)|dockerfile|makefile)$|(^|/)requirements[\\w.-]*\\.txt$',
  max_file_kb: 1,
  max_meta_kb: 1,
  max_paths: 100,
})

const archive = (files) => zipSync(Object.fromEntries(Object.entries(files).map(([k, v]) => [k, typeof v === 'string' ? strToU8(v) : v])))

describe('trimZip', () => {
  it('keeps code whole, names the rest, and leaves out builds, dependencies and big files', () => {
    const big = 'x'.repeat(2048)
    const { bytes, kept, named } = trimZip(archive({
      'payments-main/README.md': '# Payments',
      'payments-main/app/main.py': 'print(1)',
      'payments-main/Dockerfile': 'FROM python',
      'payments-main/.env.example': 'DB_URL=',
      'payments-main/package-lock.json': '{}',
      'payments-main/logo.png': new Uint8Array([137, 80, 78, 71, 0, 0]),
      'payments-main/.circleci/config.yml': 'jobs:',
      'payments-main/app/huge.py': big,
      'payments-main/node_modules/x/index.js': 'nope',
      'payments-main/dist/app.js': 'nope',
      'payments-main/coverage/lcov.json': '{}',
    }), rules)
    const out = unzipSync(bytes)
    const text = (k) => new TextDecoder().decode(out[k])
    expect(Object.keys(out).sort()).toEqual([
      'upload/.circleci/config.yml', 'upload/.env.example', 'upload/Dockerfile', 'upload/README.md',
      'upload/app/main.py', 'upload/coverage/lcov.json', 'upload/logo.png', 'upload/package-lock.json',
    ])
    expect(text('upload/app/main.py')).toBe('print(1)')
    expect(text('upload/Dockerfile')).toBe('FROM python') // the hand-over checks read it
    expect(out['upload/logo.png'].length).toBe(0) // its name only: the image never leaves the computer
    expect(out['upload/package-lock.json'].length).toBe(0) // a lockfile exists; its contents aren't needed
    expect(out['upload/coverage/lcov.json'].length).toBe(0)
    expect(kept).toBe(4)
    expect(named).toBe(4)
  })

  it('works on a zip without a top folder', () => {
    const { bytes } = trimZip(archive({ 'README.md': '# A', 'src/a.ts': 'export {}' }), rules)
    expect(Object.keys(unzipSync(bytes)).sort()).toEqual(['upload/README.md', 'upload/src/a.ts'])
  })
})

describe('helpers', () => {
  it('finds a shared top folder only when every file has it', () => {
    expect(sharedRoot(['r/a.py', 'r/b/c.py'])).toBe('r/')
    expect(sharedRoot(['r/a.py', 'README.md'])).toBe('')
  })
  it('names a pack from its zip', () => {
    expect(nameFromFile('payments-main.zip')).toBe('payments-main')
    expect(nameFromFile('My Repo (1).ZIP')).toBe('My-Repo-1-')
    expect(nameFromFile('.zip')).toBe('repository')
  })
})
