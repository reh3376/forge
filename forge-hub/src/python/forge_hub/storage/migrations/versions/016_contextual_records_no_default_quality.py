"""016 — forge_ts.contextual_records has no default quality (FB-428).

Migration 006 gave the column ``quality`` the default ``GOOD``, so a row written without a
quality was stored as a good value. No value is read into an unset code (FB-428): the record
model has no default quality either, and every writer writes the quality it was given. Without
the default, a row written without one is refused by the table (the column stays NOT NULL),
never stored as GOOD.

Only the column's default changes; no row is touched. Taken back, the default of 006 returns.

Revision ID: 016
Create Date: 2026-12-16
"""

import sqlalchemy as sa
from alembic import op

revision = "016"
down_revision = "015"
branch_labels = None
depends_on = None

_TABLE, _SCHEMA = "contextual_records", "forge_ts"


def upgrade() -> None:
    op.alter_column(
        _TABLE,
        "quality",
        server_default=None,
        existing_type=sa.Text,
        existing_nullable=False,
        schema=_SCHEMA,
    )


def downgrade() -> None:
    op.alter_column(
        _TABLE,
        "quality",
        server_default="GOOD",
        existing_type=sa.Text,
        existing_nullable=False,
        schema=_SCHEMA,
    )
