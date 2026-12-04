"""copy per-file input metadata into the finished-run record

The run record already keeps the input count/size/type. To answer "which
genomes were analysed" after the run and its files are gone, it also needs the
file identities: one entry per input file with id, size and type, plus
the ids each file parameter was given.

Revision ID: f3c6e9b24d58
Revises: e2b5d8a13c47
Create Date: 2026-12-02 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f3c6e9b24d58"
down_revision: str | None = "e2b5d8a13c47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "run_record",
        sa.Column(
            "input_files",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "run_record",
        sa.Column(
            "param_files",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )

    # Expand the run's leaf input files (falling back to the picked parameter
    # ids for older runs) and keep the file row's metadata where it survives.
    op.execute(
        """
        WITH file_ids AS (
            SELECT r.id AS run_id,
                   (jsonb_array_elements_text(r.input_file_ids))::uuid AS file_id
            FROM run r
            WHERE r.input_file_ids IS NOT NULL
              AND jsonb_array_length(r.input_file_ids) > 0
            UNION ALL
            SELECT r.id,
                   (jsonb_array_elements_text(e.value))::uuid
            FROM run r
            CROSS JOIN LATERAL jsonb_each(
                COALESCE(r.param_files, '{}'::jsonb)
            ) AS e(param, value)
            WHERE r.input_file_ids IS NULL
               OR jsonb_array_length(r.input_file_ids) = 0
        )
        UPDATE run_record rr
        SET input_files = COALESCE(agg.files, '[]'::jsonb),
            param_files = r.param_files,
            facts_version = 2
        FROM run r
        LEFT JOIN LATERAL (
            SELECT jsonb_agg(
                jsonb_build_object(
                    'id', fid.file_id,
                    'size', f.size,
                    'file_type', f.file_type
                ) ORDER BY fid.file_id
            ) AS files
            FROM file_ids fid
            LEFT JOIN file f ON f.id = fid.file_id
            WHERE fid.run_id = r.id
        ) agg ON TRUE
        WHERE r.id = rr.id
        """
    )


def downgrade() -> None:
    op.drop_column("run_record", "param_files")
    op.drop_column("run_record", "input_files")
