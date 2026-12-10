"""rackpost: order_rack -- one row per archived rack (rack SN key), with its elevation.

A rack closed by Post (flax_rack) is archived under its rack serial number as the
`rack` key of every rackpost.order_* row; this table carries what is per-rack: the
rack SN, the sales order it belongs to, its index within that sales order, and the
elevation (template + slot -> chassis serial map). Single writer: flax_control (the
order-archive route); no new reader grants -- the viewer reads as superuser.
See flax-storage-delta section 13.

Revision ID: 045000000001
Revises: 044000000001
"""
from alembic import op

revision = "045000000001"
down_revision = "044000000001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE rackpost.order_rack (
            order_id   text NOT NULL,
            rack       text NOT NULL,
            rack_sn    text NOT NULL,
            sales      text NOT NULL,
            rack_index int  NOT NULL,
            elevation  jsonb NOT NULL,
            closed_at  timestamptz NOT NULL,
            PRIMARY KEY (order_id, rack),
            UNIQUE (order_id, sales, rack_index)
        )""")
    op.execute("GRANT SELECT, INSERT, DELETE ON rackpost.order_rack TO flax_control")


def downgrade() -> None:
    op.execute("DROP TABLE rackpost.order_rack")
