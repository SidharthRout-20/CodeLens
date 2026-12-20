"""Shared fixtures: an isolated CodeLens app with a fake embedder, a scripted LLM and a fake GitHub download.

Tests never download models or call external APIs: fast, deterministic, free in CI.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import zipfile

os.environ["ENVIRONMENT"] = "test"  # disables rate limiting; must precede app imports

import numpy as np
import pytest
from fastapi.testclient import TestClient

from codelens.main import create_app
from codelens.search import tokenize
from codelens.settings import CodeLensSettings

DIM = 256
VISITOR = "test-browser-0000000001"


class FakeEmbedder:
    """Hashed bag-of-words vectors: similar wording → high cosine similarity."""

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(DIM, dtype=np.float32)
        for tok in tokenize(text):
            v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % DIM] += 1.0
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed_documents(self, texts):
        return np.stack([self._vec(t) for t in texts]) if texts else np.zeros((0, DIM), np.float32)

    def embed_query(self, text):
        return self._vec(text)


TOUR = {"overview": "A tiny demo app.", "steps": [{"title": "Entry", "path": "app/main.py", "explanation": "Start here."},
        {"title": "Utils", "path": "app/utils.py", "explanation": "Helpers."}, {"title": "UI", "path": "web/index.ts", "explanation": "Front."}]}  # fmt: skip
PACK = {"purpose": "A tiny demo app.", "architecture": "main calls utils; the web client calls the API.",
        "areas": [{"name": "Backend", "what": "The app.", "paths": ["app/main.py", "app/ghost.py"]}],
        "run": ["make deploy"],
        "week": [{"day": 2, "goal": "Read the core", "tasks": [{"text": "Read slugify", "paths": ["app/utils.py"]}]},
                 {"day": 1, "goal": "Run it", "tasks": [{"text": "Open the entry point", "paths": ["app/main.py"]}], "checkpoint": "It runs"}],
        "faq": ["Where does slugify live?"]}  # fmt: skip


class ScriptedLLM:
    """Answers by recognising which product prompt it was given."""

    RULES = [
        ("onboarding tours", TOUR), ("onboarding pack", PACK),
    ]  # fmt: skip

    async def complete(self, system, messages, *, short=False):
        for needle, reply in self.RULES:
            if system and needle.lower() in system.lower():
                return json.dumps(reply)
        return "Answer citing [1]."

    async def stream(self, system, messages):
        yield await self.complete(system, messages)


def make_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("demo-abc/README.md", "# Demo\nA tiny demo app.")
        z.writestr("demo-abc/app/__init__.py", "")
        z.writestr(
            "demo-abc/app/main.py",
            "from app.utils import slugify\n\n\ndef create_app():\n    '''Build the app.'''\n    return slugify('Hello World')\n",
        )
        z.writestr(
            "demo-abc/app/utils.py",
            "import re\n\n\ndef slugify(text):\n    return re.sub(r'\\W+', '-', text).lower()\n",
        )
        z.writestr(
            "demo-abc/web/index.ts", "import { api } from './api'\nexport function boot() {\n  return api()\n}\n"
        )
        z.writestr("demo-abc/web/api.ts", "export const api = () => fetch('/x')\n")
        z.writestr("demo-abc/node_modules/x/index.js", "ignored")
        z.writestr("demo-abc/logo.png", b"\x89PNG\x00\x00binary")
    return buf.getvalue()


def parse_sse(body: str) -> list[tuple[str, dict]]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


class FakeAccounts:
    """Neon Auth stand-in: the JWT "good-<id>" verifies as user <id>."""

    def user_id(self, token: str) -> str:
        from appcore.accounts import SignInError

        if not token.startswith("good-"):
            raise SignInError("bad")
        return token[5:]


@pytest.fixture(autouse=True)
def _fresh_lookups():
    """The /lookup answer cache is per process: each test starts without another test's answers."""
    from codelens.service import LOOKUPS

    LOOKUPS.clear()
    yield
    LOOKUPS.clear()


@pytest.fixture(autouse=True)
def _no_paid_calls(monkeypatch):
    """No test reaches Anthropic: the paid lane (paid.py) is off unless a test gives it a key and a fake client."""
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CODELENS_CLAUDE_MONTHLY_USD"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def settings(tmp_path) -> CodeLensSettings:
    return CodeLensSettings(
        _env_file=None, environment="test", data_dir=tmp_path / "data", admin_api_key=None, anthropic_api_key=None
    )


@pytest.fixture
def app_client(settings):
    """A browser's view of CodeLens: it sends its identity, and GitHub always returns the demo archive."""
    app = create_app(settings, llm_factory=lambda _s: ScriptedLLM(), embedder=FakeEmbedder())
    with TestClient(app) as c:

        async def fetch(owner, repo, ref):
            return make_zip()

        app.state.code.fetcher = fetch
        app.state.accounts = FakeAccounts()
        c.headers["X-Visitor"] = VISITOR
        yield c
