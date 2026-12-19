"""The launch funnel: steps are counted without anything personal, and only the owner can read them."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from codelens.main import create_app
from codelens.metrics import COLLECTION, summarize
from tests.conftest import FakeEmbedder, ScriptedLLM

KEY = "owner-key-for-tests-0000000000000001"


@pytest.fixture
def owned(settings):
    s = settings.model_copy(update={"admin_api_key": SecretStr(KEY)})
    app = create_app(s, llm_factory=lambda _s: ScriptedLLM(), embedder=FakeEmbedder())
    with TestClient(app) as c:
        yield c, app


def _visit(c, source, *steps, landing="start"):
    for st in ("visit", *steps):
        assert c.post("/api/code/steps", json={"step": st, "source": source, "landing": landing}).status_code == 204


def test_the_funnel_by_source_for_the_owner_only(owned):
    c, app = owned
    _visit(c, "linkedin", "tried", "pack_viewed", "read_on", "question_asked")
    _visit(c, "linkedin", "tried", "pack_viewed")
    _visit(c, "linkedin")
    _visit(c, "direct", "tried", "pack_viewed", "read_on", "question_asked", "handover_downloaded", landing="pack")
    c.post("/api/code/steps", json={"step": "limit_shown", "source": "linkedin", "detail": "daily_limit"})

    assert c.get("/api/code/steps/summary").status_code == 401  # no key
    assert c.get("/api/code/steps/summary", headers={"X-Admin-Key": "wrong"}).status_code == 401
    s = c.get("/api/code/steps/summary", headers={"X-Admin-Key": KEY}).json()
    f = {x["step"]: x for x in s["funnel"]}
    assert f["visit"]["count"] == 4 and f["tried"]["count"] == 3 and f["tried"]["of_visits"] == 0.75
    assert f["question_asked"]["count"] == 2 and f["handover_downloaded"]["of_visits"] == 0.25
    li = next(x for x in s["sources"] if x["source"] == "linkedin")
    assert li["visits"] == 3 and next(x for x in li["funnel"] if x["step"] == "pack_viewed")["of_visits"] == 0.667
    assert s["sources"][0]["source"] == "linkedin"  # most visits first
    assert s["details"]["limit_shown"] == {"daily_limit": 1} and s["other"]["limit_shown"] == 1
    assert s["per_day"][-1]["visits"] == 4
    assert s["caps"]["today"]["limit"] >= 0 and s["caps"]["month"]["used"] == 0


def test_steps_keep_nothing_personal_and_nothing_unknown(owned):
    c, app = owned
    r = c.post("/api/code/steps", json={"step": "visit", "source": "LinkedIn Post!", "detail": "x" * 40},
               headers={"X-Visitor": "browser-a-000000000001", "User-Agent": "Mozilla/5.0 Secret"})  # fmt: skip
    assert r.status_code == 204
    assert c.post("/api/code/steps", json={"step": "drop_tables", "source": "x"}).status_code == 204  # ignored
    assert c.post("/api/code/steps", json={"step": "visit", "email": "a@b.c"}).status_code == 422  # no extra fields
    rows = app.state.steps.store.list(COLLECTION)
    assert [r["step"] for r in rows] == ["visit"]
    assert rows[0]["source"] == "other"  # an unknown source isn't kept as written
    text = json.dumps(rows)
    assert "browser-a" not in text and "Mozilla" not in text and "testclient" not in text  # no id, agent or IP
    assert set(rows[0]) == {"day", "at", "step", "source", "landing", "detail", "id", "created_at", "updated_at"}


def test_no_owner_key_set_means_the_summary_isnt_there(settings):
    app = create_app(settings, llm_factory=lambda _s: ScriptedLLM(), embedder=FakeEmbedder())
    with TestClient(app) as c:
        assert c.get("/api/code/steps/summary", headers={"X-Admin-Key": "anything"}).status_code == 404


def test_an_empty_summary_is_zeros_not_an_error():
    s = summarize([])
    assert [x["count"] for x in s["funnel"]] == [0] * 6 and all(x["of_visits"] is None for x in s["funnel"])
    assert s["sources"] == [] and s["per_day"] == []
