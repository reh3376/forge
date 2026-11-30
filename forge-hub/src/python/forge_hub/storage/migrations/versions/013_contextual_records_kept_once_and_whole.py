"""013 — forge_ts.contextual_records keeps each record once, and every field of it (FB-374).

Until the line reached the hub's storage, nothing running had ever written to this
table. Connecting it showed what the table could not hold:

* **Each record id once** (transport contract T-5). The index on ``record_id`` was not
  unique, so a batch sent again was stored again. The key is ``(record_id, time)``: a
  unique index on a hypertable has to carry the partitioning column, and a record's
  source time never changes. It replaces the old index, which it also serves.
* **Every field of the record.** Of a record's times only the source time was kept; the
  server, ingestion and spoke times and the one-clock fields (which clock stamped it,
  the stamp as sent, the offset subtracted, the uncertainty, the time quality; one-clock
  record P-3) were dropped, with the connection, the lineage's adapter and the
  transformation chain. Migration 011 was the same fault one year of fields earlier; a
  test now changes every field of the record in turn and fails when a row does not.
* **What a value is.** ``raw_kind`` says whether ``raw_value`` is a number, a text, a
  boolean, bytes or JSON, so the text "42" and the number 42 come back as what they were.
* **A tag's history.** An index on ``(tag_path, time)``: the read the line needs.

The new columns are nullable because a column cannot be added otherwise to a table that
may hold rows; the store writes every one and refuses to read a row without its
ingestion time, since a time is never invented.

Revision ID: 013
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import context, op

revision = "013"
down_revision = "012"
branch_labels = None
depends_on = None

_TABLE, _SCHEMA = "contextual_records", "forge_ts"

_TEXT = (
    "connection_id",
    "raw_kind",
    "lineage_adapter_id",
    "transformation_chain",
    "source_clock",
    "time_accuracy_class",
)
_TIMES = ("server_time", "ingestion_time", "spoke_time", "source_time_as_sent")
_SECONDS = ("source_offset_seconds", "source_uncertainty_seconds")
_FLAGS = ("time_synchronized", "time_clock_failure", "time_leap_seconds_known")


def upgrade() -> None:
    for name in _TEXT:
        op.add_column(_TABLE, sa.Column(name, sa.Text), schema=_SCHEMA)
    for name in _TIMES:
        op.add_column(_TABLE, sa.Column(name, sa.DateTime(timezone=True)), schema=_SCHEMA)
    for name in _SECONDS:
        op.add_column(_TABLE, sa.Column(name, sa.Float(53)), schema=_SCHEMA)
    for name in _FLAGS:
        op.add_column(_TABLE, sa.Column(name, sa.Boolean), schema=_SCHEMA)
    op.drop_index("idx_fts_cr_record_id", table_name=_TABLE, schema=_SCHEMA)
    # Fails, naming the pair, on a table that already holds a record twice: that is a
    # fact to look at, not one to delete in a migration.
    op.create_index(
        "uq_fts_cr_record_time", _TABLE, ["record_id", "time"], unique=True, schema=_SCHEMA
    )
    op.create_index(
        "idx_fts_cr_tag_time", _TABLE, ["tag_path", sa.text("time DESC")], schema=_SCHEMA
    )


def downgrade() -> None:
    # Taking 013 back drops fields of every record the table holds, and a record without
    # its receipt time cannot be read again: a tag's whole history then fails. So it is
    # refused while the table holds anything; an empty table loses nothing.
    if not context.is_offline_mode():
        held = (
            op.get_bind()
            .execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM {_SCHEMA}.{_TABLE})"))
            .scalar()
        )
        if held:
            msg = (
                f"{_SCHEMA}.{_TABLE} holds records: taking migration 013 back would drop "
                "their time fields and leave them unreadable. Move or remove the records first."
            )
            raise RuntimeError(msg)
    op.drop_index("idx_fts_cr_tag_time", table_name=_TABLE, schema=_SCHEMA)
    op.drop_index("uq_fts_cr_record_time", table_name=_TABLE, schema=_SCHEMA)
    op.create_index("idx_fts_cr_record_id", _TABLE, ["record_id"], schema=_SCHEMA)
    for name in reversed(_TEXT + _TIMES + _SECONDS + _FLAGS):
        op.drop_column(_TABLE, name, schema=_SCHEMA)
