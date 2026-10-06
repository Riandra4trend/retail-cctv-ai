-- ClickHouse schema for the CCTV analytics store.
-- GENERATED from backend/app/services/analytics/clickhouse_ddl.py; keep in sync.
-- The backend also applies these statements idempotently at startup.

CREATE DATABASE IF NOT EXISTS cctv;

CREATE TABLE IF NOT EXISTS cctv.metric_rollups
(
    store_id UUID,
    ts DateTime64(3, 'UTC'),
    bucket_seconds UInt32,
    metric LowCardinality(String),
    camera_id Nullable(UUID),
    zone_id Nullable(UUID),
    zone_version Nullable(UInt32),
    avg Float64,
    min Float64,
    max Float64,
    last Float64,
    sum Float64,
    samples UInt32,
    inserted_at DateTime DEFAULT now()
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (store_id, ts, metric)
TTL toDateTime(ts) + INTERVAL 1100 DAY DELETE
SETTINGS index_granularity = 8192, non_replicated_deduplication_window = 10000;

CREATE TABLE IF NOT EXISTS cctv.zone_visits
(
    store_id UUID,
    zone_id UUID,
    zone_version UInt32,
    camera_id UUID,
    track_id String,
    person_id Nullable(String),
    role LowCardinality(String),
    entered_at DateTime64(3, 'UTC'),
    exited_at DateTime64(3, 'UTC'),
    duration_seconds Float64,
    inserted_at DateTime DEFAULT now()
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(entered_at)
ORDER BY (store_id, entered_at, zone_id)
TTL toDateTime(entered_at) + INTERVAL 1100 DAY DELETE
SETTINGS index_granularity = 8192, non_replicated_deduplication_window = 10000;

CREATE TABLE IF NOT EXISTS cctv.activity_segments
(
    store_id UUID,
    track_id String,
    person_id Nullable(String),
    camera_id UUID,
    role LowCardinality(String),
    state LowCardinality(String),
    started_at DateTime64(3, 'UTC'),
    ended_at DateTime64(3, 'UTC'),
    duration_seconds Float64,
    confidence Float32,
    zone_id Nullable(UUID),
    assigned_zone_id Nullable(UUID),
    in_assigned_zone Nullable(Bool),
    shift_id Nullable(UUID),
    inserted_at DateTime DEFAULT now()
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(started_at)
ORDER BY (store_id, started_at, track_id)
TTL toDateTime(started_at) + INTERVAL 1100 DAY DELETE
SETTINGS index_granularity = 8192, non_replicated_deduplication_window = 10000;

CREATE TABLE IF NOT EXISTS cctv.line_crossings
(
    store_id UUID,
    line_id UUID,
    zone_version UInt32,
    camera_id UUID,
    counting_group Nullable(String),
    direction LowCardinality(String),
    ts DateTime64(3, 'UTC'),
    track_id String,
    person_id Nullable(String),
    role LowCardinality(String),
    duplicate_of Nullable(String),
    inserted_at DateTime DEFAULT now()
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (store_id, ts, line_id)
TTL toDateTime(ts) + INTERVAL 1100 DAY DELETE
SETTINGS index_granularity = 8192, non_replicated_deduplication_window = 10000;

CREATE TABLE IF NOT EXISTS cctv.heatmap_cells
(
    store_id UUID,
    bucket_start DateTime64(3, 'UTC'),
    bucket_seconds UInt32,
    space LowCardinality(String),
    floor_id Nullable(UUID),
    camera_id Nullable(UUID),
    cell_size Float64,
    grid_w UInt16,
    grid_h UInt16,
    role LowCardinality(String),
    ix UInt16,
    iy UInt16,
    value Float64,
    speed_sum Float64,
    inserted_at DateTime DEFAULT now()
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(bucket_start)
ORDER BY (store_id, bucket_start, space, ix, iy)
TTL toDateTime(bucket_start) + INTERVAL 1100 DAY DELETE
SETTINGS index_granularity = 8192, non_replicated_deduplication_window = 10000;

CREATE TABLE IF NOT EXISTS cctv.table_sessions
(
    store_id UUID,
    zone_id UUID,
    zone_version UInt32,
    camera_id UUID,
    occupied_at DateTime64(3, 'UTC'),
    vacated_at DateTime64(3, 'UTC'),
    duration_seconds Float64,
    max_people UInt16,
    inserted_at DateTime DEFAULT now()
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(occupied_at)
ORDER BY (store_id, occupied_at, zone_id)
TTL toDateTime(occupied_at) + INTERVAL 1100 DAY DELETE
SETTINGS index_granularity = 8192, non_replicated_deduplication_window = 10000;
