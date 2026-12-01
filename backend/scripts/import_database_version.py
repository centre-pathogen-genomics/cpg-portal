"""Import an existing directory as a database version artifact.

Usage, from the backend workdir inside the worker:

    python scripts/import_database_version.py <version_id> /DB/mlst/db_all_schemes_v20260721

The source is copied, not moved. Create the database and version first (Admin >
Databases), then attach the database to the tool. This is the migration path for
curated databases that already live on the worker.
"""

import argparse
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

# Running `python scripts/...` puts scripts/ on sys.path, not the backend root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlmodel import Session  # noqa: E402

from app import databases as database_service  # noqa: E402
from app.core.db import engine  # noqa: E402
from app.models import Database, DatabaseStatus, DatabaseVersion  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version_id", type=uuid.UUID)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()

    with Session(engine) as session:
        version = session.get(DatabaseVersion, args.version_id)
        if version is None:
            print(f"Database version {args.version_id} not found", file=sys.stderr)
            return 1
        database = session.get(Database, version.database_id)
        if database is None:
            print(f"Database {version.database_id} not found", file=sys.stderr)
            return 1
        version.status = DatabaseStatus.installing
        version.installation_log = ""
        session.add(version)
        session.commit()

        lines: list[str] = []

        def log(line: str) -> None:
            lines.append(line)
            print(line, flush=True)

        try:
            path, size, content_sha256 = database_service.import_version(
                version, database, args.source, log
            )
        except Exception as exc:  # noqa: BLE001 - reported to the caller
            version.status = DatabaseStatus.failed
            version.installation_log = "\n".join([*lines, str(exc)])
            session.add(version)
            session.commit()
            print(f"Import failed: {exc}", file=sys.stderr)
            return 1

        version.status = DatabaseStatus.installed
        version.path = str(path)
        version.installed_at = datetime.now(UTC).replace(tzinfo=None)
        version.installed_size_bytes = size
        version.content_sha256 = content_sha256
        version.installation_log = "\n".join(lines)
        session.add(version)
        session.commit()
        print(f"Imported {database.name} {version.version} into {path} ({size} bytes)")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
