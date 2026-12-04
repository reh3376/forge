"""014 — forge_ts.contextual_records keeps why a record's time is not reliable (FB-420).

A record whose time is not reliable for sequence says so on itself, and since FB-420 it says
why: one code of the governed list ``forge-core/contract/lists/time-doubts.list.json``
(the proto's ``TimeQuality.doubt``). Migration 013 gave the table a column for every field
of a record; this is the column for the field FB-420 adds, so "every field kept" still holds.

The column is nullable: a record whose time is reliable, or was never judged, has no reason.

A record stored before this migration and marked not reliable has no reason, and none can be
invented for it afterwards: it could never be read again, and for a signal that does not
change it would stand as the newest record of its tag. So 014 is not applied over one. It
says so and stops, and the person running it removes those records or starts from an empty
database. Only a development database holds any: forge-ot has stored such records since
2026-12-01 (every tag's standing value at each start), and no installation exists.

Taken back, 014 would drop each record's reason, so it is not taken back while a record
holds one.

Revision ID: 014
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import context, op

revision = "014"
down_revision = "013"
branch_labels = None
depends_on = None

_TABLE, _SCHEMA = "contextual_records", "forge_ts"


def upgrade() -> None:
    if not context.is_offline_mode():
        marked = (
            op.get_bind()
            .execute(
                sa.text(
                    f"SELECT EXISTS (SELECT 1 FROM {_SCHEMA}.{_TABLE} "
                    "WHERE time_synchronized = false)"
                )
            )
            .scalar()
        )
        if marked:
            msg = (
                f"{_SCHEMA}.{_TABLE} holds records marked not reliable that were stored "
                "before a reason was kept (migration 014). No reason can be given to them "
                "afterwards, and without one they could not be read again. Remove those "
                "records, or start from an empty database, and run the migrations again."
            )
            raise RuntimeError(msg)
    op.add_column(_TABLE, sa.Column("time_doubt", sa.Text), schema=_SCHEMA)


def downgrade() -> None:
    # Taking 014 back drops each record's reason, and a record marked not reliable with no
    # reason cannot be read again. So it is refused while any record holds one.
    if not context.is_offline_mode():
        held = (
            op.get_bind()
            .execute(
                sa.text(
                    f"SELECT EXISTS (SELECT 1 FROM {_SCHEMA}.{_TABLE} WHERE time_doubt IS NOT NULL)"
                )
            )
            .scalar()
        )
        if held:
            msg = (
                f"{_SCHEMA}.{_TABLE} holds records that say why their time is not reliable: "
                "taking migration 014 back would drop the reasons and leave those records "
                "unreadable. Move or remove the records first."
            )
            raise RuntimeError(msg)
    op.drop_column(_TABLE, "time_doubt", schema=_SCHEMA)
