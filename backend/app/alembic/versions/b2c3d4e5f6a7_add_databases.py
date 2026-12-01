"""add databases, versions and tool attachments

A database is a named, stable identity with a build template; its versions
hold the immutable snapshots. Tools attach a database (not one version), so a
new installed version is available without re-attaching it to every tool.

Revision ID: b2c3d4e5f6a7
Revises: 5a1b2c3d4e5f
Create Date: 2026-12-01 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b2c3d4e5f6a7"
down_revision: str | None = "5a1b2c3d4e5f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DATABASE_STATUS = (
    "uninstalled",
    "install_queued",
    "installing",
    "installed",
    "failed",
)
VERSIONING = ("rolling", "pinned")


def upgrade() -> None:
    bind = op.get_bind()
    status = postgresql.ENUM(*DATABASE_STATUS, name="databasestatus")
    versioning = postgresql.ENUM(*VERSIONING, name="databaseversioning")
    status.create(bind, checkfirst=True)
    versioning.create(bind, checkfirst=True)

    op.create_table(
        "database",
        sa.Column("id", sa.UUID(), autoincrement=False, nullable=False),
        sa.Column("name", sa.String(), autoincrement=False, nullable=False),
        sa.Column("description", sa.String(), autoincrement=False, nullable=True),
        sa.Column(
            "install_command", sa.String(), autoincrement=False, nullable=False
        ),
        sa.Column("size_bytes", sa.BigInteger(), autoincrement=False, nullable=True),
        sa.Column(
            "install_vars",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "versioning",
            postgresql.ENUM(
                *VERSIONING, name="databaseversioning", create_type=False
            ),
            autoincrement=False,
            nullable=False,
            server_default="rolling",
        ),
        sa.Column(
            "update_interval_days",
            sa.Integer(),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), autoincrement=False, nullable=False),
        sa.PrimaryKeyConstraint("id", name="database_pkey"),
        sa.UniqueConstraint("name", name="uq_database_name"),
    )

    op.create_table(
        "database_version",
        sa.Column("id", sa.UUID(), autoincrement=False, nullable=False),
        sa.Column("database_id", sa.UUID(), autoincrement=False, nullable=False),
        sa.Column("version", sa.String(), autoincrement=False, nullable=False),
        sa.Column(
            "install_command", sa.String(), autoincrement=False, nullable=False
        ),
        sa.Column("size_bytes", sa.BigInteger(), autoincrement=False, nullable=True),
        sa.Column(
            "install_vars",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "definition_hash", sa.String(), autoincrement=False, nullable=False
        ),
        sa.Column(
            "status",
            postgresql.ENUM(
                *DATABASE_STATUS, name="databasestatus", create_type=False
            ),
            autoincrement=False,
            nullable=False,
            server_default="uninstalled",
        ),
        sa.Column(
            "installation_log", sa.String(), autoincrement=False, nullable=True
        ),
        sa.Column("path", sa.String(), autoincrement=False, nullable=True),
        sa.Column("installed_at", sa.DateTime(), autoincrement=False, nullable=True),
        sa.Column(
            "installed_size_bytes",
            sa.BigInteger(),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "content_sha256", sa.String(), autoincrement=False, nullable=True
        ),
        sa.Column("created_at", sa.DateTime(), autoincrement=False, nullable=False),
        sa.ForeignKeyConstraint(
            ["database_id"],
            ["database.id"],
            name="database_version_database_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="database_version_pkey"),
        sa.UniqueConstraint(
            "database_id",
            "version",
            name="uq_database_version_database_version",
        ),
    )
    op.create_index(
        "ix_database_version_database_id",
        "database_version",
        ["database_id"],
    )

    op.create_table(
        "tool_database",
        sa.Column("tool_id", sa.UUID(), autoincrement=False, nullable=False),
        sa.Column("name", sa.String(), autoincrement=False, nullable=False),
        sa.Column("database_id", sa.UUID(), autoincrement=False, nullable=False),
        sa.Column(
            "required",
            sa.Boolean(),
            autoincrement=False,
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column(
            "default_version_id", sa.UUID(), autoincrement=False, nullable=True
        ),
        sa.ForeignKeyConstraint(
            ["tool_id"],
            ["tool.id"],
            name="tool_database_tool_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["database_id"],
            ["database.id"],
            name="tool_database_database_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["default_version_id"],
            ["database_version.id"],
            name="tool_database_default_version_id_fkey",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("tool_id", "name", name="tool_database_pkey"),
    )
    op.create_index(
        "ix_tool_database_database_id", "tool_database", ["database_id"]
    )

    op.add_column(
        "run",
        sa.Column(
            "data",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("run", "data")
    op.drop_index("ix_tool_database_database_id", table_name="tool_database")
    op.drop_table("tool_database")
    op.drop_index(
        "ix_database_version_database_id", table_name="database_version"
    )
    op.drop_table("database_version")
    op.drop_table("database")
    op.execute("DROP TYPE IF EXISTS databaseversioning")
    op.execute("DROP TYPE IF EXISTS databasestatus")
