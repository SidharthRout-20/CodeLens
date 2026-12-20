"""Private repositories through GitHub sign-in (a GitHub App the person chooses repositories for).

How it works:

1. "Sign in with GitHub" goes to GitHub's authorize page (/github/start) and comes back to /github/callback with a
   one-time code, which becomes a user access token. That token can read only the repositories the person installed
   the app on, and only what the app may read (repository contents, read-only), and it expires after 8 hours.
2. The token lives in one cookie: encrypted with a key derived from the app's client secret, HttpOnly (page scripts
   can't read it), sent only to /api/code/github/*. Nothing about it is stored on the server.
3. /github/repos lists the repositories the person granted; /github/index reads one into a private pack (service.py:
   never reused, opened only by its owner or someone they share its link with).

Off unless CODELENS_GITHUB_APP_SLUG, CODELENS_GITHUB_CLIENT_ID and CODELENS_GITHUB_CLIENT_SECRET are set (the app's
settings are in SELF-HOSTING.md). Sign-out deletes the cookie and revokes the token at GitHub.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import re
import secrets
from collections.abc import AsyncIterator, Callable
from typing import Annotated, Any
from urllib.parse import urlencode, urlsplit

import httpx
import nacl.exceptions
import nacl.secret
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from appcore.security import limiter
from codelens.identity import tenant
from codelens.service import MAX_ZIP_MB, CodeService, get_code, indexing

COOKIE = "codelens_gh"
STATE_COOKIE = "codelens_gh_state"
COOKIE_PATH = "/api/code/github"
API = "https://api.github.com"
FULL_NAME = re.compile(r"^[A-Za-z0-9][\w.-]{0,38}/[\w.-]{1,100}$")
BRANCH = re.compile(r"^[\w./-]{1,100}$")
MAX_INSTALLATIONS = 10
PAGE = 100

router = APIRouter(prefix="/api/code/github", tags=["codelens-github"])


def config() -> dict[str, str] | None:
    """The GitHub App's settings, or None when sign-in is off."""
    keys = {"slug": "CODELENS_GITHUB_APP_SLUG", "client_id": "CODELENS_GITHUB_CLIENT_ID",
            "client_secret": "CODELENS_GITHUB_CLIENT_SECRET"}  # fmt: skip
    values = {k: os.environ.get(v, "").strip() for k, v in keys.items()}
    return values if all(values.values()) else None


def _box(cfg: dict[str, str]) -> nacl.secret.SecretBox:
    return nacl.secret.SecretBox(hashlib.sha256(b"codelens-github-cookie|" + cfg["client_secret"].encode()).digest())


def seal(cfg: dict[str, str], token: str) -> str:
    return base64.urlsafe_b64encode(bytes(_box(cfg).encrypt(token.encode()))).decode()


def unseal(cfg: dict[str, str], value: str | None) -> str | None:
    if not value:
        return None
    try:
        return _box(cfg).decrypt(base64.urlsafe_b64decode(value.encode())).decode()
    except (ValueError, nacl.exceptions.CryptoError):
        return None


def http_client(request: Request) -> httpx.AsyncClient:
    """GitHub's API client (tests put a fake transport on app.state.github_transport)."""
    transport = getattr(request.app.state, "github_transport", None)
    return httpx.AsyncClient(timeout=60, follow_redirects=False, transport=transport)


def _secure(request: Request) -> bool:
    return bool(request.app.state.settings.is_production)


def _enabled() -> dict[str, str]:
    cfg = config()
    if cfg is None:
        raise HTTPException(404, "GitHub sign-in isn't switched on here.")
    return cfg


def _token(request: Request, cfg: dict[str, str]) -> str:
    token = unseal(cfg, request.cookies.get(COOKIE))
    if not token:
        raise HTTPException(401, "Sign in with GitHub first.")
    return token


@router.get("/options")
def options(request: Request) -> dict[str, Any]:
    """Whether GitHub sign-in is on here, and whether this browser is signed in."""
    cfg = config()
    return {"enabled": cfg is not None, "connected": bool(cfg and unseal(cfg, request.cookies.get(COOKIE)))}


@router.get("/start")
def start(request: Request) -> RedirectResponse:
    """Off to GitHub's authorize page, with a one-time state that the callback checks (no forged sign-ins)."""
    cfg = _enabled()
    state = secrets.token_urlsafe(24)
    # No redirect_uri: GitHub returns to the app's one callback URL (behind Vercel's proxy, the request's own address
    # can't be trusted to match it).
    query = urlencode({"client_id": cfg["client_id"], "state": state})
    res = RedirectResponse(f"https://github.com/login/oauth/authorize?{query}", status_code=302)
    res.set_cookie(STATE_COOKIE, state, max_age=600, path=COOKIE_PATH, httponly=True, secure=_secure(request),
                   samesite="lax")  # fmt: skip
    return res


@router.get("/callback")
async def callback(request: Request, code: str = "", state: str = "") -> RedirectResponse:
    """Back from GitHub: check the state, swap the code for a token, keep it in the encrypted cookie."""
    cfg = _enabled()
    expected = request.cookies.get(STATE_COOKIE) or ""
    if not code or not state or not secrets.compare_digest(state.encode(), expected.encode()):
        return _back("signin-expired")
    async with http_client(request) as client:
        r = await client.post(
            "https://github.com/login/oauth/access_token",
            data={"client_id": cfg["client_id"], "client_secret": cfg["client_secret"], "code": code},
            headers={"Accept": "application/json"},
        )
    body = r.json() if r.status_code == 200 else {}
    token = body.get("access_token")
    if not token:
        return _back("signin-failed")
    res = _back(None)
    res.set_cookie(COOKIE, seal(cfg, token), max_age=int(body.get("expires_in") or 8 * 3600), path=COOKIE_PATH,
                   httponly=True, secure=_secure(request), samesite="lax")  # fmt: skip
    res.delete_cookie(STATE_COOKIE, path=COOKIE_PATH)
    return res


def _back(problem: str | None) -> RedirectResponse:
    return RedirectResponse("/codelens/github" + (f"?problem={problem}" if problem else ""), status_code=302)


@router.post("/signout", status_code=204)
async def signout(request: Request) -> Response:
    """Forget the token here and revoke it at GitHub (best effort: the cookie goes either way)."""
    cfg = _enabled()
    token = unseal(cfg, request.cookies.get(COOKIE))
    if token:
        try:
            async with http_client(request) as client:
                await client.request("DELETE", f"{API}/applications/{cfg['client_id']}/token",
                                     auth=(cfg["client_id"], cfg["client_secret"]), json={"access_token": token})  # fmt: skip
        except httpx.HTTPError:
            pass
    res = Response(status_code=204)
    res.delete_cookie(COOKIE, path=COOKIE_PATH)
    return res


def _gh_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "CodeLens",
            "X-GitHub-Api-Version": "2022-11-28"}  # fmt: skip


@router.get("/repos")
@limiter.limit("20/minute")
async def repos(request: Request) -> dict[str, Any]:
    """The repositories this person let CodeLens read (every installation of the app they can see)."""
    cfg = _enabled()
    token = _token(request, cfg)
    out: list[dict[str, Any]] = []
    async with http_client(request) as client:
        r = await client.get(f"{API}/user/installations", params={"per_page": PAGE}, headers=_gh_headers(token))
        if r.status_code == 401:
            raise HTTPException(401, "Your GitHub sign-in has expired. Sign in again.")
        if r.status_code != 200:
            raise HTTPException(502, f"GitHub returned {r.status_code}.")
        installs = r.json().get("installations", [])[:MAX_INSTALLATIONS]
        pages = await asyncio.gather(*(
            client.get(f"{API}/user/installations/{i['id']}/repositories", params={"per_page": PAGE},
                       headers=_gh_headers(token))
            for i in installs
        ))  # fmt: skip
    for page in pages:
        if page.status_code != 200:
            continue
        for repo in page.json().get("repositories", []):
            out.append({"full_name": repo["full_name"], "private": bool(repo.get("private")),
                        "default_branch": repo.get("default_branch"), "updated_at": repo.get("pushed_at")})  # fmt: skip
    out.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    return {"repos": out, "choose_url": f"https://github.com/apps/{cfg['slug']}/installations/new"}


class IndexIn(BaseModel):
    full_name: str = Field(max_length=140)
    ref: str | None = Field(None, max_length=100)


async def download(client: httpx.AsyncClient, token: str, full_name: str, ref: str | None) -> bytes:
    """The repository's zip through GitHub's API: it answers with a short-lived link on codeload.github.com, the only
    host followed (no request goes anywhere else)."""
    r = await client.get(f"{API}/repos/{full_name}/zipball/{ref or ''}".rstrip("/"), headers=_gh_headers(token))
    if r.status_code in (401, 403, 404):
        raise HTTPException(404, "GitHub didn't give CodeLens this repository. Check it's one you chose for CodeLens.")
    location = r.headers.get("location", "")
    if (
        r.status_code != 302
        or urlsplit(location).hostname != "codeload.github.com"
        or urlsplit(location).scheme != "https"
    ):
        raise HTTPException(502, f"GitHub returned {r.status_code}.")
    limit = MAX_ZIP_MB * 1024 * 1024
    buf = bytearray()
    async with client.stream("GET", location, headers={"User-Agent": "CodeLens"}) as z:
        if z.status_code != 200:
            raise HTTPException(502, f"GitHub returned {z.status_code}.")
        async for part in z.aiter_bytes():
            buf += part
            if len(buf) > limit:
                raise HTTPException(413, f"Repository archive is larger than {MAX_ZIP_MB} MB.")
    return bytes(buf)


Code = Annotated[CodeService, Depends(get_code)]
Who = Annotated[str, Depends(tenant)]


@router.post("/index")
@limiter.limit("5/minute")
async def index(request: Request, body: IndexIn, svc: Code, who: Who) -> StreamingResponse:
    """Read one of the person's GitHub repositories into a private pack. Progress comes back as /repos's events."""
    cfg = _enabled()
    token = _token(request, cfg)
    if not FULL_NAME.match(body.full_name) or (body.ref and (not BRANCH.match(body.ref) or ".." in body.ref)):
        raise HTTPException(422, "Pick a repository from the list.")
    owner, name = body.full_name.split("/", 1)
    make_client: Callable[[], httpx.AsyncClient] = lambda: http_client(request)  # noqa: E731

    async def run() -> AsyncIterator[dict[str, Any]]:
        svc.month_left()
        yield {
            "event": "stage",
            "stage": "download",
            "detail": f"{body.full_name}: private, through your GitHub sign-in",
        }
        async with make_client() as client:
            blob = await download(client, token, body.full_name, body.ref)
        url = f"https://github.com/{owner}/{name}"
        async for ev in svc.read_archive(blob, owner=owner, name=name, ref=body.ref, url=url, private=True):
            yield ev

    await asyncio.to_thread(svc.sweep)
    return indexing(svc, who, run(), bad_zip="GitHub returned an invalid archive.")
