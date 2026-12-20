"""A little paid experiment: Claude takes over when Groq's free tier runs out, within a hard monthly budget.

CodeLens runs on Groq's free tier through the LLM router (appcore.llm). On a busy day the free quota runs out and a
visitor would see "opens again in 3 h". Until CodeLens has real traffic and pays its own way, Claude serves those
requests instead, within a small budget:

* **Overflow only.** Claude is called only when the router has no free model left (out of quota, or rate-limited
  for now). Every other request stays free.
* **The model follows the repository.** Small and in one language: Claude Haiku 5.5. Large, or in three or more
  languages: Claude Opus 5.5. Everything in between: Claude Sonnet 5.5 (`model_for`).
* **A hard monthly cap** (CODELENS_CLAUDE_MONTHLY_USD, $5 by default), metered per call from Claude's own token
  counts at list price. A call is made only when the cap still has room for a generous estimate of it. Past the cap,
  and on any Claude failure, the visitor gets the usual countdown, as if this lane didn't exist.
* Off without ANTHROPIC_API_KEY. Each call goes into the router's call log (metadata only, like every model call),
  so the router page shows it next to the free models.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import datetime as dt
import logging
import os
import time
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from typing import Any

from appcore.docstore import DocStore
from appcore.llm import TASKS, NoCompatibleModelError, for_task
from appcore.llm.prices import PRICES
from appcore.llm.router import report_call

logger = logging.getLogger(__name__)

HAIKU, SONNET, OPUS = "claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"
NAMES = {HAIKU: "Claude Haiku 5.5", SONNET: "Claude Sonnet 5.5", OPUS: "Claude Opus 5.5"}
SMALL_LINES, LARGE_LINES = 3_000, 30_000  # lines of code (not docs or config)
MANY_LANGUAGES = 3
NOT_CODE = {"markdown", "config", "text"}
COLLECTION = "paid_spend"
# Kept back for each call before it is made: its prompt plus this many output tokens (thinking included) at the
# model's price. Packs measure about 1.3k output tokens; this leaves room for thinking.
RESERVE_OUTPUT_TOKENS = 6_000

# The repository a request is about, set by CodeService while it works on one (ids and sizes only).
REPO: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("codelens_repo", default=None)


def monthly_cap() -> float:
    raw = os.environ.get("CODELENS_CLAUDE_MONTHLY_USD", "")
    try:
        return max(0.0, float(raw)) if raw.strip() else 5.0
    except ValueError:
        return 5.0


@contextlib.contextmanager
def reading(repo: dict[str, Any]) -> Iterator[None]:
    """While CodeLens works on this repository, an overflow call picks its Claude model from it."""
    token = REPO.set(repo)
    try:
        yield
    finally:
        REPO.reset(token)


def size_of(repo: dict[str, Any] | None) -> tuple[int, int]:
    """(lines of code, programming languages) of an indexed repository."""
    langs = (repo or {}).get("languages") or {}
    code = {k: int(v or 0) for k, v in langs.items() if k not in NOT_CODE}
    return sum(code.values()), len(code)


def model_for(repo: dict[str, Any] | None) -> tuple[str, str]:
    """The Claude model for this repository, and why in a few words."""
    if not repo:
        return SONNET, "no repository in hand: the middle of the range"
    lines, langs = size_of(repo)
    if lines >= LARGE_LINES or langs >= MANY_LANGUAGES:
        return OPUS, f"large or mixed repository ({lines:,} lines of code, {langs} languages)"
    if lines <= SMALL_LINES and langs <= 1:
        return HAIKU, f"small repository ({lines:,} lines of code, {max(langs, 1)} language)"
    return SONNET, f"mid-sized repository ({lines:,} lines of code, {langs} languages)"


def _month(now: dt.datetime | None = None) -> str:
    return (now or dt.datetime.now(dt.UTC)).strftime("%Y-%m")


def _iso() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _complexity(task: str) -> str | None:
    """The task's declared reasoning level, as the free router logs it (the paid lane doesn't classify)."""
    profile = TASKS.get(task)
    return profile.complexity.name if profile else None


def _claude(settings: Any) -> Any:
    from appcore.llm.chat import ClaudeLLM

    return ClaudeLLM(settings)


class PaidLane:
    """Claude behind the free tier: the budget, the meter and the client per model."""

    def __init__(self, store: DocStore, settings: Any, factory: Callable[[Any], Any] | None = None) -> None:
        self.store, self.settings = store, settings
        self._factory = factory or _claude
        self._clients: dict[str, Any] = {}

    # ── state ────────────────────────────────────────────────────────────────
    def has_key(self) -> bool:
        key = getattr(self.settings, "anthropic_api_key", None)
        return bool((key and key.get_secret_value()) or os.environ.get("ANTHROPIC_API_KEY"))

    def spend(self, now: dt.datetime | None = None) -> dict[str, Any]:
        d = self.store.get(COLLECTION, _month(now)) or {}
        return {
            "month": _month(now), "usd": round(float(d.get("usd", 0)), 4), "calls": int(d.get("calls", 0)),
            "input_tokens": int(d.get("input_tokens", 0)), "output_tokens": int(d.get("output_tokens", 0)),
            "over_budget": int(d.get("over_budget", 0)), "errors": int(d.get("errors", 0)),
            "models": dict(d.get("models") or {}),
        }  # fmt: skip

    def _add(self, *, model: str | None = None, usd: float = 0, i: int = 0, o: int = 0, over: bool = False,
             error: bool = False) -> None:  # fmt: skip
        s = self.spend()
        models = s["models"]
        if model and not (over or error):
            m = models.get(model) or {}
            models[model] = {"calls": int(m.get("calls", 0)) + 1, "usd": round(float(m.get("usd", 0)) + usd, 6)}
        self.store.put(COLLECTION, {
            "usd": round(s["usd"] + usd, 6), "calls": s["calls"] + (1 if model and not (over or error) else 0),
            "input_tokens": s["input_tokens"] + i, "output_tokens": s["output_tokens"] + o,
            "over_budget": s["over_budget"] + int(over), "errors": s["errors"] + int(error), "models": models,
        }, id=s["month"])  # fmt: skip

    def view(self) -> dict[str, Any]:
        """What the router page shows: on or off, this month's spend against the cap, and the rule."""
        s, cap = self.spend(), monthly_cap()
        return {
            "on": self.has_key() and cap > 0, "has_key": self.has_key(), "cap_usd": cap, **s,
            "rule": [
                {"model": HAIKU, "name": NAMES[HAIKU], "when": f"up to {SMALL_LINES:,} lines of code in one language"},
                {"model": SONNET, "name": NAMES[SONNET], "when": "anything in between"},
                {"model": OPUS, "name": NAMES[OPUS],
                 "when": f"{LARGE_LINES:,}+ lines of code, or {MANY_LANGUAGES}+ languages"},
            ],
        }  # fmt: skip

    # ── a call ───────────────────────────────────────────────────────────────
    def _reserve(self, model: str, system: str | None, messages: Sequence[Any]) -> float:
        chars = len(system or "") + sum(len(str(m.get("content", ""))) for m in messages)
        price_in, price_out = PRICES[model]
        return (chars / 3 * price_in + RESERVE_OUTPUT_TOKENS * price_out) / 1_000_000

    def _client(self, model: str) -> Any:
        if model not in self._clients:
            self._clients[model] = self._factory(self.settings.model_copy(update={"claude_model": model}))
        return self._clients[model]

    def _log(self, task: str, model: str, why: str, started: float, outcome: str, usage: Any, error: str | None,
             reason: str) -> None:  # fmt: skip
        product, _, feature = task.partition(".")
        i, o = int(getattr(usage, "input_tokens", 0) or 0), int(getattr(usage, "output_tokens", 0) or 0)
        report_call({
            "at": _iso(), "product": product, "feature": feature or "default", "task": task, "model": model,
            "provider": "anthropic", "lane": "paid", "outcome": outcome, "error": error, "fallback": True,
            "attempts": 2, "latency_ms": round((time.perf_counter() - started) * 1000), "input_tokens": i,
            "output_tokens": o, "estimated": usage is None, "complexity": _complexity(task),
            "routing": {
                "selected": model, "reason": reason,
                "attempts": [{"model": "Groq free tier", "ok": False, "error": why}, {"model": model, "ok": outcome == "ok",
                             "error": error}],
            },
        })  # fmt: skip

    async def complete(self, task: str, system: str | None, messages: Sequence[Any], *, short: bool,
                       why: str) -> str | None:  # fmt: skip
        """Claude's reply, or None when this lane can't serve the call (off, over budget, or Claude failed)."""
        cap = monthly_cap()
        if cap <= 0 or not self.has_key():
            return None
        model, because = model_for(REPO.get())
        spent = (await asyncio.to_thread(self.spend))["usd"]
        if spent + self._reserve(model, system, messages) > cap:
            logger.info("paid lane: over this month's $%.2f budget; showing the countdown", cap)
            await asyncio.to_thread(self._add, over=True)
            return None
        reason = f"free tier {why}: overflow to {NAMES[model]} ({because})"
        started = time.perf_counter()
        try:
            client = self._client(model)
            text = await client.complete(system, messages, short=short)
        except Exception as exc:  # noqa: BLE001 - Claude failing must leave the visitor where they were
            logger.warning("paid lane: %s failed (%s); showing the countdown", model, type(exc).__name__)
            await asyncio.to_thread(self._add, error=True)
            self._log(task, model, why, started, "error", None, type(exc).__name__, reason)
            return None
        usage = getattr(client, "last_usage", None)
        i, o = int(getattr(usage, "input_tokens", 0) or 0), int(getattr(usage, "output_tokens", 0) or 0)
        price_in, price_out = PRICES[model]
        await asyncio.to_thread(self._add, model=model, usd=(i * price_in + o * price_out) / 1_000_000, i=i, o=o)
        self._log(task, model, why, started, "ok", usage, None, reason)
        return text


class OverflowLLM:
    """The free router first; when it has no free model left for a while, the paid lane; else its countdown."""

    def __init__(self, base: Any, lane: PaidLane, task: str = "app.unspecified") -> None:
        self.base, self.lane, self.task = base, lane, task

    def for_task(self, task: str) -> OverflowLLM:
        return OverflowLLM(self.base, self.lane, task)

    async def complete(self, system: str | None, messages: Sequence[Any], *, short: bool = False) -> str:
        try:
            return await for_task(self.base, self.task).complete(system, messages, short=short)
        except NoCompatibleModelError as exc:
            if not exc.retry_after:  # not a "come back later": no free model could ever serve it
                raise
            why = "out of today's quota" if exc.quota else "busy for a moment"
            text = await self.lane.complete(self.task, system, messages, short=short, why=why)
            if text is None:
                raise
            return text

    async def stream(self, system: str | None, messages: Sequence[Any]) -> AsyncIterator[str]:
        async for chunk in for_task(self.base, self.task).stream(system, messages):
            yield chunk
