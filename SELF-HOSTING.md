# CodeLens for private code

CodeLens reads public GitHub repositories from a link. For private code there are three ways in. Choose by how far
the code may travel.

| | Upload a zip | Sign in with GitHub | Run it in your company |
|---|---|---|---|
| Where | the hosted app | the hosted app | your servers |
| Setup | none | none for users; the site owner registers a GitHub App once | Docker, about 15 minutes |
| What leaves your computer | the code files CodeLens reads | the repositories you choose on GitHub | nothing, with your own model |
| Size | up to 4 MB once trimmed to code | 40 MB archive | up to 40 MB per upload; you set the limits |
| Who can open the pack | you, and people you share its link with | you, and people you share its link with | whoever can reach your install |

All three make a **private pack**:

- It is never reused for anyone else.
- It never shows up for other visitors, and it is never looked up as an example.
- It opens only for the browser or account that made it, or for someone holding its share link. The link carries a
  key after `#`, which browsers never send to a server.
- Its owner can delete it, with its stored code, from the pack page. A pack nobody opens for 30 days is deleted.

On the hosted app, code is stored in CodeLens's database (Neon Postgres) for search. To write the pack and answer
questions, it is also sent to the AI model provider: Groq, and Anthropic only if the paid lane is switched on. If
your code must not leave your network, run CodeLens yourself with Ollama.

## 1. Upload a zip

On the start page, choose **Upload a .zip**. GitHub's **Code → Download ZIP** works, and so does
`git archive --format=zip -o repo.zip HEAD`.

Before anything is sent, the browser trims the zip by the same rules the server reads by (`GET
/api/code/upload/rules`):

- It sends whole the code, docs and config files CodeLens indexes, plus small files like `.env.example`,
  `CODEOWNERS` and `Dockerfile`.
- It sends only the names of other files, so the hand-over checks still see tests, CI and lockfiles.
- It leaves out images, builds, `node_modules` and `.git` entirely.

If a repository is still over 4 MB once trimmed, zip one service or folder at a time, or self-host.

## 2. Sign in with GitHub

The person chooses on GitHub which repositories CodeLens may read, and the access is read-only. The sign-in lasts 8
hours. Its token is kept only in an encrypted cookie that page scripts can't read, so CodeLens's database never
stores it. Signing out revokes the token at GitHub.

### Switching it on (the site owner, once)

1. On GitHub, open **Settings → Developer settings → GitHub Apps → New GitHub App** and fill it in as follows.
   - **GitHub App name**: for example `CodeLens Reader`. Its URL slug is what you set below.
   - **Homepage URL**: the app's address, for example `https://codelens-one-tawny.vercel.app`.
   - **Callback URL**: `https://<your address>/api/code/github/callback`.
   - **Expire user authorization tokens**: on.
   - **Request user authorization (OAuth) during installation**: off.
   - **Setup URL**: `https://<your address>/codelens/github`, with **Redirect on update** on.
   - **Webhook → Active**: off.
   - **Repository permissions → Contents**: Read-only. Metadata is set to Read-only on its own. Nothing else.
   - **Where can this GitHub App be installed?**: Any account.
2. Create the app, then generate a **client secret** on its page.
3. Set three environment variables where the API runs: in Vercel, **Settings → Environment Variables**, Production;
   self-hosted, in `deploy/codelens.env`. Then redeploy.
   - `CODELENS_GITHUB_APP_SLUG`: the app's URL slug, the part after `github.com/apps/`.
   - `CODELENS_GITHUB_CLIENT_ID`: the app's client ID.
   - `CODELENS_GITHUB_CLIENT_SECRET`: the client secret.

Until all three are set, the start page shows "GitHub sign-in · soon" and the `/api/code/github/*` endpoints answer
404.

## 3. Run it in your company

You need Docker with Compose, and about 2 GB of disk.

```sh
git clone --recurse-submodules https://github.com/SidharthRout-20/CodeLens.git
cd CodeLens
cp deploy/codelens.env.example deploy/codelens.env    # choose the model, set the address
docker compose up -d --build                           # http://localhost:8080
```

What runs:

- **web**: nginx with the built app. It forwards `/api` to the API and streams progress.
- **api**: the FastAPI service. Its indexes, SQLite files and the embedding model sit in the `codelens-data` volume.
  The embedding model is fetched at build time, so the running server needs no internet access for it.
- **ollama** (optional, `--profile ollama`): a model on your own hardware.

### Keeping the code inside your network

Set `LLM_PROVIDER=ollama`, `OLLAMA_BASE_URL=http://ollama:11434` and `OLLAMA_MODEL` in `deploy/codelens.env`. Then
start the stack with `docker compose --profile ollama up -d --build` and pull the model once:
`docker compose exec ollama ollama pull <model>`.

The pack is written as JSON, so pick a model that follows instructions well. Bigger models write better packs, and a
GPU makes them much faster. Search embeddings always run locally (ONNX, no GPU needed).

### Settings

| Variable | Self-hosted default | What it does |
|---|---|---|
| `LLM_PROVIDER` | `groq` | `groq`, `ollama` or `anthropic`: the model that writes packs and answers. |
| `FRONTEND_URL` | `http://localhost:8080` | The address people open. |
| `ENVIRONMENT` | `development` | Set `production` once served over HTTPS: secure cookies, API docs hidden. |
| `DATABASE_URL` | unset (SQLite in the volume) | A shared Postgres, if you'd rather. |
| `CODELENS_DAILY_INDEXES` / `CODELENS_MONTHLY_INDEXES` | 1000 / 100000 | New repositories read per day and per month. |
| `CODELENS_UPLOAD_MB` | 40 | The largest trimmed zip the API takes (40 at most). |
| `CODELENS_MAX_CHUNKS` | 1500 | Pieces of code indexed per repository. Higher searches more of a big repository. |
| `CODELENS_GITHUB_*` | unset | GitHub sign-in, as in section 2, with your own GitHub App. |

Put your company's HTTPS and single sign-on in front of port 8080, for example a reverse proxy or an internal load
balancer. CodeLens doesn't add a login of its own to a self-hosted install.

To upgrade, run `git pull --recurse-submodules && docker compose up -d --build`. Data stays in the volumes.

> These Docker files haven't been built in CI yet. If a build fails on your machine, please open an issue with the
> error.
