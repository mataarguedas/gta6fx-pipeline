"""States table with Census population (Prompt 7).

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-20 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "states",
        sa.Column("abbr", sa.String(length=2), nullable=False),
        sa.Column("fips", sa.String(length=2), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("population", sa.Integer(), nullable=True),
        sa.Column("population_year", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("abbr", name=op.f("pk_states")),
        sa.UniqueConstraint("fips", name=op.f("uq_states_fips")),
    )


def downgrade() -> None:
    op.drop_table("states")
