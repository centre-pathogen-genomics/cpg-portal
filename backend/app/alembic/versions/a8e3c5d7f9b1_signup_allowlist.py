"""signup allowlist, email verification and canonical emails

Self-signups whose address is not on the allowlist stay inactive after
confirming their email until an admin approves them. `email_verified` records
the confirmation; existing accounts count as verified when they are active.

`email_canonical` identifies the mailbox (lowercase, no +tag, no Gmail dots)
and is unique, so aliases of one inbox cannot enroll twice. Existing rows that
collide are listed and the upgrade stops: delete or rename them first.

Revision ID: a8e3c5d7f9b1
Revises: f3c6e9b24d58
Create Date: 2026-12-08 00:00:00.000000

"""

from collections import defaultdict
from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

from app.core.email_policy import canonicalize_email

# revision identifiers, used by Alembic.
revision: str = "a8e3c5d7f9b1"
down_revision: str | None = "f3c6e9b24d58"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "user",
        sa.Column(
            "email_verified",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.execute('UPDATE "user" SET email_verified = is_active')
    op.alter_column("user", "email_verified", server_default=None)

    op.add_column(
        "user",
        sa.Column("email_canonical", sqlmodel.AutoString(length=255), nullable=True),
    )
    connection = op.get_bind()
    rows = connection.execute(sa.text('SELECT id, email FROM "user"')).all()
    by_canonical: dict[str, list[str]] = defaultdict(list)
    for _, email in rows:
        by_canonical[canonicalize_email(email)].append(email)
    collisions = {c: emails for c, emails in by_canonical.items() if len(emails) > 1}
    if collisions:
        listing = "; ".join(
            f"{c}: {', '.join(sorted(emails))}" for c, emails in sorted(collisions.items())
        )
        raise RuntimeError(
            "These accounts share a mailbox; delete or rename all but one of "
            f"each before upgrading: {listing}"
        )
    for user_id, email in rows:
        connection.execute(
            sa.text('UPDATE "user" SET email_canonical = :c WHERE id = :id'),
            {"c": canonicalize_email(email), "id": user_id},
        )
    op.alter_column("user", "email_canonical", nullable=False)
    op.create_index(
        op.f("ix_user_email_canonical"), "user", ["email_canonical"], unique=True
    )

    op.create_table(
        "signup_allowlist_entry",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("pattern", sqlmodel.AutoString(length=255), nullable=False),
        sa.Column("note", sqlmodel.AutoString(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_signup_allowlist_entry_pattern"),
        "signup_allowlist_entry",
        ["pattern"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_signup_allowlist_entry_pattern"), table_name="signup_allowlist_entry"
    )
    op.drop_table("signup_allowlist_entry")
    op.drop_index(op.f("ix_user_email_canonical"), table_name="user")
    op.drop_column("user", "email_canonical")
    op.drop_column("user", "email_verified")
