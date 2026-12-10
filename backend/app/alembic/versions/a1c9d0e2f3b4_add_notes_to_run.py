"""add notes to run

Revision ID: a1c9d0e2f3b4
Revises: e9a4c2f7b1d3
Create Date: 2026-12-10 00:00:00.000000

"""

import sqlalchemy as sa
import sqlmodel
from alembic import op

# revision identifiers, used by Alembic.
revision = "a1c9d0e2f3b4"
down_revision = "e9a4c2f7b1d3"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "run",
        sa.Column("notes", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )


def downgrade():
    op.drop_column("run", "notes")
