"""The launch funnel: how many visits turn into a pack someone reads, a question, a hand-over, a shared link.

Counted without cookies and without anything personal. The browser reports each step at most once per page load
(web/src/codelens/steps.js): no visitor id, no IP address, no account, nothing kept on the device for it. A row is
only: the day, the step, where the visit came from ("linkedin", "github", "direct"…), the page it landed on, and a
short detail (which chapter, which limit). Browsers that send Global Privacy Control report nothing.

* POST /api/code/steps                 → one step (allow-listed names, short sanitised fields, rate-limited)
* GET  /api/code/steps/summary?days=7  → the funnel by source and by day, failures and limits, and the caps in use:
                                         owner only (X-Admin-Key = ADMIN_API_KEY; 404 when no key is set)
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import secrets
from collections import Counter, defaultdict
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from appcore.docstore import DocStore
from appcore.security import limiter, require_admin

logger = logging.getLogger(__name__)

COLLECTION = "steps"
KEEP_DAYS = 180
# The funnel, in order: each step is a share of the visits. Then the other steps worth counting.
FUNNEL = (
    ("visit", "Visited"),
    ("tried", "Tried it (an example, or their own repo)"),
    ("pack_viewed", "Saw an onboarding pack"),
    ("read_on", "Read past the first chapter"),
    ("question_asked", "Asked a question"),
    ("handover_downloaded", "Downloaded the hand-over document"),
)
OTHER = ("example_opened", "build_started", "build_done", "build_failed", "limit_shown", "answer_shown",
         "share_copied", "chapter_opened", "router_viewed")  # fmt: skip
STEPS = {name for name, _ in FUNNEL} | set(OTHER)
SOURCES = ("linkedin", "github", "x", "search", "reddit", "hackernews", "other", "direct")
_SLUG = re.compile(r"[^a-z0-9_-]+")


def slug(value: str | None, limit: int = 24) -> str:
    return _SLUG.sub("-", (value or "").strip().lower())[:limit].strip("-")


class StepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    step: str = Field(max_length=32)
    source: str = Field("direct", max_length=40)
    landing: str = Field("start", max_length=16)
    detail: str = Field("", max_length=40)

    @field_validator("source", "landing", "detail")
    @classmethod
    def _slug(cls, v: str) -> str:
        return slug(v)


class Steps:
    def __init__(self, store: DocStore) -> None:
        self.store = store
        self._writes = 0

    def record(self, s: StepIn, now: dt.datetime | None = None) -> bool:
        if s.step not in STEPS:
            return False
        now = now or dt.datetime.now(dt.UTC)
        source = s.source if s.source in SOURCES else ("other" if s.source else "direct")
        row = {"day": now.strftime("%Y-%m-%d"), "at": now.isoformat(timespec="seconds"), "step": s.step,
               "source": source, "landing": s.landing or "start", "detail": s.detail}  # fmt: skip
        try:
            self.store.append(COLLECTION, row, id=f"{row['at']}:{secrets.token_hex(5)}")
            self._writes += 1
            if self._writes % 200 == 1:
                cutoff = (now - dt.timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
                self.store.prune(COLLECTION, cutoff)
        except Exception:  # noqa: BLE001 - a lost count must never break the page
            logger.info("codelens steps: write failed")
            return False
        return True

    def rows(self, days: int, now: dt.datetime | None = None) -> list[dict[str, Any]]:
        since = ((now or dt.datetime.now(dt.UTC)) - dt.timedelta(days=days - 1)).strftime("%Y-%m-%d")
        return [r for r in self.store.list(COLLECTION, limit=100_000) if (r.get("day") or "") >= since]


def _rate(n: int, of: int) -> float | None:
    return round(n / of, 3) if of else None


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_source: dict[str, Counter[str]] = defaultdict(Counter)
    by_day: dict[str, Counter[str]] = defaultdict(Counter)
    details: dict[str, Counter[str]] = defaultdict(Counter)
    total: Counter[str] = Counter()
    for r in rows:
        step = r.get("step") or ""
        total[step] += 1
        by_source[r.get("source") or "direct"][step] += 1
        by_day[r.get("day") or ""][step] += 1
        if r.get("detail"):
            details[step][r["detail"]] += 1

    def funnel(c: Counter[str]) -> list[dict[str, Any]]:
        visits = c["visit"]
        return [{"step": s, "label": label, "count": c[s], "of_visits": _rate(c[s], visits)} for s, label in FUNNEL]

    return {
        "funnel": funnel(total),
        "sources": sorted(
            ({"source": src, "visits": c["visit"], "funnel": funnel(c)} for src, c in by_source.items()),
            key=lambda x: -x["visits"],
        ),
        "per_day": [
            {
                "day": d,
                "visits": c["visit"],
                "tried": c["tried"],
                "pack_viewed": c["pack_viewed"],
                "question_asked": c["question_asked"],
            }
            for d, c in sorted(by_day.items())
        ],  # fmt: skip
        "other": {s: total[s] for s in OTHER},
        "details": {s: dict(c.most_common(10)) for s, c in details.items()},
    }


router = APIRouter(prefix="/api/code/steps", tags=["codelens-metrics"])


def _steps(request: Request) -> Steps:
    return request.app.state.steps


@router.post("", status_code=204)
@limiter.limit("120/minute")
def step(request: Request, body: StepIn) -> None:
    """One step of a visit. Unknown step names are ignored (204 either way: nothing to learn by probing)."""
    _steps(request).record(body)


@router.get("/summary", dependencies=[Depends(require_admin)])
@limiter.limit("30/minute")
def summary(request: Request, days: int = Query(7, ge=1, le=KEEP_DAYS)) -> dict[str, Any]:
    from codelens import service

    code = request.app.state.code
    now = dt.datetime.now(dt.UTC)
    used = {
        k: int((code.db.get("usage", now.strftime(fmt)) or {}).get("indexes", 0))
        for k, fmt in (("today", "%Y-%m-%d"), ("month", "%Y-%m"))
    }
    caps = {
        "today": {"used": used["today"], "limit": service.daily_indexes()},
        "month": {"used": used["month"], "limit": service.monthly_indexes()},
    }
    return {"days": days, "kept_days": KEEP_DAYS, "caps": caps, **summarize(_steps(request).rows(days, now))}
