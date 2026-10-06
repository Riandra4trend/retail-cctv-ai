"""Analytics store factory (``CCTV_ANALYTICS_BACKEND=sql|clickhouse``)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .base import AnalyticsStore

if TYPE_CHECKING:
    from app.config import Settings
    from app.db import Database


def create_analytics_store(settings: Settings, db: Database) -> AnalyticsStore:
    if settings.analytics_backend == "clickhouse":
        from .clickhouse_store import ClickHouseAnalyticsStore

        return ClickHouseAnalyticsStore(
            host=settings.clickhouse_host,
            port=settings.clickhouse_port,
            username=settings.clickhouse_user,
            password=settings.clickhouse_password.get_secret_value() if settings.clickhouse_password else "",
            database=settings.clickhouse_database,
            secure=settings.clickhouse_secure,
            apply_ddl=settings.clickhouse_apply_ddl,
        )
    from .sql_store import SqlAnalyticsStore

    return SqlAnalyticsStore(db.engine)


__all__ = ["AnalyticsStore", "create_analytics_store"]
