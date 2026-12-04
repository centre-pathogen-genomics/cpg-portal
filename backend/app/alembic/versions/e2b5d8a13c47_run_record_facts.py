"""copy run facts into the finished-run record

Extends the finished-run copy with the facts an analysis needs and the run
itself may lose when its owner deletes it: the wall-clock duration, the input
files' size/type/count, the run's name and tags.

Revision ID: e2b5d8a13c47
Revises: b2c3d4e5f6a7
Create Date: 2026-12-02 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e2b5d8a13c47"
down_revision: str | None = "b2c3d4e5f6a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


INPUT_IDS_SQL = """
    SELECT (jsonb_array_elements_text(r.input_file_ids))::uuid
"""


def upgrade() -> None:
    op.add_column("run_record", sa.Column("name", sa.String(), nullable=True))
    op.add_column(
        "run_record",
        sa.Column("tags", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "run_record",
        sa.Column(
            "data", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
    )
    op.add_column(
        "run_record",
        sa.Column(
            "n_input_files", sa.Integer(), nullable=False, server_default="0"
        ),
    )
    op.add_column(
        "run_record", sa.Column("input_bytes", sa.BigInteger(), nullable=True)
    )
    op.add_column(
        "run_record",
        sa.Column(
            "input_file_types",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "run_record",
        sa.Column("duration_seconds", sa.Float(), nullable=True),
    )
    op.add_column(
        "run_record",
        sa.Column(
            "facts_version", sa.Integer(), nullable=False, server_default="0"
        ),
    )

    # Copy what the surviving runs still know. Runs deleted before this
    # migration keep only what their record already held.
    op.execute(
        f"""
        UPDATE run_record rr
        SET name = r.name,
            tags = r.tags,
            data = r.data,
            duration_seconds = CASE
                WHEN rr.started_at IS NOT NULL AND rr.finished_at IS NOT NULL
                THEN EXTRACT(EPOCH FROM (rr.finished_at - rr.started_at))
            END,
            n_input_files = COALESCE(
                jsonb_array_length(r.input_file_ids), 0
            ),
            input_bytes = (
                SELECT SUM(f.size) FROM file f WHERE f.id IN ({INPUT_IDS_SQL})
            ),
            input_file_types = (
                SELECT to_jsonb(array_agg(DISTINCT f.file_type))
                FROM file f WHERE f.id IN ({INPUT_IDS_SQL})
            ),
            facts_version = 1
        FROM run r
        WHERE r.id = rr.id
        """
    )

    op.alter_column("run_record", "n_input_files", server_default=None)
    op.alter_column("run_record", "facts_version", server_default=None)


def downgrade() -> None:
    op.drop_column("run_record", "facts_version")
    op.drop_column("run_record", "duration_seconds")
    op.drop_column("run_record", "input_file_types")
    op.drop_column("run_record", "input_bytes")
    op.drop_column("run_record", "data")
    op.drop_column("run_record", "n_input_files")
    op.drop_column("run_record", "tags")
    op.drop_column("run_record", "name")
