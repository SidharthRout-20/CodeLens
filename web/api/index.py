"""Vercel entry point: CodeLens's API, served next to the web app from the same project and address.

vercel.json sends every /api/* request here. The API package (../api) and the shared core (../core/py-core) are
installed from web/pyproject.toml at build time; the paths below also let it start from a plain checkout.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
for _path in ("api/src", "core/py-core/src"):
    if (_REPO / _path).is_dir():
        sys.path.append(str(_REPO / _path))

from codelens.main import create_app  # noqa: E402

app = create_app()
