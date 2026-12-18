"""CodeLens's settings: appcore's shared settings (database, LLM, CORS, security) plus CodeLens's own.

Values come from environment variables or `api/.env` (see `.env.example`). CodeLens's own limits
(CODELENS_MAX_CHUNKS, CODELENS_MONTHLY_INDEXES) are read in service.py.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import SettingsConfigDict

from appcore.settings import CoreSettings

API_DIR = Path(__file__).resolve().parents[2]  # api/


class CodeLensSettings(CoreSettings):
    model_config = SettingsConfigDict(
        env_file=(API_DIR / ".env",), env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    app_name: str = "CodeLens"
    # Local SQLite files when DATABASE_URL is unset. Repositories live in the "codelens" store (its Postgres schema),
    # the same one the portfolio site uses, so both see the same indexes when they share a database.
    data_dir: Path = API_DIR / "data"
    # Any localhost port during development; the deployed frontend is added with FRONTEND_URL / CORS_ORIGINS.
    cors_origin_regex: str = r"http://(localhost|127\.0\.0\.1)(:\d+)?"

    @property
    def model_cache_dir(self) -> Path:
        return self.data_dir / "models"


@lru_cache
def get_settings() -> CodeLensSettings:
    return CodeLensSettings()
