"""CodeLens: onboard onto a public GitHub repository without a KT session.

It indexes the repo, then builds an onboarding pack (what the project is, how it's put together, how to run it, a
reading path and a week-one plan, every file reference checked against the repo) and answers questions with
file-and-line citations.

Pipeline (streamed as SSE progress events):
  download (zip over HTTPS, size-capped, read in memory: no extraction, no zip-slip)
  → filter (text source files only, vendored/build dirs skipped, per-file and file-count caps)
  → chunk  (Python: `ast` functions/classes with exact line ranges; other languages: symbol-boundary regex,
            falling back to 60-line windows)
  → embed  (local FastEmbed, bge-small-en-v1.5) + BM25, fused with Reciprocal Rank Fusion at query time
  → graph  (import edges between files: Python `ast`, JS/TS `import`/`require` relative paths, Go imports under the
            go.mod module, Java/Kotlin `import a.b.C` and `import a.b.*`)

A big repo is cut to fit (MAX_FILES, MAX_CHUNKS) by what matters most, not archive order: source code before tests,
docs and examples, every file keeping at least one searchable chunk where it can; `coverage` says how much was kept.

Beyond questions and the pack: a hand-over readiness report (readiness.py: checks with evidence, risks, a module
map, a meeting plan and starter files) and the hand-over document (handover.py), both deterministic.
"""

from __future__ import annotations

import ast
import asyncio
import datetime as dt
import io
import json
import logging
import os
import posixpath
import re
import secrets
import time
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any

import httpx
import numpy as np
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from rank_bm25 import BM25Okapi

from appcore.ai import Lenient, ask_json, ask_text, clip, llm_failure, sse
from appcore.docstore import DocStore, new_id, now_iso
from appcore.llm import NoCompatibleModelError
from appcore.security import limiter, rate_limit_value
from codelens import handover as handover_doc
from codelens import paid
from codelens import readiness as readiness_report
from codelens.identity import OWNER, account, browser, tenant
from codelens.search import reciprocal_rank_fusion, tokenize

logger = logging.getLogger(__name__)

REPO_URL = re.compile(
    r"^https://github\.com/([A-Za-z0-9][\w.-]{0,38})/([\w.-]{1,100}?)(?:\.git)?(?:/tree/([\w./-]{1,100}))?/?$"
)
MAX_ZIP_MB = 40
# A private repository can come as an upload. One request to the hosted app carries at most 4.5 MB (Vercel), so the
# browser first trims the zip to the files CodeLens reads (see /upload/rules); self-hosted, set CODELENS_UPLOAD_MB.
UPLOAD_MB = 4
UPLOAD_NAME = re.compile(r"^[A-Za-z0-9][\w.-]{0,99}$")
PRIVATE_OWNER = "private"  # an uploaded archive has no GitHub owner: its pack is listed as private/<name>
MAX_FILES = 1500
MAX_FILE_KB = 160
# The default, measured on the deployed backend (17 Dec 2026): embedding runs at 2.4-3.2 pieces a second after ~20 s
# of start-up, and a 1,662-piece repo stopped making progress at 213 s, so 300 finishes in about 2 minutes.
# CODELENS_MAX_CHUNKS overrides it.
MAX_CHUNKS = 300
# Indexes allowed a calendar month (UTC). Vercel's Hobby plan includes 4 Active CPU-hours a month and pauses every
# deployment once they're used up; an index takes about 2 minutes on one vCPU, so 60 use at most about 2 CPU-hours and
# leave the rest for the other apps. CODELENS_MONTHLY_INDEXES overrides it; 0 turns indexing off.
MONTHLY_INDEXES = 60
# New repositories a day (UTC), so a busy day (a post, a link shared around) can't use up the whole month at once.
# CODELENS_DAILY_INDEXES overrides it; 0 turns indexing off. Repos already read still open (REUSE_DAYS).
DAILY_INDEXES = 15
KEEP_DAYS = 30  # an index nobody has opened for this long is deleted (each big repo stores about 4-6 MB)
# The same repo (and branch) indexed this recently is opened again instead of being read from scratch: instant for the
# next person, and no monthly slot or model call spent. Each pack says when its code was read.
REUSE_DAYS = 7
MAX_TENANTS = 1000  # whose list a shared index is on: the most recent this many
SWEEP_EVERY = dt.timedelta(hours=1)  # the clean-up runs at most this often, on index requests
WINDOW_LINES = 60
EMBED_SLICE = 48  # chunks embedded per step while indexing
CODE_EXT = {
    ".py": "python", ".js": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".mjs": "javascript", ".go": "go", ".java": "java", ".kt": "kotlin", ".rs": "rust", ".rb": "ruby",
    ".php": "php", ".cs": "csharp", ".cpp": "cpp", ".c": "c", ".h": "c", ".swift": "swift", ".scala": "scala",
    ".md": "markdown", ".toml": "config", ".yaml": "config", ".yml": "config", ".json": "config",
    ".sql": "sql", ".sh": "shell", ".css": "css", ".html": "html", ".vue": "vue", ".svelte": "svelte",
    ".mod": "config",  # go.mod: the module path Go imports resolve under
}  # fmt: skip
SKIP_DIRS = {"node_modules", "dist", "build", ".git", "vendor", "__pycache__", ".venv", "venv", "target", ".next",
             "coverage", ".idea", ".vscode", "site-packages", "third_party", "out", ".pytest_cache"}  # fmt: skip
SKIP_FILES = re.compile(r"(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|\.min\.(js|css)|\.map)$")
SYMBOL_START = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?\s+(\w+)|class\s+(\w+)|interface\s+(\w+)|"
    r"type\s+(\w+)\s*=|const\s+(\w+)\s*=\s*(?:async\s*)?\(|func\s+(?:\([^)]*\)\s*)?(\w+)|"
    r"(?:public|private|protected|static|\s)+[\w<>\[\],\s]+\s+(\w+)\s*\([^)]*\)\s*\{|fn\s+(\w+)|def\s+(\w+))"
)
# Definitions that don't start with a keyword: `morgan.format('dev', function …)`, `exports.parse = …`,
# `Router.prototype.handle = function …`.
REGISTERED = re.compile(
    r"^\s*(?:[\w$]+\.)+\w+\(\s*['\"]([\w:-]+)['\"]\s*,\s*(?:async\s+)?(?:function|\()|"
    r"^\s*(?:module\.)?exports\.([\w$]+)\s*=|^\s*(?:[\w$]+\.)+([\w$]+)\s*=\s*(?:async\s+)?function"
)
# Control-flow words the method pattern would otherwise take for names (`  if (x) {` is not a function called "if").
NOT_SYMBOLS = {"if", "else", "for", "while", "switch", "catch", "return", "do", "try", "with", "new", "typeof", "await"}


def symbol_at(line: str) -> str | None:
    """The name a line starts defining, or None (control flow is never a definition)."""
    for pattern in (SYMBOL_START, REGISTERED):
        if m := pattern.match(line):
            name = next((g for g in m.groups() if g), None)
            if name and name not in NOT_SYMBOLS:
                return name
    return None


class RepoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(max_length=300)


class LookupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    urls: list[str] = Field(max_length=12)


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=600)


class TourStep(Lenient):
    title: str = Field(max_length=120)
    path: str = Field(max_length=300)
    explanation: str = Field(max_length=800)


class Tour(Lenient):
    overview: str = Field(max_length=1500)
    steps: list[TourStep] = Field(min_length=3, max_length=10)


class Area(Lenient):
    name: str = Field(max_length=80)
    what: str = Field(max_length=400)
    paths: list[str] = Field(default_factory=list, max_length=6)


class Task(Lenient):
    text: str = Field(max_length=300)
    paths: list[str] = Field(default_factory=list, max_length=4)


class PlanDay(Lenient):
    day: int = Field(ge=1, le=5)
    goal: str = Field(max_length=160)
    tasks: list[Task] = Field(default_factory=list, max_length=5)
    checkpoint: str = Field("", max_length=240)


class Pack(Lenient):
    _aliases = {"week": "week_plan", "plan": "week_plan", "modules": "areas", "faq": "questions"}
    purpose: str = Field(max_length=600)
    architecture: str = Field(max_length=1200)
    areas: list[Area] = Field(default_factory=list, max_length=8)
    run: list[str] = Field(default_factory=list, max_length=8)
    week_plan: list[PlanDay] = Field(default_factory=list, max_length=5)
    questions: list[str] = Field(default_factory=list, max_length=6)


ASK_SYSTEM = """You are a senior engineer explaining a codebase. The numbered excerpts below were retrieved from the
repository for this question (the user did not write them); answer using ONLY them.
Cite every claim with [n] (the excerpt number). Mention file paths and function names. Use short paragraphs or
bullets and fenced code only when quoting. Name only files that appear in the excerpts: never guess a path.
If the excerpts don't answer the question, say so plainly and say which of the excerpted files is the closest lead."""

TOUR_SYSTEM = """You create onboarding tours for engineers new to a repository.
Reply with ONE JSON object: {"overview": str (what the project is, its architecture, 4-6 sentences),
 "steps": [{"title": str, "path": str (an existing file path from the list), "explanation": str}] (5-8 steps,
 ordered as a newcomer should read the code: entry points first, then core modules, then supporting code)}"""


PACK_SYSTEM = """You write the onboarding pack a new engineer gets on their first day, replacing a KT session.
Use ONLY the README, file list and connections given. Reply with ONE JSON object:
{"purpose": str (2-3 plain sentences: what the project does and for whom),
 "architecture": str (4-6 sentences: the main parts and how a request or data flows through them),
 "areas": [{"name": str, "what": str (one sentence), "paths": [existing file paths]}] (3-7 areas of the code),
 "run": [str] (setup / run / test commands that appear in the README, copied exactly; [] if it has none),
 "week_plan": [{"day": 1-5, "goal": str, "tasks": [{"text": str, "paths": [existing file paths]}] (2-4 tasks),
   "checkpoint": str (how they know the day went well)}] (exactly 5 days: day 1 set up and run it, then read the
   core flow, then the main areas, then make a small safe change, day 5 review and own a starter task),
 "questions": [str] (5 questions a newcomer would ask about THIS codebase)}
Only use file paths from the list. Never invent commands, services or people."""


_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def code_tokens(text: str) -> list[str]:
    """Search terms for code: identifiers also count as their words (cartTotal → cart total, save_user → save user)."""
    words = _CAMEL.sub(" ", text).replace("_", " ")
    return tokenize(f"{text} {words}")


# ── Chunking ─────────────────────────────────────────────────────────────
def chunk_python(path: str, source: str) -> list[dict[str, Any]]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return chunk_generic(path, source)
    lines = source.splitlines()
    chunks: list[dict[str, Any]] = []
    covered: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and hasattr(node, "end_lineno"):
            start = min([d.lineno for d in getattr(node, "decorator_list", [])] + [node.lineno])
            end = node.end_lineno or start
            if isinstance(node, ast.ClassDef) and end - start > WINDOW_LINES * 2:
                end = start + 15  # big class: header + docstring; methods are chunked on their own
            chunks.append({"path": path, "start": start, "end": end, "symbol": node.name,
                           "text": "\n".join(lines[start - 1 : end])})  # fmt: skip
            covered.update(range(start, end + 1))
    rest = [i for i in range(1, len(lines) + 1) if i not in covered and lines[i - 1].strip()]
    if rest:  # module-level code (imports, constants, main block)
        for i in range(0, len(rest), WINDOW_LINES):
            block = rest[i : i + WINDOW_LINES]
            # the lines aren't next to each other: keep their numbers so findings can point at the right one
            chunks.append({"path": path, "start": block[0], "end": block[-1], "symbol": "(module)", "lines": block,
                           "text": "\n".join(lines[n - 1] for n in block)})  # fmt: skip
    return chunks


DOC_FILE = re.compile(r"(?i)\.(md|mdx|rst|txt|adoc)$|(^|/)(readme|license|contributing|code_of_conduct)[^/]*$")
CHANGELOG = re.compile(r"(?i)(^|/)(changelog|history|changes|news|releases?)[^/]*$")
ABOUT_DOCS = re.compile(r"(?i)\b(readme|docs?|documentation|install|setup|usage|changelog|history|release|license)\b")


def select(chunks: list[dict[str, Any]], fused: list[tuple[str, float]], query: str, k: int) -> list[tuple[str, float]]:
    """The top k by fused rank, but a question about the code gets code: at most 2 doc excerpts and 1 changelog
    excerpt (they mention every feature by name, so they outrank the code that implements it)."""
    caps = (4, 2) if ABOUT_DOCS.search(query) else (2, 1)
    docs = logs = 0
    out = []
    for i, score in fused:
        path = chunks[int(i)]["path"]
        if CHANGELOG.search(path):
            if logs >= caps[1]:
                continue
            logs += 1
        elif DOC_FILE.search(path):
            if docs >= caps[0]:
                continue
            docs += 1
        out.append((i, score))
        if len(out) == k:
            break
    return out


def focus(text: str, query: str, limit: int = 1800) -> str:
    """A long excerpt cut to the lines that match the question (not just its first lines)."""
    if len(text) <= limit:
        return text
    terms = {t for t in code_tokens(query) if len(t) > 2}
    lines = text.splitlines()
    best = max(range(len(lines)), key=lambda n: sum(t in lines[n].lower() for t in terms), default=0)
    start = end = best
    size = len(lines[best]) if lines else 0
    while size < limit and (start > 0 or end < len(lines) - 1):
        if start > 0:
            start -= 1
            size += len(lines[start]) + 1
        if end < len(lines) - 1 and size < limit:
            end += 1
            size += len(lines[end]) + 1
    return ("…\n" if start else "") + "\n".join(lines[start : end + 1]) + ("\n…" if end < len(lines) - 1 else "")


def chunk_generic(path: str, source: str) -> list[dict[str, Any]]:
    lines = source.splitlines()
    starts = [(i + 1, name) for i, ln in enumerate(lines) if (name := symbol_at(ln))]
    chunks: list[dict[str, Any]] = []
    if not starts:
        for i in range(0, len(lines), WINDOW_LINES):
            chunks.append({"path": path, "start": i + 1, "end": min(len(lines), i + WINDOW_LINES), "symbol": None,
                           "text": "\n".join(lines[i : i + WINDOW_LINES])})  # fmt: skip
        return chunks
    if starts[0][0] > 1:
        starts.insert(0, (1, "(header)"))
    for (start, sym), nxt in zip(starts, [s[0] for s in starts[1:]] + [len(lines) + 1], strict=True):
        end = nxt - 1
        for s in range(start, end + 1, WINDOW_LINES * 2):  # split very long symbols
            e = min(end, s + WINDOW_LINES * 2 - 1)
            text = "\n".join(lines[s - 1 : e])
            if text.strip():
                chunks.append({"path": path, "start": s, "end": e, "symbol": sym, "text": text})
    return chunks


# Files that support the code rather than being it: tests, docs, examples, fixtures, benchmarks.
SECONDARY = re.compile(
    r"(?i)(^|/)(tests?|__tests__|spec|specs|testing|testdata|docs?|documentation|examples?|samples?|demos?|"
    r"fixtures?|benchmarks?|e2e)/|(^|/)test_[^/]+\.py$|_test\.(py|go)$|\.(test|spec)\.[jt]sx?$|Tests?\.(java|kt)$"
)
WORKFLOW = re.compile(r"^\.github/workflows/")


def file_rank(path: str) -> tuple[int, int, str]:
    """Which files matter most when a repo is too big to keep whole: the README and CI workflows, then source code,
    then tests, docs, examples and fixtures; shallow paths before deep ones."""
    if ("/" not in path and path.lower().startswith("readme")) or WORKFLOW.match(path):
        tier = 0
    elif SECONDARY.search(path) or DOC_FILE.search(path):
        tier = 2
    else:
        tier = 1
    return tier, path.count("/"), path


def is_source(path: str) -> bool:
    return file_rank(path)[0] < 2


def max_chunks() -> int:
    """MAX_CHUNKS, or CODELENS_MAX_CHUNKS when set to a sensible number (100 or more)."""
    try:
        value = int(os.environ.get("CODELENS_MAX_CHUNKS", ""))
    except ValueError:
        return MAX_CHUNKS
    return value if value >= 100 else MAX_CHUNKS


def _count_setting(name: str, default: int) -> int:
    """A whole number from the environment (0 allowed), or the default when it's unset or not a whole number."""
    try:
        value = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value >= 0 else default


def monthly_indexes() -> int:
    """MONTHLY_INDEXES, or CODELENS_MONTHLY_INDEXES when set to a whole number (0 turns indexing off)."""
    return _count_setting("CODELENS_MONTHLY_INDEXES", MONTHLY_INDEXES)


def daily_indexes() -> int:
    """DAILY_INDEXES, or CODELENS_DAILY_INDEXES when set to a whole number (0 turns indexing off)."""
    return _count_setting("CODELENS_DAILY_INDEXES", DAILY_INDEXES)


def upload_mb() -> int:
    """UPLOAD_MB, or CODELENS_UPLOAD_MB (self-hosted, where no 4.5 MB request limit applies), at most MAX_ZIP_MB."""
    return min(_count_setting("CODELENS_UPLOAD_MB", UPLOAD_MB) or UPLOAD_MB, MAX_ZIP_MB)


def limit_reached(message: str, kind: str, retry_after: float) -> HTTPException:
    """429 with what to show: the sentence, why (kind), and in how many seconds it opens again."""
    seconds = max(1, int(retry_after))
    return HTTPException(
        429, {"message": message, "kind": kind, "retry_after": seconds}, headers={"Retry-After": str(seconds)}
    )


def model_unavailable(exc: Exception) -> HTTPException:
    """A model call that failed, for the browser. Out of free quota: 429 with when to try again; else 503."""
    if isinstance(exc, NoCompatibleModelError) and exc.retry_after:
        kind = "model_quota" if exc.quota else "model_busy"
        return limit_reached(str(exc), kind, exc.retry_after)
    return HTTPException(503, llm_failure(exc))


def budget(chunks: list[dict[str, Any]], limit: int | None = None) -> list[dict[str, Any]]:
    """At most `limit` chunks, spread so every file stays searchable: each file's first chunk (best-ranked files
    first), then source files' further chunks one round at a time, then the rest's. Original order is kept."""
    limit = max_chunks() if limit is None else limit
    if len(chunks) <= limit:
        return chunks
    by_file: dict[str, list[int]] = {}
    for i, c in enumerate(chunks):
        by_file.setdefault(c["path"], []).append(i)
    ranked = sorted(by_file, key=file_rank)
    keep = [by_file[f][0] for f in ranked][:limit]
    for tier in ([f for f in ranked if is_source(f)], [f for f in ranked if not is_source(f)]):
        depth = 1
        while len(keep) < limit:
            row = [by_file[f][depth] for f in tier if depth < len(by_file[f])]
            if not row:
                break
            keep += row[: limit - len(keep)]
            depth += 1
    return [chunks[i] for i in sorted(keep)]


def coverage(files: dict[str, str], chunks: list[dict[str, Any]], source_files: int) -> dict[str, Any]:
    """How much of the repo search can answer from: shown when a big repo was only partly indexed."""
    searchable = {c["path"] for c in chunks}
    return {
        "source_files": max(source_files, sum(1 for p in files if is_source(p))),
        "indexed": len(files),
        "searchable": len(searchable),
        "searchable_source": sum(1 for p in searchable if is_source(p)),
        "partial": len(files) >= MAX_FILES or len(searchable) < len(files),
    }


GO_MODULE = re.compile(r"(?m)^\s*module\s+(\S+)")
GO_IMPORT_BLOCK = re.compile(r"(?ms)^\s*import\s*\((.*?)\)")
GO_IMPORT_LINE = re.compile(r'(?m)^\s*import\s+(?:[\w.]+\s+)?"([^"]+)"')
GO_QUOTED = re.compile(r'"([^"]+)"')
JVM_IMPORT = re.compile(r"(?m)^\s*import\s+(?:static\s+)?([\w.]+?)(\.\*)?\s*(?:;|\s+as\s+\w+|$)")
JVM_EXT = (".java", ".kt")


class ImportLookup:
    """What resolving imports needs, built once per repo (not once per file): the Go module from go.mod and the
    folders of Go files, and Java/Kotlin files by class name and by folder."""

    def __init__(self, files: dict[str, str]) -> None:
        self.go_module = self.go_root = None
        mods = sorted((p for p in files if posixpath.basename(p) == "go.mod"), key=lambda p: p.count("/"))
        if mods and (m := GO_MODULE.search(files[mods[0]])):
            self.go_module, self.go_root = m[1], posixpath.dirname(mods[0])
        self.go_dirs: dict[str, list[str]] = {}
        self.jvm_names: dict[str, list[str]] = {}
        self.jvm_dirs: dict[str, list[str]] = {}
        for p in files:
            if p.endswith(".go") and not p.endswith("_test.go"):
                self.go_dirs.setdefault(posixpath.dirname(p), []).append(p)
            elif p.endswith(JVM_EXT):
                stem = posixpath.splitext(posixpath.basename(p))[0]
                self.jvm_names.setdefault(stem, []).append(p)
                self.jvm_dirs.setdefault(posixpath.dirname(p), []).append(p)

    def go(self, source: str) -> set[str]:
        if not self.go_module:
            return set()
        specs = GO_IMPORT_LINE.findall(source)
        for block in GO_IMPORT_BLOCK.findall(source):
            specs += GO_QUOTED.findall(block)
        out: set[str] = set()
        for spec in specs:
            if spec != self.go_module and not spec.startswith(self.go_module + "/"):
                continue  # the standard library or another module
            folder = posixpath.join(self.go_root or "", spec[len(self.go_module) + 1 :]).strip("/")
            out.update(self.go_dirs.get(folder, []))
        return out

    def jvm(self, source: str) -> set[str]:
        out: set[str] = set()
        for name, star in JVM_IMPORT.findall(source):
            parts = name.split(".")
            if star:
                suffix = "/".join(parts)
                for folder, members in self.jvm_dirs.items():
                    if folder == suffix or folder.endswith("/" + suffix):
                        out.update(members)
                continue
            for cut in (len(parts), len(parts) - 1):  # `import static a.b.C.method`: the class is one name up
                if cut < 1:
                    break
                tail = "/".join(parts[:cut])
                hits = [
                    p for p in self.jvm_names.get(parts[cut - 1], [])
                    if (stem := posixpath.splitext(p)[0]) == tail or stem.endswith("/" + tail)
                ]  # fmt: skip
                if hits:
                    out.update(hits)
                    break
        return out


def imports_of(path: str, source: str, files: set[str], lookup: ImportLookup | None = None) -> set[str]:
    """Edges from `path` to other files in the repo. Go and Java/Kotlin need `lookup` (the go.mod module and the
    class and folder index, built once per repo)."""
    out: set[str] = set()
    base = posixpath.dirname(path)
    if path.endswith(".go"):
        out = lookup.go(source) if lookup else set()
    elif path.endswith(JVM_EXT):
        out = lookup.jvm(source) if lookup else set()
    elif path.endswith(".py"):
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return out
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if node.level:
                    parent = base
                    for _ in range(node.level - 1):
                        parent = posixpath.dirname(parent)
                    names = [posixpath.join(parent, mod.replace(".", "/")).replace("/", ".")] + [
                        posixpath.join(parent, mod.replace(".", "/"), a.name).replace("/", ".") for a in node.names
                    ]
                else:
                    names = [mod] + [f"{mod}.{a.name}" for a in node.names]
            for name in names:
                rel = name.strip(".").replace(".", "/")
                for cand in (f"{rel}.py", f"{rel}/__init__.py"):
                    for f in files:  # match full path or any suffix (src/ layouts)
                        if f == cand or f.endswith("/" + cand):
                            out.add(f)
    else:
        for m in re.finditer(
            r"""(?:import\s[^'"]*?from\s*|import\s*\(?\s*|require\(\s*)['"](\.{1,2}/[^'"]+)['"]""", source
        ):
            target = posixpath.normpath(posixpath.join(base, m[1]))
            for cand in (
                target,
                *(target + e for e in (".ts", ".tsx", ".js", ".jsx", ".mjs", "/index.ts", "/index.tsx", "/index.js")),
            ):
                if cand in files:
                    out.add(cand)
                    break
    out.discard(path)
    return out


def read_zip(blob: bytes, stats: dict[str, int] | None = None) -> tuple[dict[str, str], str]:
    """→ ({path: text}, readme). Reads entries in memory only; never writes archive paths to disk.

    Over MAX_FILES, the files kept are the ones that matter most (file_rank), not whichever the archive lists first.
    `stats`, when given, receives how many files were eligible and how many of those are source code."""
    files: dict[str, str] = {}
    readme = ""
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        eligible: list[tuple[str, zipfile.ZipInfo]] = []
        for info in zf.infolist():
            if info.is_dir() or "/" not in info.filename:
                continue
            path = info.filename.split("/", 1)[1]  # strip the "<repo>-<sha>/" root folder
            parts = path.split("/")
            if any(p in SKIP_DIRS or p.startswith(".") and p not in (".github",) for p in parts[:-1]):
                continue
            ext = Path(path).suffix.lower()
            if ext not in CODE_EXT or SKIP_FILES.search(path) or info.file_size > MAX_FILE_KB * 1024:
                continue
            eligible.append((path, info))
        if stats is not None:
            stats["eligible"] = len(eligible)
            stats["source_files"] = sum(1 for p, _ in eligible if is_source(p))
        for path, info in sorted(eligible, key=lambda e: file_rank(e[0])):
            with zf.open(info) as fh:
                raw = fh.read(MAX_FILE_KB * 1024 + 1)
            if b"\x00" in raw[:2048]:
                continue  # binary
            text = raw.decode("utf-8", errors="replace")
            if path.lower() in ("readme.md", "readme.rst", "readme"):
                readme = text
            files[path] = text
            if len(files) >= MAX_FILES:
                break
    return files, readme


class CodeService:
    def __init__(self, store: DocStore, get_llm, embedder) -> None:  # noqa: ANN001
        self.db = store  # repo metadata as documents; the search index (vectors + chunks) as blobs
        self.get_llm = get_llm
        self.embedder = embedder
        self.fetcher = None  # injectable for tests: async (owner, repo, ref) -> bytes
        self._cache: dict[str, tuple[list[dict[str, Any]], np.ndarray, BM25Okapi]] = {}
        self._swept: dt.datetime | None = None

    def touch(self, repo: dict[str, Any]) -> None:
        """Note that someone opened this repo (its page, a question, the pack), so it isn't cleaned up.
        Written at most every few hours, not on every request."""
        last = repo.get("last_opened")
        now = dt.datetime.now(dt.UTC)
        if last and now - dt.datetime.fromisoformat(last) < dt.timedelta(hours=6):
            return
        self.db.patch("repos", repo["id"], {"last_opened": now_iso()})

    def cleanup(self, now: dt.datetime | None = None) -> int:
        """Delete the indexes (document, chunks and vectors) of repos nobody has opened for KEEP_DAYS days: the free
        database is small. A repo never opened since indexing counts from when it was indexed."""
        cutoff = ((now or dt.datetime.now(dt.UTC)) - dt.timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
        removed = 0
        for r in self.db.list("repos", limit=10_000):
            seen = r.get("last_opened") or r.get("created_at")
            if seen and seen < cutoff:
                self.delete(r["id"])
                removed += 1
        if removed:
            logger.info("codelens: removed %d repo index(es) not opened in %d days", removed, KEEP_DAYS)
        return removed

    def sweep(self) -> None:
        """The clean-up, run lazily on index requests (at most once an hour per process); never blocks indexing."""
        now = dt.datetime.now(dt.UTC)
        if self._swept and now - self._swept < SWEEP_EVERY:
            return
        self._swept = now
        try:
            self.cleanup(now)
        except Exception:  # noqa: BLE001
            logger.exception("codelens: clean-up of old indexes failed")

    def existing(self, url: str, *, with_pack: bool = False, now: dt.datetime | None = None) -> dict[str, Any] | None:
        """The newest complete index of this repo and branch read in the last REUSE_DAYS days, or None. With
        with_pack, only one whose onboarding pack is written (so it opens without any model call)."""
        return self.existing_many([url], with_pack=with_pack, now=now)[url]

    def existing_many(
        self, urls: list[str], *, with_pack: bool = False, now: dt.datetime | None = None
    ) -> dict[str, dict[str, Any] | None]:
        """`existing` for several URLs with one read of the repository list (each row is a whole document)."""
        wanted = {u: m for u in urls if (m := REPO_URL.match(u.strip()))}
        if not wanted:
            return dict.fromkeys(urls)
        since = ((now or dt.datetime.now(dt.UTC)) - dt.timedelta(days=REUSE_DAYS)).isoformat(timespec="seconds")
        rows = [
            r for r in self.db.list("repos", limit=10_000)
            if (r.get("created_at") or "") >= since
            and not r.get("private")  # a private repository's index is only ever its owner's
            and "all_paths" in r  # indexed with every check (older indexes lack the hand-over facts)
            and (r.get("pack") or not with_pack)
        ]  # fmt: skip
        out: dict[str, dict[str, Any] | None] = dict.fromkeys(urls)
        for u, m in wanted.items():
            owner, name, ref = m[1].lower(), m[2].lower(), m[3] or None
            hits = [
                r for r in rows
                if str(r.get("owner", "")).lower() == owner and str(r.get("name", "")).lower() == name
                and (r.get("ref") or None) == ref
            ]  # fmt: skip
            out[u] = max(hits, key=lambda r: r.get("created_at") or "", default=None)
        return out

    def month_left(self, now: dt.datetime | None = None, *, count: bool = False) -> None:
        """Refuse an index once this month's limit (monthly_indexes) or today's (daily_indexes) is used up; with
        count, use one of each up. Checked before the download and counted once the archive has code, so a mistyped
        URL costs nothing. Two indexes starting at the same moment on different servers can both pass the last slot:
        off by one at most per extra server, well inside the CPU allowance the limits protect."""
        now = now or dt.datetime.now(dt.UTC)
        month, day = now.strftime("%Y-%m"), now.strftime("%Y-%m-%d")
        used = int((self.db.get("usage", month) or {}).get("indexes", 0))
        today = int((self.db.get("usage", day) or {}).get("indexes", 0))
        limit, daily = monthly_indexes(), daily_indexes()
        if used >= limit:
            start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            reopens = (start + dt.timedelta(days=32)).replace(day=1)
            done = (
                f"CodeLens has reached this month's limit of {limit} new repositories, so it isn't reading more "
                f"until 1 {reopens:%B}."
                if limit
                else f"CodeLens isn't reading new repositories until 1 {reopens:%B}."
            )
            raise limit_reached(
                f"{done} Repositories already read still open, and so do the examples.",
                "monthly_limit",
                (reopens - now).total_seconds(),
            )
        if today >= daily:
            tomorrow = now.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=1)
            done = (
                f"CodeLens has read today's {daily} new repositories (a free server, so it keeps a daily limit)."
                if daily
                else "CodeLens isn't reading new repositories today."
            )
            raise limit_reached(
                f"{done} Repositories already read still open, and so do the examples.",
                "daily_limit",
                (tomorrow - now).total_seconds(),
            )
        if count:
            self.db.put("usage", {"indexes": used + 1}, id=month)
            self.db.put("usage", {"indexes": today + 1}, id=day)

    async def download(self, owner: str, repo: str, ref: str | None) -> bytes:
        if self.fetcher is not None:
            return await self.fetcher(owner, repo, ref)
        url = f"https://codeload.github.com/{owner}/{repo}/zip/{'refs/heads/' + ref if ref else 'HEAD'}"
        limit = MAX_ZIP_MB * 1024 * 1024
        async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:  # fixed host: no SSRF surface
            async with client.stream("GET", url, headers={"User-Agent": "CodeLens"}) as r:
                if r.status_code == 404:
                    raise HTTPException(404, "Repository not found (it must be public).")
                if r.status_code != 200:
                    raise HTTPException(502, f"GitHub returned {r.status_code}.")
                buf = bytearray()
                async for part in r.aiter_bytes():
                    buf += part
                    if len(buf) > limit:
                        raise HTTPException(413, f"Repository archive is larger than {MAX_ZIP_MB} MB.")
        return bytes(buf)

    async def index(self, url: str) -> AsyncIterator[dict[str, Any]]:
        m = REPO_URL.match(url.strip())
        if not m:
            raise HTTPException(422, "Use a public GitHub URL like https://github.com/owner/repo")
        owner, name, ref = m[1], m[2], m[3]
        if ref and (".." in ref or ref.startswith("/")):
            raise HTTPException(422, "Invalid branch name.")
        if (hit := self.existing(url)) is not None:  # read recently: open it (no download, no slot, no model call)
            self.touch(hit)
            yield {"event": "stage", "stage": "download", "detail": f"{owner}/{name}: already read"}
            yield {"event": "done", "repo": public(hit), "reused": True}
            return
        self.month_left()
        yield {"event": "stage", "stage": "download", "detail": f"{owner}/{name}"}
        blob = await self.download(owner, name, ref)
        async for ev in self.read_archive(
            blob, owner=owner, name=name, ref=ref, url=f"https://github.com/{owner}/{name}"
        ):
            yield ev

    async def index_upload(self, blob: bytes, name: str) -> AsyncIterator[dict[str, Any]]:
        """A private repository uploaded as a zip. Its pack is never reused for anyone else, and opens only for whoever
        uploaded it or someone they gave its link (with its key) to."""
        if not UPLOAD_NAME.match(name):
            raise HTTPException(422, "Name it with letters, digits, dots, dashes or underscores.")
        if not zipfile.is_zipfile(io.BytesIO(blob)):
            raise HTTPException(422, "That file isn't a zip archive.")
        self.month_left()
        yield {"event": "stage", "stage": "download", "detail": f"{name}: uploaded, private"}
        async for ev in self.read_archive(blob, owner=PRIVATE_OWNER, name=name, ref=None, url=None, private=True):
            yield ev

    async def read_archive(
        self, blob: bytes, *, owner: str, name: str, ref: str | None, url: str | None, private: bool = False
    ) -> AsyncIterator[dict[str, Any]]:
        """Everything after the download: read the files, chunk, embed, map imports, and save the index."""
        cpu0 = time.process_time()  # this server's CPU spent on the index: what the monthly limit is set from
        yield {"event": "stage", "stage": "read", "detail": f"{len(blob) / 1e6:.1f} MB archive"}
        stats: dict[str, int] = {}
        files, readme = await asyncio.to_thread(read_zip, blob, stats)
        extra = await asyncio.to_thread(readiness_report.archive_meta, blob)  # every path + .env.example, CODEOWNERS…
        if not files:
            raise HTTPException(422, "No supported source files found in this repository.")
        self.month_left(count=True)
        langs: dict[str, int] = {}
        for p, t in files.items():
            lang = CODE_EXT[Path(p).suffix.lower()]
            langs[lang] = langs.get(lang, 0) + t.count("\n") + 1
        yield {"event": "preview", **preview_of(files, langs, readme)}
        yield {"event": "stage", "stage": "chunk", "detail": f"{len(files)} files"}
        chunks: list[dict[str, Any]] = []
        for path, text in files.items():
            if CODE_EXT[Path(path).suffix.lower()] == "python":
                chunks += chunk_python(path, text)
            else:
                chunks += chunk_generic(path, text)
        chunks = budget([c for c in chunks if c["text"].strip()])
        cover = coverage(files, chunks, stats.get("source_files", 0))
        yield {"event": "stage", "stage": "embed", "detail": f"{len(chunks)} chunks"}
        texts = [f"{c['path']} {c['symbol'] or ''}\n{c['text'][:1500]}" for c in chunks]
        parts = []
        for i in range(0, len(texts), EMBED_SLICE):  # in slices: bounded memory, and progress the reader can see
            parts.append(np.asarray(await asyncio.to_thread(self.embedder.embed_documents, texts[i : i + EMBED_SLICE])))
            yield {"event": "progress", "done": min(i + EMBED_SLICE, len(texts)), "total": len(texts)}
        vectors = np.concatenate(parts) if parts else np.zeros((0, 0), dtype=np.float32)
        yield {"event": "stage", "stage": "graph", "detail": "import edges"}
        file_set, lookup = set(files), ImportLookup(files)
        edges = sorted({(src, dst) for src, text in files.items() for dst in imports_of(src, text, file_set, lookup)})
        cpu_s = round(time.process_time() - cpu0, 1)
        logger.info("codelens: indexed %s/%s: %d chunks, %.1f s of CPU", owner, name, len(chunks), cpu_s)
        yield {"event": "found", "edges": len(edges), "symbols": sum(1 for c in chunks if c.get("symbol")),
               "coverage": cover}  # fmt: skip

        repo_id = new_id()
        buf = io.BytesIO()
        np.save(buf, np.asarray(vectors, dtype=np.float32))
        self.db.put_blob(f"{repo_id}.npy", buf.getvalue())
        self.db.put_blob(f"{repo_id}.json", json.dumps(chunks).encode("utf-8"))
        doc = self.db.put(
            "repos",
            {
                "owner": owner, "name": name, "ref": ref, "url": url,
                "files": sorted(files), "file_lines": {p: t.count("\n") + 1 for p, t in files.items()},
                "edges": edges, "languages": dict(sorted(langs.items(), key=lambda kv: -kv[1])),
                "chunks": len(chunks), "coverage": cover, "readme": readme[:6000], "tour": None, "pack": None,
                "cpu_s": cpu_s, **extra,
                # Private: kept out of reuse and lookups; the key lets the owner share it (only they are told it).
                **({"private": True, "share_key": secrets.token_urlsafe(24)} if private else {}),
            },
            id=repo_id,
        )  # fmt: skip
        yield {"event": "done", "repo": public(doc)}

    def _load(self, repo_id: str) -> tuple[list[dict[str, Any]], np.ndarray, BM25Okapi]:
        if repo_id not in self._cache:
            raw_chunks, raw_vecs = self.db.get_blob(f"{repo_id}.json"), self.db.get_blob(f"{repo_id}.npy")
            if raw_chunks is None or raw_vecs is None:
                raise KeyError(repo_id)
            chunks = json.loads(raw_chunks)
            vecs = np.load(io.BytesIO(raw_vecs))
            bm25 = BM25Okapi([code_tokens(f"{c['path']} {c['symbol'] or ''} {c['text']}") or ["_"] for c in chunks])
            self._cache = {repo_id: (chunks, vecs, bm25)}  # keep one repo hot
        return self._cache[repo_id]

    async def search(self, repo_id: str, query: str, k: int = 8) -> list[dict[str, Any]]:
        chunks, vecs, bm25 = await asyncio.to_thread(self._load, repo_id)
        q = np.asarray(await asyncio.to_thread(self.embedder.embed_query, query), dtype=np.float32)
        sims = (vecs @ q) / (np.linalg.norm(vecs, axis=1) * (np.linalg.norm(q) or 1) + 1e-9)
        dense = [str(i) for i in np.argsort(-sims)[:40]]
        lexical = [str(i) for i in np.argsort(-bm25.get_scores(code_tokens(query)))[:40]]
        fused = sorted(reciprocal_rank_fusion([dense, lexical]).items(), key=lambda kv: -kv[1])
        return [{**chunks[int(i)], "score": round(s, 4)} for i, s in select(chunks, fused, query, k)]

    async def ask(self, repo: dict[str, Any], question: str) -> dict[str, Any]:
        hits = await self.search(repo["id"], question)
        context = "\n\n".join(
            f"[{n}] {h['path']} L{h['start']}-{h['end']} ({h['symbol'] or 'block'})\n```\n{focus(h['text'], question)}\n```"
            for n, h in enumerate(hits, start=1)
        )
        with paid.reading(repo):  # if the free tier is out, Claude's model is picked from this repository
            answer = await ask_text(
                self.get_llm,
                ASK_SYSTEM,
                f"REPOSITORY: {repo['owner']}/{repo['name']}\n\n{context}\n\nQUESTION: {question}",
                task="codelens.ask",
            )
        return {"answer": answer.strip(), "sources": [{"n": n, **h} for n, h in enumerate(hits, start=1)]}

    async def tour(self, repo: dict[str, Any]) -> dict[str, Any]:
        if repo.get("tour"):
            return repo["tour"]
        files = repo["files"]
        degree: dict[str, int] = {}
        for a, b in repo["edges"]:
            degree[a] = degree.get(a, 0) + 1
            degree[b] = degree.get(b, 0) + 2
        central = sorted(files, key=lambda f: -degree.get(f, 0))[:25]
        prompt = (
            f"REPO: {repo['owner']}/{repo['name']}  LANGUAGES: {repo['languages']}\n\nREADME:\n{clip(repo.get('readme') or '(none)', 3500)}\n\n"
            f"FILES ({len(files)}):\n" + "\n".join(files[:250]) + "\n\nMOST CONNECTED FILES:\n" + "\n".join(central)
        )
        with paid.reading(repo):
            tour = await ask_json(self.get_llm, TOUR_SYSTEM, prompt, Tour, task="codelens.tour")
        steps = [s for s in tour.steps if s.path in set(files)] or tour.steps  # drop hallucinated paths
        result = {"overview": tour.overview, "steps": [s.model_dump() for s in steps]}
        self.db.patch("repos", repo["id"], {"tour": result})
        return result

    async def pack(self, repo: dict[str, Any]) -> dict[str, Any]:
        """The onboarding pack: generated once per repo, every file path checked against the index."""
        if repo.get("pack"):
            return repo["pack"]
        tour = await self.tour(repo)
        files = repo["files"]
        degree: dict[str, int] = {}
        for a, b in repo["edges"]:
            degree[a] = degree.get(a, 0) + 1
            degree[b] = degree.get(b, 0) + 2
        central = sorted(files, key=lambda f: -degree.get(f, 0))[:30]
        prompt = (
            f"REPO: {repo['owner']}/{repo['name']}  LANGUAGES: {repo['languages']}\n\n"
            f"README:\n{clip(repo.get('readme') or '(none)', 5000)}\n\n"
            f"FILES ({len(files)}):\n" + "\n".join(files[:300]) + "\n\nMOST CONNECTED FILES:\n" + "\n".join(central)
        )
        with paid.reading(repo):
            raw = await ask_json(self.get_llm, PACK_SYSTEM, prompt, Pack, task="codelens.pack")
        known = set(files)
        readme = repo.get("readme") or ""

        def real(paths: list[str]) -> list[str]:
            return [x for x in paths if x in known]

        result = {
            "purpose": raw.purpose,
            "architecture": raw.architecture,
            "areas": [{**a.model_dump(), "paths": real(a.paths)} for a in raw.areas],
            # Commands are shown only when they really appear in the README (never invented).
            "run": [c for c in raw.run if c.strip() and c.strip() in readme],
            "reading_path": tour["steps"],
            "week_plan": [
                {**d.model_dump(), "tasks": [{**t.model_dump(), "paths": real(t.paths)} for t in d.tasks]}
                for d in sorted(raw.week_plan, key=lambda d: d.day)
            ],
            "questions": raw.questions,
        }
        self.db.patch("repos", repo["id"], {"pack": result})
        LOOKUPS.clear()  # this repo now opens instantly: say so on this server's next lookup
        return result

    async def readiness(self, repo: dict[str, Any]) -> dict[str, Any]:
        """Is it ready to hand over? Deterministic checks, risks, module map, meeting plan and starter files."""
        chunks, _, _ = await asyncio.to_thread(self._load, repo["id"])
        return await asyncio.to_thread(readiness_report.assess, repo, chunks, repo.get("pack"))

    async def handover(self, repo: dict[str, Any]) -> dict[str, Any]:
        """The hand-over document (Markdown + printable HTML): the pack, plus facts read from the code itself."""
        pack = await self.pack(repo)
        chunks, _, _ = await asyncio.to_thread(self._load, repo["id"])
        facts = handover_doc.facts(repo, chunks)
        ready = await asyncio.to_thread(readiness_report.assess, repo, chunks, pack)
        return {
            "markdown": handover_doc.markdown(repo, pack, facts, ready=ready),
            "html": handover_doc.to_html(repo, pack, facts, ready=ready),
            "filename": handover_doc.filename(repo, "md"),
            "html_filename": handover_doc.filename(repo, "html"),
        }

    def snippet(self, repo_id: str, path: str, start: int, end: int) -> dict[str, Any]:
        chunks, _, _ = self._load(repo_id)
        parts = sorted((c for c in chunks if c["path"] == path), key=lambda c: c["start"])
        text = "\n".join(c["text"] for c in parts if c["end"] >= start and c["start"] <= end)
        return {"path": path, "start": start, "end": end, "text": text}

    def delete(self, repo_id: str) -> None:
        for ext in ("npy", "json"):
            self.db.delete_blob(f"{repo_id}.{ext}")
        self._cache.pop(repo_id, None)
        self.db.delete("repos", repo_id)
        LOOKUPS.clear()


def preview_of(files: dict[str, str], langs: dict[str, int], readme: str) -> dict[str, Any]:
    """What CodeLens has found so far, shown while it keeps working: real numbers, never placeholders."""
    total = sum(langs.values()) or 1
    folders: dict[str, int] = {}
    for p in files:
        top = p.split("/", 1)[0] if "/" in p else "(root)"
        folders[top] = folders.get(top, 0) + 1
    heading = (ln.lstrip("# ").strip() for ln in readme.splitlines() if ln.startswith("#"))
    title = next((h for h in heading if h), "")
    step = max(1, len(files) // 40)
    return {
        "files": len(files),
        "lines": total,
        "languages": [
            {"name": k, "share": round(v * 100 / total)} for k, v in sorted(langs.items(), key=lambda kv: -kv[1])[:5]
        ],
        "folders": [k for k, _ in sorted(folders.items(), key=lambda kv: -kv[1])[:6]],
        "sample": sorted(files)[::step][:40],
        "title": title[:120],
    }


# Recent /lookup answers on this server: URLs → (expires at, answer). Cleared when a pack is written or a repo deleted.
LOOKUP_TTL_S = 60
LOOKUPS: dict[tuple[str, ...], tuple[float, dict[str, str | None]]] = {}


def public(doc: dict[str, Any]) -> dict[str, Any]:
    # tenants: whose list it's on (hashed ids), nobody else's business. share_key: only its owner is told it (get_repo).
    hidden = ("readme", "file_lines", "pack", "all_paths", "meta", "tenants", "share_key")
    return {k: v for k, v in doc.items() if k not in hidden}


# ── API ───────────────────────────────────────────────────────────────────
def get_code(request: Request) -> CodeService:
    return request.app.state.code


Code = Annotated[CodeService, Depends(get_code)]
router = APIRouter(prefix="/api/code", tags=["codelens"])


def caller(request: Request) -> str | None:
    """Who is asking, when they say (the signed-in account, else this browser); None for nobody. Never 401s."""
    return account(request, request.headers.get("authorization")) or browser(request.headers.get("x-visitor"))


def can_open(doc: dict[str, Any], who: str | None, key: str | None) -> bool:
    """Public GitHub code opens for anyone with the link. A private repository opens for whoever indexed it, or for
    a request carrying its share key (the owner's "Share with a new joiner" link puts it after a #, so it never
    reaches a server log)."""
    if not doc.get("private"):
        return True
    if who and who in (doc.get("tenants") or []):
        return True
    want = doc.get("share_key") or ""
    return bool(key and want and secrets.compare_digest(key.encode(), want.encode()))


def _repo(svc: CodeService, repo_id: str, request: Request) -> dict[str, Any]:
    """The repository, if this request may open it. A private one it may not open answers 404, as if it weren't there."""
    doc = svc.db.get("repos", repo_id[:40])
    # Who is asking is looked up only for private code: an expired sign-in never blocks a public pack.
    if doc is None or doc.get("private") and not can_open(doc, caller(request), request.headers.get("x-pack-key")):
        raise HTTPException(404, "Repository not indexed.")
    return doc


# Whose list a repository is on. Public GitHub code opens for anyone with its link (share it with a new joiner);
# private code only as can_open says. The list and deleting are per person (identity.py).
Who = Annotated[str, Depends(tenant)]


def _mine(doc: dict[str, Any], who: str) -> bool:
    tenants = doc.get("tenants")
    return who in tenants if tenants is not None else who == OWNER  # made before identities: the site owner's


@router.post("/repos")
@limiter.limit("5/minute")
async def index_repo(request: Request, body: RepoIn, svc: Code, who: Who) -> StreamingResponse:
    await asyncio.to_thread(svc.sweep)  # drop indexes nobody has opened for KEEP_DAYS days
    return indexing(svc, who, svc.index(body.url), bad_zip="GitHub returned an invalid archive.")


def indexing(svc: CodeService, who: str, run: AsyncIterator[dict[str, Any]], *, bad_zip: str) -> StreamingResponse:
    """An index's progress as Server-Sent Events; the finished repository goes on the caller's list."""

    async def events() -> AsyncIterator[str]:
        try:
            async for ev in run:
                if ev.get("event") == "done" and ev.get("repo", {}).get("id"):
                    add_tenant(svc, ev["repo"]["id"], who, reused=bool(ev.get("reused")))
                yield sse(ev.pop("event"), ev)
        except HTTPException as exc:
            yield sse("error", exc.detail if isinstance(exc.detail, dict) else {"message": exc.detail})
        except zipfile.BadZipFile:
            yield sse("error", {"message": bad_zip})
        except httpx.HTTPError:
            yield sse("error", {"message": "Couldn't reach GitHub. Check the connection and try again."})
        except Exception as exc:  # noqa: BLE001
            yield sse("error", {"message": llm_failure(exc)})

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@router.get("/upload/rules")
def upload_rules() -> dict[str, Any]:
    """What the browser keeps from a zip before uploading it: the files CodeLens reads (code, docs, config), the few
    small files the hand-over checks read whole, and every other path's name only. Served from the same constants
    the server reads by, so the two never drift apart."""
    return {
        "max_upload_mb": upload_mb(),
        "code_ext": sorted(CODE_EXT),
        "skip_dirs": sorted(SKIP_DIRS),
        "skip_parts": sorted(readiness_report.SKIP_PARTS),
        "skip_files": SKIP_FILES.pattern,
        "meta_file": readiness_report.META_FILE.pattern.removeprefix("(?i)"),  # case-insensitive: the browser adds "i"
        "max_file_kb": MAX_FILE_KB,
        "max_meta_kb": readiness_report.MAX_META_KB,
        "max_paths": readiness_report.MAX_PATHS,
    }


@router.post("/upload")
@limiter.limit("5/minute")
async def upload_repo(request: Request, svc: Code, who: Who, name: str = "") -> StreamingResponse:
    """A private repository as a zip (the raw request body; the browser trims it first). Progress comes back as the
    same events as /repos."""
    limit = upload_mb() * 1024 * 1024
    if int(request.headers.get("content-length") or 0) > limit:
        raise HTTPException(413, f"The trimmed archive is over {upload_mb()} MB, the most the online version takes.")
    blob = bytearray()
    async for part in request.stream():
        blob += part
        if len(blob) > limit:
            raise HTTPException(
                413, f"The trimmed archive is over {upload_mb()} MB, the most the online version takes."
            )
    await asyncio.to_thread(svc.sweep)
    return indexing(svc, who, svc.index_upload(bytes(blob), name.strip()), bad_zip="That zip couldn't be read.")


def add_tenant(svc: CodeService, repo_id: str, who: str, *, reused: bool) -> None:
    """Put a repo on someone's list. A reused index keeps whoever already has it (it's shared); a reused one made
    before identities existed is the site owner's."""
    doc = svc.db.get("repos", repo_id) or {}
    current = (doc.get("tenants") if doc.get("tenants") is not None else [OWNER]) if reused else []
    if who not in current:
        svc.db.patch("repos", repo_id, {"tenants": [*current, who][-MAX_TENANTS:]})


@router.post("/lookup")
@limiter.limit("30/minute")
def lookup(request: Request, body: LookupIn, svc: Code) -> dict[str, str | None]:
    """For each URL, the id of a recent index whose pack is ready (it opens instantly), or None.

    Every start page asks this about the same example repos, so answers are kept for LOOKUP_TTL_S on each server:
    a burst of visitors costs one read of the repository list, not one per visitor."""
    key, now = tuple(body.urls), time.monotonic()
    cached = LOOKUPS.get(key)
    if cached and cached[0] > now:
        return cached[1]
    hits = svc.existing_many(body.urls, with_pack=True)
    answer = {u: (hit["id"] if hit else None) for u, hit in hits.items()}
    if len(LOOKUPS) >= 256:  # many different URL lists: start over rather than grow
        LOOKUPS.clear()
    LOOKUPS[key] = (now + LOOKUP_TTL_S, answer)
    return answer


@router.post("/claim")
def claim_repos(
    request: Request,
    svc: Code,
    authorization: Annotated[str | None, Header()] = None,
    x_visitor: Annotated[str | None, Header()] = None,
) -> dict[str, int]:
    """Just signed in: the repos this browser indexed join the account's list (on every device)."""
    to, came_from = account(request, authorization), browser(x_visitor)
    if not to:
        raise HTTPException(401, "Sign in first.")
    moved = 0
    for r in svc.db.list("repos", limit=500):
        tenants = r.get("tenants") or []
        if came_from in tenants and to not in tenants:
            svc.db.patch("repos", r["id"], {"tenants": [t for t in tenants if t != came_from] + [to]})
            moved += 1
    return {"moved": moved}


@router.get("/repos")
def list_repos(svc: Code, who: Who) -> list[dict[str, Any]]:
    """Your repositories (each person sees only the ones they indexed)."""
    return [public(r) for r in svc.db.list("repos", limit=500) if _mine(r, who)][:50]


@router.get("/repos/{repo_id}")
def get_repo(request: Request, repo_id: str, svc: Code) -> dict[str, Any]:
    doc = _repo(svc, repo_id, request)
    svc.touch(doc)
    out = public(doc)
    if doc.get("private") and caller(request) in (doc.get("tenants") or []):
        out["share_key"] = doc.get("share_key")  # the owner's, to share the pack with a new joiner
    return out


@router.delete("/repos/{repo_id}", status_code=204)
def delete_repo(request: Request, repo_id: str, svc: Code, who: Who) -> None:
    """Only the person who indexed it can remove it (anyone else gets 404, as if it weren't there)."""
    doc = _repo(svc, repo_id, request)
    if not _mine(doc, who):
        raise HTTPException(404, "Repository not indexed.")
    svc.delete(repo_id[:40])


@router.post("/repos/{repo_id}/ask")
@limiter.limit(rate_limit_value)
async def ask(request: Request, repo_id: str, body: AskIn, svc: Code) -> dict[str, Any]:
    repo = _repo(svc, repo_id, request)
    svc.touch(repo)
    try:
        return await svc.ask(repo, body.question)
    except Exception as exc:  # noqa: BLE001
        raise model_unavailable(exc) from None


@router.post("/repos/{repo_id}/tour")
@limiter.limit(rate_limit_value)
async def tour(request: Request, repo_id: str, svc: Code) -> dict[str, Any]:
    repo = _repo(svc, repo_id, request)
    try:
        return await svc.tour(repo)
    except Exception as exc:  # noqa: BLE001
        raise model_unavailable(exc) from None


@router.post("/repos/{repo_id}/pack")
@limiter.limit(rate_limit_value)
async def pack(request: Request, repo_id: str, svc: Code) -> dict[str, Any]:
    repo = _repo(svc, repo_id, request)
    svc.touch(repo)
    try:
        return await svc.pack(repo)
    except Exception as exc:  # noqa: BLE001
        raise model_unavailable(exc) from None


@router.post("/repos/{repo_id}/handover")
@limiter.limit(rate_limit_value)
async def handover(request: Request, repo_id: str, svc: Code) -> dict[str, Any]:
    """A hand-over document to download and share (Markdown, and HTML to print or save as PDF)."""
    repo = _repo(svc, repo_id, request)
    try:
        return await svc.handover(repo)
    except KeyError:
        raise HTTPException(404, "This repository's index is gone. Index it again.") from None
    except Exception as exc:  # noqa: BLE001
        raise model_unavailable(exc) from None


@router.get("/repos/{repo_id}/readiness")
@limiter.limit("20/minute")
async def readiness(request: Request, repo_id: str, svc: Code) -> dict[str, Any]:
    repo = _repo(svc, repo_id, request)
    try:
        return await svc.readiness(repo)
    except KeyError as exc:
        raise HTTPException(404, "This repository's index is gone. Index it again.") from exc


@router.get("/repos/{repo_id}/file")
def file_snippet(
    request: Request, repo_id: str, path: str, svc: Code, start: int = 1, end: int = 200
) -> dict[str, Any]:
    repo = _repo(svc, repo_id, request)
    if path not in set(repo["files"]):  # only paths we indexed
        raise HTTPException(404, "File not in index.")
    return svc.snippet(repo["id"], path, max(1, start), min(max(start, end), start + 400))
