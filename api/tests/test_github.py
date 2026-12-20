"""GitHub sign-in for private repositories: off until configured, state-checked, token only in an encrypted cookie."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from tests.conftest import make_zip, parse_sse

A = {"X-Visitor": "browser-a-000000000001"}
B = {"X-Visitor": "browser-b-000000000002"}
TOKEN = "gho_secret_token_value"


@pytest.fixture
def github(app_client, monkeypatch):
    """GitHub sign-in switched on, with a fake GitHub behind it."""
    monkeypatch.setenv("CODELENS_GITHUB_APP_SLUG", "codelens-test")
    monkeypatch.setenv("CODELENS_GITHUB_CLIENT_ID", "cid")
    monkeypatch.setenv("CODELENS_GITHUB_CLIENT_SECRET", "csecret")
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        path = req.url.path
        if req.url.host == "github.com" and path == "/login/oauth/access_token":
            ok = b"code=good-code" in req.content and b"client_secret=csecret" in req.content
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 28800} if ok else {"error": "bad"})
        if req.url.host == "codeload.github.com":
            return httpx.Response(200, content=make_zip())
        if req.headers.get("authorization") != f"Bearer {TOKEN}" and req.method != "DELETE":
            return httpx.Response(401)
        if path == "/user/installations":
            return httpx.Response(200, json={"installations": [{"id": 7}]})
        if path == "/user/installations/7/repositories":
            return httpx.Response(200, json={"repositories": [
                {"full_name": "acme/old", "private": True, "default_branch": "main", "pushed_at": "2026-01-01"},
                {"full_name": "acme/secret", "private": True, "default_branch": "main", "pushed_at": "2026-12-01"}]})  # fmt: skip
        if path == "/repos/acme/secret/zipball":
            return httpx.Response(
                302, headers={"location": "https://codeload.github.com/acme/secret/legacy.zip/main?token=t"}
            )
        if path == "/repos/acme/evil/zipball":
            return httpx.Response(302, headers={"location": "https://evil.example/steal"})
        if req.method == "DELETE" and path == "/applications/cid/token":
            return httpx.Response(204)
        return httpx.Response(404)

    app_client.app.state.github_transport = httpx.MockTransport(handler)
    return app_client, calls


def sign_in(c) -> None:
    start = c.get("/api/code/github/start", follow_redirects=False)
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    back = c.get("/api/code/github/callback", params={"code": "good-code", "state": state}, follow_redirects=False)
    assert back.status_code == 302 and back.headers["location"] == "/codelens/github"


def test_github_sign_in_is_off_until_configured(app_client):
    c = app_client
    assert c.get("/api/code/github/options").json() == {"enabled": False, "connected": False}
    assert c.get("/api/code/github/start", follow_redirects=False).status_code == 404
    assert c.get("/api/code/github/repos").status_code == 404
    assert c.post("/api/code/github/index", json={"full_name": "a/b"}).status_code == 404


def test_sign_in_checks_state_and_keeps_the_token_only_encrypted(github):
    c, _ = github
    assert c.get("/api/code/github/options").json() == {"enabled": True, "connected": False}
    start = c.get("/api/code/github/start", follow_redirects=False)
    target = urlsplit(start.headers["location"])
    assert target.hostname == "github.com" and parse_qs(target.query)["client_id"] == ["cid"]
    forged = c.get("/api/code/github/callback", params={"code": "good-code", "state": "forged"}, follow_redirects=False)
    assert forged.headers["location"] == "/codelens/github?problem=signin-expired"
    assert c.get("/api/code/github/options").json()["connected"] is False
    sign_in(c)
    cookie = c.cookies.get("codelens_gh")
    assert cookie and TOKEN not in cookie  # encrypted: the token itself is never visible
    assert c.get("/api/code/github/options").json() == {"enabled": True, "connected": True}
    c.cookies.clear()
    c.cookies.set("codelens_gh", cookie[:-4] + "AAAA")  # tampered: not signed in
    assert c.get("/api/code/github/repos").status_code == 401


def test_a_bad_code_signs_nobody_in(github):
    c, _ = github
    start = c.get("/api/code/github/start", follow_redirects=False)
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    back = c.get("/api/code/github/callback", params={"code": "bad", "state": state}, follow_redirects=False)
    assert back.headers["location"] == "/codelens/github?problem=signin-failed" and not c.cookies.get("codelens_gh")


def test_lists_chosen_repos_and_reads_one_into_a_private_pack(github):
    c, calls = github
    assert c.get("/api/code/github/repos").status_code == 401
    sign_in(c)
    listed = c.get("/api/code/github/repos").json()
    assert [r["full_name"] for r in listed["repos"]] == ["acme/secret", "acme/old"]  # most recently pushed first
    assert listed["choose_url"] == "https://github.com/apps/codelens-test/installations/new"
    events = parse_sse(c.post("/api/code/github/index", json={"full_name": "acme/secret"}, headers=A).text)
    assert events[-1][0] == "done", events[-1]
    repo = events[-1][1]["repo"]
    assert repo["private"] is True and repo["url"] == "https://github.com/acme/secret" and "share_key" not in repo
    assert c.get(f"/api/code/repos/{repo['id']}", headers=A).json()["share_key"]
    assert c.get(f"/api/code/repos/{repo['id']}", headers=B).status_code == 404  # nobody else, without the key
    url = "https://github.com/acme/secret"
    assert c.post("/api/code/lookup", json={"urls": [url]}).json() == {url: None}  # never offered for reuse
    codeload = [r for r in calls if r.url.host == "codeload.github.com"]
    assert codeload and "authorization" not in codeload[0].headers  # the token goes to GitHub's API only


def test_only_codeload_is_followed_and_names_are_checked(github):
    c, calls = github
    sign_in(c)
    events = parse_sse(c.post("/api/code/github/index", json={"full_name": "acme/evil"}, headers=A).text)
    assert events[-1][0] == "error" and not any(r.url.host == "evil.example" for r in calls)
    assert c.post("/api/code/github/index", json={"full_name": "../x"}, headers=A).status_code == 422
    assert c.post("/api/code/github/index", json={"full_name": "a/b", "ref": "../main"}, headers=A).status_code == 422


def test_sign_out_revokes_the_token_and_forgets_it(github):
    c, calls = github
    sign_in(c)
    assert c.post("/api/code/github/signout").status_code == 204
    assert any(r.method == "DELETE" and r.url.path == "/applications/cid/token" for r in calls)
    assert c.get("/api/code/github/options").json()["connected"] is False
