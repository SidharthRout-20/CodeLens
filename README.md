# CodeLens

Onboard onto any codebase in a week, without waiting for KT sessions.

Paste a public GitHub repository. CodeLens reads the code and gives you an onboarding pack: what the project does,
how it fits together, what to read first, a plan for your first week, a hand-over readiness check, and answers to
any question with the exact files and lines.

## How it works

```
download   the repository's zip over HTTPS (size-capped, read in memory: no extraction)
filter     text source files only; vendored and build folders skipped; source code ranked before tests and docs
chunk      Python by ast (functions and classes with exact lines); other languages at symbol boundaries
embed      local FastEmbed (bge-small-en-v1.5, ONNX: no API, no GPU) + BM25, fused with Reciprocal Rank Fusion
graph      import edges between files (Python, JS/TS, Go, Java/Kotlin)
```

The onboarding pack and answers come from an LLM through the shared core's router (Groq's free tier by default).
Every file path the LLM mentions is checked against the index; invented paths are dropped. The readiness report
and the hand-over document are deterministic: they state only what the code shows.

Limits, sized for a Vercel Hobby function (300 s, one vCPU, 4 Active CPU-hours a month):

| Setting | Default | Why |
|---|---|---|
| `CODELENS_MAX_CHUNKS` | 300 | Indexing finishes in about 2 minutes. A bigger repository keeps each file's first piece it can and says how much is searchable. |
| `CODELENS_MONTHLY_INDEXES` | 60 | At most about 2 CPU-hours a month. Past it, CodeLens says when indexing reopens; indexed repositories keep working. |
| Archive size | 40 MB | Read in memory. |
| Index kept | 30 days after last opened | The free database is small. |

## Layout

```
api/     the FastAPI service (src/codelens) and its tests
web/     the React app, and web/api/index.py: the API served from the same Vercel project
core/    the shared core (BackendCodeHub), a pinned git submodule: py-core (settings, storage, LLM router,
         security) and web-core (UI kit, router, HTTP client, identity)
```

## Run it locally

```sh
git clone --recurse-submodules https://github.com/SidharthRout-20/CodeLens.git
cd CodeLens

# API (Python 3.12+), on http://127.0.0.1:8200
cd api
python -m venv .venv && .venv/Scripts/activate      # macOS / Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env                                 # add GROQ_API_KEY for the pack and answers
uvicorn codelens.main:create_app --factory --port 8200

# Web, on http://localhost:5176 (sends /api to the API above)
cd ../web
npm ci
npm run dev
```

The first index downloads the embedding model (about 130 MB) into `api/data/models`.

## Checks

```sh
cd api && ruff check . && ruff format --check . && pytest
cd web && npm run lint && npm test && npm run build
```

CI runs the same on every push and pull request.

## Deploy (Vercel)

One project with its root directory set to `web/`: the static site, plus `web/api/index.py` as the API function
(`vercel.json` routes `/api/*` to it). Set `GROQ_API_KEY` and `DATABASE_URL` in the project's environment variables.
Each identity (a browser's random `X-Visitor` token, or a signed-in account) sees only its own repository list;
a repository's page opens for anyone with its link.

CodeLens also runs inside the portfolio site (github.com/SidharthRout-20/AI-FullStack-Developer-Portfolio) at
`/codelens`, from the same `codelens` database schema.
