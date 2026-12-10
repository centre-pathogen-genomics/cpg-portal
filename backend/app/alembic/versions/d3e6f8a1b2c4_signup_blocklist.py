"""signup blocklist

Addresses and domains whose self-signups wait for admin approval after
confirming their email, unless the allowlist also matches.

Revision ID: d3e6f8a1b2c4
Revises: a8e3c5d7f9b1
Create Date: 2026-12-09 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d3e6f8a1b2c4"
down_revision: str | None = "a8e3c5d7f9b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "signup_blocklist_entry",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("pattern", sqlmodel.AutoString(length=255), nullable=False),
        sa.Column("note", sqlmodel.AutoString(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_signup_blocklist_entry_pattern"),
        "signup_blocklist_entry",
        ["pattern"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_signup_blocklist_entry_pattern"), table_name="signup_blocklist_entry"
    )
    op.drop_table("signup_blocklist_entry")
