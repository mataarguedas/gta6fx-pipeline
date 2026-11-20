"""Initial schema: every table in PRD §8.3.

Revision ID: 0001
Revises:
Create Date: 2026-11-20 15:36:01.172773
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_summaries",
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("cache_key", name=op.f("pk_ai_summaries")),
    )
    op.create_table(
        "cities",
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("state", sa.String(length=2), nullable=False),
        sa.Column("fips", sa.String(length=2), nullable=False),
        sa.Column("lat", sa.Float(), nullable=False),
        sa.Column("lon", sa.Float(), nullable=False),
        sa.Column("population", sa.Integer(), nullable=True),
        sa.Column("adapter", sa.String(length=16), nullable=False),
        sa.Column("dataset_ref", sa.Text(), nullable=True),
        sa.Column("history_start", sa.Date(), nullable=True),
        sa.Column("included", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint(
            "adapter IN ('socrata', 'arcgis', 'ckan', 'carto')", name=op.f("ck_cities_adapter")
        ),
        sa.CheckConstraint(
            "population IS NULL OR population > 0", name=op.f("ck_cities_population_positive")
        ),
        sa.PrimaryKeyConstraint("slug", name=op.f("pk_cities")),
    )
    op.create_table(
        "model_runs",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("git_sha", sa.String(length=40), nullable=True),
        sa.Column("config_hash", sa.String(length=80), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')", name=op.f("ck_model_runs_status")
        ),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_model_runs")),
    )
    op.create_index(
        op.f("ix_model_runs_status_started_at"),
        "model_runs",
        ["status", "started_at"],
        unique=False,
    )
    op.create_table(
        "rtci_monthly",
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("offense_group", sa.String(length=32), nullable=False),
        sa.Column("count", sa.Float(), nullable=False),
        sa.Column("n_agencies", sa.Integer(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "offense_group IN ('homicide', 'aggravated_assault', 'robbery', 'burglary', 'larceny_theft', 'motor_vehicle_theft', 'violent_total', 'property_total', 'all_total')",
            name=op.f("ck_rtci_monthly_offense_group"),
        ),
        sa.PrimaryKeyConstraint("month", "offense_group", name=op.f("pk_rtci_monthly")),
    )
    op.create_table(
        "trends_state",
        sa.Column("game", sa.String(length=8), nullable=False),
        sa.Column("window", sa.String(length=8), nullable=False),
        sa.Column("state", sa.String(length=2), nullable=False),
        sa.Column("interest", sa.Integer(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("game IN ('GTA6', 'GTAV')", name=op.f("ck_trends_state_game")),
        sa.CheckConstraint("\"window\" IN ('pre', 'post')", name=op.f("ck_trends_state_window")),
        sa.CheckConstraint(
            "interest IS NULL OR interest BETWEEN 0 AND 100",
            name=op.f("ck_trends_state_interest_range"),
        ),
        sa.PrimaryKeyConstraint("game", "window", "state", name=op.f("pk_trends_state")),
    )
    op.create_table(
        "ai_usage",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("tokens_in", sa.Integer(), nullable=False),
        sa.Column("tokens_out", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("cost_usd >= 0", name=op.f("ck_ai_usage_cost_non_negative")),
        sa.CheckConstraint(
            "tokens_in >= 0 AND tokens_out >= 0", name=op.f("ck_ai_usage_tokens_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["model_runs.run_id"],
            name=op.f("fk_ai_usage_run_id_model_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_usage")),
    )
    op.create_index(op.f("ix_ai_usage_created_at"), "ai_usage", ["created_at"], unique=False)
    op.create_table(
        "daily_counts",
        sa.Column("city_slug", sa.String(length=64), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("offense_group", sa.String(length=32), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "offense_group IN ('homicide', 'aggravated_assault', 'robbery', 'burglary', 'larceny_theft', 'motor_vehicle_theft', 'violent_total', 'property_total', 'all_total')",
            name=op.f("ck_daily_counts_offense_group"),
        ),
        sa.CheckConstraint("count >= 0", name=op.f("ck_daily_counts_count_non_negative")),
        sa.ForeignKeyConstraint(
            ["city_slug"],
            ["cities.slug"],
            name=op.f("fk_daily_counts_city_slug_cities"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("city_slug", "date", "offense_group", name=op.f("pk_daily_counts")),
    )
    op.create_index(
        op.f("ix_daily_counts_offense_group_date"),
        "daily_counts",
        ["offense_group", "date"],
        unique=False,
    )
    op.create_table(
        "fbi_annual",
        sa.Column("ori", sa.String(length=16), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("offense_group", sa.String(length=32), nullable=False),
        sa.Column("city_slug", sa.String(length=64), nullable=True),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "offense_group IN ('homicide', 'aggravated_assault', 'robbery', 'burglary', 'larceny_theft', 'motor_vehicle_theft', 'violent_total', 'property_total', 'all_total')",
            name=op.f("ck_fbi_annual_offense_group"),
        ),
        sa.ForeignKeyConstraint(
            ["city_slug"],
            ["cities.slug"],
            name=op.f("fk_fbi_annual_city_slug_cities"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("ori", "year", "offense_group", name=op.f("pk_fbi_annual")),
    )
    op.create_table(
        "model_results",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("game", sa.String(length=8), nullable=False),
        sa.Column("scope", sa.String(length=64), nullable=False),
        sa.Column("offense", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=32), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint("game IN ('GTA6', 'GTAV')", name=op.f("ck_model_results_game")),
        sa.CheckConstraint(
            "offense IN ('homicide', 'aggravated_assault', 'robbery', 'burglary', 'larceny_theft', 'motor_vehicle_theft', 'violent_total', 'property_total', 'all_total')",
            name=op.f("ck_model_results_offense"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["model_runs.run_id"],
            name=op.f("fk_model_results_run_id_model_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "run_id", "game", "scope", "offense", "model", name=op.f("pk_model_results")
        ),
    )
    op.create_table(
        "offense_mappings",
        sa.Column("city_slug", sa.String(length=64), nullable=False),
        sa.Column("source_code", sa.Text(), nullable=False),
        sa.Column("mapping_version", sa.String(length=32), nullable=False),
        sa.Column("offense_group", sa.String(length=32), nullable=False),
        sa.CheckConstraint(
            "offense_group IN ('homicide', 'aggravated_assault', 'robbery', 'burglary', 'larceny_theft', 'motor_vehicle_theft', 'violent_total', 'property_total', 'all_total')",
            name=op.f("ck_offense_mappings_offense_group"),
        ),
        sa.ForeignKeyConstraint(
            ["city_slug"],
            ["cities.slug"],
            name=op.f("fk_offense_mappings_city_slug_cities"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "city_slug", "source_code", "mapping_version", name=op.f("pk_offense_mappings")
        ),
    )
    op.create_table(
        "source_freshness",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("city_slug", sa.String(length=64), nullable=True),
        sa.Column("last_occurrence_date", sa.Date(), nullable=True),
        sa.Column("rows", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("unmapped", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('ok', 'stale', 'error')", name=op.f("ck_source_freshness_status")
        ),
        sa.ForeignKeyConstraint(
            ["city_slug"],
            ["cities.slug"],
            name=op.f("fk_source_freshness_city_slug_cities"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_freshness")),
    )
    op.create_index(
        op.f("ix_source_freshness_source_city_slug_checked_at"),
        "source_freshness",
        ["source", "city_slug", "checked_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_source_freshness_source_city_slug_checked_at"), table_name="source_freshness"
    )
    op.drop_table("source_freshness")
    op.drop_table("offense_mappings")
    op.drop_table("model_results")
    op.drop_table("fbi_annual")
    op.drop_index(op.f("ix_daily_counts_offense_group_date"), table_name="daily_counts")
    op.drop_table("daily_counts")
    op.drop_index(op.f("ix_ai_usage_created_at"), table_name="ai_usage")
    op.drop_table("ai_usage")
    op.drop_table("trends_state")
    op.drop_table("rtci_monthly")
    op.drop_index(op.f("ix_model_runs_status_started_at"), table_name="model_runs")
    op.drop_table("model_runs")
    op.drop_table("cities")
    op.drop_table("ai_summaries")
