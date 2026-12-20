"""Router observatory: every model call the LLM router makes, kept with the reason it chose that model, and the
numbers that show how routing is going.

The router (appcore.llm) already decides deterministically (classify the request → rule out every model that can't
serve it → score the rest → call the best → fall back on failure), and explains each decision. But it keeps those
explanations in one server instance's memory, which a serverless host throws away on every cold start. This module
keeps them in the product's own database, one row per finished call, and turns them into stats.

Deliberately product-agnostic (it imports nothing from CodeLens): it is the piece meant to become the shared LLM
router service / MCP server once it has proven itself here.

* `RouterLog(store).record` is the router's call sink (`appcore.llm.set_call_sink`). Quick, and it never raises.
* GET  /api/router/stats?days=7   → volume, success, first-choice rate, latency, tokens, list-price cost; per model,
                                    per task; why models were ruled out; fallback chains; daily quota left; per day
* GET  /api/router/calls?limit=40 → the most recent calls, each with its routing explanation
* GET  /api/router/calls/{id}     → one call's full explanation
* GET  /api/router/policy         → the models (eligibility, capabilities, live availability), the declared tasks
                                    and the scoring rules the router applies
* POST /api/router/preview        → dry run: which model a described request would get now, and why (no model call)

A row holds metadata only: when, task, model, outcome, latency, tokens and the routing explanation (scores, rule-out
reasons, attempts). Never the prompt, the answer, or who asked. Rows older than KEEP_DAYS are pruned as rows are
written.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import secrets
import statistics
from collections import Counter, defaultdict
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from appcore.docstore import DocStore
from appcore.llm import TASKS, LLMRequest, get_router
from appcore.llm.prices import usd_of
from appcore.llm.router import FLOOR, WEIGHTS
from appcore.security import limiter

logger = logging.getLogger(__name__)

KEEP_DAYS = 30
COLLECTION = "llm_calls"
# Rule-outs that hold for every request of a kind (a speech model for text, a paid model): true, but they would drown
# out the ones that depend on the moment (rate limits, quota, context size, the reasoning floor). Listed apart.
_STANDING = ("wrong endpoint", "not free-tier eligible", "specialised model", "capabilities not verified",
             "preview models disabled")  # fmt: skip
_NUMBERS = re.compile(r"\s*\((?:~|score )?[\d.,+> ~]+\)")  # "(~1200+4096 > 8192)": details, not a different reason


class RouterLog:
    """The durable call log. `record` is the router's sink."""

    def __init__(self, store: DocStore) -> None:
        self.store = store
        self._writes = 0

    def record(self, call: dict[str, Any]) -> None:
        row = {**call, "usd": round(usd_of(call), 6)}
        row.setdefault("task", f"{call.get('product')}.{call.get('feature')}")
        doc_id = str(call.get("decision_id") or f"{call.get('at')}:{secrets.token_hex(4)}")
        try:
            self.store.append(COLLECTION, row, id=doc_id)
            self._writes += 1
            if self._writes % 100 == 1:  # now and then: keep only the last KEEP_DAYS
                self.prune()
        except Exception:  # noqa: BLE001 - losing one log row must never fail the user's request
            logger.info("router log: write failed")

    def prune(self) -> int:
        cutoff = (dt.datetime.now(dt.UTC) - dt.timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
        return self.store.prune(COLLECTION, cutoff)

    def rows(self, days: int, limit: int = 5000) -> list[dict[str, Any]]:
        """Newest first."""
        since = (dt.datetime.now(dt.UTC) - dt.timedelta(days=days)).isoformat(timespec="seconds")
        rows = [r for r in self.store.list(COLLECTION, limit=limit) if (r.get("at") or "") >= since]
        return sorted(rows, key=lambda r: r.get("at") or "", reverse=True)

    def get(self, call_id: str) -> dict[str, Any] | None:
        return self.store.get(COLLECTION, call_id)


# ── stats ─────────────────────────────────────────────────────────────────────
def _ms(rows: list[dict[str, Any]]) -> tuple[int | None, int | None]:
    times = sorted(float(r["latency_ms"]) for r in rows if r.get("outcome") == "ok" and r.get("latency_ms") is not None)
    if not times:
        return None, None
    p95 = statistics.quantiles(times, n=20)[-1] if len(times) >= 2 else times[0]
    return round(statistics.median(times)), round(p95)


def _rate(n: int, of: int) -> float | None:
    return round(n / of, 3) if of else None


def _routing(r: dict[str, Any]) -> dict[str, Any]:
    return r.get("routing") or {}


def _first_choice(r: dict[str, Any]) -> bool:
    """Served by the model ranked first, at the first attempt."""
    return r.get("outcome") == "ok" and not r.get("fallback") and _routing(r).get("selected") in (None, r.get("model"))


def _totals(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    ok = [r for r in rows if r.get("outcome") == "ok"]
    p50, p95 = _ms(rows)
    tin = sum(r.get("input_tokens") or 0 for r in ok)
    tout = sum(r.get("output_tokens") or 0 for r in ok)
    return {
        "calls": n,
        "ok": len(ok),
        "success_rate": _rate(len(ok), n),
        "first_choice_rate": _rate(sum(1 for r in rows if _first_choice(r)), n),
        "fallback_rate": _rate(sum(1 for r in rows if r.get("fallback")), n),
        "quota_refusals": sum(1 for r in rows if r.get("error") == "quota"),
        "failed": sum(1 for r in rows if r.get("outcome") not in ("ok", "empty")),
        "p50_ms": p50,
        "p95_ms": p95,
        "input_tokens": tin,
        "output_tokens": tout,
        "usd": round(sum(float(r.get("usd") or 0) for r in rows), 4),
        # What was really billed: only the paid lane's calls (paid.py). Groq's free tier bills nothing.
        "billed_usd": round(sum(float(r.get("usd") or 0) for r in rows if r.get("lane") == "paid"), 4),
    }


def summarize(rows: list[dict[str, Any]], recent: int = 40) -> dict[str, Any]:
    """What a set of calls (newest first) says about routing."""
    by_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    ruled_out: Counter[tuple[str, str]] = Counter()
    standing: dict[str, str] = {}
    chains: Counter[str] = Counter()
    first_pick: Counter[str] = Counter()
    quota: dict[str, dict[str, Any]] = {}
    for r in rows:
        by_model[r.get("model") or "none"].append(r)
        by_task[r.get("task") or "?"].append(r)
        by_day[(r.get("at") or "")[:10]].append(r)
        rt = _routing(r)
        if rt.get("selected"):
            first_pick[rt["selected"]] += 1
        for model, why in (rt.get("rejected") or {}).items():
            why = _NUMBERS.sub("", str(why))
            if any(why.startswith(k) for k in _STANDING):
                standing.setdefault(model, why)
            else:
                ruled_out[(model, why)] += 1
        attempts = rt.get("attempts") or []
        if r.get("fallback") or any(not a.get("ok") for a in attempts):
            steps = (a.get("model") if a.get("ok") else f"{a.get('model')} ({a.get('error')})" for a in attempts)
            chains[" → ".join(str(s) for s in steps)] += 1
        model, q = r.get("model"), rt.get("rate_limit")
        if model and q and model not in quota:  # rows are newest first: the first one seen is the latest report
            quota[model] = {"at": r.get("at"), **(q.get("requests_per_day") or {})}

    n = len(rows)
    models = []
    for model, rs in by_model.items():
        p50, p95 = _ms(rs)
        ok = [r for r in rs if r.get("outcome") == "ok"]
        models.append({
            "model": model, "calls": len(rs), "share": _rate(len(rs), n), "ok": len(ok),
            "success_rate": _rate(len(ok), len(rs)), "ranked_first": first_pick.get(model, 0),
            "served_as_fallback": sum(1 for r in rs if r.get("fallback")), "p50_ms": p50, "p95_ms": p95,
            "tokens": sum((r.get("input_tokens") or 0) + (r.get("output_tokens") or 0) for r in ok),
            "usd": round(sum(float(r.get("usd") or 0) for r in rs), 4),
        })  # fmt: skip
    tasks = []
    for task, rs in by_task.items():
        p50, p95 = _ms(rs)
        tasks.append({
            "task": task, "calls": len(rs), "models": dict(Counter(r.get("model") or "none" for r in rs)),
            "complexity": dict(Counter(r.get("complexity") or "?" for r in rs)),
            "success_rate": _rate(sum(1 for r in rs if r.get("outcome") == "ok"), len(rs)),
            "fallback_rate": _rate(sum(1 for r in rs if r.get("fallback")), len(rs)), "p50_ms": p50, "p95_ms": p95,
            "avg_input_tokens": round(statistics.mean([r.get("input_tokens") or 0 for r in rs])) if rs else None,
        })  # fmt: skip
    return {
        "total": _totals(rows),
        "models": sorted(models, key=lambda m: -m["calls"]),
        "tasks": sorted(tasks, key=lambda t: -t["calls"]),
        "ruled_out": [{"model": m, "reason": why, "times": c} for (m, why), c in ruled_out.most_common(12)],
        "never_eligible": [{"model": m, "reason": why} for m, why in sorted(standing.items())],
        "fallback_chains": [{"chain": ch, "times": c} for ch, c in chains.most_common(8)],
        "quota": [{"model": m, **q} for m, q in sorted(quota.items())],
        "per_day": [
            {
                "day": d,
                "calls": len(rs),
                "ok": sum(1 for r in rs if r.get("outcome") == "ok"),
                "fallbacks": sum(1 for r in rs if r.get("fallback")),
            }
            for d, rs in sorted(by_day.items())
        ],  # fmt: skip
        "recent": [brief(r) for r in rows[:recent]],
    }


def brief(r: dict[str, Any]) -> dict[str, Any]:
    """One call for a list: what happened and the one-line reason."""
    rt = _routing(r)
    return {
        "id": r.get("decision_id") or r.get("id"), "at": r.get("at"), "task": r.get("task"), "model": r.get("model"),
        "selected": rt.get("selected"), "reason": rt.get("reason"), "complexity": r.get("complexity"),
        "outcome": r.get("outcome"), "error": r.get("error"), "fallback": r.get("fallback"),
        "attempts": r.get("attempts"), "latency_ms": r.get("latency_ms"), "input_tokens": r.get("input_tokens"),
        "output_tokens": r.get("output_tokens"), "estimated": r.get("estimated"), "usd": r.get("usd"),
    }  # fmt: skip


def explain(r: dict[str, Any]) -> dict[str, Any]:
    """One call in full: the brief plus how it was classified, every candidate's score and every rule-out."""
    rt = _routing(r)
    return {
        **brief(r),
        "classification": rt.get("classification") or {},
        "candidates": rt.get("candidates") or [],
        "rejected": [{"model": m, "reason": why} for m, why in (rt.get("rejected") or {}).items()],
        "attempt_log": rt.get("attempts") or [],
        "rate_limit": rt.get("rate_limit"),
    }


# ── API ───────────────────────────────────────────────────────────────────────
router = APIRouter(prefix="/api/router", tags=["llm-router"])


def _log(request: Request) -> RouterLog:
    log: RouterLog | None = getattr(request.app.state, "router_log", None)
    if log is None:
        raise HTTPException(503, "The router log isn't set up on this server.")
    return log


def _llm_router(request: Request):  # noqa: ANN202
    settings = request.app.state.settings
    return get_router(settings) if settings.llm_provider == "groq" else None


@router.get("/stats")
@limiter.limit("30/minute")
async def stats(request: Request, days: int = Query(7, ge=1, le=KEEP_DAYS)) -> dict[str, Any]:
    rows = await asyncio.to_thread(_log(request).rows, days)
    out = {"days": days, "kept_days": KEEP_DAYS, **summarize(rows)}
    out["never_eligible"] = await _current_reasons(request, out["never_eligible"])
    lane = getattr(request.app.state, "paid", None)
    out["paid"] = await asyncio.to_thread(lane.view) if lane is not None else None
    return out


async def _current_reasons(request: Request, never: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A logged reason is from the time of the call; a model Groq no longer lists says so now instead."""
    router_ = _llm_router(request)
    if router_ is None or not router_.configured:
        return never
    await router_.discover_models()  # cached for hours; free (no tokens)
    out = []
    for n in never:
        ok, why = router_.catalog.available(n["model"])
        out.append({**n, "reason": "no longer offered by Groq"} if not ok and "not listed" in why else n)
    return out


@router.get("/calls")
@limiter.limit("30/minute")
def calls(request: Request, limit: int = Query(40, ge=1, le=200)) -> list[dict[str, Any]]:
    return [brief(r) for r in _log(request).rows(KEEP_DAYS, limit=limit)]


@router.get("/calls/{call_id}")
@limiter.limit("60/minute")
def call(request: Request, call_id: str) -> dict[str, Any]:
    r = _log(request).get(call_id[:64])
    if r is None:
        raise HTTPException(404, "Call not found (calls are kept for 30 days).")
    return explain(r)


@router.get("/policy")
@limiter.limit("30/minute")
async def policy(request: Request) -> dict[str, Any]:
    """The rules: which models exist, which can be chosen and why not, the declared tasks, and the scoring weights."""
    settings = request.app.state.settings
    r = _llm_router(request)
    if r is None:
        return {"provider": settings.llm_provider, "routed": False, "models": [], "tasks": [], "weights": {}}
    if r.configured:
        await r.discover_models()  # cached for hours; free (no tokens)
    tasks = [
        {"task": t, "complexity": p.complexity.name, "category": p.category, "structured": p.structured,
         "floor_tier": FLOOR[p.complexity], "max_output_tokens": p.max_output_tokens}
        for t, p in sorted(TASKS.items())
    ]  # fmt: skip
    return {
        "provider": "groq",
        "routed": True,
        "configured": r.configured,
        "safe_default": settings.groq_model,
        "discovery": {"at": r.catalog.discovered_iso, "error": r.catalog.discovery_error},
        "models": r.catalog.snapshot(),
        "live_quota": r.quota.snapshot(),  # this server instance only
        "tasks": tasks,
        "floor": {k.name: v for k, v in FLOOR.items()},
        "weights": WEIGHTS,
    }


class PreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: str = Field(min_length=3, max_length=80)
    input_chars: int = Field(2000, ge=0, le=2_000_000)
    message: str = Field("", max_length=2000, description="optional wording: only used for the complexity signals")
    structured: Literal["none", "json", "schema", "strict"] | None = None


@router.post("/preview")
@limiter.limit("20/minute")
async def preview(request: Request, body: PreviewIn) -> dict[str, Any]:
    """Which model a request like this would get right now, and why. No model is called."""
    r = _llm_router(request)
    if r is None:
        raise HTTPException(409, "This server doesn't route: LLM_PROVIDER isn't groq.")
    if r.configured:
        await r.discover_models()
    filler = max(0, body.input_chars - len(body.message))
    req = LLMRequest(
        task=body.task,
        messages=[{"role": "user", "content": ("x" * filler) + body.message}],
        structured=body.structured,
    )
    d = r.select_model(req).as_dict()
    return {
        "selected": d["selected"],
        "reason": d["reason"],
        "outcome": d["outcome"],
        "classification": d["classification"],
        "candidates": d["candidates"],
        "rejected": [{"model": m, "reason": why} for m, why in d["rejected"].items()],
    }
