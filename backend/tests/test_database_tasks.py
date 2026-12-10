import asyncio
from pathlib import Path

import pytest
from sqlmodel import Session

from app import databases as data_service
from app.core.config import settings
from app.models import (
    Database,
    DatabaseStatus,
    DatabaseVersion,
    Run,
    RunStatus,
    Tool,
    ToolDatabase,
    ToolStatus,
    Versioning,
)
from app.tasks import install_database_version
from tests.utils.user import create_random_user
from tests.utils.utils import random_lower_string


@pytest.fixture(autouse=True)
def _install_without_sandbox(monkeypatch) -> None:
    """These tests are about what an install does, not where: they run the
    command directly instead of in an apptainer container."""
    monkeypatch.setattr(settings, "SANDBOX_ENABLED", False)


def _database(
    db: Session,
    command: str,
    *,
    install_vars: list[dict] | None = None,
    versioning: Versioning = Versioning.rolling,
) -> Database:
    database = Database(
        name=f"db-{random_lower_string()}",
        install_command=command,
        install_vars=install_vars or [],
        versioning=versioning,
    )
    db.add(database)
    db.commit()
    db.refresh(database)
    return database


def _version(
    db: Session,
    database: Database,
    *,
    version: str = "1",
    command: str | None = None,
) -> DatabaseVersion:
    row = DatabaseVersion(
        database_id=database.id,
        version=version,
        install_command=command or database.install_command,
        install_vars=database.install_vars,
        definition_hash="",
        status=DatabaseStatus.install_queued,
    )
    row.definition_hash = data_service.definition_hash(row)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _tool(db: Session, command: str) -> Tool:
    tool = Tool(
        name=f"tool-{random_lower_string()}",
        command=command,
        enabled=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()
    db.refresh(tool)
    return tool


def _require(
    db: Session,
    tool: Tool,
    database: Database,
    *,
    default: DatabaseVersion | None = None,
) -> ToolDatabase:
    attachment = ToolDatabase(
        tool_id=tool.id,
        name="db",
        database_id=database.id,
        required=True,
        default_version_id=default.id if default is not None else None,
    )
    db.add(attachment)
    db.commit()
    return attachment


def test_install_publishes_a_shared_version(db: Session, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    database = _database(
        db,
        'mkdir -p "$CPG_DATA_DIR" && printf hello > "$CPG_DATA_DIR/hello.txt"',
    )
    version = _version(db, database)

    assert (
        asyncio.run(install_database_version(version_id=version.id, session=db)) is True
    )

    db.refresh(version)
    assert version.status == DatabaseStatus.installed
    assert version.path is not None
    assert (
        tmp_path / "artifacts" / str(version.id) / "hello.txt"
    ).read_text() == "hello"
    assert version.installed_size_bytes and version.installed_size_bytes > 0
    assert "Install finished" in (version.installation_log or "")

    # A second request sees the installed version and does not run the command
    # again.
    assert (
        asyncio.run(install_database_version(version_id=version.id, session=db))
        is False
    )


def test_install_scrubs_secret_values_from_the_log(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    monkeypatch.setenv("MSLTDB_API_KEY", "super-secret-key")
    database = _database(
        db,
        'echo "$MSLTDB_API_KEY"; mkdir -p "$CPG_DATA_DIR"',
        install_vars=[
            {
                "name": "MSLTDB_API_KEY",
                "secret": True,
                "required": True,
            }
        ],
    )
    version = _version(db, database)

    assert (
        asyncio.run(install_database_version(version_id=version.id, session=db)) is True
    )

    db.refresh(version)
    assert "super-secret-key" not in (version.installation_log or "")
    assert "***" in (version.installation_log or "")


def test_install_uses_a_secret_default_and_scrubs_it(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    monkeypatch.delenv("INTERNAL_SECRET", raising=False)
    database = _database(
        db,
        'printf "%s" "$INTERNAL_SECRET" > "$CPG_DATA_DIR/secret.txt"; '
        'echo "$INTERNAL_SECRET"',
        install_vars=[
            {
                "name": "INTERNAL_SECRET",
                "secret": True,
                "required": True,
                "default": "internal-secret",
            }
        ],
    )
    version = _version(db, database)

    assert (
        asyncio.run(install_database_version(version_id=version.id, session=db)) is True
    )

    db.refresh(version)
    installed = Path(version.path or "")
    assert (installed / "secret.txt").read_text() == "internal-secret"
    assert "internal-secret" not in (version.installation_log or "")
    assert "***" in (version.installation_log or "")


def test_secret_default_does_not_change_the_definition_hash() -> None:
    first = DatabaseVersion(
        database_id=__import__("uuid").uuid4(),
        version="1",
        install_command="true",
        install_vars=[
            {
                "name": "INTERNAL_SECRET",
                "secret": True,
                "required": True,
                "default": "one",
            }
        ],
    )
    second = DatabaseVersion(
        database_id=first.database_id,
        version="1",
        install_command="true",
        install_vars=[
            {
                "name": "INTERNAL_SECRET",
                "secret": True,
                "required": True,
                "default": "two",
            }
        ],
    )

    assert data_service.definition_hash(first) == data_service.definition_hash(second)


def test_two_tools_share_one_version(db: Session, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    database = _database(
        db, 'mkdir -p "$CPG_DATA_DIR" && printf hello > "$CPG_DATA_DIR/hello.txt"'
    )
    version = _version(db, database)
    assert (
        asyncio.run(install_database_version(version_id=version.id, session=db)) is True
    )

    tool_a = _tool(db, "cat {{ database.path }}/hello.txt")
    tool_b = _tool(db, "cat {{ database.path }}/hello.txt")
    _require(db, tool_a, database)
    _require(db, tool_b, database)

    a = data_service.resolve_run_data(db, tool_a)
    b = data_service.resolve_run_data(db, tool_b)
    assert a == b
    assert a[0]["path"] == "/data/db"
    assert a[0]["version_id"] == str(version.id)

    owner = create_random_user(db)
    run = Run(
        status=RunStatus.pending,
        params={},
        data=a,
        tool_id=tool_a.id,
        owner_id=owner.id,
    )
    db.add(run)
    db.commit()
    mounts = data_service.mounts_for_run(db, run)
    assert mounts == [(tmp_path / "artifacts" / str(version.id), "/data/db")]


def test_missing_required_version_blocks_the_run(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    database = _database(db, "true")
    _version(db, database)
    tool = _tool(db, "cat {{ database.path }}/hello.txt")
    _require(db, tool, database)

    with pytest.raises(data_service.DataNotInstalled):
        data_service.resolve_run_data(db, tool)


def test_install_uses_values_supplied_for_this_install(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    database = _database(
        db,
        'printf "%s" "$MY_SECRET" > "$CPG_DATA_DIR/secret.txt"; echo "$MY_SECRET"',
        install_vars=[{"name": "MY_SECRET", "secret": True, "required": True}],
    )
    version = _version(db, database)
    secrets_path = data_service.write_install_secrets({"MY_SECRET": "super-secret"})
    assert secrets_path is not None

    assert (
        asyncio.run(
            install_database_version(
                version_id=version.id,
                secrets_path=str(secrets_path),
                session=db,
            )
        )
        is True
    )

    db.refresh(version)
    installed = Path(version.path or "")
    assert (installed / "secret.txt").read_text() == "super-secret"
    assert "super-secret" not in (version.installation_log or "")
    assert "***" in (version.installation_log or "")
    assert not secrets_path.exists()


def test_install_reports_a_missing_required_value(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    monkeypatch.delenv("MISSING_SECRET", raising=False)
    database = _database(
        db,
        "true",
        install_vars=[{"name": "MISSING_SECRET", "secret": True, "required": True}],
    )
    version = _version(db, database)

    assert (
        asyncio.run(install_database_version(version_id=version.id, session=db))
        is False
    )

    db.refresh(version)
    assert version.status == DatabaseStatus.failed
    assert "Missing required install variable: MISSING_SECRET" in (
        version.installation_log or ""
    )


def test_newest_installed_version_wins_without_a_pin(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    database = _database(db, 'mkdir -p "$CPG_DATA_DIR"')
    tool = _tool(db, "true")
    _require(db, tool, database)

    old = _version(db, database, version="1")
    assert asyncio.run(install_database_version(version_id=old.id, session=db)) is True
    assert data_service.resolve_run_data(db, tool)[0]["version_id"] == str(old.id)

    new = _version(db, database, version="2")
    assert asyncio.run(install_database_version(version_id=new.id, session=db)) is True
    assert data_service.resolve_run_data(db, tool)[0]["version_id"] == str(new.id)


def test_a_pinned_version_is_used_even_when_newer_is_installed(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    database = _database(db, 'mkdir -p "$CPG_DATA_DIR"')
    old = _version(db, database, version="1")
    new = _version(db, database, version="2")
    assert asyncio.run(install_database_version(version_id=old.id, session=db)) is True
    assert asyncio.run(install_database_version(version_id=new.id, session=db)) is True
    tool = _tool(db, "true")
    _require(db, tool, database, default=old)

    selection = data_service.resolve_run_data(db, tool)
    assert selection[0]["version_id"] == str(old.id)
    assert selection[0]["version"] == "1"


def test_a_run_can_request_a_version_by_label(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    database = _database(db, 'mkdir -p "$CPG_DATA_DIR"')
    old = _version(db, database, version="1")
    new = _version(db, database, version="2")
    for version in (old, new):
        assert (
            asyncio.run(install_database_version(version_id=version.id, session=db))
            is True
        )
    tool = _tool(db, "true")
    _require(db, tool, database)

    selection = data_service.resolve_run_data(
        db, tool, [{"name": "db", "version": "1"}]
    )
    assert selection[0]["version_id"] == str(old.id)


def test_import_version_copies_an_existing_tree(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    database = _database(db, "true")
    version = _version(db, database)
    source = tmp_path / "source"
    source.mkdir()
    (source / "hello.txt").write_text("hello")

    path, size, _ = data_service.import_version(
        version, database, source, lambda line: None
    )

    assert (path / "hello.txt").read_text() == "hello"
    assert (path / data_service.MANIFEST_NAME).is_file()
    assert size > 0


def test_install_command_does_not_see_the_worker_environment(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    monkeypatch.setenv("WORKER_ONLY_SECRET", "worker-secret")
    database = _database(
        db,
        'mkdir -p "$CPG_DATA_DIR"; printf "%s" "${WORKER_ONLY_SECRET:-}" '
        '> "$CPG_DATA_DIR/seen.txt"',
    )
    version = _version(db, database)

    assert (
        asyncio.run(install_database_version(version_id=version.id, session=db)) is True
    )

    seen = tmp_path / "artifacts" / str(version.id) / "seen.txt"
    assert seen.read_text() == ""
