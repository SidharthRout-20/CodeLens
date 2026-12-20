"""Private repositories: an uploaded zip makes a pack only its owner, or someone given its share link, can open."""

from __future__ import annotations

import re

from tests.conftest import make_zip, parse_sse

A = {"X-Visitor": "browser-a-000000000001"}
B = {"X-Visitor": "browser-b-000000000002"}
ZIP = {"Content-Type": "application/zip"}


def upload(c, name="payments", blob=None, headers=A):
    res = c.post("/api/code/upload", params={"name": name}, content=make_zip() if blob is None else blob,
                 headers={**headers, **ZIP})  # fmt: skip
    return res, (parse_sse(res.text) if res.status_code == 200 else [])


def test_an_uploaded_zip_becomes_a_private_pack(app_client):
    c = app_client
    _, events = upload(c)
    assert events[-1][0] == "done", events[-1]
    repo = events[-1][1]["repo"]
    assert repo["private"] is True and repo["owner"] == "private" and repo["name"] == "payments"
    assert repo["url"] is None and "share_key" not in repo and "tenants" not in repo
    assert "app/main.py" in repo["files"]

    mine = c.get(f"/api/code/repos/{repo['id']}", headers=A).json()
    assert mine["private"] is True and len(mine["share_key"]) >= 30  # only its owner is told the key
    assert [r["id"] for r in c.get("/api/code/repos", headers=A).json()] == [repo["id"]]
    assert c.post(f"/api/code/repos/{repo['id']}/pack", headers=A).status_code == 200
    assert (
        c.post(f"/api/code/repos/{repo['id']}/ask", json={"question": "where is slugify?"}, headers=A).status_code
        == 200
    )
    doc = c.post(f"/api/code/repos/{repo['id']}/handover", headers=A).json()
    assert "an uploaded archive (private)" in doc["markdown"] and "None" not in doc["markdown"].split("\n")[2]
    assert "class=url" not in doc["html"]  # no GitHub link on the cover


def test_nobody_else_can_open_a_private_pack_without_its_key(app_client):
    c = app_client
    _, events = upload(c)
    rid = events[-1][1]["repo"]["id"]
    key = c.get(f"/api/code/repos/{rid}", headers=A).json()["share_key"]
    asks = [
        ("get", f"/api/code/repos/{rid}", None),
        ("post", f"/api/code/repos/{rid}/pack", None),
        ("post", f"/api/code/repos/{rid}/tour", None),
        ("post", f"/api/code/repos/{rid}/ask", {"question": "how?"}),
        ("post", f"/api/code/repos/{rid}/handover", None),
        ("get", f"/api/code/repos/{rid}/readiness", None),
        ("get", f"/api/code/repos/{rid}/file?path=app/utils.py", None),
    ]
    for method, url, body in asks:
        for headers in (B, {**B, "X-Pack-Key": "wrong-key-000000000000000000"}, {**B, "X-Pack-Key": key[:-1]}):
            res = (
                getattr(c, method)(url, json=body, headers=headers)
                if body
                else getattr(c, method)(url, headers=headers)
            )
            assert res.status_code == 404, (url, res.status_code)  # as if it weren't there
        ok = (
            getattr(c, method)(url, json=body, headers={**B, "X-Pack-Key": key})
            if body
            else getattr(c, method)(url, headers={**B, "X-Pack-Key": key})
        )
        assert ok.status_code == 200, (url, ok.status_code)
    shared = c.get(f"/api/code/repos/{rid}", headers={**B, "X-Pack-Key": key}).json()
    assert "share_key" not in shared  # a joiner opens it; they aren't told the key again by the server
    assert c.get("/api/code/repos", headers=B).json() == []
    assert c.delete(f"/api/code/repos/{rid}", headers={**B, "X-Pack-Key": key}).status_code == 404  # only its owner
    assert c.delete(f"/api/code/repos/{rid}", headers=A).status_code == 204
    assert c.get(f"/api/code/repos/{rid}", headers=A).status_code == 404


def test_a_private_pack_is_never_reused_or_looked_up(app_client):
    c = app_client
    _, events = upload(c, name="demo")
    private_id = events[-1][1]["repo"]["id"]
    url = "https://github.com/private/demo"  # the same owner/name a public repo could have
    assert c.post("/api/code/lookup", json={"urls": [url]}).json() == {url: None}
    public = parse_sse(c.post("/api/code/repos", json={"url": url}, headers=B).text)
    assert public[-1][0] == "done" and not public[-1][1].get("reused")
    assert public[-1][1]["repo"]["id"] != private_id and not public[-1][1]["repo"].get("private")
    again = parse_sse(upload(c, name="demo")[0].text)  # uploading again reads it again, never shares an index
    assert again[-1][1]["repo"]["id"] not in (private_id, public[-1][1]["repo"]["id"])


def test_a_public_pack_still_opens_for_anyone_even_with_an_expired_sign_in(app_client):
    c = app_client
    events = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/demo"}, headers=A).text)
    rid = events[-1][1]["repo"]["id"]
    assert c.get(f"/api/code/repos/{rid}", headers=B).status_code == 200
    assert c.get(f"/api/code/repos/{rid}", headers={"Authorization": "Bearer expired"}).status_code == 200


def test_uploads_are_checked_and_count_against_the_caps(app_client, monkeypatch):
    c = app_client
    _, events = upload(c, blob=b"not a zip at all")
    assert events[-1] == ("error", {"message": "That file isn't a zip archive."})
    _, events = upload(c, name="../etc")
    assert events[-1][0] == "error" and "letters, digits" in events[-1][1]["message"]
    monkeypatch.setenv("CODELENS_UPLOAD_MB", "1")
    res, _ = upload(c, blob=b"x" * (1024 * 1024 + 10))
    assert res.status_code == 413 and "over 1 MB" in res.json()["detail"]
    monkeypatch.setenv("CODELENS_DAILY_INDEXES", "0")
    _, events = upload(c)
    assert events[-1][0] == "error" and events[-1][1]["kind"] == "daily_limit"
    assert c.post("/api/code/upload", content=make_zip(), headers={**ZIP, "X-Visitor": ""}).status_code == 401


def test_upload_rules_match_what_the_server_reads(app_client):
    rules = app_client.get("/api/code/upload/rules").json()
    assert ".py" in rules["code_ext"] and "node_modules" in rules["skip_parts"] and rules["max_upload_mb"] == 4
    assert re.search(rules["meta_file"], "dockerfile") and re.search(rules["skip_files"], "package-lock.json")
    assert not rules["meta_file"].startswith("(?i)")  # the browser adds the "i" flag itself
