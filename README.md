# CodeLens

Onboard onto any codebase in a week, without waiting for KT sessions.

Paste a public GitHub repository. CodeLens reads the code and gives you an onboarding pack: what the project does,
how it fits together, what to read first, a plan for your first week, a hand-over readiness check, and answers to
any question with the exact files and lines.

**Private code** comes in three ways: upload a zip, sign in with GitHub and choose repositories, or run CodeLens inside
your company (Docker, with your own model if the code must not leave your network). A private pack is never reused
for anyone else and opens only for its owner or someone they share its link with. See
[SELF-HOSTING.md](SELF-HOSTING.md).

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

**The router, in the open.** Each model call is kept in CodeLens's database with the reason its model was chosen:
how the request was classified, every eligible model's score, every model ruled out and why, and each attempt
(`api/src/codelens/routerlog.py`, metadata only, 30 days). `/codelens/router` shows it: success, first-choice and
fallback rates, latency, tokens, model share, rule-out reasons, quota left, each decision, and a dry run that says
which model a request would get. The module imports nothing from CodeLens, so it can move into a shared router
service or MCP server.

**The hand-over document** prints (or saves as PDF) as a formal knowledge-transfer document: cover and document
control (ID, version, status, revision history, distribution), contents, numbered sections, risk and action
registers, tables for the outgoing owner to fill in and a sign-off block, on A4 with a running header and
"Page X of Y". The Markdown version carries the same details for wikis.

Limits, sized for a Vercel Hobby function (300 s, one vCPU, 4 Active CPU-hours a month):

| Setting | Default | Why |
|---|---|---|
| `CODELENS_MAX_CHUNKS` | 300 | Indexing finishes in about 2 minutes. A bigger repository keeps each file's first piece it can and says how much is searchable. |
| `CODELENS_MONTHLY_INDEXES` | 60 | At most about 2 CPU-hours a month. Past it, CodeLens says when indexing reopens; indexed repositories keep working. |
| Archive size | 40 MB | Read in memory. |
| Uploaded zip | 4 MB once trimmed (`CODELENS_UPLOAD_MB`) | Vercel takes at most 4.5 MB per request; the browser sends only the files CodeLens reads. |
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
