"""rackpost: rackpost.order_component.mac -- a NIC port's own MAC.

macinv -v prints, per NIC port, its PCI function, its MAC and its CARD's serial (both
ports of a dual-port card share it). Finish archives one component row per port with
serial = the card serial, slot = the PCI function, mac = the port MAC (NULL for every
other part), so a port is identifiable by MAC as well as by card serial.

Same table, same single writer (flax_control) and grants: no grant change.
See flax-storage-delta.md §13.

Revision ID: 046000000001
Revises: 045000000001
"""
from alembic import op

revision = "046000000001"
down_revision = "045000000001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE rackpost.order_component ADD COLUMN mac macaddr")
    op.execute("CREATE INDEX order_component_mac ON rackpost.order_component (mac)")


def downgrade() -> None:
    op.execute("DROP INDEX rackpost.order_component_mac")
    op.execute("ALTER TABLE rackpost.order_component DROP COLUMN mac")
