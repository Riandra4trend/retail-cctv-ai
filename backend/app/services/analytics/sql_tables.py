"""SQLAlchemy Core tables for the SQL analytics backend (``CCTV_ANALYTICS_BACKEND=sql``).

``b15`` columns hold the 15-minute bucket index (epoch seconds // 900) so time bucketing can be
grouped portably in SQL (PostgreSQL and SQLite) and finished in Python in the store's timezone.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, Column, Float, Index, Integer, MetaData, String, Table, Uuid

from app.models.base import NAMING_CONVENTION
from app.models.coltypes import UTCDateTime

analytics_metadata = MetaData(naming_convention=NAMING_CONVENTION)

_PK = BigInteger().with_variant(Integer, "sqlite")


def _id() -> Column[int]:
    return Column("id", _PK, primary_key=True, autoincrement=True)


metric_rollups = Table(
    "metric_rollups",
    analytics_metadata,
    _id(),
    Column("store_id", Uuid, nullable=False),
    Column("ts", UTCDateTime, nullable=False),
    Column("b15", BigInteger, nullable=False),
    Column("bucket_seconds", Integer, nullable=False, default=60),
    Column("metric", String(32), nullable=False),
    Column("camera_id", Uuid),
    Column("zone_id", Uuid),
    Column("zone_version", Integer),
    Column("avg", Float, nullable=False, default=0.0),
    Column("min", Float, nullable=False, default=0.0),
    Column("max", Float, nullable=False, default=0.0),
    Column("last", Float, nullable=False, default=0.0),
    Column("sum", Float, nullable=False, default=0.0),
    Column("samples", Integer, nullable=False, default=0),
    Index("ix_metric_rollups_store_metric_b15", "store_id", "metric", "b15"),
    Index("ix_metric_rollups_store_ts", "store_id", "ts"),
)

zone_visits = Table(
    "zone_visits",
    analytics_metadata,
    _id(),
    Column("store_id", Uuid, nullable=False),
    Column("zone_id", Uuid, nullable=False),
    Column("zone_version", Integer, nullable=False),
    Column("camera_id", Uuid, nullable=False),
    Column("track_id", String(128), nullable=False),
    Column("person_id", String(128)),
    Column("role", String(16), nullable=False),
    Column("entered_at", UTCDateTime, nullable=False),
    Column("exited_at", UTCDateTime, nullable=False),
    Column("duration_seconds", Float, nullable=False),
    Index("ix_zone_visits_store_entered", "store_id", "entered_at"),
)

activity_segments = Table(
    "activity_segments",
    analytics_metadata,
    _id(),
    Column("store_id", Uuid, nullable=False),
    Column("track_id", String(128), nullable=False),
    Column("person_id", String(128)),
    Column("camera_id", Uuid, nullable=False),
    Column("role", String(16), nullable=False),
    Column("state", String(20), nullable=False),
    Column("started_at", UTCDateTime, nullable=False),
    Column("ended_at", UTCDateTime, nullable=False),
    Column("duration_seconds", Float, nullable=False),
    Column("confidence", Float, nullable=False, default=1.0),
    Column("zone_id", Uuid),
    Column("assigned_zone_id", Uuid),
    Column("in_assigned_zone", Boolean),
    Column("shift_id", Uuid),
    Index("ix_activity_segments_store_started", "store_id", "started_at"),
)

line_crossings = Table(
    "line_crossings",
    analytics_metadata,
    _id(),
    Column("store_id", Uuid, nullable=False),
    Column("line_id", Uuid, nullable=False),
    Column("zone_version", Integer, nullable=False),
    Column("camera_id", Uuid, nullable=False),
    Column("counting_group", String(64)),
    Column("direction", String(4), nullable=False),
    Column("ts", UTCDateTime, nullable=False),
    Column("b15", BigInteger, nullable=False),
    Column("track_id", String(128), nullable=False),
    Column("person_id", String(128)),
    Column("role", String(16), nullable=False),
    Column("duplicate_of", String(128)),
    Index("ix_line_crossings_store_ts", "store_id", "ts"),
)

heatmap_cells = Table(
    "heatmap_cells",
    analytics_metadata,
    _id(),
    Column("store_id", Uuid, nullable=False),
    Column("bucket_start", UTCDateTime, nullable=False),
    Column("bucket_seconds", Integer, nullable=False),
    Column("space", String(8), nullable=False),
    Column("floor_id", Uuid),
    Column("camera_id", Uuid),
    Column("cell_size", Float, nullable=False),
    Column("grid_w", Integer, nullable=False),
    Column("grid_h", Integer, nullable=False),
    Column("role", String(16), nullable=False),
    Column("ix", Integer, nullable=False),
    Column("iy", Integer, nullable=False),
    Column("value", Float, nullable=False),
    Column("speed_sum", Float, nullable=False, default=0.0),
    Index("ix_heatmap_cells_floor_bucket", "floor_id", "bucket_start"),
    Index("ix_heatmap_cells_camera_bucket", "camera_id", "bucket_start"),
    Index("ix_heatmap_cells_store_bucket", "store_id", "bucket_start"),
)

table_sessions = Table(
    "table_sessions",
    analytics_metadata,
    _id(),
    Column("store_id", Uuid, nullable=False),
    Column("zone_id", Uuid, nullable=False),
    Column("zone_version", Integer, nullable=False),
    Column("camera_id", Uuid, nullable=False),
    Column("occupied_at", UTCDateTime, nullable=False),
    Column("vacated_at", UTCDateTime, nullable=False),
    Column("duration_seconds", Float, nullable=False),
    Column("max_people", Integer, nullable=False, default=1),
    Index("ix_table_sessions_store_occupied", "store_id", "occupied_at"),
)

ALL_TABLES = (metric_rollups, zone_visits, activity_segments, line_crossings, heatmap_cells, table_sessions)

# Column holding the event time per table (retention and range deletes).
TIME_COLUMN = {
    "metric_rollups": "ts",
    "zone_visits": "entered_at",
    "activity_segments": "started_at",
    "line_crossings": "ts",
    "heatmap_cells": "bucket_start",
    "table_sessions": "occupied_at",
}
