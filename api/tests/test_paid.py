"""The little paid experiment (paid.py): Claude only when the free tier is out, within a monthly budget."""

from __future__ import annotations

import asyncio
import types

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from appcore.llm import NoCompatibleModelError
from codelens import paid
from codelens.main import create_app
from tests.conftest import PACK, TOUR, VISITOR, FakeEmbedder, make_zip, parse_sse

SMALL = {"languages": {"python": 900, "markdown": 40, "config": 20}}
MIDDLE = {"languages": {"python": 9_000, "typescript": 4_000}}
LARGE = {"languages": {"go": 41_000}}
MIXED = {"languages": {"python": 2_000, "typescript": 900, "rust": 300}}


def test_the_claude_model_follows_the_repository():
    assert paid.model_for(SMALL)[0] == paid.HAIKU  # docs and config don't count as code
    assert paid.model_for(MIDDLE)[0] == paid.SONNET
    assert paid.model_for(LARGE)[0] == paid.OPUS
    assert paid.model_for(MIXED)[0] == paid.OPUS  # three languages, however small
    assert paid.model_for(None)[0] == paid.SONNET
    assert "900 lines of code" in paid.model_for(SMALL)[1]


class OutOfQuota:
    async def complete(self, system, messages, *, short=False):
        raise NoCompatibleModelError("Groq's free-tier limit has been reached.", retry_after=125.4, quota=True)


class FakeClaude:
    """Stands in for appcore's ClaudeLLM: answers like the scripted LLM and reports token usage."""

    made: list[str] = []

    def __init__(self, settings):
        self.model = settings.claude_model
        FakeClaude.made.append(self.model)
        self.last_usage = None

    async def complete(self, system, messages, *, short=False):
        import json

        self.last_usage = types.SimpleNamespace(input_tokens=2_000, output_tokens=1_500)
        if "onboarding tours" in (system or "").lower():
            return json.dumps(TOUR)
        if "onboarding pack" in (system or "").lower():
            return json.dumps(PACK)
        return "Answer citing [1]."


class Broken(FakeClaude):
    async def complete(self, system, messages, *, short=False):
        raise RuntimeError("overloaded")


def _app(settings, client=FakeClaude, key="sk-test"):
    s = settings.model_copy(update={"anthropic_api_key": SecretStr(key) if key else None})
    app = create_app(s, llm_factory=lambda _s: OutOfQuota(), embedder=FakeEmbedder())
    app.state.paid._factory = client
    return app


def _repo(c, app):
    async def fetch(owner, repo, ref):
        return make_zip()

    app.state.code.fetcher = fetch
    c.headers["X-Visitor"] = VISITOR
    return parse_sse(c.post("/api/code/repos", json={"url": "https://github.com/acme/demo"}).text)[-1][1]["repo"]


def test_when_the_free_tier_is_out_claude_writes_the_pack_and_it_is_metered(settings):
    FakeClaude.made = []
    app = _app(settings)
    with TestClient(app) as c:
        repo = _repo(c, app)
        r = c.post(f"/api/code/repos/{repo['id']}/pack")
        assert r.status_code == 200 and r.json()["purpose"] == PACK["purpose"]
        assert FakeClaude.made == [paid.SONNET]  # the demo has Python and TypeScript; one client serves both calls

        spend = app.state.paid.spend()
        assert spend["calls"] == 2 and spend["models"][paid.SONNET]["calls"] == 2  # the tour, then the pack
        assert spend["usd"] == pytest.approx(2 * (2_000 * 2.0 + 1_500 * 10.0) / 1e6)
        row = app.state.router_log.rows(7)[0]  # the router page's own call log
        assert row["lane"] == "paid" and row["model"] == paid.SONNET and row["outcome"] == "ok"
        assert row["complexity"] == "COMPLEX"  # the pack task's declared level, as the free router logs it
        assert row["routing"]["attempts"][0] == {
            "model": "Groq free tier",
            "ok": False,
            "error": "out of today's quota",
        }

        stats = c.get("/api/router/stats?days=7").json()
        assert stats["paid"]["on"] and stats["paid"]["cap_usd"] == 5.0 and stats["paid"]["calls"] == 2
        assert stats["total"]["billed_usd"] == pytest.approx(spend["usd"], abs=1e-4)


def test_past_the_budget_the_visitor_gets_the_usual_countdown(settings, monkeypatch):
    monkeypatch.setenv("CODELENS_CLAUDE_MONTHLY_USD", "0.001")  # less than one call's reserve
    FakeClaude.made = []
    app = _app(settings)
    with TestClient(app) as c:
        repo = _repo(c, app)
        r = c.post(f"/api/code/repos/{repo['id']}/ask", json={"question": "where?"})
        assert r.status_code == 429 and r.json()["detail"]["kind"] == "model_quota"
        assert FakeClaude.made == [] and app.state.paid.spend()["over_budget"] == 1


@pytest.mark.parametrize(("client", "key"), [(FakeClaude, None), (Broken, "sk-test")])
def test_without_a_key_or_when_claude_fails_nothing_changes_for_the_visitor(settings, client, key):
    app = _app(settings, client=client, key=key)
    with TestClient(app) as c:
        repo = _repo(c, app)
        r = c.post(f"/api/code/repos/{repo['id']}/ask", json={"question": "where?"})
        assert r.status_code == 429 and r.headers["Retry-After"] == "125"
        assert app.state.paid.spend()["calls"] == 0
        assert app.state.paid.spend()["errors"] == (1 if client is Broken else 0)


def test_a_request_no_free_model_could_ever_serve_is_not_sent_to_claude(settings):
    class NeverFits:
        async def complete(self, system, messages, *, short=False):
            raise NoCompatibleModelError("No free model fits this request.")

    lane = paid.PaidLane(None, settings.model_copy(update={"anthropic_api_key": SecretStr("k")}), factory=FakeClaude)
    llm = paid.OverflowLLM(NeverFits(), lane).for_task("codelens.ask")
    with pytest.raises(NoCompatibleModelError):
        asyncio.run(llm.complete(None, [{"role": "user", "content": "hi"}]))
