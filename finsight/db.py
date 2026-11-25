"""Database engine helpers."""

from __future__ import annotations

from functools import lru_cache

from sqlalchemy import Engine, create_engine

from finsight.config import get_settings


@lru_cache(maxsize=4)
def get_engine(dbname: str | None = None) -> Engine:
    return create_engine(get_settings().database_url(dbname), pool_pre_ping=True, future=True)
