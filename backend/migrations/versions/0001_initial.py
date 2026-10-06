"""Initial schema.

* Application tables (organizations ... llm_usage) on PostgreSQL or SQLite.
* SQL analytics tables (metric_rollups, zone_visits, activity_segments, line_crossings,
  heatmap_cells, table_sessions) only when CCTV_ANALYTICS_BACKEND=sql (ClickHouse otherwise).
* PostgreSQL only: the PostGIS extension and the ``zone_floor_geom`` view exposing active zones'
  floor polygons as geometries for PRD 2 (skipped with a warning when PostGIS is unavailable).

Revision ID: 0001_initial
Revises:
Create Date: 2026-10-05
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

from app.models.coltypes import UTCDateTime

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

log = logging.getLogger("alembic.runtime.migration")

ANALYTICS_TABLES = ("activity_segments", "heatmap_cells", "line_crossings", "metric_rollups", "table_sessions", "zone_visits")

ZONE_FLOOR_GEOM_VIEW = """
CREATE OR REPLACE VIEW zone_floor_geom AS
SELECT
    z.id AS zone_id,
    z.store_id,
    z.camera_id,
    c.floor_id,
    z.name,
    z.type,
    z.version,
    z.area_m2,
    ST_SetSRID(
        ST_GeomFromGeoJSON(
            CASE
                WHEN z.type = 'entrance_line' THEN
                    jsonb_build_object('type', 'LineString', 'coordinates', z.floor_points)::text
                ELSE
                    jsonb_build_object(
                        'type', 'Polygon',
                        'coordinates', jsonb_build_array(z.floor_points || jsonb_build_array(z.floor_points -> 0))
                    )::text
            END
        ),
        0
    ) AS geom
FROM zones z
JOIN cameras c ON c.id = z.camera_id
WHERE z.active
  AND z.floor_points IS NOT NULL
  AND c.floor_id IS NOT NULL
  AND (
      (z.type = 'entrance_line' AND jsonb_array_length(z.floor_points) = 2)
      OR (z.type <> 'entrance_line' AND jsonb_array_length(z.floor_points) >= 3)
  )
"""


def _analytics_in_sql() -> bool:
    from app.config import get_settings

    return get_settings().analytics_backend == "sql"


def _postgis_available() -> bool:
    if context.is_offline_mode():
        return True  # emit the statements into the generated SQL script
    bind = op.get_bind()
    row = bind.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'postgis'")).first()
    return row is not None


def upgrade() -> None:
    bind = op.get_bind()
    op.create_table('audit_logs',
    sa.Column('org_id', sa.Uuid(), nullable=True),
    sa.Column('at', UTCDateTime(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=True),
    sa.Column('user_email', sa.String(length=320), nullable=True),
    sa.Column('action', sa.String(length=64), nullable=False),
    sa.Column('resource_type', sa.String(length=64), nullable=False),
    sa.Column('resource_id', sa.String(length=128), nullable=True),
    sa.Column('store_id', sa.Uuid(), nullable=True),
    sa.Column('ip', sa.String(length=64), nullable=True),
    sa.Column('user_agent', sa.String(length=512), nullable=True),
    sa.Column('details', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_logs'))
    )
    with op.batch_alter_table('audit_logs', schema=None) as batch_op:
        batch_op.create_index('ix_audit_logs_action', ['action'], unique=False)
        batch_op.create_index('ix_audit_logs_org_at', ['org_id', 'at'], unique=False)
        batch_op.create_index('ix_audit_logs_store', ['store_id'], unique=False)

    op.create_table('export_files',
    sa.Column('org_id', sa.Uuid(), nullable=True),
    sa.Column('key', sa.String(length=512), nullable=False),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('size', sa.Integer(), nullable=True),
    sa.Column('created_by', sa.String(length=320), nullable=True),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('expires_at', UTCDateTime(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_export_files'))
    )
    with op.batch_alter_table('export_files', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_export_files_created_at'), ['created_at'], unique=False)

    op.create_table('ingest_failures',
    sa.Column('store_id', sa.Uuid(), nullable=True),
    sa.Column('transport', sa.String(length=8), nullable=False),
    sa.Column('subject', sa.String(length=255), nullable=True),
    sa.Column('kind', sa.String(length=16), nullable=True),
    sa.Column('msg_id', sa.String(length=64), nullable=True),
    sa.Column('error', sa.Text(), nullable=False),
    sa.Column('payload', sa.Text(), nullable=True),
    sa.Column('deliveries', sa.Integer(), nullable=False),
    sa.Column('received_at', UTCDateTime(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ingest_failures'))
    )
    with op.batch_alter_table('ingest_failures', schema=None) as batch_op:
        batch_op.create_index('ix_ingest_failures_received', ['received_at'], unique=False)

    op.create_table('ingested_messages',
    sa.Column('msg_id', sa.Uuid(), nullable=False),
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('sent_at', UTCDateTime(), nullable=True),
    sa.Column('received_at', UTCDateTime(), nullable=False),
    sa.PrimaryKeyConstraint('msg_id', name=op.f('pk_ingested_messages'))
    )
    with op.batch_alter_table('ingested_messages', schema=None) as batch_op:
        batch_op.create_index('ix_ingested_messages_received', ['received_at'], unique=False)

    op.create_table('llm_cache',
    sa.Column('key', sa.String(length=64), nullable=False),
    sa.Column('alias', sa.String(length=32), nullable=False),
    sa.Column('model', sa.String(length=128), nullable=True),
    sa.Column('response', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('expires_at', UTCDateTime(), nullable=False),
    sa.PrimaryKeyConstraint('key', name=op.f('pk_llm_cache'))
    )
    with op.batch_alter_table('llm_cache', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_llm_cache_expires_at'), ['expires_at'], unique=False)

    op.create_table('llm_usage',
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('model', sa.String(length=128), nullable=False),
    sa.Column('requests', sa.Integer(), nullable=False),
    sa.Column('failures', sa.Integer(), nullable=False),
    sa.Column('input_tokens', sa.Integer(), nullable=False),
    sa.Column('output_tokens', sa.Integer(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_llm_usage'))
    )
    with op.batch_alter_table('llm_usage', schema=None) as batch_op:
        batch_op.create_index('uq_llm_usage_day_model', ['day', 'model'], unique=True)

    op.create_table('organizations',
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('default_locale', sa.String(length=5), nullable=False),
    sa.Column('settings', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_organizations'))
    )

    op.create_table('regions',
    sa.Column('org_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], name=op.f('fk_regions_org_id_organizations'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_regions'))
    )
    with op.batch_alter_table('regions', schema=None) as batch_op:
        batch_op.create_index('uq_regions_org_name', ['org_id', 'name'], unique=True)

    op.create_table('retention_settings',
    sa.Column('org_id', sa.Uuid(), nullable=False),
    sa.Column('raw_video_days', sa.Integer(), nullable=False),
    sa.Column('event_clips_days', sa.Integer(), nullable=False),
    sa.Column('structured_events_days', sa.Integer(), nullable=False),
    sa.Column('analytics_days', sa.Integer(), nullable=False),
    sa.Column('audit_log_days', sa.Integer(), nullable=False),
    sa.Column('dataset_days', sa.Integer(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.Column('updated_by', sa.String(length=320), nullable=True),
    sa.Column('last_run_at', UTCDateTime(), nullable=True),
    sa.Column('last_run_result', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], name=op.f('fk_retention_settings_org_id_organizations'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('org_id', name=op.f('pk_retention_settings'))
    )

    op.create_table('users',
    sa.Column('org_id', sa.Uuid(), nullable=True),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('locale', sa.String(length=5), nullable=False),
    sa.Column('sub', sa.String(length=255), nullable=True),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('invited', sa.Boolean(), nullable=False),
    sa.Column('invited_by', sa.String(length=320), nullable=True),
    sa.Column('activated_at', UTCDateTime(), nullable=True),
    sa.Column('last_login_at', UTCDateTime(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], name=op.f('fk_users_org_id_organizations'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('email', name=op.f('uq_users_email')),
    sa.UniqueConstraint('sub', name=op.f('uq_users_sub'))
    )
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_users_org_id'), ['org_id'], unique=False)

    op.create_table('role_assignments',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('role', sa.String(length=32), nullable=False),
    sa.Column('scope_type', sa.String(length=10), nullable=False),
    sa.Column('scope_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_role_assignments_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_role_assignments'))
    )
    with op.batch_alter_table('role_assignments', schema=None) as batch_op:
        batch_op.create_index('ix_role_assignments_scope', ['scope_type', 'scope_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_role_assignments_user_id'), ['user_id'], unique=False)
        batch_op.create_index('uq_role_assignments_unique', ['user_id', 'role', 'scope_type', 'scope_id'], unique=True)

    op.create_table('stores',
    sa.Column('org_id', sa.Uuid(), nullable=False),
    sa.Column('region_id', sa.Uuid(), nullable=True),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('code', sa.String(length=64), nullable=False),
    sa.Column('address', sa.Text(), nullable=True),
    sa.Column('timezone', sa.String(length=64), nullable=False),
    sa.Column('opening_hours', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('capacity', sa.Integer(), nullable=True),
    sa.Column('occupancy_mode', sa.String(length=20), nullable=False),
    sa.Column('day_reset_time', sa.String(length=5), nullable=False),
    sa.Column('staff_roles', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('edge_settings', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('deleted_at', UTCDateTime(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], name=op.f('fk_stores_org_id_organizations'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['region_id'], ['regions.id'], name=op.f('fk_stores_region_id_regions'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_stores'))
    )
    with op.batch_alter_table('stores', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_stores_org_id'), ['org_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_stores_region_id'), ['region_id'], unique=False)
        batch_op.create_index('uq_stores_org_code_active', ['org_id', 'code'], unique=True, postgresql_where=sa.text('deleted_at IS NULL'), sqlite_where=sa.text('deleted_at IS NULL'))

    op.create_table('edge_devices',
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('device_id', sa.String(length=128), nullable=False),
    sa.Column('token_prefix', sa.String(length=16), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('token_rotated_at', UTCDateTime(), nullable=True),
    sa.Column('last_seen_at', UTCDateTime(), nullable=True),
    sa.Column('last_health_at', UTCDateTime(), nullable=True),
    sa.Column('last_config_fetch_at', UTCDateTime(), nullable=True),
    sa.Column('version', sa.String(length=64), nullable=True),
    sa.Column('config_version', sa.String(length=64), nullable=True),
    sa.Column('health', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('reported_device_id', sa.String(length=128), nullable=True),
    sa.Column('offline_marked_at', UTCDateTime(), nullable=True),
    sa.Column('revoked_at', UTCDateTime(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_edge_devices_store_id_stores'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_edge_devices')),
    sa.UniqueConstraint('device_id', name=op.f('uq_edge_devices_device_id')),
    sa.UniqueConstraint('token_prefix', name=op.f('uq_edge_devices_token_prefix'))
    )
    with op.batch_alter_table('edge_devices', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_edge_devices_store_id'), ['store_id'], unique=False)

    op.create_table('events',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('org_id', sa.Uuid(), nullable=False),
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('camera_id', sa.Uuid(), nullable=True),
    sa.Column('zone_id', sa.Uuid(), nullable=True),
    sa.Column('zone_version', sa.Integer(), nullable=True),
    sa.Column('rule_id', sa.Uuid(), nullable=True),
    sa.Column('rule_version', sa.Integer(), nullable=True),
    sa.Column('rule_name', sa.String(length=200), nullable=True),
    sa.Column('type', sa.String(length=64), nullable=False),
    sa.Column('severity', sa.String(length=10), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('subject', sa.String(length=16), nullable=False),
    sa.Column('subject_role', sa.String(length=16), nullable=True),
    sa.Column('track_id', sa.String(length=128), nullable=True),
    sa.Column('person_id', sa.String(length=128), nullable=True),
    sa.Column('started_at', UTCDateTime(), nullable=False),
    sa.Column('triggered_at', UTCDateTime(), nullable=False),
    sa.Column('ended_at', UTCDateTime(), nullable=True),
    sa.Column('duration_seconds', sa.Float(), nullable=True),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('value', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('threshold', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('peak_value', sa.Float(), nullable=True),
    sa.Column('bbox', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('edge_clip_status', sa.String(length=10), nullable=False),
    sa.Column('edge_snapshot_status', sa.String(length=10), nullable=False),
    sa.Column('clip_status', sa.String(length=10), nullable=False),
    sa.Column('snapshot_status', sa.String(length=10), nullable=False),
    sa.Column('clip_key', sa.String(length=512), nullable=True),
    sa.Column('snapshot_key', sa.String(length=512), nullable=True),
    sa.Column('clip_size', sa.Integer(), nullable=True),
    sa.Column('snapshot_size', sa.Integer(), nullable=True),
    sa.Column('media_expired_at', UTCDateTime(), nullable=True),
    sa.Column('attributes', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('last_action', sa.String(length=10), nullable=False),
    sa.Column('device_id', sa.String(length=128), nullable=True),
    sa.Column('received_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.Column('acknowledged_at', UTCDateTime(), nullable=True),
    sa.Column('acknowledged_by', sa.String(length=320), nullable=True),
    sa.Column('resolved_at', UTCDateTime(), nullable=True),
    sa.Column('resolved_by', sa.String(length=320), nullable=True),
    sa.Column('false_positive_reason', sa.Text(), nullable=True),
    sa.Column('comment_count', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], name=op.f('fk_events_org_id_organizations'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_events_store_id_stores'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_events'))
    )
    with op.batch_alter_table('events', schema=None) as batch_op:
        batch_op.create_index('ix_events_rule', ['rule_id'], unique=False)
        batch_op.create_index('ix_events_status', ['status'], unique=False)
        batch_op.create_index('ix_events_store_triggered', ['store_id', 'triggered_at'], unique=False)
        batch_op.create_index('ix_events_triggered_id', ['triggered_at', 'id'], unique=False)
        batch_op.create_index('ix_events_type', ['type'], unique=False)

    op.create_table('floors',
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('level', sa.Integer(), nullable=False),
    sa.Column('width_m', sa.Float(), nullable=False),
    sa.Column('height_m', sa.Float(), nullable=False),
    sa.Column('plan_key', sa.String(length=512), nullable=True),
    sa.Column('plan_content_type', sa.String(length=64), nullable=True),
    sa.Column('plan_width_px', sa.Integer(), nullable=True),
    sa.Column('plan_height_px', sa.Integer(), nullable=True),
    sa.Column('deleted_at', UTCDateTime(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_floors_store_id_stores'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_floors'))
    )
    with op.batch_alter_table('floors', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_floors_store_id'), ['store_id'], unique=False)

    op.create_table('manual_counts',
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('date', sa.Date(), nullable=False),
    sa.Column('entries', sa.Integer(), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('created_by', sa.String(length=320), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_manual_counts_store_id_stores'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_manual_counts'))
    )
    with op.batch_alter_table('manual_counts', schema=None) as batch_op:
        batch_op.create_index('uq_manual_counts_store_date', ['store_id', 'date'], unique=True)

    op.create_table('notification_channels',
    sa.Column('org_id', sa.Uuid(), nullable=False),
    sa.Column('store_id', sa.Uuid(), nullable=True),
    sa.Column('channel', sa.String(length=16), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('target_enc', sa.Text(), nullable=False),
    sa.Column('target_masked', sa.String(length=320), nullable=False),
    sa.Column('secret_enc', sa.Text(), nullable=True),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], name=op.f('fk_notification_channels_org_id_organizations'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_notification_channels_store_id_stores'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_notification_channels'))
    )
    with op.batch_alter_table('notification_channels', schema=None) as batch_op:
        batch_op.create_index('ix_notification_channels_org_store', ['org_id', 'store_id'], unique=False)

    op.create_table('rules',
    sa.Column('org_id', sa.Uuid(), nullable=False),
    sa.Column('store_id', sa.Uuid(), nullable=True),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('subject', sa.String(length=16), nullable=False),
    sa.Column('metric', sa.String(length=40), nullable=False),
    sa.Column('operator', sa.String(length=4), nullable=False),
    sa.Column('threshold', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('duration_seconds', sa.Integer(), nullable=False),
    sa.Column('grace_seconds', sa.Integer(), nullable=False),
    sa.Column('cooldown_seconds', sa.Integer(), nullable=False),
    sa.Column('schedule', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('scope', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('severity', sa.String(length=10), nullable=False),
    sa.Column('actions', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('template', sa.String(length=64), nullable=True),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_by', sa.String(length=320), nullable=True),
    sa.Column('deleted_at', UTCDateTime(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], name=op.f('fk_rules_org_id_organizations'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_rules_store_id_stores'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rules'))
    )
    with op.batch_alter_table('rules', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_rules_org_id'), ['org_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_rules_store_id'), ['store_id'], unique=False)

    op.create_table('shifts',
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('role', sa.String(length=64), nullable=False),
    sa.Column('zone_ids', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('days', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('start', sa.String(length=5), nullable=False),
    sa.Column('end', sa.String(length=5), nullable=False),
    sa.Column('breaks', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('required_staff', sa.Integer(), nullable=False),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('deleted_at', UTCDateTime(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_shifts_store_id_stores'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_shifts'))
    )
    with op.batch_alter_table('shifts', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_shifts_store_id'), ['store_id'], unique=False)

    op.create_table('summaries',
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('period', sa.String(length=8), nullable=False),
    sa.Column('period_start', sa.Date(), nullable=False),
    sa.Column('period_end', sa.Date(), nullable=False),
    sa.Column('locale', sa.String(length=5), nullable=False),
    sa.Column('headline', sa.Text(), nullable=False),
    sa.Column('highlights', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('concerns', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('recommendations', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('source', sa.String(length=10), nullable=False),
    sa.Column('model', sa.String(length=128), nullable=True),
    sa.Column('metrics', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_summaries_store_id_stores'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_summaries'))
    )
    with op.batch_alter_table('summaries', schema=None) as batch_op:
        batch_op.create_index('uq_summaries_period', ['store_id', 'period', 'period_start', 'locale'], unique=True)

    op.create_table('track_labels',
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('camera_id', sa.Uuid(), nullable=False),
    sa.Column('track_id', sa.String(length=128), nullable=False),
    sa.Column('role', sa.String(length=16), nullable=False),
    sa.Column('event_id', sa.Uuid(), nullable=True),
    sa.Column('user_id', sa.Uuid(), nullable=True),
    sa.Column('applied_on_edge', sa.Boolean(), nullable=False),
    sa.Column('dataset_item_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_track_labels_store_id_stores'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_track_labels_user_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_track_labels'))
    )
    with op.batch_alter_table('track_labels', schema=None) as batch_op:
        batch_op.create_index('ix_track_labels_store_track', ['store_id', 'camera_id', 'track_id'], unique=False)

    op.create_table('alert_deliveries',
    sa.Column('event_id', sa.Uuid(), nullable=False),
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('channel', sa.String(length=16), nullable=False),
    sa.Column('channel_id', sa.Uuid(), nullable=True),
    sa.Column('target_enc', sa.Text(), nullable=True),
    sa.Column('target_masked', sa.String(length=320), nullable=True),
    sa.Column('target_hash', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('next_attempt_at', UTCDateTime(), nullable=True),
    sa.Column('lease_until', UTCDateTime(), nullable=True),
    sa.Column('sent_at', UTCDateTime(), nullable=True),
    sa.Column('latency_ms', sa.Integer(), nullable=True),
    sa.Column('locale', sa.String(length=5), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['channel_id'], ['notification_channels.id'], name=op.f('fk_alert_deliveries_channel_id_notification_channels'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], name=op.f('fk_alert_deliveries_event_id_events'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_alert_deliveries'))
    )
    with op.batch_alter_table('alert_deliveries', schema=None) as batch_op:
        batch_op.create_index('ix_alert_deliveries_due', ['status', 'next_attempt_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_alert_deliveries_store_id'), ['store_id'], unique=False)
        batch_op.create_index('uq_alert_deliveries_dedupe', ['event_id', 'kind', 'channel', 'target_hash'], unique=True)

    op.create_table('cameras',
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('floor_id', sa.Uuid(), nullable=True),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('stream_url_enc', sa.Text(), nullable=False),
    sa.Column('stream_url_masked', sa.String(length=2048), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('analysis_fps', sa.Float(), nullable=False),
    sa.Column('ptz', sa.Boolean(), nullable=False),
    sa.Column('onvif_xaddr', sa.String(length=1024), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('input_fps', sa.Float(), nullable=True),
    sa.Column('analysis_fps_actual', sa.Float(), nullable=True),
    sa.Column('width', sa.Integer(), nullable=True),
    sa.Column('height', sa.Integer(), nullable=True),
    sa.Column('codec', sa.String(length=32), nullable=True),
    sa.Column('last_frame_at', UTCDateTime(), nullable=True),
    sa.Column('health_flags', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('health', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('health_updated_at', UTCDateTime(), nullable=True),
    sa.Column('privacy_masks', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('calibration', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('overlaps_with', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('deleted_at', UTCDateTime(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['floor_id'], ['floors.id'], name=op.f('fk_cameras_floor_id_floors'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_cameras_store_id_stores'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_cameras'))
    )
    with op.batch_alter_table('cameras', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_cameras_store_id'), ['store_id'], unique=False)

    op.create_table('dataset_items',
    sa.Column('org_id', sa.Uuid(), nullable=False),
    sa.Column('source', sa.String(length=20), nullable=False),
    sa.Column('event_id', sa.Uuid(), nullable=True),
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('camera_id', sa.Uuid(), nullable=True),
    sa.Column('track_id', sa.String(length=128), nullable=True),
    sa.Column('label', sa.String(length=200), nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('clip_key', sa.String(length=512), nullable=True),
    sa.Column('snapshot_key', sa.String(length=512), nullable=True),
    sa.Column('annotation', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('created_by', sa.String(length=320), nullable=True),
    sa.Column('exported_at', UTCDateTime(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], name=op.f('fk_dataset_items_event_id_events'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], name=op.f('fk_dataset_items_org_id_organizations'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_dataset_items_store_id_stores'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_dataset_items'))
    )
    with op.batch_alter_table('dataset_items', schema=None) as batch_op:
        batch_op.create_index('ix_dataset_items_created', ['created_at', 'id'], unique=False)
        batch_op.create_index(batch_op.f('ix_dataset_items_store_id'), ['store_id'], unique=False)

    op.create_table('event_comments',
    sa.Column('event_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=True),
    sa.Column('user_name', sa.String(length=200), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], name=op.f('fk_event_comments_event_id_events'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_event_comments_user_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_event_comments'))
    )
    with op.batch_alter_table('event_comments', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_event_comments_event_id'), ['event_id'], unique=False)

    op.create_table('event_history',
    sa.Column('event_id', sa.Uuid(), nullable=False),
    sa.Column('at', UTCDateTime(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=True),
    sa.Column('user_name', sa.String(length=200), nullable=True),
    sa.Column('from_status', sa.String(length=16), nullable=True),
    sa.Column('to_status', sa.String(length=16), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], name=op.f('fk_event_history_event_id_events'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_event_history_user_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_event_history'))
    )
    with op.batch_alter_table('event_history', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_event_history_event_id'), ['event_id'], unique=False)

    op.create_table('notifications',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('org_id', sa.Uuid(), nullable=True),
    sa.Column('event_id', sa.Uuid(), nullable=True),
    sa.Column('store_id', sa.Uuid(), nullable=True),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('severity', sa.String(length=10), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('read_at', UTCDateTime(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], name=op.f('fk_notifications_event_id_events'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_notifications_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_notifications'))
    )
    with op.batch_alter_table('notifications', schema=None) as batch_op:
        batch_op.create_index('ix_notifications_user_created', ['user_id', 'created_at'], unique=False)
        batch_op.create_index('uq_notifications_user_event_kind', ['user_id', 'event_id', 'kind'], unique=True)

    op.create_table('zone_templates',
    sa.Column('org_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('source_camera_id', sa.Uuid(), nullable=True),
    sa.Column('source_store_id', sa.Uuid(), nullable=True),
    sa.Column('zones', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('created_by', sa.String(length=320), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], name=op.f('fk_zone_templates_org_id_organizations'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_camera_id'], ['cameras.id'], name=op.f('fk_zone_templates_source_camera_id_cameras'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['source_store_id'], ['stores.id'], name=op.f('fk_zone_templates_source_store_id_stores'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_zone_templates'))
    )
    with op.batch_alter_table('zone_templates', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_zone_templates_org_id'), ['org_id'], unique=False)

    op.create_table('zones',
    sa.Column('store_id', sa.Uuid(), nullable=False),
    sa.Column('camera_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('type', sa.String(length=32), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('points', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('in_side', sa.String(length=8), nullable=False),
    sa.Column('counting_group', sa.String(length=64), nullable=True),
    sa.Column('capacity', sa.Integer(), nullable=True),
    sa.Column('role', sa.String(length=64), nullable=True),
    sa.Column('is_table', sa.Boolean(), nullable=False),
    sa.Column('seats', sa.Integer(), nullable=True),
    sa.Column('phone_exempt', sa.Boolean(), nullable=False),
    sa.Column('color', sa.String(length=7), nullable=False),
    sa.Column('floor_points', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('area_m2', sa.Float(), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', UTCDateTime(), nullable=False),
    sa.Column('updated_at', UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['camera_id'], ['cameras.id'], name=op.f('fk_zones_camera_id_cameras'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_zones_store_id_stores'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_zones'))
    )
    with op.batch_alter_table('zones', schema=None) as batch_op:
        batch_op.create_index('ix_zones_store_camera', ['store_id', 'camera_id'], unique=False)

    op.create_table('zone_versions',
    sa.Column('zone_id', sa.Uuid(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('type', sa.String(length=32), nullable=False),
    sa.Column('points', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('in_side', sa.String(length=8), nullable=False),
    sa.Column('floor_points', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('valid_from', UTCDateTime(), nullable=False),
    sa.Column('valid_to', UTCDateTime(), nullable=True),
    sa.Column('created_by', sa.String(length=320), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['zone_id'], ['zones.id'], name=op.f('fk_zone_versions_zone_id_zones'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_zone_versions'))
    )
    with op.batch_alter_table('zone_versions', schema=None) as batch_op:
        batch_op.create_index('uq_zone_versions_zone_version', ['zone_id', 'version'], unique=True)

    if _analytics_in_sql():
        op.create_table('activity_segments',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
        sa.Column('store_id', sa.Uuid(), nullable=False),
        sa.Column('track_id', sa.String(length=128), nullable=False),
        sa.Column('person_id', sa.String(length=128), nullable=True),
        sa.Column('camera_id', sa.Uuid(), nullable=False),
        sa.Column('role', sa.String(length=16), nullable=False),
        sa.Column('state', sa.String(length=20), nullable=False),
        sa.Column('started_at', UTCDateTime(), nullable=False),
        sa.Column('ended_at', UTCDateTime(), nullable=False),
        sa.Column('duration_seconds', sa.Float(), nullable=False),
        sa.Column('confidence', sa.Float(), nullable=False),
        sa.Column('zone_id', sa.Uuid(), nullable=True),
        sa.Column('assigned_zone_id', sa.Uuid(), nullable=True),
        sa.Column('in_assigned_zone', sa.Boolean(), nullable=True),
        sa.Column('shift_id', sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_activity_segments'))
        )
        with op.batch_alter_table('activity_segments', schema=None) as batch_op:
            batch_op.create_index('ix_activity_segments_store_started', ['store_id', 'started_at'], unique=False)
        op.create_table('heatmap_cells',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
        sa.Column('store_id', sa.Uuid(), nullable=False),
        sa.Column('bucket_start', UTCDateTime(), nullable=False),
        sa.Column('bucket_seconds', sa.Integer(), nullable=False),
        sa.Column('space', sa.String(length=8), nullable=False),
        sa.Column('floor_id', sa.Uuid(), nullable=True),
        sa.Column('camera_id', sa.Uuid(), nullable=True),
        sa.Column('cell_size', sa.Float(), nullable=False),
        sa.Column('grid_w', sa.Integer(), nullable=False),
        sa.Column('grid_h', sa.Integer(), nullable=False),
        sa.Column('role', sa.String(length=16), nullable=False),
        sa.Column('ix', sa.Integer(), nullable=False),
        sa.Column('iy', sa.Integer(), nullable=False),
        sa.Column('value', sa.Float(), nullable=False),
        sa.Column('speed_sum', sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_heatmap_cells'))
        )
        with op.batch_alter_table('heatmap_cells', schema=None) as batch_op:
            batch_op.create_index('ix_heatmap_cells_camera_bucket', ['camera_id', 'bucket_start'], unique=False)
            batch_op.create_index('ix_heatmap_cells_floor_bucket', ['floor_id', 'bucket_start'], unique=False)
            batch_op.create_index('ix_heatmap_cells_store_bucket', ['store_id', 'bucket_start'], unique=False)
        op.create_table('line_crossings',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
        sa.Column('store_id', sa.Uuid(), nullable=False),
        sa.Column('line_id', sa.Uuid(), nullable=False),
        sa.Column('zone_version', sa.Integer(), nullable=False),
        sa.Column('camera_id', sa.Uuid(), nullable=False),
        sa.Column('counting_group', sa.String(length=64), nullable=True),
        sa.Column('direction', sa.String(length=4), nullable=False),
        sa.Column('ts', UTCDateTime(), nullable=False),
        sa.Column('b15', sa.BigInteger(), nullable=False),
        sa.Column('track_id', sa.String(length=128), nullable=False),
        sa.Column('person_id', sa.String(length=128), nullable=True),
        sa.Column('role', sa.String(length=16), nullable=False),
        sa.Column('duplicate_of', sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_line_crossings'))
        )
        with op.batch_alter_table('line_crossings', schema=None) as batch_op:
            batch_op.create_index('ix_line_crossings_store_ts', ['store_id', 'ts'], unique=False)
        op.create_table('metric_rollups',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
        sa.Column('store_id', sa.Uuid(), nullable=False),
        sa.Column('ts', UTCDateTime(), nullable=False),
        sa.Column('b15', sa.BigInteger(), nullable=False),
        sa.Column('bucket_seconds', sa.Integer(), nullable=False),
        sa.Column('metric', sa.String(length=32), nullable=False),
        sa.Column('camera_id', sa.Uuid(), nullable=True),
        sa.Column('zone_id', sa.Uuid(), nullable=True),
        sa.Column('zone_version', sa.Integer(), nullable=True),
        sa.Column('avg', sa.Float(), nullable=False),
        sa.Column('min', sa.Float(), nullable=False),
        sa.Column('max', sa.Float(), nullable=False),
        sa.Column('last', sa.Float(), nullable=False),
        sa.Column('sum', sa.Float(), nullable=False),
        sa.Column('samples', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_metric_rollups'))
        )
        with op.batch_alter_table('metric_rollups', schema=None) as batch_op:
            batch_op.create_index('ix_metric_rollups_store_metric_b15', ['store_id', 'metric', 'b15'], unique=False)
            batch_op.create_index('ix_metric_rollups_store_ts', ['store_id', 'ts'], unique=False)
        op.create_table('table_sessions',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
        sa.Column('store_id', sa.Uuid(), nullable=False),
        sa.Column('zone_id', sa.Uuid(), nullable=False),
        sa.Column('zone_version', sa.Integer(), nullable=False),
        sa.Column('camera_id', sa.Uuid(), nullable=False),
        sa.Column('occupied_at', UTCDateTime(), nullable=False),
        sa.Column('vacated_at', UTCDateTime(), nullable=False),
        sa.Column('duration_seconds', sa.Float(), nullable=False),
        sa.Column('max_people', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_table_sessions'))
        )
        with op.batch_alter_table('table_sessions', schema=None) as batch_op:
            batch_op.create_index('ix_table_sessions_store_occupied', ['store_id', 'occupied_at'], unique=False)
        op.create_table('zone_visits',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
        sa.Column('store_id', sa.Uuid(), nullable=False),
        sa.Column('zone_id', sa.Uuid(), nullable=False),
        sa.Column('zone_version', sa.Integer(), nullable=False),
        sa.Column('camera_id', sa.Uuid(), nullable=False),
        sa.Column('track_id', sa.String(length=128), nullable=False),
        sa.Column('person_id', sa.String(length=128), nullable=True),
        sa.Column('role', sa.String(length=16), nullable=False),
        sa.Column('entered_at', UTCDateTime(), nullable=False),
        sa.Column('exited_at', UTCDateTime(), nullable=False),
        sa.Column('duration_seconds', sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_zone_visits'))
        )
        with op.batch_alter_table('zone_visits', schema=None) as batch_op:
            batch_op.create_index('ix_zone_visits_store_entered', ['store_id', 'entered_at'], unique=False)
    if bind.dialect.name == "postgresql":
        if _postgis_available():
            op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
            op.execute(ZONE_FLOOR_GEOM_VIEW)
        else:
            log.warning("PostGIS is not available; skipping the zone_floor_geom view (PRD 2)")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP VIEW IF EXISTS zone_floor_geom")
    if _analytics_in_sql():
        with op.batch_alter_table('zone_visits', schema=None) as batch_op:
            batch_op.drop_index('ix_zone_visits_store_entered')
        op.drop_table('zone_visits')
        with op.batch_alter_table('table_sessions', schema=None) as batch_op:
            batch_op.drop_index('ix_table_sessions_store_occupied')
        op.drop_table('table_sessions')
        with op.batch_alter_table('metric_rollups', schema=None) as batch_op:
            batch_op.drop_index('ix_metric_rollups_store_ts')
            batch_op.drop_index('ix_metric_rollups_store_metric_b15')
        op.drop_table('metric_rollups')
        with op.batch_alter_table('line_crossings', schema=None) as batch_op:
            batch_op.drop_index('ix_line_crossings_store_ts')
        op.drop_table('line_crossings')
        with op.batch_alter_table('heatmap_cells', schema=None) as batch_op:
            batch_op.drop_index('ix_heatmap_cells_store_bucket')
            batch_op.drop_index('ix_heatmap_cells_floor_bucket')
            batch_op.drop_index('ix_heatmap_cells_camera_bucket')
        op.drop_table('heatmap_cells')
        with op.batch_alter_table('activity_segments', schema=None) as batch_op:
            batch_op.drop_index('ix_activity_segments_store_started')
        op.drop_table('activity_segments')
    with op.batch_alter_table('zone_versions', schema=None) as batch_op:
        batch_op.drop_index('uq_zone_versions_zone_version')

    op.drop_table('zone_versions')

    with op.batch_alter_table('zones', schema=None) as batch_op:
        batch_op.drop_index('ix_zones_store_camera')

    op.drop_table('zones')

    with op.batch_alter_table('zone_templates', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_zone_templates_org_id'))

    op.drop_table('zone_templates')

    with op.batch_alter_table('notifications', schema=None) as batch_op:
        batch_op.drop_index('uq_notifications_user_event_kind')
        batch_op.drop_index('ix_notifications_user_created')

    op.drop_table('notifications')

    with op.batch_alter_table('event_history', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_event_history_event_id'))

    op.drop_table('event_history')

    with op.batch_alter_table('event_comments', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_event_comments_event_id'))

    op.drop_table('event_comments')

    with op.batch_alter_table('dataset_items', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_dataset_items_store_id'))
        batch_op.drop_index('ix_dataset_items_created')

    op.drop_table('dataset_items')

    with op.batch_alter_table('cameras', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_cameras_store_id'))

    op.drop_table('cameras')

    with op.batch_alter_table('alert_deliveries', schema=None) as batch_op:
        batch_op.drop_index('uq_alert_deliveries_dedupe')
        batch_op.drop_index(batch_op.f('ix_alert_deliveries_store_id'))
        batch_op.drop_index('ix_alert_deliveries_due')

    op.drop_table('alert_deliveries')

    with op.batch_alter_table('track_labels', schema=None) as batch_op:
        batch_op.drop_index('ix_track_labels_store_track')

    op.drop_table('track_labels')

    with op.batch_alter_table('summaries', schema=None) as batch_op:
        batch_op.drop_index('uq_summaries_period')

    op.drop_table('summaries')

    with op.batch_alter_table('shifts', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_shifts_store_id'))

    op.drop_table('shifts')

    with op.batch_alter_table('rules', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_rules_store_id'))
        batch_op.drop_index(batch_op.f('ix_rules_org_id'))

    op.drop_table('rules')

    with op.batch_alter_table('notification_channels', schema=None) as batch_op:
        batch_op.drop_index('ix_notification_channels_org_store')

    op.drop_table('notification_channels')

    with op.batch_alter_table('manual_counts', schema=None) as batch_op:
        batch_op.drop_index('uq_manual_counts_store_date')

    op.drop_table('manual_counts')

    with op.batch_alter_table('floors', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_floors_store_id'))

    op.drop_table('floors')

    with op.batch_alter_table('events', schema=None) as batch_op:
        batch_op.drop_index('ix_events_type')
        batch_op.drop_index('ix_events_triggered_id')
        batch_op.drop_index('ix_events_store_triggered')
        batch_op.drop_index('ix_events_status')
        batch_op.drop_index('ix_events_rule')

    op.drop_table('events')

    with op.batch_alter_table('edge_devices', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_edge_devices_store_id'))

    op.drop_table('edge_devices')

    with op.batch_alter_table('stores', schema=None) as batch_op:
        batch_op.drop_index('uq_stores_org_code_active', postgresql_where=sa.text('deleted_at IS NULL'), sqlite_where=sa.text('deleted_at IS NULL'))
        batch_op.drop_index(batch_op.f('ix_stores_region_id'))
        batch_op.drop_index(batch_op.f('ix_stores_org_id'))

    op.drop_table('stores')

    with op.batch_alter_table('role_assignments', schema=None) as batch_op:
        batch_op.drop_index('uq_role_assignments_unique')
        batch_op.drop_index(batch_op.f('ix_role_assignments_user_id'))
        batch_op.drop_index('ix_role_assignments_scope')

    op.drop_table('role_assignments')

    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_users_org_id'))

    op.drop_table('users')

    op.drop_table('retention_settings')

    with op.batch_alter_table('regions', schema=None) as batch_op:
        batch_op.drop_index('uq_regions_org_name')

    op.drop_table('regions')

    op.drop_table('organizations')

    with op.batch_alter_table('llm_usage', schema=None) as batch_op:
        batch_op.drop_index('uq_llm_usage_day_model')

    op.drop_table('llm_usage')

    with op.batch_alter_table('llm_cache', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_llm_cache_expires_at'))

    op.drop_table('llm_cache')

    with op.batch_alter_table('ingested_messages', schema=None) as batch_op:
        batch_op.drop_index('ix_ingested_messages_received')

    op.drop_table('ingested_messages')

    with op.batch_alter_table('ingest_failures', schema=None) as batch_op:
        batch_op.drop_index('ix_ingest_failures_received')

    op.drop_table('ingest_failures')

    with op.batch_alter_table('export_files', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_export_files_created_at'))

    op.drop_table('export_files')

    with op.batch_alter_table('audit_logs', schema=None) as batch_op:
        batch_op.drop_index('ix_audit_logs_store')
        batch_op.drop_index('ix_audit_logs_org_at')
        batch_op.drop_index('ix_audit_logs_action')

    op.drop_table('audit_logs')
