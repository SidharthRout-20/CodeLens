"""CodeLens hand-over document: what an outgoing owner hands to the next one, as a file to download and share.

Built from two sources, kept apart on purpose:
  * the onboarding pack (written by the model from the README and file list; every path in it already checked
    against the index, commands already checked against the README), and
  * facts read straight from the indexed code (no model): languages, folders, manifests and dependencies,
    environment variable NAMES the code reads (never values), test files, CI workflows, entry points and the most
    connected files.
Anything only the outgoing owner can know (where it runs, who uses it, known issues, secrets) is left as a blank
checklist to fill in, never guessed. With a readiness report (readiness.py) the document also carries the readiness
score and its gaps, the module map, the risks and a hand-over meeting plan. Sections are numbered as they're built.

Pure functions (unit-tested); the route lives in service.py. Output: Markdown and a self-contained, printable HTML
page (open it and "Save as PDF").
"""

from __future__ import annotations

import html
import json
import posixpath
import re
from datetime import UTC, datetime
from typing import Any

ENV_PATTERNS = [
    re.compile(r"os\.environ(?:\.get)?\(\s*['\"]([A-Z][A-Z0-9_]{1,60})['\"]"),
    re.compile(r"os\.environ\[\s*['\"]([A-Z][A-Z0-9_]{1,60})['\"]\s*\]"),
    re.compile(r"os\.getenv\(\s*['\"]([A-Z][A-Z0-9_]{1,60})['\"]"),
    re.compile(r"process\.env\.([A-Z][A-Z0-9_]{1,60})\b"),
    re.compile(r"process\.env\[\s*['\"]([A-Z][A-Z0-9_]{1,60})['\"]\s*\]"),
    re.compile(r"import\.meta\.env\.([A-Z][A-Z0-9_]{1,60})\b"),
    re.compile(r"System\.getenv\(\s*\"([A-Z][A-Z0-9_]{1,60})\""),
    re.compile(r"os\.Getenv\(\s*\"([A-Z][A-Z0-9_]{1,60})\""),
    re.compile(r"ENV\[\s*['\"]([A-Z][A-Z0-9_]{1,60})['\"]\s*\]"),
    re.compile(r"env::var\(\s*\"([A-Z][A-Z0-9_]{1,60})\""),
]
MANIFESTS = {
    "package.json": "Node.js (npm)", "pyproject.toml": "Python (pyproject)", "requirements.txt": "Python (pip)",
    "setup.py": "Python (setuptools)", "go.mod": "Go modules", "Cargo.toml": "Rust (Cargo)", "pom.xml": "Java (Maven)",
    "build.gradle": "Java/Kotlin (Gradle)", "build.gradle.kts": "Kotlin (Gradle)", "Gemfile": "Ruby (Bundler)",
    "composer.json": "PHP (Composer)", "docker-compose.yml": "Docker Compose", "docker-compose.yaml": "Docker Compose",
}  # fmt: skip
TEST_FILE = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]+\.py$|_test\.(py|go)$|\.(test|spec)\.[jt]sx?$")
NOT_TESTS = re.compile(r"\.(ya?ml|json|toml|md|txt|cfg|ini|snap)$|(^|/)\.[^/]+$")  # config next to the tests
CI_FILE = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$|(^|/)\.gitlab-ci\.ya?ml$|(^|/)\.circleci/config\.ya?ml$")
ENTRY_NAMES = {
    "main.py", "app.py", "__main__.py", "manage.py", "cli.py", "server.py", "wsgi.py", "asgi.py", "index.js", "index.ts",
    "server.js", "server.ts", "app.js", "app.ts", "main.js", "main.ts", "main.jsx", "main.tsx", "App.jsx", "App.tsx",
    "main.go", "main.rs", "lib.rs", "Main.java", "Application.java", "Program.cs",
}  # fmt: skip


def file_texts(chunks: list[dict[str, Any]]) -> dict[str, str]:
    """Each indexed file's text, put back together from its chunks (in line order)."""
    by_path: dict[str, list[dict[str, Any]]] = {}
    for c in chunks:
        by_path.setdefault(c["path"], []).append(c)
    return {p: "\n".join(c["text"] for c in sorted(cs, key=lambda c: c.get("start", 0))) for p, cs in by_path.items()}


def env_vars(texts: dict[str, str], limit: int = 40) -> list[dict[str, Any]]:
    """Environment variable names the code reads, with the files that read them. Names only, never values."""
    found: dict[str, set[str]] = {}
    for path, text in texts.items():
        for pat in ENV_PATTERNS:
            for name in pat.findall(text):
                found.setdefault(name, set()).add(path)
    rows = [{"name": n, "files": sorted(ps)[:3]} for n, ps in sorted(found.items())]
    return rows[:limit]


def dependencies(texts: dict[str, str], limit: int = 25) -> list[dict[str, Any]]:
    """Declared dependencies (names only) from the manifests that were indexed."""
    out: list[dict[str, Any]] = []
    for path, text in sorted(texts.items()):
        base = posixpath.basename(path)
        names: list[str] = []
        if base == "package.json":
            try:
                data = json.loads(text)
            except ValueError:
                continue
            names = list((data.get("dependencies") or {}).keys())
            dev = list((data.get("devDependencies") or {}).keys())
            if names or dev:
                out.append({"file": path, "runtime": names[:limit], "dev": dev[:limit]})
            continue
        if base == "requirements.txt":
            names = [re.split(r"[<>=!~\[; ]", ln.strip(), maxsplit=1)[0] for ln in text.splitlines()]
            names = [n for n in names if n and not n.startswith(("#", "-"))]
        elif base == "pyproject.toml":
            block = re.search(r"(?ms)^dependencies\s*=\s*\[(.*?)\]", text)
            if block:
                names = [
                    re.split(r"[<>=!~\[; ]", s, maxsplit=1)[0] for s in re.findall(r"['\"]([^'\"]+)['\"]", block[1])
                ]
        elif base == "go.mod":
            names = re.findall(r"(?m)^\s*([\w.\-]+/[\w.\-/]+)\s+v[\d.]+", text)
        elif base == "Cargo.toml":
            block = re.search(r"(?ms)^\[dependencies\](.*?)(^\[|\Z)", text)
            if block:
                names = re.findall(r"(?m)^([\w\-]+)\s*=", block[1])
        if names:
            out.append({"file": path, "runtime": sorted(set(names))[:limit], "dev": []})
    return out[:6]


def facts(repo: dict[str, Any], chunks: list[dict[str, Any]]) -> dict[str, Any]:
    """Everything the document states about the code itself, read from the index (no model)."""
    files: list[str] = repo["files"]
    meta: dict[str, str] = repo.get("meta") or {}  # small project files kept at indexing (requirements.txt…)
    texts = {**file_texts(chunks), **meta}
    listed = files + [p for p in meta if p not in set(files)]
    total = sum(repo["languages"].values()) or 1
    folders: dict[str, int] = {}
    for p in files:
        top = p.split("/", 1)[0] if "/" in p else "(root)"
        folders[top] = folders.get(top, 0) + 1
    degree: dict[str, int] = {}
    for a, b in repo.get("edges") or []:
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 2
    # Tests and CI from every path in the archive: a workflow or test file can exist without being indexed
    # (a big repo's cap, or a type CodeLens doesn't read), and "no CI" must not be said when there is one.
    everywhere = sorted(set(repo.get("all_paths") or []) | set(files))
    return {
        "languages": [
            {"name": k, "share": round(v * 100 / total)}
            for k, v in sorted(repo["languages"].items(), key=lambda kv: -kv[1])[:6]
        ],
        "lines": total,
        "files": len(files),
        "folders": sorted(folders.items(), key=lambda kv: (-kv[1], kv[0]))[:12],
        "manifests": [
            {"file": p, "kind": MANIFESTS[posixpath.basename(p)]} for p in listed if posixpath.basename(p) in MANIFESTS
        ][:10],
        "dependencies": dependencies(texts),
        "env": env_vars(texts),
        "tests": [p for p in everywhere if TEST_FILE.search(p) and not NOT_TESTS.search(p)],
        "ci": [p for p in everywhere if CI_FILE.search(p)],
        "entry_points": [p for p in files if posixpath.basename(p) in ENTRY_NAMES and p.count("/") <= 3][:10],
        "central": [p for p, _ in sorted(degree.items(), key=lambda kv: -kv[1]) if p in set(files)][:10],
    }


STATUS = {"pass": "Done", "warn": "Partly", "fail": "Missing", "unknown": "Not checked"}


def _renumber_md(text: str) -> str:
    n = 0

    def number(m: re.Match[str]) -> str:
        nonlocal n
        n += 1
        return f"## {n}. "

    return re.sub(r"(?m)^## (?:\d+\. )?", number, text)


def _renumber_html(page: str) -> str:
    n = 0

    def number(_: re.Match[str]) -> str:
        nonlocal n
        n += 1
        return f"<h2>{n}. "

    return re.sub(r"<h2>(?:\d+\. )?", number, page)


def _where(item: dict[str, Any]) -> str:
    return item["path"] + (f":{item['line']}" if item.get("line") else "")


def _date(now: datetime | None) -> str:
    return (now or datetime.now(UTC)).strftime("%d %b %Y")


def filename(repo: dict[str, Any], ext: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", f"{repo['owner']}-{repo['name']}").strip("-")
    return f"handover-{safe}.{ext}"


def markdown(
    repo: dict[str, Any],
    pack: dict[str, Any],
    f: dict[str, Any],
    now: datetime | None = None,
    ready: dict[str, Any] | None = None,
) -> str:
    """The hand-over document as Markdown (GitHub, Confluence, Notion and most wikis take it as is)."""
    code = lambda p: f"`{p}`"  # noqa: E731
    out: list[str] = [
        f"# Hand-over: {repo['owner']}/{repo['name']}",
        "",
        f"_Prepared with CodeLens on {_date(now)} from "
        + (f"<{repo['url']}>" if repo.get("url") else "an uploaded archive (private)")
        + (f" (branch `{repo['ref']}`)" if repo.get("ref") else "")
        + ". Every file path below exists in the indexed code; commands are copied from the README. Sections marked "
        "**To fill in** need the outgoing owner._",
        "",
        "| Document ID | Version | Status | Classification |",
        "| --- | --- | --- | --- |",
        f"| {doc_id(repo)} | {VERSION} | {DOC_STATUS} | {CLASSIFICATION} |",
        "",
        "## Summary",
        "",
        pack.get("purpose") or "_No summary yet._",
        "",
    ]
    if ready:
        out += [
            "## Hand-over readiness",
            "",
            f"**{ready['score']}/100: {ready['grade']}.** Checked by CodeLens from the code and the file list, not estimated.",
            "",
            "| Check | Status | What CodeLens found | To do |",
            "| --- | --- | --- | --- |",
        ]
        out += [
            f"| {c['title']} | {STATUS[c['status']]} | {c['detail']} | {c['fix'] or '—'} |".replace("\n", " ")
            for c in ready["checks"]
        ]
        out.append("")
    out += [
        "## How it fits together",
        "",
        pack.get("architecture") or "_Not described yet._",
        "",
    ]
    if ready and ready["modules"]["mermaid"]:
        out += [
            "Which part of the code uses which (from the imports; the numbers count imports):",
            "",
            "```mermaid",
            ready["modules"]["mermaid"],
            "```",
            "",
        ]
    out += [
        "## Tech stack",
        "",
        f"- **Size:** {f['files']} files, about {f['lines']:,} lines.",
        "- **Languages:** " + ", ".join(f"{x['name']} {x['share']}%" for x in f["languages"]) + ".",
    ]
    if f["manifests"]:
        out.append(
            "- **Build and packaging:** " + ", ".join(f"{m['kind']} ({code(m['file'])})" for m in f["manifests"]) + "."
        )
    for d in f["dependencies"]:
        if d["runtime"]:
            out.append(f"- **Dependencies in {code(d['file'])}:** " + ", ".join(d["runtime"]) + ".")
        if d["dev"]:
            out.append(f"- **Development-only in {code(d['file'])}:** " + ", ".join(d["dev"]) + ".")
    out += ["", "## Repository map", "", "| Folder | Files |", "| --- | ---: |"]
    out += [f"| {code(name)} | {n} |" for name, n in f["folders"]]
    out += ["", "## Main areas", ""]
    for a in pack.get("areas") or []:
        paths = ", ".join(code(p) for p in a.get("paths") or [])
        out.append(f"- **{a['name']}:** {a['what']}" + (f" Files: {paths}." if paths else ""))
    if not pack.get("areas"):
        out.append("_Not described yet._")
    out += ["", "## Key files", ""]
    if f["entry_points"]:
        out.append("- **Entry points:** " + ", ".join(code(p) for p in f["entry_points"]) + ".")
    if f["central"]:
        out.append("- **Most connected (imported by many others):** " + ", ".join(code(p) for p in f["central"]) + ".")
    if ready:
        r = ready["risks"]
        out += ["", "## Risks to know", ""]
        if r["untested_critical"]:
            out.append("- **Many files depend on these, and no test touches them:** " + ", ".join(
                f"{code(x['path'])} (used by {x['used_by']})" for x in r["untested_critical"]) + ".")  # fmt: skip
        if r["large"]:
            out.append("- **Biggest files (read them with the outgoing owner):** " + ", ".join(
                f"{code(x['path'])} ({x['lines']:,} lines)" for x in r["large"]) + ".")  # fmt: skip
        if r["secrets"]:
            out.append("- **Possible secrets in the code (rotate and remove):** " + ", ".join(
                f"{x['kind']} in {code(_where(x))}" for x in r["secrets"][:8]) + ".")  # fmt: skip
        if r["debt_total"]:
            out.append(f"- **{r['debt_total']} TODO / FIXME / HACK notes**, for example:")
            out += [f"  - {code(_where(x))} {x['tag']}: {x['text']}" for x in r["debt"][:6]]
        if not (r["untested_critical"] or r["large"] or r["secrets"] or r["debt_total"]):
            out.append("Nothing stood out in the indexed code.")
        actions = action_register(ready)
        out += ["", "## Action register", ""]
        if actions:
            out += [
                "Open items to close before or during the hand-over.",
                "",
                "| ID | Action | From check | Status | Owner | Due |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
            out += [f"| {a['id']} | {a['action']} | {a['source']} | {a['status']} |  |  |".replace("\n", " ")
                    for a in actions]  # fmt: skip
        else:
            out.append("No open actions: every readiness check passed.")
    out += ["", "## Run, test and ship", ""]
    if pack.get("run"):
        out += ["From the README:", "", "```sh", *pack["run"], "```", ""]
    else:
        out += ["The README lists no setup commands. **To fill in:** how to run it locally.", ""]
    out.append(
        f"- **Tests:** {len(f['tests'])} test file(s)"
        + (
            ", for example " + ", ".join(code(p) for p in f["tests"][:4])
            if f["tests"]
            else "; none found in the repository"
        )
        + "."
    )
    out.append(
        "- **CI:** "
        + (", ".join(code(p) for p in f["ci"]) if f["ci"] else "no CI workflow found in the repository")
        + "."
    )
    out += ["", "## Configuration", ""]
    if f["env"]:
        out += [
            "Environment variables the code reads (names only; get the values from the outgoing owner, never from chat or email):",
            "",
        ]
        out += ["| Variable | Read in |", "| --- | --- |"]
        out += [f"| {code(e['name'])} | " + ", ".join(code(p) for p in e["files"]) + " |" for e in f["env"]]
    else:
        out.append("No environment variables found in the indexed code.")
    out += ["", "## What to read first", ""]
    for i, s in enumerate(pack.get("reading_path") or [], 1):
        out.append(f"{i}. **{s['title']}** ({code(s['path'])}): {s['explanation']}")
    if ready:
        out += ["", "## Hand-over sessions", "", "A plan for the meetings with the outgoing owner:", ""]
        for i, m in enumerate(ready["sessions"], 1):
            out.append(f"**Session {i}: {m['title']}** ({m['minutes']} min). {m['goal']}")
            if m["open"]:
                out.append("- Open: " + ", ".join(code(p) for p in m["open"]))
            out += [f"- Ask: {q}" for q in m["ask"]]
            out.append("")
    out += ["", "## First week for the new owner", ""]
    for d in pack.get("week_plan") or []:
        out.append(f"**Day {d['day']}: {d['goal']}**")
        out += [
            f"- [ ] {t['text']}"
            + (" (" + ", ".join(code(p) for p in t.get("paths") or []) + ")" if t.get("paths") else "")
            for t in d.get("tasks") or []
        ]
        if d.get("checkpoint"):
            out.append(f"- Checkpoint: {d['checkpoint']}")
        out.append("")
    out += ["## Questions for the hand-over meeting", ""]
    out += [f"- {q}" for q in pack.get("questions") or []]
    out += [
        "",
        "## To fill in by the outgoing owner",
        "",
        "- [ ] **Where it runs:** environments, URLs, how it's deployed and who can deploy.",
        "- [ ] **Access:** repository, CI, cloud and third-party accounts the new owner needs.",
        "- [ ] **Secrets:** where each variable under Configuration is stored and who can rotate it.",
        "- [ ] **Who uses it:** teams, customers or services that depend on it, and how to reach them.",
        "- [ ] **Known issues and risks:** open bugs, fragile areas, debt worth knowing about.",
        "- [ ] **In flight:** open pull requests, half-done work and upcoming deadlines.",
        "- [ ] **People:** who to ask about what.",
        "",
    ]
    if ready and ready["starter"]:
        out += [
            "CodeLens drafted "
            + " and ".join(code(n) for n in ready["starter"])
            + " to start from (in the CodeLens app).",
            "",
        ]
    out += ["## Sign-off", "", "| Role | Name | Signature | Date |", "| --- | --- | --- | --- |"]
    out += [f"| {r} |  |  |  |" for r in SIGNERS]
    out.append("")
    return _renumber_md("\n".join(out))


# ── Registers and document details, shared by the Markdown and the printed document ─────────────────────────
VERSION = "0.1"
DOC_STATUS = "Draft, for the outgoing owner to complete"
CLASSIFICATION = "Internal"


def doc_id(repo: dict[str, Any]) -> str:
    return f"HO-{str(repo.get('id') or 'repo')[:8].upper()}"


def risk_register(ready: dict[str, Any] | None) -> list[dict[str, str]]:
    """What the readiness report found, as numbered risks. The priority is CodeLens's suggestion from the kind of
    risk (a committed secret is high, a TODO is low), stated as such in the document; the owner adjusts it."""
    if not ready:
        return []
    r = ready["risks"]
    rows: list[dict[str, str]] = []
    for x in r["secrets"][:8]:
        rows.append({"risk": "Possible secret committed to the code", "evidence": f"{x['kind']} in {_where(x)}",
                     "priority": "High", "action": "Rotate it, remove it from the code and the git history, and load "
                     "it from the environment."})  # fmt: skip
    for x in r["untested_critical"][:5]:
        rows.append({"risk": "Widely used file that no test touches", "evidence": f"{x['path']} (used by {x['used_by']})",
                     "priority": "Medium", "action": "Add tests before changing it; review it with the outgoing owner."})  # fmt: skip
    if r["large"]:
        rows.append({"risk": "Very large files, hard to change safely",
                     "evidence": ", ".join(f"{x['path']} ({x['lines']:,} lines)" for x in r["large"][:4]),
                     "priority": "Low", "action": "Walk through them in a hand-over session."})  # fmt: skip
    if r["debt_total"]:
        rows.append({"risk": f"{r['debt_total']} TODO / FIXME / HACK notes in the code",
                     "evidence": "; ".join(f"{_where(x)} {x['tag']}: {x['text']}" for x in r["debt"][:3]),
                     "priority": "Low", "action": "Ask which still matter; turn the real ones into tickets."})  # fmt: skip
    return [{"id": f"R-{i:02d}", **row} for i, row in enumerate(rows, 1)]


def action_register(ready: dict[str, Any] | None) -> list[dict[str, str]]:
    """Every readiness check that isn't done, as an open action for the outgoing owner."""
    if not ready:
        return []
    rows = [c for c in ready["checks"] if c["status"] != "pass"]
    return [
        {"id": f"A-{i:02d}", "action": c["fix"] or f"Confirm: {c['title']}", "source": c["title"],
         "status": STATUS[c["status"]]}
        for i, c in enumerate(rows, 1)
    ]  # fmt: skip


# Operational facts only the outgoing owner knows: each a table to fill in (blank rows), never guessed.
FILL_IN = [
    ("Environments", "Where it runs and how it gets there.", ["Environment", "URL / location", "How it's deployed", "Who can deploy"]),
    ("Access", "Accounts the new owner needs.", ["System or account", "Needed for", "Granted by", "Done"]),
    ("Secrets", "Where each variable under Configuration is kept.", ["Variable", "Stored in", "Who can rotate it"]),
    ("Consumers and dependents", "Teams, customers or services that rely on it.", ["Who", "How they use it", "Contact"]),
    ("Known issues", "Open bugs, fragile areas, debt worth knowing about.", ["Issue", "Impact", "Workaround / ticket"]),
    ("Work in flight", "Open pull requests, half-done work, deadlines.", ["Item", "State", "Next step", "Due"]),
    ("Contacts", "Who to ask about what.", ["Area", "Person", "How to reach them"]),
]  # fmt: skip
SIGNERS = ("Outgoing owner", "Incoming owner", "Engineering manager")


# ── The printable document (open it, then "Save as PDF") ───────────────────────────────────────────────────────
# Printed pages: A4 with the document's name and ID on top, and "Page X of Y" below (filled in by to_html).
_PAGE = """
@page{{size:A4;margin:24mm 18mm 20mm;
@top-left{{content:{hl};{font}}}@top-right{{content:{hr};{font}}}
@bottom-left{{content:{fl};{font}}}@bottom-right{{content:"Page " counter(page) " of " counter(pages);{font}}}}}
@page :first{{@top-left{{content:none}}@top-right{{content:none}}@bottom-left{{content:none}}@bottom-right{{content:none}}}}
"""
_CSS = """
:root{--ink:#1b1e23;--muted:#5d636d;--line:#d9dce1;--soft:#f3f4f6;--accent:#c2410c;--band:#1f2937}
*{box-sizing:border-box}html{background:#e9ebef}
body{margin:0;color:var(--ink);font:10.5pt/1.55 "Segoe UI",Inter,system-ui,-apple-system,Arial,sans-serif;
-webkit-print-color-adjust:exact;print-color-adjust:exact}
.sheet{max-width:210mm;margin:24px auto;background:#fff;padding:20mm 18mm;box-shadow:0 1px 6px rgba(0,0,0,.12)}
a{color:inherit}h1,h2,h3{font-weight:650;color:#111318;line-height:1.25}
h2{font-size:15pt;margin:0 0 3mm;padding-bottom:2mm;border-bottom:1.5pt solid var(--band)}
h2 .no,h3 .no{color:var(--accent);margin-right:2.5mm}h3{font-size:11.5pt;margin:6mm 0 2mm}
section{margin:0 0 9mm}p,li{margin:1.5mm 0}ul,ol{padding-left:6mm}
code{font:9pt/1.35 Consolas,"SFMono-Regular",Menlo,monospace;background:var(--soft);padding:0 1.2mm;border-radius:1mm;
word-break:break-word}
pre{background:var(--soft);border:0.5pt solid var(--line);border-left:2pt solid var(--accent);padding:3mm 4mm;
font:9pt/1.5 Consolas,Menlo,monospace;white-space:pre-wrap;word-break:break-word}
table{border-collapse:collapse;width:100%;font-size:9.5pt;margin:2mm 0 3mm}
thead{display:table-header-group}th{background:var(--band);color:#fff;font-weight:600;text-align:left;padding:1.8mm 2.4mm}
td{border-bottom:0.5pt solid var(--line);padding:1.8mm 2.4mm;vertical-align:top}tbody tr:nth-child(even) td{background:#fafafb}
td.n,th.n{text-align:right;white-space:nowrap}td.id,th.id{white-space:nowrap;width:1%}td.k{width:34%;font-weight:600;color:#30343b;background:var(--soft)}
td.blank{height:9mm}.meta{color:var(--muted);font-size:9pt}.note{color:var(--muted);font-size:9pt;margin-top:1mm}
.badge{display:inline-block;white-space:nowrap;font-size:8.5pt;font-weight:650;padding:0.3mm 2mm;border-radius:5mm;border:0.6pt solid}
.s-pass{color:#166534;border-color:#86efac;background:#f0fdf4}.s-warn{color:#92400e;border-color:#fcd34d;background:#fffbeb}
.s-fail{color:#991b1b;border-color:#fca5a5;background:#fef2f2}.s-unknown{color:#475569;border-color:#cbd5e1;background:#f8fafc}
.p-High{color:#991b1b;border-color:#fca5a5;background:#fef2f2}.p-Medium{color:#92400e;border-color:#fcd34d;background:#fffbeb}
.p-Low{color:#475569;border-color:#cbd5e1;background:#f8fafc}
.cover{min-height:245mm;display:flex;flex-direction:column}
.cover .eyebrow{font-size:9pt;letter-spacing:.18em;text-transform:uppercase;color:var(--accent);font-weight:700;margin:12mm 0 3mm}
.cover h1{font-size:28pt;margin:0}.cover .sub{font-size:15pt;color:#30343b;margin:2mm 0 1mm}
.cover .url{color:var(--muted);font-size:10pt;margin-bottom:10mm}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:3mm;margin:4mm 0 8mm}
.kpi{border:0.6pt solid var(--line);border-top:2pt solid var(--band);padding:2.5mm 3mm}
.kpi b{display:block;font-size:15pt;color:#111318}.kpi span{font-size:8.5pt;color:var(--muted)}
.cover .foot{margin-top:auto;font-size:8.5pt;color:var(--muted);border-top:0.5pt solid var(--line);padding-top:3mm}
.toc{break-before:page;break-inside:avoid}.toc ol{list-style:none;padding:0}.toc li{display:flex;gap:3mm;border-bottom:0.5pt dotted var(--line);padding:1mm 0;margin:0}
.toc .no{color:var(--accent);min-width:9mm;font-weight:650}.toc a{text-decoration:none}
.day{font-weight:650;margin:4mm 0 1mm}.todo{list-style:none;padding-left:0}.todo li::before{content:"\\2610\\00a0\\00a0";color:var(--muted)}
.sign td{height:15mm}.asks{margin:0;padding-left:4.5mm}.asks li{margin:0 0 1mm}.bar{max-width:210mm;margin:16px auto 0;display:flex;gap:8px;justify-content:flex-end}
.bar button{font:inherit;font-size:13px;padding:7px 14px;border-radius:999px;border:1px solid #c9ccd3;background:#fff;cursor:pointer}
@media print{html{background:#fff}.bar{display:none}.sheet{margin:0;padding:0;max-width:none;box-shadow:none}
.cover{min-height:auto;height:240mm;break-after:page}.front{break-after:page}h2,h3,.day,h2+p.meta,h3+p.meta,h2+p{break-after:avoid}
tr,pre,.kpi,.toc li,table.form,table.sign{break-inside:avoid}section{break-inside:auto}a{text-decoration:none}}
"""


def _css_str(text: str) -> str:
    """A CSS string literal (page headers and footers are CSS, not HTML)."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def _table(
    head: list[str], rows: list[list[str]], *, num: tuple[int, ...] = (), cls: str = "", ids: bool = False
) -> str:
    """Cells are HTML already. Header rows repeat on every printed page. `ids`: the first column holds IDs (R-01)."""

    def kind(i: int) -> str:
        return " class=n" if i in num else " class=id" if ids and i == 0 else ""

    th = "".join(f"<th{kind(i)}>{h}</th>" for i, h in enumerate(head))
    body = "".join("<tr>" + "".join(f"<td{kind(i)}>{cell}</td>" for i, cell in enumerate(r)) + "</tr>" for r in rows)
    return f"<table{f' class={cls}' if cls else ''}><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"


def _kv(rows: list[tuple[str, str]]) -> str:
    return (
        "<table><tbody>" + "".join(f"<tr><td class=k>{k}</td><td>{v}</td></tr>" for k, v in rows) + "</tbody></table>"
    )


def _blank(head: list[str], rows: int = 3) -> str:
    rows_html = [["&nbsp;"] * len(head) for _ in range(rows)]
    return _table(head, rows_html, cls="form").replace("<td>&nbsp;", "<td class=blank>&nbsp;")


def to_html(
    repo: dict[str, Any],
    pack: dict[str, Any],
    f: dict[str, Any],
    now: datetime | None = None,
    ready: dict[str, Any] | None = None,
) -> str:
    """The same document as one printable HTML page, laid out like a formal knowledge-transfer document: a cover with
    the document's details, document control (revision history, distribution, scope), a table of contents, numbered
    sections, risk and action registers, tables for the outgoing owner to fill in, and a sign-off block. Printed
    (A4), every page carries the document's name and ID and "Page X of Y". No scripts from elsewhere, no assets."""
    e = html.escape
    c = lambda p: f"<code>{e(p)}</code>"  # noqa: E731
    name = f"{repo['owner']}/{repo['name']}"
    did, date = doc_id(repo), _date(now)
    risks, actions = risk_register(ready), action_register(ready)
    sections: list[tuple[str, str]] = []  # (title, body): numbered in order
    sub: dict[str, int] = {}

    def h3(sec: int, title: str) -> str:
        sub[str(sec)] = sub.get(str(sec), 0) + 1
        return f"<h3><span class=no>{sec}.{sub[str(sec)]}</span>{e(title)}</h3>"

    def add(title: str, body: Any) -> None:
        sections.append((title, body(len(sections) + 1) if callable(body) else body))

    # 1. Executive summary
    def summary(n: int) -> str:
        facts_rows = [
            ("Purpose", e(pack.get("purpose") or "Not described yet.")),
            ("Size", f"{f['files']} files, about {f['lines']:,} lines"),
            ("Languages", e(", ".join(f"{x['name']} {x['share']}%" for x in f["languages"]) or "—")),
            ("Tests", f"{len(f['tests'])} test file(s)" if f["tests"] else "None found in the repository"),
            ("Continuous integration", ", ".join(c(p) for p in f["ci"]) if f["ci"] else "None found in the repository"),
        ]
        if ready:
            facts_rows.append(("Hand-over readiness", f"<b>{ready['score']}/100</b>, {e(ready['grade'])}"))
            facts_rows.append(("Open items", f"{len(actions)} action(s), {len(risks)} risk(s) "
                               f"({sum(r['priority'] == 'High' for r in risks)} high)"))  # fmt: skip
        return _kv(facts_rows)

    add("Executive summary", summary)

    if ready:

        def readiness(n: int) -> str:
            rows = [
                [e(x["title"]), f"<span class='badge s-{x['status']}'>{STATUS[x['status']]}</span>", e(x["detail"]),
                 e(x["fix"] or "—")]
                for x in ready["checks"]
            ]  # fmt: skip
            return (
                f"<p><b>{ready['score']}/100: {e(ready['grade'])}.</b> Checked by CodeLens from the code and the file "
                "list, not estimated. Every check that isn't done is listed as an action in the action register.</p>"
                + _table(["Check", "Status", "What CodeLens found", "To do"], rows)
            )

        add("Hand-over readiness", readiness)

    def overview(n: int) -> str:
        out = f"<p>{e(pack.get('architecture') or 'Not described yet.')}</p>"
        if pack.get("areas"):
            out += h3(n, "Main areas") + _table(
                ["Area", "Responsibility", "Key files"],
                [[f"<b>{e(a['name'])}</b>", e(a["what"]), ", ".join(c(p) for p in a.get("paths") or []) or "—"]
                 for a in pack["areas"]],
            )  # fmt: skip
        if ready and ready["modules"]["edges"]:
            out += (
                h3(n, "Module dependencies") + "<p class=meta>Which part of the code uses which, from the imports.</p>"
            )
            out += _table(
                ["From", "Uses", "Imports"],
                [[c(m["from"]), c(m["to"]), str(m["imports"])] for m in ready["modules"]["edges"][:12]],
                num=(2,),
            )
        return out

    add("System overview", overview)

    def stack(n: int) -> str:
        rows = [("Languages", e(", ".join(f"{x['name']} {x['share']}%" for x in f["languages"]) or "—"))]
        if f["manifests"]:
            rows.append(("Build and packaging", ", ".join(f"{e(m['kind'])} ({c(m['file'])})" for m in f["manifests"])))
        for d in f["dependencies"]:
            if d["runtime"]:
                rows.append((f"Dependencies ({c(d['file'])})", e(", ".join(d["runtime"]))))
            if d["dev"]:
                rows.append((f"Development only ({c(d['file'])})", e(", ".join(d["dev"]))))
        return _kv(rows)

    add("Technology stack", stack)

    def structure(n: int) -> str:
        out = _table(["Folder", "Files"], [[c(k), str(v)] for k, v in f["folders"]], num=(1,))
        rows = []
        if f["entry_points"]:
            rows.append(("Entry points", ", ".join(c(p) for p in f["entry_points"])))
        if f["central"]:
            rows.append(("Most connected (imported by many others)", ", ".join(c(p) for p in f["central"])))
        return out + (h3(n, "Key files") + _kv(rows) if rows else "")

    add("Repository structure", structure)

    def build(n: int) -> str:
        out = h3(n, "Run locally")
        out += (
            f"<p class=meta>Copied from the README.</p><pre>{e(chr(10).join(pack['run']))}</pre>"
            if pack.get("run")
            else "<p>The README lists no setup commands. <b>To fill in:</b> how to run it locally.</p>"
        )
        tests = (
            f"{len(f['tests'])} test file(s), for example " + ", ".join(c(p) for p in f["tests"][:4])
            if f["tests"]
            else "None found in the repository"
        )
        ci = ", ".join(c(p) for p in f["ci"]) if f["ci"] else "No CI workflow found in the repository"
        return out + h3(n, "Tests and CI") + _kv([("Tests", tests), ("Continuous integration", ci)])

    add("Build, test and deployment", build)

    def config(n: int) -> str:
        if not f["env"]:
            return "<p>No environment variables found in the indexed code.</p>"
        return (
            "<p>Environment variables the code reads. Names only: get the values from the outgoing owner through the "
            "team's secret store, never by chat or email.</p>"
            + _table(["Variable", "Read in"], [[c(v["name"]), ", ".join(c(p) for p in v["files"])] for v in f["env"]])
        )

    add("Configuration", config)

    if ready:
        add("Risk register", (
            "<p class=meta>Priority is CodeLens's suggestion from the kind of risk; the owners should adjust it.</p>"
            + (_table(["ID", "Risk", "Evidence", "Priority", "Suggested action"],
                      [[r["id"], e(r["risk"]), c(r["evidence"]), f"<span class='badge p-{r['priority']}'>{r['priority']}</span>",
                        e(r["action"])] for r in risks], ids=True)
               if risks else "<p>Nothing stood out in the indexed code.</p>")
        ))  # fmt: skip
        add("Action register", (
            "<p class=meta>Open items to close before or during the hand-over. Owner and due date to be agreed.</p>"
            + (_table(["ID", "Action", "From check", "Status", "Owner", "Due"],
                      [[a["id"], e(a["action"]), e(a["source"]), e(a["status"]), "&nbsp;", "&nbsp;"] for a in actions], ids=True)
               if actions else "<p>No open actions: every readiness check passed.</p>")
        ))  # fmt: skip

        def sessions(n: int) -> str:
            def session(m: dict[str, Any]) -> str:
                files = (
                    f"<div class=note>Open together: {', '.join(c(p) for p in m['open'])}</div>" if m["open"] else ""
                )
                return f"<b>{e(m['title'])}</b><div class=meta>{e(m['goal'])}</div>{files}"

            rows = [
                [str(i), session(m), f"{m['minutes']} min",
                 "<ul class=asks>" + "".join(f"<li>{e(q)}</li>" for q in m["ask"]) + "</ul>" if m["ask"] else "—"]
                for i, m in enumerate(ready["sessions"], 1)
            ]  # fmt: skip
            total = sum(m["minutes"] for m in ready["sessions"])
            return f"<p>{len(rows)} sessions with the outgoing owner, about {total} minutes in all.</p>" + _table(
                ["#", "Session", "Length", "Questions to cover"], rows, num=(0, 2)
            )

        add("Knowledge-transfer sessions", sessions)

    def onboarding(n: int) -> str:
        out = ""
        if pack.get("reading_path"):
            out += h3(n, "Reading path") + _table(
                ["#", "Read", "File", "Why"],
                [[str(i), f"<b>{e(s['title'])}</b>", c(s["path"]), e(s["explanation"])]
                 for i, s in enumerate(pack["reading_path"], 1)],
                num=(0,),
            )  # fmt: skip
        if pack.get("week_plan"):
            out += h3(n, "First week")
            for d in pack["week_plan"]:
                out += f"<p class=day>Day {d['day']}: {e(d['goal'])}</p><ul class=todo>"
                for t in d.get("tasks") or []:
                    paths = ", ".join(c(p) for p in t.get("paths") or [])
                    out += f"<li>{e(t['text'])}" + (f" ({paths})" if paths else "") + "</li>"
                out += "</ul>" + (f"<p class=note>Checkpoint: {e(d['checkpoint'])}</p>" if d.get("checkpoint") else "")
        return out or "<p>Not planned yet.</p>"

    add("Onboarding plan for the incoming owner", onboarding)
    if pack.get("questions"):
        add(
            "Questions for the hand-over meeting",
            "<ol>" + "".join(f"<li>{e(q)}</li>" for q in pack["questions"]) + "</ol>",
        )

    def fill_in(n: int) -> str:
        out = "<p>Only the outgoing owner knows these. CodeLens leaves them blank rather than guess.</p>"
        for title, lead, head in FILL_IN:
            out += h3(n, title) + f"<p class=meta>{e(lead)}</p>"
            if title == "Secrets" and f["env"]:
                out += _table(head, [[c(v["name"]), "&nbsp;", "&nbsp;"] for v in f["env"][:12]])
            else:
                out += _blank(head)
        if ready and ready["starter"]:
            out += (
                "<p class=note>CodeLens drafted "
                + " and ".join(c(x) for x in ready["starter"])
                + " to start from (in the CodeLens app).</p>"
            )
        return out

    add("To fill in by the outgoing owner", fill_in)
    add("Sign-off", (
        "<p>Signing confirms the hand-over sessions took place, the sections above were completed or reviewed, and "
        "open actions have an owner and a due date.</p>"
        + _table(["Role", "Name", "Signature", "Date"], [[f"<b>{r}</b>", "&nbsp;", "&nbsp;", "&nbsp;"] for r in SIGNERS],
                 cls="sign")
    ))  # fmt: skip

    # Front matter: cover, document control, table of contents.
    branch = c(repo["ref"]) if repo.get("ref") else "Default branch"
    kpis = [
        (f"{ready['score']}/100" if ready else "—", "Hand-over readiness"),
        (str(len(risks)), "Risks recorded"),
        (str(len(actions)), "Open actions"),
        (f"{f['files']:,}", "Files analysed"),
    ]
    cover = (
        "<div class=cover><p class=eyebrow>Knowledge transfer</p><h1>Hand-over document</h1>"
        f"<p class=sub>{e(name)}</p>"
        + (f'<p class=url><a href="{e(repo["url"])}">{e(repo["url"])}</a></p>' if repo.get("url") else "")
        + "<div class=kpis>"
        + "".join(f"<div class=kpi><b>{v}</b><span>{k}</span></div>" for v, k in kpis)
        + "</div>"
        + _kv(
            [
                ("Document ID", did),
                ("Version", VERSION),
                ("Status", DOC_STATUS),
                ("Date", date),
                ("Repository", e(name)),
                ("Branch", branch),
                ("Prepared by", "CodeLens (automated code analysis)"),
                ("Outgoing owner", "&nbsp;"),
                ("Incoming owner", "&nbsp;"),
                ("Classification", CLASSIFICATION),
            ]
        )  # fmt: skip
        + f"<p class=foot>{e(CLASSIFICATION)}. Contains no secret values: environment variables are listed by name "
        "only, and possible secrets by file and line.</p></div>"
    )
    control = (
        "<div class=front><section><h2>Document control</h2>"
        "<h3>Revision history</h3>"
        + _table(["Version", "Date", "Author", "Changes"],
                 [[VERSION, date, "CodeLens", "Generated from the repository"]] + [["&nbsp;"] * 4 for _ in range(2)])
        + "<h3>Distribution</h3>" + _blank(["Name", "Role", "Purpose"], 2)
        + "<h3>About this document</h3><ul>"
        "<li><b>Purpose:</b> hand ownership of the code to a new owner without losing what the outgoing owner knows.</li>"
        "<li><b>Sources:</b> the repository's code, file list and README, read by CodeLens. Facts about the code (stack, "
        "settings, tests, CI, risks) are read from it directly; the summary, areas and plans are written by a model "
        "from the README and file list, with every file path checked against the repository.</li>"
        "<li><b>Limits:</b> CodeLens reads the code, not the running system: environments, access, people and known "
        "issues are left for the outgoing owner (section “To fill in by the outgoing owner”).</li>"
        "<li><b>Conventions:</b> file paths are in <code>monospace</code>; IDs R-nn are risks, A-nn are actions.</li>"
        "</ul></section><section class=toc><h2>Contents</h2><ol>"
        + "".join(f"<li><span class=no>{i}</span><a href=\"#s{i}\">{e(t)}</a></li>" for i, (t, _) in enumerate(sections, 1))
        + "</ol></section></div>"
    )  # fmt: skip
    body = "".join(
        f"<section id=s{i}><h2><span class=no>{i}</span>{e(t)}</h2>{b}</section>"
        for i, (t, b) in enumerate(sections, 1)
    )
    page_css = _PAGE.format(
        hl=_css_str(f"Hand-over document: {name}"),
        hr=_css_str(f"{did} · v{VERSION} · {CLASSIFICATION}"),
        fl=_css_str(f"Prepared with CodeLens on {date}"),
        font='font:8.5pt/1.2 "Segoe UI",Arial,sans-serif;color:#6b6f76',
    )
    title = f"Hand-over {repo['owner']}-{repo['name']} {did} v{VERSION}"  # the browser's default PDF file name
    return (
        '<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">'
        f"<title>{e(title)}</title><style>{page_css}{_CSS}</style></head><body>"
        '<div class=bar><button onclick="print()">Print or save as PDF</button></div>'
        f"<main class=sheet>{cover}{control}{body}</main></body></html>"
    )
