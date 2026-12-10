"""auth_token.new_email for confirmed email changes

A self-service email change is applied only once the new address confirms it;
the pending address rides on its single-use CHANGE_EMAIL token.

Revision ID: e9a4c2f7b1d3
Revises: d3e6f8a1b2c4
Create Date: 2026-12-10 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e9a4c2f7b1d3"
down_revision: str | None = "d3e6f8a1b2c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "auth_token",
        sa.Column(
            "new_email", sqlmodel.sql.sqltypes.AutoString(length=255), nullable=True
        ),
    )


def downgrade() -> None:
    # Pending email changes cannot survive without their address.
    op.execute("DELETE FROM auth_token WHERE purpose = 'change_email'")
    op.drop_column("auth_token", "new_email")
