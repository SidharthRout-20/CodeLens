"""The router observatory: real routing (appcore's LLMRouter) over a fake Groq, kept and explained in CodeLens's DB."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from appcore.llm import get_router, set_call_sink
from appcore.llm.chat import build_llm
from appcore.llm.transport import ChatResult, ProviderError
from codelens.main import create_app
from codelens.routerlog import COLLECTION, summarize
from tests.conftest import VISITOR, FakeEmbedder, ScriptedLLM, make_zip, parse_sse

QUESTION = "how is slugify implemented in this secret-sauce project?"


class FakeGroq:
    """Groq's API as the router sees it: a model list, chat replies with usage and rate-limit headers."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.fail: dict[str, ProviderError] = {}  # model → the error it raises once

    async def list_models(self):
        ids = ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-safeguard-20b")
        return [{"id": m, "active": True, "context_window": 131_072} for m in ids]

    async def chat(self, model, messages, params):
        self.calls.append(model)
        if err := self.fail.pop(model, None):
            raise err
        system = messages[0]["content"] if messages[0]["role"] == "system" else ""
        text = await ScriptedLLM().complete(system, messages[1:])  # the same replies the other tests script
        headers = {"x-ratelimit-limit-requests": "1000", "x-ratelimit-remaining-requests": "990",
                   "x-ratelimit-reset-requests": "1h0m0s"}  # fmt: skip
        return ChatResult(text=text, input_tokens=1200, output_tokens=300, headers=headers)


@pytest.fixture
def routed(tmp_path):
    """CodeLens with the real Groq router; only the HTTP calls to Groq are faked."""
    from codelens.settings import CodeLensSettings

    s = CodeLensSettings(_env_file=None, environment="test", data_dir=tmp_path / "data", llm_provider="groq",
                         groq_api_key="test-key", admin_api_key=None)  # fmt: skip
    groq = FakeGroq()
    get_router(s)._transport = groq
    app = create_app(s, llm_factory=build_llm, embedder=FakeEmbedder())
    with TestClient(app) as c:

        async def fetch(owner, repo, ref):
            return make_zip()

        app.state.code.fetcher = fetch
        c.headers["X-Visitor"] = VISITOR
        yield c, groq, app
    set_call_sink(None)


def _index(c) -> str:
    return parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/demo"}).text)[-1][1]["repo"]["id"]


def test_every_call_is_kept_with_why_that_model_was_chosen(routed):
    c, groq, app = routed
    repo = _index(c)
    assert c.post(f"/api/code/repos/{repo}/pack").status_code == 200
    assert c.post(f"/api/code/repos/{repo}/ask", json={"question": QUESTION}).status_code == 200

    stats = c.get("/api/router/stats", params={"days": 7}).json()
    # The pack is built on a tour: three calls in all.
    assert stats["total"]["calls"] == 3 and stats["total"]["success_rate"] == 1.0
    assert stats["total"]["first_choice_rate"] == 1.0 and stats["total"]["input_tokens"] == 3600
    assert {t["task"] for t in stats["tasks"]} == {"codelens.tour", "codelens.pack", "codelens.ask"}
    assert stats["quota"][0]["remaining"] == 990  # daily requests left, as Groq last reported them
    # The pack is a complex task: the small model is ruled out by the reasoning floor, and that's counted.
    assert any(r["model"] == "openai/gpt-oss-20b" and "reasoning floor" in r["reason"] for r in stats["ruled_out"])

    pack_call = next(x for x in stats["recent"] if x["task"] == "codelens.pack")
    why = c.get(f"/api/router/calls/{pack_call['id']}").json()
    assert why["model"] == "openai/gpt-oss-120b" and "best eligible match" in why["reason"]
    assert why["classification"]["complexity"] == "COMPLEX" and why["classification"]["reasons"]
    assert why["candidates"][0]["model"] == "openai/gpt-oss-120b"
    assert {r["model"] for r in why["rejected"]} >= {"openai/gpt-oss-safeguard-20b", "llama-3.3-70b-versatile"}
    assert c.get("/api/router/calls/nope").status_code == 404

    # Metadata only: the question (and the code it was asked about) never reaches the log.
    rows = json.dumps(app.state.router_log.store.list(COLLECTION))
    assert "secret-sauce" not in rows and "slugify" not in rows


def test_a_fallback_is_explained_and_counted(routed):
    c, groq, _ = routed
    repo = _index(c)
    groq.fail["openai/gpt-oss-120b"] = ProviderError("rate_limit", status=429, retry_after=60)
    assert c.post(f"/api/code/repos/{repo}/pack").status_code == 200
    stats = c.get("/api/router/stats").json()
    call = next(x for x in stats["recent"] if x["fallback"])  # the tour, the first call after the 429
    assert call["selected"] == "openai/gpt-oss-120b" and call["model"] != call["selected"]
    assert stats["total"]["first_choice_rate"] == 0.5 and stats["total"]["fallback_rate"] == 0.5
    assert stats["fallback_chains"][0]["chain"].startswith("openai/gpt-oss-120b (rate_limit) → ")


def test_preview_explains_a_choice_without_calling_a_model(routed):
    c, groq, _ = routed
    before = len(groq.calls)
    simple = c.post("/api/router/preview", json={"task": "codelens.ask", "input_chars": 2000}).json()
    big = c.post("/api/router/preview", json={"task": "codelens.pack", "input_chars": 30000}).json()
    assert len(groq.calls) == before  # a dry run spends no tokens
    assert simple["selected"] and simple["classification"]["complexity"] == "STANDARD"
    assert big["selected"] == "openai/gpt-oss-120b" and big["classification"]["complexity"] == "COMPLEX"
    assert any("reasoning floor" in r["reason"] for r in big["rejected"])
    assert c.post("/api/router/preview", json={"task": "x"}).status_code == 422


def test_policy_lists_models_tasks_and_scoring(routed):
    c, _, _ = routed
    p = c.get("/api/router/policy").json()
    assert p["routed"] and p["safe_default"] == "openai/gpt-oss-120b"
    assert {"codelens.ask", "codelens.pack", "codelens.tour"} <= {t["task"] for t in p["tasks"]}
    eligible = {m["id"] for m in p["models"] if m["free_tier"] and m["available"]}
    assert "openai/gpt-oss-120b" in eligible and "llama-3.3-70b-versatile" not in eligible
    assert p["weights"]["overkill_per_tier"] > 0 and p["floor"]["COMPLEX"] == 3


def test_summary_of_no_calls_is_empty_not_an_error():
    s = summarize([])
    assert s["total"]["calls"] == 0 and s["total"]["success_rate"] is None and s["models"] == [] and s["recent"] == []
