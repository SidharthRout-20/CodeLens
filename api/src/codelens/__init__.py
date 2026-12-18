"""CodeLens: onboard onto a public GitHub repository without a KT session.

On Vercel the deployment bundle is read-only and /tmp is the only writable directory, so the serverless defaults are
set here, before fastembed / Hugging Face are imported (they read their cache paths on import). Explicit environment
variables still win.
"""

from __future__ import annotations

import os

if os.environ.get("VERCEL"):
    for _key, _value in {
        "DATA_DIR": "/tmp/codelens-data",  # noqa: S108 - SQLite (without DATABASE_URL) and the model cache
        "HF_HOME": "/tmp/hf-home",  # noqa: S108
        "XDG_CACHE_HOME": "/tmp/cache",  # noqa: S108
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "ENVIRONMENT": "production",
    }.items():
        os.environ.setdefault(_key, _value)

from codelens import tasks as _tasks  # noqa: E402, F401  (registers CodeLens's LLM tasks)
