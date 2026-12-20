"""CodeLens as a standalone FastAPI service.

Run locally (from api/):   uvicorn codelens.main:create_app --factory --reload --port 8200
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from appcore import security
from appcore.accounts import accounts_from
from appcore.docstore import DocStore
from appcore.errors import ErrorsAsJSON
from appcore.llm import set_call_sink
from appcore.llm.chat import ChatLLM, build_llm
from appcore.logs import configure_logging
from appcore.security import SecurityHeadersMiddleware, limiter
from appcore.settings import database_hint
from codelens import github, metrics, paid, routerlog, service
from codelens.service import CodeService
from codelens.settings import CodeLensSettings, get_settings


def create_app(
    settings: CodeLensSettings | None = None,
    llm_factory: Callable[[CodeLensSettings], ChatLLM] = build_llm,
    embedder: Any = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    security.use_settings(lambda: settings)

    store = DocStore(settings.data_dir / "codelens.sqlite3", settings.db_url)
    # The little paid experiment: Claude serves what the free tier can't, within a monthly budget (paid.py).
    lane = paid.PaidLane(store, settings)
    llm: dict[str, ChatLLM] = {}

    def get_llm() -> ChatLLM:  # built on first use, so the service starts without an API key
        if "llm" not in llm:
            llm["llm"] = paid.OverflowLLM(llm_factory(settings), lane)
        return llm["llm"]

    if embedder is None:
        from codelens.embeddings import LazyEmbedder

        # Loaded on first use (indexing, a question), not at start-up: a fresh server that only opens packs never
        # spends CPU loading the ~130 MB model.
        embedder = LazyEmbedder(settings.model_cache_dir)

    app = FastAPI(title="CodeLens API", version="1.0.0", docs_url=None if settings.is_production else "/docs")
    app.state.settings = settings
    app.state.paid = lane
    app.state.code = CodeService(store, get_llm, embedder)
    # Every routed model call is kept with the reason it chose that model (routerlog.py: the router observatory).
    app.state.router_log = routerlog.RouterLog(store)
    set_call_sink(app.state.router_log.record)
    app.state.steps = metrics.Steps(store)  # the launch funnel: steps of a visit, no cookies, nothing personal
    app.state.accounts = accounts_from(settings.neon_auth_base_url)  # None: sign-in off

    app.add_middleware(ErrorsAsJSON)  # inside CORS: even a crash answers with CORS headers
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_origin_regex=settings.cors_origin_regex or None,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "Authorization", "X-Visitor", "X-Pack-Key"],
        expose_headers=["Retry-After"],
        max_age=600,
    )
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    app.include_router(service.router)
    app.include_router(routerlog.router)
    app.include_router(metrics.router)
    app.include_router(github.router)  # private repositories through GitHub sign-in (off until configured)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        src = settings.db_source
        return {
            "status": "ok",
            "service": "codelens",
            "storage": settings.storage,
            "storage_source": src and src[0],
            "storage_hint": None if src else database_hint(os.environ),
        }

    return app
