"""index runs for the admin run ledger

The ledger filters and sorts every user's runs by date, owner, tool and status;
without indexes those queries scan the whole table.

Revision ID: b7d3e9a15c42
Revises: a1c9d0e2f3b4
Create Date: 2026-12-11 00:00:00.000000

"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "b7d3e9a15c42"
down_revision = "a1c9d0e2f3b4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_run_created_at", "run", ["created_at"], unique=False)
    op.create_index(
        "ix_run_owner_created_at", "run", ["owner_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_run_tool_created_at", "run", ["tool_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_run_status_created_at", "run", ["status", "created_at"], unique=False
    )


def downgrade():
    op.drop_index("ix_run_status_created_at", table_name="run")
    op.drop_index("ix_run_tool_created_at", table_name="run")
    op.drop_index("ix_run_owner_created_at", table_name="run")
    op.drop_index("ix_run_created_at", table_name="run")
