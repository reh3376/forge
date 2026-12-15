"""015 — forge_ts.clock_judgements: the hub's judgement of each module's clock outlives its process.

FB-460, A-25 HS-6 and row 16 of ``docs/decisions/a-hub-that-does-not-stop.md``. The hub refuses
a module whose clock it cannot read, or whose clock is outside the class it declared, until three
good probes (one-clock record P-5). That judgement lived in the hub's memory, so a hub that
started again took up the module's records until its own probes refused it once more. It is kept
here now: one row per module, the fields of ``forge_core.clock.ClockJudgement`` and when the row
was written. The hub reads the table at its start, before anything is judged by it, and writes a
row at each change of a gate's state.

The state is held to the gate's closed set by the table itself, and no field may be empty, so the
database refuses what the hub's coercion refuses. A tolerance class is checked by the hub against
the one-clock record's classes when it reads a row (the classes are the record's, not this
table's). It lies beside the records it decides on, in the record store's database.

Taken back, the table and every kept judgement go: the hub before this migration keeps none.

Revision ID: 015
Create Date: 2026-12-14
"""

import sqlalchemy as sa
from alembic import op

revision = "015"
down_revision = "014"
branch_labels = None
depends_on = None

_TABLE, _SCHEMA = "clock_judgements", "forge_ts"
#: The states of a gated clock (``forge_core.clock.CLOCK_STATES``), in the gate's order.
STATES = ("OK", "CLOCK_UNREADABLE", "CLOCK_OUT_OF_TOLERANCE")


def upgrade() -> None:
    states = ", ".join(f"'{state}'" for state in STATES)
    op.create_table(
        _TABLE,
        sa.Column("module_id", sa.Text, primary_key=True),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("cause", sa.Text, nullable=False),
        sa.Column("tolerance_class", sa.Text, nullable=False),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("written_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"state IN ({states})", name="ck_fcj_state"),
        sa.CheckConstraint("module_id <> ''", name="ck_fcj_module_id"),
        sa.CheckConstraint("cause <> ''", name="ck_fcj_cause"),
        sa.CheckConstraint("tolerance_class <> ''", name="ck_fcj_tolerance_class"),
        schema=_SCHEMA,
    )


def downgrade() -> None:
    op.drop_table(_TABLE, schema=_SCHEMA)
