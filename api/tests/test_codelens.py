"""CodeLens: chunking, the index budget and monthly limit, indexing, questions, the pack, hand-over and readiness."""

from __future__ import annotations

import io
import re
import zipfile

from codelens.identity import browser
from codelens.service import chunk_generic, chunk_python, imports_of, read_zip
from tests.conftest import make_zip, parse_sse

A = {"X-Visitor": "browser-a-000000000001"}
B = {"X-Visitor": "browser-b-000000000002"}


def test_codelens_chunking_and_imports():
    py = "import os\n\n@dec\ndef a():\n    return 1\n\nclass B:\n    def m(self):\n        pass\n"
    chunks = chunk_python("x.py", py)
    a = next(c for c in chunks if c["symbol"] == "a")
    assert (a["start"], a["end"]) == (3, 5)  # decorator included, exact lines
    assert any(c["symbol"] == "m" for c in chunks) and any(c["symbol"] == "(module)" for c in chunks)
    ts = chunk_generic("a.ts", "import x from 'y'\nexport function go() {\n  return 1\n}\nexport class K {}\n")
    assert [c["symbol"] for c in ts] == ["(header)", "go", "K"]
    files, readme = read_zip(make_zip())
    assert "node_modules/x/index.js" not in files and "logo.png" not in files and readme.startswith("# Demo")
    assert imports_of("app/main.py", files["app/main.py"], set(files)) == {"app/utils.py"}
    assert imports_of("web/index.ts", files["web/index.ts"], set(files)) == {"web/api.ts"}


def test_codelens_budget_keeps_every_file_and_gives_source_the_spare_chunks():
    from codelens.service import budget, coverage

    def chunks_of(path, n):
        return [{"path": path, "start": i, "end": i, "symbol": None, "text": f"{path} {i}"} for i in range(n)]

    chunks = chunks_of("docs/guide.md", 6) + chunks_of("src/core.py", 6) + chunks_of("tests/test_core.py", 6)
    chunks += chunks_of("src/deep/inner/util.py", 6)
    kept = budget(chunks, limit=10)
    per_file = {p: sum(c["path"] == p for c in kept) for p in {c["path"] for c in chunks}}
    assert len(kept) == 10 and all(n >= 1 for n in per_file.values())  # every file still searchable
    assert per_file["src/core.py"] + per_file["src/deep/inner/util.py"] == 8  # the spare chunks went to source
    assert per_file["docs/guide.md"] == per_file["tests/test_core.py"] == 1
    assert kept == [c for c in chunks if c in kept]  # original order kept
    assert budget(chunks, limit=100) == chunks  # under the cap: untouched

    files = {p: "" for p in per_file}
    cover = coverage(files, kept, source_files=2)
    assert cover == {"source_files": 2, "indexed": 4, "searchable": 4, "searchable_source": 2, "partial": False}
    cover = coverage({**files, "src/extra.py": ""}, kept, source_files=3)
    assert cover["partial"] is True and cover["searchable"] < cover["indexed"]


def test_codelens_chunk_cap_is_configurable(monkeypatch):
    from codelens.service import MAX_CHUNKS, budget, max_chunks

    chunks = [{"path": f"src/f{i}.py", "start": 1, "end": 1, "symbol": None, "text": "x"} for i in range(300)]
    monkeypatch.setenv("CODELENS_MAX_CHUNKS", "150")
    assert max_chunks() == 150 and len(budget(chunks)) == 150
    for bad in ("", "lots", "5"):  # unset, not a number, or too small to be useful: the default
        monkeypatch.setenv("CODELENS_MAX_CHUNKS", bad)
        assert max_chunks() == MAX_CHUNKS == 300


def test_codelens_stops_indexing_at_the_monthly_limit(app_client, monkeypatch):
    import datetime as dt

    from codelens.service import MONTHLY_INDEXES, monthly_indexes

    c = app_client
    svc = c.app.state.code
    month = dt.datetime.now(dt.UTC).strftime("%Y-%m")
    monkeypatch.setenv("CODELENS_MONTHLY_INDEXES", "2")
    bad = parse_sse(c.post("/api/code/repos", json={"url": "https://evil.example/x/y"}).text)
    assert bad[-1][0] == "error" and svc.db.get("usage", month) is None  # a rejected URL uses nothing up
    for name in ("one", "two"):
        events = parse_sse(c.post("/api/code/repos", json={"url": f"https://github.com/acme/{name}"}).text)
        assert events[-1][0] == "done"
    assert svc.db.get("usage", month)["indexes"] == 2
    events = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/three"}).text)
    assert events[-1][0] == "error" and "this month's limit of 2" in events[-1][1]["message"]
    assert not [e for e, _ in events if e == "stage"]  # refused before downloading anything
    assert svc.db.get("usage", month)["indexes"] == 2
    monkeypatch.setenv("CODELENS_MONTHLY_INDEXES", "3")
    assert parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/three"}).text)[-1][0] == "done"
    for bad_value, expected in (("", MONTHLY_INDEXES), ("many", MONTHLY_INDEXES), ("-1", MONTHLY_INDEXES), ("0", 0)):
        monkeypatch.setenv("CODELENS_MONTHLY_INDEXES", bad_value)
        assert monthly_indexes() == expected
    assert MONTHLY_INDEXES == 60
    # a new month starts from zero
    svc.db.put("usage", {"indexes": 99}, id=month)
    next_month = dt.datetime.now(dt.UTC).replace(day=1) + dt.timedelta(days=32)
    monkeypatch.setenv("CODELENS_MONTHLY_INDEXES", "1")
    svc.month_left(next_month, count=True)
    assert svc.db.get("usage", next_month.strftime("%Y-%m"))["indexes"] == 1


def test_codelens_deletes_indexes_not_opened_for_30_days(app_client):
    import datetime as dt

    c = app_client
    svc = c.app.state.code
    old = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/old"}).text)[-1][1]["repo"]
    kept = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/kept"}).text)[-1][1]["repo"]
    assert c.get(f"/api/code/repos/{kept['id']}").status_code == 200  # opening it records last_opened
    assert svc.db.get("repos", kept["id"])["last_opened"]
    now = dt.datetime.now(dt.UTC)
    assert svc.cleanup(now + dt.timedelta(days=20)) == 0  # nothing is 30 days old yet
    svc.db.patch("repos", kept["id"], {"last_opened": (now - dt.timedelta(days=31)).isoformat(timespec="seconds")})
    c.get(f"/api/code/repos/{old['id']}")  # opened just now: stays
    svc._swept = None
    new = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/new"}).text)[-1][1]["repo"]
    assert svc.db.get("repos", kept["id"]) is None and svc.db.get("repos", old["id"]) is not None  # lazy clean-up ran
    assert svc.db.get_blob(f"{kept['id']}.json") is None and svc.db.get_blob(f"{kept['id']}.npy") is None
    assert c.get(f"/api/code/repos/{kept['id']}").status_code == 404
    svc.db.patch("repos", old["id"], {"last_opened": (now + dt.timedelta(days=10)).isoformat(timespec="seconds")})
    # never opened since indexing: counts from when it was indexed
    assert svc.cleanup(now + dt.timedelta(days=31)) == 1
    assert svc.db.get("repos", new["id"]) is None and svc.db.get("repos", old["id"]) is not None


def test_codelens_read_zip_keeps_source_over_docs_when_over_the_cap(monkeypatch):
    import codelens.service as cl

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:  # docs and examples first in the archive, source code last
        for i in range(4):
            z.writestr(f"big-1/docs/page{i}.md", "# page")
            z.writestr(f"big-1/examples/ex{i}.py", "print(1)")
        z.writestr("big-1/src/app/main.py", "def main():\n    pass\n")
        z.writestr("big-1/src/app/db.py", "def connect():\n    pass\n")
        z.writestr("big-1/.github/workflows/ci.yml", "on: push\n")
        z.writestr("big-1/README.md", "# Big")
    monkeypatch.setattr(cl, "MAX_FILES", 4)
    stats: dict[str, int] = {}
    files, readme = cl.read_zip(buf.getvalue(), stats)
    assert set(files) == {"README.md", ".github/workflows/ci.yml", "src/app/main.py", "src/app/db.py"}
    assert readme == "# Big" and stats == {"eligible": 12, "source_files": 4}


def test_codelens_go_and_java_import_edges():
    from codelens.service import ImportLookup

    go = {
        "go.mod": "module github.com/acme/shop\n\ngo 1.22\n",
        "main.go": 'package main\n\nimport (\n\t"fmt"\n\tdb "github.com/acme/shop/internal/db"\n)\n',
        "internal/db/conn.go": 'package db\n\nimport "github.com/acme/shop/internal/util"\n',
        "internal/db/conn_test.go": "package db\n",
        "internal/util/strings.go": "package util\n",
    }
    lookup = ImportLookup(go)
    assert imports_of("main.go", go["main.go"], set(go), lookup) == {"internal/db/conn.go"}  # not the _test file
    assert imports_of("internal/db/conn.go", go["internal/db/conn.go"], set(go), lookup) == {"internal/util/strings.go"}
    no_mod = {k: v for k, v in go.items() if k != "go.mod"}
    assert imports_of("main.go", go["main.go"], set(no_mod), ImportLookup(no_mod)) == set()  # no module: no edges

    jvm = {
        "src/main/java/com/acme/App.java": "package com.acme;\n\nimport com.acme.owner.OwnerController;\n"
        "import com.acme.model.*;\nimport java.util.List;\nimport static com.acme.util.Strings.trim;\n",
        "src/main/java/com/acme/owner/OwnerController.java": "package com.acme.owner;\n",
        "src/main/java/com/acme/model/Pet.java": "package com.acme.model;\n",
        "src/main/kotlin/com/acme/model/Owner.kt": "package com.acme.model\n\nimport com.acme.owner.OwnerController as C\n",
        "src/main/java/com/acme/util/Strings.java": "package com.acme.util;\n",
    }
    lookup = ImportLookup(jvm)
    app = "src/main/java/com/acme/App.java"
    assert imports_of(app, jvm[app], set(jvm), lookup) == {
        "src/main/java/com/acme/owner/OwnerController.java",
        "src/main/java/com/acme/model/Pet.java",  # a.b.* is every file in that package's folders,
        "src/main/kotlin/com/acme/model/Owner.kt",  # Kotlin ones included
        "src/main/java/com/acme/util/Strings.java",  # import static: the class one name up
    }
    owner = "src/main/kotlin/com/acme/model/Owner.kt"
    assert imports_of(owner, jvm[owner], set(jvm), lookup) == {"src/main/java/com/acme/owner/OwnerController.java"}


def test_codelens_handover_finds_ci_and_tests_in_every_archive_path():
    from codelens.handover import facts

    repo = {"files": ["app/main.py"], "languages": {"python": 10}, "edges": [],
            "all_paths": ["app/main.py", ".github/workflows/ci.yml", "tests/test_main.py", "Dockerfile"]}  # fmt: skip
    f = facts(repo, [])
    assert f["ci"] == [".github/workflows/ci.yml"] and f["tests"] == ["tests/test_main.py"]
    assert facts({**repo, "all_paths": None}, [])["ci"] == []  # older index, no path list: only the indexed files


def test_codelens_index_ask_tour(app_client):
    c = app_client
    bad = parse_sse(c.post("/api/code/repos", json={"url": "https://evil.example/x/y"}).text)
    assert bad[-1][0] == "error"
    events = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/demo"}).text)
    assert [e for e, _ in events if e == "stage"] and events[-1][0] == "done"
    preview = next(d for e, d in events if e == "preview")  # what it found, shown while it works
    assert preview["files"] == 6 and preview["title"] == "Demo" and "app" in preview["folders"]
    assert preview["languages"][0]["name"] == "python" and "app/main.py" in preview["sample"]
    assert next(d for e, d in events if e == "found")["edges"] >= 1
    repo = events[-1][1]["repo"]
    assert ["app/main.py", "app/utils.py"] in repo["edges"] and repo["languages"]
    ans = c.post(f"/api/code/repos/{repo['id']}/ask", json={"question": "how is slugify implemented?"}).json()
    assert any(s["path"] == "app/utils.py" for s in ans["sources"])
    tour = c.post(f"/api/code/repos/{repo['id']}/tour").json()
    assert [s["path"] for s in tour["steps"]] == ["app/main.py", "app/utils.py", "web/index.ts"]
    pack = c.post(f"/api/code/repos/{repo['id']}/pack").json()
    assert pack["areas"][0]["paths"] == ["app/main.py"]  # invented paths dropped
    assert pack["run"] == []  # commands not in the README are never shown
    assert [d["day"] for d in pack["week_plan"]] == [1, 2] and pack["reading_path"][0]["path"] == "app/main.py"
    assert pack["questions"] == ["Where does slugify live?"]
    assert c.post(f"/api/code/repos/{repo['id']}/pack").json() == pack  # generated once, then kept
    snip = c.get(f"/api/code/repos/{repo['id']}/file", params={"path": "app/utils.py", "start": 1, "end": 5}).json()
    assert "def slugify" in snip["text"]
    assert c.get(f"/api/code/repos/{repo['id']}/file", params={"path": "../../.env"}).status_code == 404


def test_codelens_handover_document_states_only_what_the_code_shows(app_client):
    c = app_client

    async def fetch(owner, repo, ref):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("svc-1/README.md", "# Svc\nA tiny service.")
            z.writestr(
                "svc-1/app/main.py",
                "import os\n\nKEY = os.environ.get('PAYMENT_API_KEY', 'sk-live-123')\n"
                'DB = os.getenv("DATABASE_URL")\n\n\ndef create_app():\n    return KEY\n',
            )
            z.writestr("svc-1/web/client.ts", "export const base = import.meta.env.VITE_API_URL\n")
            z.writestr("svc-1/package.json", '{"dependencies": {"react": "^18"}, "devDependencies": {"vite": "^5"}}')
            z.writestr("svc-1/tests/test_main.py", "def test_ok():\n    assert True\n")
            z.writestr("svc-1/.github/workflows/ci.yml", "on: push\njobs: {}\n")
        return buf.getvalue()

    c.app.state.code.fetcher = fetch
    repo = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/svc"}).text)[-1][1]["repo"]
    doc = c.post(f"/api/code/repos/{repo['id']}/handover").json()
    md, page = doc["markdown"], doc["html"]
    assert doc["filename"] == "handover-acme-svc.md" and doc["html_filename"] == "handover-acme-svc.html"
    assert md.startswith("# Hand-over: acme/svc") and "A tiny demo app." in md  # the pack's summary
    for name in ("PAYMENT_API_KEY", "DATABASE_URL", "VITE_API_URL"):  # variable names the code reads...
        assert name in md and name in page
    assert "sk-live-123" not in md and "sk-live-123" not in page  # ...never their values
    assert "react" in md and "vite" in md and "`tests/test_main.py`" in md and "`.github/workflows/ci.yml`" in md
    assert "make deploy" not in md  # a command that isn't in the README is never shown
    assert "To fill in by the outgoing owner" in md and "<script" not in page and page.startswith("<!doctype html>")
    assert c.post("/api/code/repos/nope/handover").status_code == 404


def test_codelens_readiness_checks_with_evidence_and_never_shows_a_secret(app_client):
    c = app_client
    aws = "AKIA" + "ABCDEFGHIJKLMNOP"  # a fake key, built so this file never holds one

    async def fetch(owner, repo, ref):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            readme = (
                "# Svc\n\n```sh\npip install -r requirements.txt\npython -m app.main\n```\nSet DATABASE_URL first.\n"
            )
            z.writestr("svc-1/README.md", readme)
            z.writestr(
                "svc-1/app/main.py",
                "import os\nfrom app import db\n\nKEY = os.environ.get('PAYMENT_API_KEY')\nURL = os.getenv('DATABASE_URL')\n"
                f"AWS = '{aws}'\n\n\ndef run():\n    # TODO: retry failed payments\n    return db.connect()\n",
            )
            z.writestr("svc-1/app/db.py", "def connect():\n    return 1\n")
            z.writestr("svc-1/app/jobs.py", "from app.db import connect\n\n\ndef nightly():\n    return connect()\n")
            z.writestr("svc-1/app/api.py", "from app import db\n\n\ndef handler():\n    return db.connect()\n")
            z.writestr("svc-1/requirements.txt", "fastapi==0.110.0\nhttpx\n")
            z.writestr(
                "svc-1/tests/test_api.py", "from app import api\n\n\ndef test_handler():\n    assert api.handler()\n"
            )
            z.writestr("svc-1/.github/workflows/ci.yml", "on: push\njobs: {}\n")
            z.writestr("svc-1/Dockerfile", "FROM python:3.12\n")  # not indexed, but on the file list
            z.writestr("svc-1/.env.example", "DATABASE_URL=\n")
        return buf.getvalue()

    c.app.state.code.fetcher = fetch
    repo = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/svc"}).text)[-1][1]["repo"]
    assert "all_paths" not in repo and "meta" not in repo  # kept server-side
    r = c.get(f"/api/code/repos/{repo['id']}/readiness")
    assert r.status_code == 200, r.text
    assert aws not in r.text  # where a secret is, never what it is
    got = r.json()
    status = {x["id"]: x["status"] for x in got["checks"]}
    assert status == {"run": "pass", "config": "warn", "tests": "pass", "ci": "pass", "secrets": "fail", "lock": "warn",
                      "deploy": "pass", "owners": "warn", "licence": "warn", "docs": "warn"}  # fmt: skip
    config = next(x for x in got["checks"] if x["id"] == "config")
    assert config["evidence"] == ["PAYMENT_API_KEY"]  # DATABASE_URL is documented (README, .env.example)
    secrets = got["risks"]["secrets"]
    assert secrets == [{"path": "app/main.py", "line": 6, "kind": "AWS access key", "confidence": "high"}]
    assert {"path": "app/db.py", "used_by": 3, "lines": 3} in got["risks"]["untested_critical"]
    assert all(x["path"] != "app/api.py" for x in got["risks"]["untested_critical"])  # a test imports it
    assert got["risks"]["debt"][0] == {
        "path": "app/main.py",
        "line": 10,
        "tag": "TODO",
        "text": "retry failed payments",
    }
    assert 0 < got["score"] < 80 and got["complete"] is True
    assert "PAYMENT_API_KEY=" in got["starter"][".env.example"] and "@owner-to-fill" in got["starter"]["CODEOWNERS"]
    assert {"from": "tests", "to": "app", "imports": 1} in got["modules"]["edges"]
    assert (
        got["sessions"][0]["title"] == "Run it together" and got["sessions"][-1]["title"] == "Risks and the checklist"
    )
    doc = c.post(f"/api/code/repos/{repo['id']}/handover").json()
    md = doc["markdown"]
    assert aws not in md and aws not in doc["html"]
    assert "Hand-over readiness" in md and "AWS access key in `app/main.py:6`" in md and "```mermaid" in md
    numbers = [int(line.split(".", 1)[0][3:]) for line in md.splitlines() if line.startswith("## ")]
    assert numbers == list(range(1, len(numbers) + 1))  # sections numbered in order
    # A formal document: its details, registers with IDs, tables to fill in and a sign-off, in both formats.
    page = doc["html"]
    assert f"HO-{repo['id'][:8].upper()}" in md and "| A-01 |" in md and "## " in md and "Sign-off" in md
    for part in ("Document control", "Revision history", "Contents", "Risk register", "Action register",
                 "Knowledge-transfer sessions", "Sign-off", 'counter(pages)', "@page"):  # fmt: skip
        assert part in page, part
    assert "R-01" in page and "AWS access key in app/main.py:6" in page and "badge p-High" in page
    shown = [int(n) for n in re.findall(r"<h2><span class=no>(\d+)</span>", page)]
    assert shown == list(range(1, len(shown) + 1)) and len(shown) >= 12  # numbered sections, in order
    assert c.get("/api/code/repos/nope/readiness").status_code == 404


def test_codelens_finds_definitions_not_control_flow():
    from codelens.service import chunk_generic, focus, select, symbol_at

    assert symbol_at("    if (typeof format === 'function') {") is None  # control flow is not a function called "if"
    assert symbol_at("morgan.format('dev', function developmentFormatLine (tokens, req, res) {") == "dev"
    assert (
        symbol_at("exports.parse = parse") == "parse" and symbol_at("function morgan (format, options) {") == "morgan"
    )
    src = "function a () {\n  if (x) {\n    return 1\n  }\n}\nmorgan.format('dev', function () {\n  return 2\n})\n"
    assert [c["symbol"] for c in chunk_generic("index.js", src)] == ["a", "dev"]
    # Docs and changelogs can't crowd the code out of a code question.
    chunks = [{"path": p} for p in ("HISTORY.md", "HISTORY.md", "README.md", "README.md", "README.md", "index.js")]
    fused = [(str(i), 1.0 - i / 10) for i in range(6)]
    assert [chunks[int(i)]["path"] for i, _ in select(chunks, fused, "where is dev defined?", 4)] == [
        "HISTORY.md",
        "README.md",
        "README.md",
        "index.js",
    ]
    # A long excerpt is cut around the lines that match the question.
    long = (
        "\n".join(f"line {n} filler filler filler" for n in range(200)) + "\nmorgan.format('dev', fn)\n" + "tail\n" * 50
    )
    assert "morgan.format('dev'" in focus(long, "where is the dev format defined", limit=400)


def test_codelens_lists_and_deletes_only_your_own_repos(app_client):
    c = app_client
    store = c.app.state.code.db
    mine = store.put("repos", {"owner": "o", "name": "a", "files": [], "edges": [], "languages": {}, "chunks": 0,
                               "tenants": [browser(A["X-Visitor"])]})  # fmt: skip
    legacy = store.put("repos", {"owner": "o", "name": "old", "files": [], "edges": [], "languages": {}, "chunks": 0})
    assert [r["name"] for r in c.get("/api/code/repos", headers=A).json()] == ["a"]
    assert c.get("/api/code/repos", headers=B).json() == []  # nor the site owner's repos made before identities
    assert c.get(f"/api/code/repos/{mine['id']}", headers=B).status_code == 200  # a share link opens for anyone
    assert c.delete(f"/api/code/repos/{mine['id']}", headers=B).status_code == 404  # but only its owner can delete it
    assert c.delete(f"/api/code/repos/{legacy['id']}", headers=A).status_code == 404
    assert c.delete(f"/api/code/repos/{mine['id']}", headers=A).status_code == 204


def test_signing_in_brings_this_browsers_repos_along(app_client):
    c = app_client
    store = c.app.state.code.db
    store.put("repos", {"owner": "o", "name": "mine", "files": [], "edges": [], "languages": {}, "chunks": 0,
                        "tenants": [browser(A["X-Visitor"])]})  # fmt: skip
    user = {"Authorization": "Bearer good-sid", **A}
    assert c.post("/api/code/claim", headers=user).json() == {"moved": 1}
    assert [r["name"] for r in c.get("/api/code/repos", headers={"Authorization": "Bearer good-sid"}).json()] == [
        "mine"
    ]
    assert c.post("/api/code/claim", headers=A).status_code == 401  # claiming needs a signed-in account


def test_visitor_tokens_are_never_stored_raw():
    assert browser("short") is None and browser("x" * 20).startswith("b:") and "x" * 20 not in browser("x" * 20)


def test_no_identity_is_refused(app_client):
    del app_client.headers["X-Visitor"]
    assert app_client.get("/api/code/repos").status_code == 401


def test_health(app_client):
    body = app_client.get("/api/health").json()
    assert body["status"] == "ok" and body["service"] == "codelens" and body["storage"] == "sqlite"


def test_a_repo_read_recently_opens_again_instead_of_being_read_from_scratch(app_client, monkeypatch):
    import datetime as dt

    from codelens.service import REUSE_DAYS

    c = app_client
    svc = c.app.state.code
    downloads = []

    async def fetch(owner, repo, ref):
        downloads.append(f"{owner}/{repo}")
        return make_zip()

    svc.fetcher = fetch
    month = dt.datetime.now(dt.UTC).strftime("%Y-%m")
    first = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/demo"}, headers=A).text)
    repo = first[-1][1]["repo"]
    assert "tenants" not in repo  # whose list it's on is nobody else's business

    # Someone else pastes the same repo (other spelling, .git, trailing slash): the same index opens straight away.
    monkeypatch.setenv("CODELENS_MONTHLY_INDEXES", "1")  # the month is used up, yet a reused repo still opens
    again = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/ACME/Demo.git/"}, headers=B).text)
    assert again[-1][0] == "done" and again[-1][1]["repo"]["id"] == repo["id"] and again[-1][1]["reused"] is True
    assert downloads == ["acme/demo"] and svc.db.get("usage", month)["indexes"] == 1  # no download, no slot used
    assert not [d for e, d in again if e == "stage" and d["stage"] != "download"]
    # It's on both lists now, and either of them can still find it.
    assert [r["id"] for r in c.get("/api/code/repos", headers=A).json()] == [repo["id"]]
    assert [r["id"] for r in c.get("/api/code/repos", headers=B).json()] == [repo["id"]]

    # Another branch is another index.
    monkeypatch.setenv("CODELENS_MONTHLY_INDEXES", "5")
    other = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/demo/tree/dev"}).text)
    assert other[-1][1]["repo"]["id"] != repo["id"] and downloads == ["acme/demo", "acme/demo"]

    # The lookup says which examples open instantly: only one whose pack is written.
    urls = ["https://github.com/acme/demo", "https://github.com/acme/nothing", "not a url"]
    assert c.post("/api/code/lookup", json={"urls": urls}).json() == dict.fromkeys(urls)
    assert c.post(f"/api/code/repos/{repo['id']}/pack").status_code == 200
    assert c.post("/api/code/lookup", json={"urls": urls}).json()["https://github.com/acme/demo"] == repo["id"]
    assert c.post("/api/code/lookup", json={"urls": ["x"] * 13}).status_code == 422

    # Read too long ago: read again from GitHub, as a new index.
    later = dt.datetime.now(dt.UTC) + dt.timedelta(days=REUSE_DAYS + 1)
    assert svc.existing("https://github.com/acme/demo", now=later) is None
    assert svc.existing("https://github.com/acme/demo")["id"] == repo["id"]


def test_a_busy_day_cant_use_up_the_month_and_says_when_it_opens_again(app_client, monkeypatch):
    import datetime as dt

    c = app_client
    svc = c.app.state.code
    day = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d")
    monkeypatch.setenv("CODELENS_DAILY_INDEXES", "1")
    assert parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/one"}).text)[-1][0] == "done"
    assert svc.db.get("usage", day)["indexes"] == 1
    events = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/two"}).text)
    kind, data = events[-1]
    assert kind == "error" and data["kind"] == "daily_limit" and 0 < data["retry_after"] <= 86_400
    assert "today's 1 new repositories" in data["message"] and "examples" in data["message"]
    assert not [e for e, _ in events if e == "stage"]  # refused before downloading anything
    # A repo already read still opens on a full day.
    assert parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/one"}).text)[-1][0] == "done"
    # The month's limit says when it opens again too.
    monkeypatch.setenv("CODELENS_DAILY_INDEXES", "5")
    monkeypatch.setenv("CODELENS_MONTHLY_INDEXES", "1")
    data = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/two"}).text)[-1][1]
    assert data["kind"] == "monthly_limit" and data["retry_after"] <= 31 * 86_400 and "until 1 " in data["message"]


def test_out_of_free_model_quota_is_a_countdown_not_a_crash(settings):
    from fastapi.testclient import TestClient

    from appcore.llm import NoCompatibleModelError
    from codelens.main import create_app
    from tests.conftest import VISITOR, FakeEmbedder

    class OutOfQuota:
        async def complete(self, system, messages, *, short=False):
            raise NoCompatibleModelError("Groq's free-tier limit has been reached.", retry_after=125.4, quota=True)

    app = create_app(settings, llm_factory=lambda _s: OutOfQuota(), embedder=FakeEmbedder())
    with TestClient(app) as c:

        async def fetch(owner, repo, ref):
            return make_zip()

        app.state.code.fetcher = fetch
        c.headers["X-Visitor"] = VISITOR
        repo = parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/demo"}).text)[-1][1]["repo"]
        for path, body in (
            (f"/api/code/repos/{repo['id']}/pack", None),
            (f"/api/code/repos/{repo['id']}/ask", {"question": "where?"}),
        ):
            r = c.post(path, json=body)
            assert r.status_code == 429 and r.headers["Retry-After"] == "125"
            assert r.json()["detail"] == {"message": "Groq's free-tier limit has been reached.", "kind": "model_quota",
                                          "retry_after": 125}  # fmt: skip


def test_the_embedding_model_loads_only_when_something_needs_it(settings, monkeypatch):
    from codelens import embeddings
    from codelens.main import create_app
    from tests.conftest import FakeEmbedder, ScriptedLLM

    made = []

    class Counting(FakeEmbedder):
        def __init__(self, *args, **kwargs):
            made.append(args)

    monkeypatch.setattr(embeddings, "Embedder", Counting)
    app = create_app(settings, llm_factory=lambda _s: ScriptedLLM())
    lazy = app.state.code.embedder
    assert made == [] and not lazy.loaded  # starting the app (a pack page, a cold start) loads nothing
    lazy.embed_query("where is slugify?")
    lazy.embed_documents(["a", "b"])
    assert len(made) == 1 and lazy.loaded  # made once, on first use


def test_indexing_switched_off_says_so_plainly(app_client, monkeypatch):
    monkeypatch.setenv("CODELENS_DAILY_INDEXES", "0")
    data = parse_sse(app_client.post("/api/code/repos", json={"url": "https://github.com/acme/x"}).text)[-1][1]
    assert data["message"].startswith("CodeLens isn't reading new repositories today.") and " 0 " not in data["message"]
    monkeypatch.setenv("CODELENS_MONTHLY_INDEXES", "0")
    data = parse_sse(app_client.post("/api/code/repos", json={"url": "https://github.com/acme/x"}).text)[-1][1]
    assert data["kind"] == "monthly_limit" and "isn't reading new repositories until 1 " in data["message"]


def test_a_burst_of_start_pages_reads_the_repository_list_once(app_client):
    c = app_client
    svc = c.app.state.code
    reads = []
    real = svc.db.list
    svc.db.list = lambda collection, **kw: (reads.append(collection), real(collection, **kw))[1]
    urls = [
        "https://github.com/pallets/itsdangerous",
        "https://github.com/expressjs/morgan",
        "https://github.com/pallets/markupsafe",
    ]
    for _ in range(20):  # twenty visitors' start pages, one server
        assert c.post("/api/code/lookup", json={"urls": urls}).json() == dict.fromkeys(urls)
    assert reads == ["repos"]  # one read for all three URLs, then the cached answer
