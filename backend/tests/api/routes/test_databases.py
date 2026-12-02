import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app import databases as database_service
from app.api.routes.databases import (
    create_database,
    create_database_version,
    delete_database,
    delete_database_version,
    install_database_version,
    read_database,
    read_databases,
    uninstall_database_version,
    update_database,
)
from app.api.routes.tools import (
    attach_tool_database,
    create_tool,
    detach_tool_database,
    read_tool_databases,
    update_tool_database,
)
from app.core.config import settings
from app.models import (
    Database,
    DatabaseCreate,
    DatabaseStatus,
    DatabaseUpdate,
    DatabaseVersion,
    DatabaseVersionCreate,
    DataInstallRequest,
    InstallVar,
    Tool,
    ToolCreate,
    ToolDatabase,
    ToolDatabaseAttach,
    ToolDatabaseRef,
    ToolDatabaseUpdate,
    ToolStatus,
    User,
    Versioning,
)
from tests.utils.utils import random_lower_string


@pytest.fixture(autouse=True)
def _artifacts(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))


def _vars(*items: dict) -> Any:
    """Install variable declarations as the API accepts them."""
    return list(items)


def _tool(db: Session) -> Tool:
    tool = Tool(
        name=f"tool-{random_lower_string()}",
        command="true",
        enabled=True,
        is_default=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()
    db.refresh(tool)
    return tool


def _superuser(db: Session) -> User:
    user = db.exec(select(User).where(User.is_superuser)).first()
    assert user is not None
    return user


def _database(
    db: Session,
    name: str,
    *,
    versioning: Versioning = Versioning.rolling,
    install_vars: list[dict] | None = None,
    update_interval_days: int | None = None,
) -> Database:
    public = create_database(
        session=db,
        database_in=DatabaseCreate(
            name=name,
            description="A test database",
            install_command='mkdir -p "$CPG_DATA_DIR"',
            install_vars=install_vars if install_vars is not None else [],
            versioning=versioning,
            update_interval_days=update_interval_days,
        ),
    )
    row = db.get(Database, public.id)
    assert row is not None
    return row


def _version(
    db: Session,
    database: Database,
    version: str = "1",
    **kwargs,
) -> DatabaseVersion:
    public = asyncio.run(
        create_database_version(
            database.id,
            session=db,
            version_in=DatabaseVersionCreate(version=version, install=False, **kwargs),
        )
    )
    row = db.get(DatabaseVersion, public.id)
    assert row is not None
    return row


def _attach(db: Session, tool: Tool, database: Database, **kwargs) -> None:
    attach_tool_database(
        session=db,
        tool_id=tool.id,
        attachment=ToolDatabaseAttach(
            name=kwargs.pop("name", "db"), database_id=database.id, **kwargs
        ),
    )


def test_create_attach_and_detach_a_database(db: Session) -> None:
    name = f"db-{random_lower_string()}"
    database = _database(db, name)
    assert database.name == name

    listed = read_databases(session=db)
    assert any(item.id == database.id for item in listed)

    version = _version(db, database)
    tool = _tool(db)
    _attach(db, tool, database)

    rows = read_tool_databases(session=db, tool_id=tool.id)
    assert len(rows) == 1
    assert rows[0].name == "db"
    assert rows[0].database_name == name
    assert [item.id for item in rows[0].versions] == [version.id]
    assert rows[0].resolved_version_id is None

    detach_tool_database(session=db, tool_id=tool.id, name="db")
    assert read_tool_databases(session=db, tool_id=tool.id) == []


def test_rolling_version_without_a_label_uses_a_timestamp(db: Session) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    first = asyncio.run(
        create_database_version(
            database.id,
            session=db,
            version_in=DatabaseVersionCreate(install=False),
        )
    )
    second = asyncio.run(
        create_database_version(
            database.id,
            session=db,
            version_in=DatabaseVersionCreate(install=False),
        )
    )

    assert first.version[:8].isdigit()
    assert first.version[8] == "."
    assert second.version != first.version


def test_pinned_database_requires_a_version_label(db: Session) -> None:
    database = _database(
        db, f"db-{random_lower_string()}", versioning=Versioning.pinned
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            create_database_version(
                database.id,
                session=db,
                version_in=DatabaseVersionCreate(install=False),
            )
        )
    assert exc.value.status_code == 400
    assert "pins upstream versions" in exc.value.detail


def test_create_database_requires_a_name(db: Session) -> None:
    with pytest.raises(HTTPException) as exc_info:
        create_database(
            session=db,
            database_in=DatabaseCreate(name=" ", install_command="true"),
        )
    assert exc_info.value.status_code == 400
    assert "Name is required" in exc_info.value.detail


def test_duplicate_database_is_rejected(db: Session) -> None:
    name = f"db-{random_lower_string()}"
    _database(db, name)
    with pytest.raises(HTTPException) as exc_info:
        _database(db, name)
    assert exc_info.value.status_code == 409


def test_duplicate_version_is_rejected(db: Session) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    _version(db, database, "20260626")
    with pytest.raises(HTTPException) as exc_info:
        _version(db, database, "20260626")
    assert exc_info.value.status_code == 409
    assert "already exists" in exc_info.value.detail


def test_tool_databases_include_the_installation_log(db: Session) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    version = _version(db, database)
    tool = _tool(db)
    _attach(db, tool, database)
    version.status = DatabaseStatus.failed
    version.installation_log = "install failed"
    db.add(version)
    db.commit()

    rows = read_tool_databases(session=db, tool_id=tool.id, current_user=_superuser(db))
    assert rows[0].versions[0].installation_log == "install failed"
    public_rows = read_tool_databases(session=db, tool_id=tool.id)
    assert public_rows[0].versions[0].installation_log is None


def test_update_database_template_keeps_existing_versions(db: Session) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    version = _version(db, database)
    before = version.definition_hash

    updated = update_database(
        database.id,
        session=db,
        database_in=DatabaseUpdate(
            description="Updated description",
            install_command='echo "$CPG_DATA_DIR"',
            size_bytes=123,
            update_interval_days=30,
            install_vars=_vars(
                {
                    "name": "MY_SECRET",
                    "description": "A secret",
                    "secret": True,
                    "required": True,
                }
            ),
        ),
    )

    assert updated.description == "Updated description"
    assert updated.install_command == 'echo "$CPG_DATA_DIR"'
    assert updated.size_bytes == 123
    assert updated.update_interval_days == 30
    assert updated.install_vars is not None
    assert updated.install_vars[0].name == "MY_SECRET"
    db.refresh(version)
    assert version.definition_hash == before
    assert version.install_command == 'mkdir -p "$CPG_DATA_DIR"'


def test_secret_defaults_are_stored_but_never_returned(db: Session) -> None:
    database = _database(
        db,
        f"db-{random_lower_string()}",
        install_vars=_vars(
            {
                "name": "INTERNAL_SECRET",
                "secret": True,
                "required": True,
                "default": "internal-secret",
            }
        ),
    )
    db.refresh(database)
    stored = InstallVar.model_validate(database.install_vars[0])
    assert stored.default == "internal-secret"

    public = next(item for item in read_databases(session=db) if item.id == database.id)
    assert public.install_vars is not None
    assert public.install_vars[0].default is None
    assert public.install_vars[0].default_set is True

    version = _version(db, database)
    tool = _tool(db)
    _attach(db, tool, database)
    rows = read_tool_databases(session=db, tool_id=tool.id)
    install_vars = rows[0].versions[0].install_vars
    assert install_vars is not None
    assert install_vars[0].default is None
    assert install_vars[0].default_set is True
    db.refresh(version)
    assert InstallVar.model_validate(version.install_vars[0]).default == (
        "internal-secret"
    )


def test_update_keeps_a_secret_default_unless_cleared(db: Session) -> None:
    database = _database(
        db,
        f"db-{random_lower_string()}",
        install_vars=_vars(
            {
                "name": "INTERNAL_SECRET",
                "secret": True,
                "required": True,
                "default": "internal-secret",
            }
        ),
    )

    update_database(
        database.id,
        session=db,
        database_in=DatabaseUpdate(
            install_vars=_vars(
                {
                    "name": "INTERNAL_SECRET",
                    "secret": True,
                    "required": True,
                }
            )
        ),
    )
    db.refresh(database)
    assert (
        InstallVar.model_validate(database.install_vars[0]).default == "internal-secret"
    )

    update_database(
        database.id,
        session=db,
        database_in=DatabaseUpdate(
            install_vars=_vars(
                {
                    "name": "INTERNAL_SECRET",
                    "secret": True,
                    "required": True,
                    "clear_default": True,
                }
            )
        ),
    )
    db.refresh(database)
    assert InstallVar.model_validate(database.install_vars[0]).default is None


def test_a_pinned_version_can_override_the_install_command(db: Session) -> None:
    """The Kraken case: the new version names a new tarball URL."""
    database = _database(
        db, f"db-{random_lower_string()}", versioning=Versioning.pinned
    )
    version = _version(
        db,
        database,
        "20260626",
        install_command='curl -fsSL "https://example/k2_20260626.tar.gz" | tar -xz',
        size_bytes=16_000_000_000,
    )

    assert version.version == "20260626"
    assert version.install_command.endswith('k2_20260626.tar.gz" | tar -xz')
    assert version.size_bytes == 16_000_000_000


def test_resolved_version_prefers_a_pin_then_the_newest_installed(
    db: Session,
) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    first = _version(db, database, "1")
    second = _version(db, database, "2")
    tool = _tool(db)
    _attach(db, tool, database)

    # Nothing installed: no resolved version, so a required run is blocked.
    assert (
        read_tool_databases(session=db, tool_id=tool.id)[0].resolved_version_id is None
    )

    first.status = DatabaseStatus.installed
    first.installed_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=2)
    first.path = str(_artifact_dir(first))
    db.add(first)
    db.commit()
    rows = read_tool_databases(session=db, tool_id=tool.id)
    assert rows[0].resolved_version_id == first.id

    # A newer installed version takes over without re-attaching.
    second.status = DatabaseStatus.installed
    second.installed_at = datetime.now(UTC).replace(tzinfo=None)
    second.path = str(_artifact_dir(second))
    db.add(second)
    db.commit()
    rows = read_tool_databases(session=db, tool_id=tool.id)
    assert rows[0].resolved_version_id == second.id

    # A pin wins over the newest installed version.
    update_tool_database(
        session=db,
        tool_id=tool.id,
        name="db",
        attachment_in=ToolDatabaseUpdate(default_version_id=first.id),
    )
    rows = read_tool_databases(session=db, tool_id=tool.id)
    assert rows[0].resolved_version_id == first.id
    assert rows[0].default_version == "1"


def test_a_pinned_version_that_is_uninstalled_is_not_resolved(
    db: Session,
) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    installed = _version(db, database, "1")
    pinned = _version(db, database, "2")
    installed.status = DatabaseStatus.installed
    installed.installed_at = datetime.now(UTC).replace(tzinfo=None)
    installed.path = str(_artifact_dir(installed))
    db.add(installed)
    db.commit()
    tool = _tool(db)
    _attach(db, tool, database, default_version_id=pinned.id)

    assert (
        read_tool_databases(session=db, tool_id=tool.id)[0].resolved_version_id is None
    )


def test_install_queues_the_version(db: Session, monkeypatch) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    version = _version(db, database)
    assert version.status == DatabaseStatus.uninstalled
    captured: dict = {}

    async def fake_kiq(*args, **kwargs):  # noqa: ARG001
        captured.update(kwargs)
        return SimpleNamespace(task_id="task-id")

    monkeypatch.setattr("app.api.routes.databases.install_task.kiq", fake_kiq)
    asyncio.run(
        install_database_version(database.id, version.id, session=db, payload=None)
    )

    db.refresh(version)
    assert version.status == DatabaseStatus.install_queued
    assert captured["version_id"] == version.id


def test_install_accepts_values_supplied_at_install_time(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    database = _database(
        db,
        f"db-{random_lower_string()}",
        install_vars=_vars({"name": "MY_SECRET", "secret": True, "required": True}),
    )
    version = _version(db, database)
    captured: dict = {}

    async def fake_kiq(*args, **kwargs):  # noqa: ARG001
        captured.update(kwargs)
        return SimpleNamespace(task_id="task-id")

    monkeypatch.setattr("app.api.routes.databases.install_task.kiq", fake_kiq)
    asyncio.run(
        install_database_version(
            database.id,
            version.id,
            session=db,
            payload=DataInstallRequest(vars={"MY_SECRET": "value"}),
        )
    )

    db.refresh(version)
    assert version.status == DatabaseStatus.install_queued
    secrets_path = Path(captured["secrets_path"])
    assert json.loads(secrets_path.read_text()) == {"MY_SECRET": "value"}
    secrets_path.unlink()


def test_install_rejects_unknown_values(db: Session, monkeypatch) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    version = _version(db, database)

    async def fake_kiq(*args, **kwargs):  # noqa: ARG001
        raise AssertionError("the task must not be enqueued")

    monkeypatch.setattr("app.api.routes.databases.install_task.kiq", fake_kiq)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            install_database_version(
                database.id,
                version.id,
                session=db,
                payload=DataInstallRequest(vars={"NOT_DECLARED": "value"}),
            )
        )
    assert exc_info.value.status_code == 400
    assert "NOT_DECLARED" in exc_info.value.detail


def test_two_databases_reject_a_singular_database_command_at_save(
    db: Session,
) -> None:
    first = _database(db, f"db-{random_lower_string()}")
    second = _database(db, f"db-{random_lower_string()}")
    tool_in = ToolCreate(
        name=f"tool-{random_lower_string()}",
        command="cat {{ database.path }}/data.txt",
        data=[
            ToolDatabaseRef(name="one", database_id=first.id),
            ToolDatabaseRef(name="two", database_id=second.id),
        ],
    )

    with pytest.raises(HTTPException) as exc_info:
        create_tool(session=db, tool_in=tool_in)

    assert exc_info.value.status_code == 400
    assert "databases['name']" in exc_info.value.detail
    assert "mounts 2 databases" in exc_info.value.detail


def test_two_databases_accept_a_named_databases_command(db: Session) -> None:
    first = _database(db, f"db-{random_lower_string()}")
    second = _database(db, f"db-{random_lower_string()}")
    tool_in = ToolCreate(
        name=f"tool-{random_lower_string()}",
        command="cat {{ databases['one'].path }}/data.txt",
        data=[
            ToolDatabaseRef(name="one", database_id=first.id),
            ToolDatabaseRef(name="two", database_id=second.id),
        ],
    )

    public = create_tool(session=db, tool_in=tool_in)

    assert len(public.data) == 2


def test_attaching_a_second_database_rejects_a_singular_command(
    db: Session,
) -> None:
    tool = Tool(
        name=f"tool-{random_lower_string()}",
        command="cat {{ database.path }}/data.txt",
        enabled=True,
        is_default=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()
    db.refresh(tool)
    first = _database(db, f"db-{random_lower_string()}")
    second = _database(db, f"db-{random_lower_string()}")
    _attach(db, tool, first, name="one")

    with pytest.raises(HTTPException) as exc_info:
        _attach(db, tool, second, name="two")

    assert exc_info.value.status_code == 400
    assert "databases['name']" in exc_info.value.detail


def test_database_lists_the_tools_that_mount_it(db: Session) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    tool = _tool(db)
    _attach(db, tool, database)

    public = read_database(database_id=database.id, session=db)

    assert [
        (attachment.tool_id, attachment.tool_name, attachment.mount_name)
        for attachment in public.tools
    ] == [(tool.id, tool.name, "db")]


def test_uninstall_deletes_a_rolling_version(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    database = _database(db, f"db-{random_lower_string()}")
    version = _version(db, database)
    path = database_service.version_path(version.id)
    path.mkdir(parents=True)
    (path / "data.txt").write_text("x", encoding="utf-8")
    version.status = DatabaseStatus.installed
    version.path = str(path)
    version.installed_size_bytes = 1
    db.add(version)
    db.commit()

    message = uninstall_database_version(database.id, version.id, session=db)

    assert db.get(DatabaseVersion, version.id) is None
    assert not path.exists()
    assert "uninstalled and deleted" in message.message


def test_uninstall_a_rolling_version_clears_a_pinned_default(
    db: Session,
) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    version = _version(db, database)
    version.status = DatabaseStatus.installed
    db.add(version)
    db.commit()
    tool = _tool(db)
    _attach(db, tool, database, default_version_id=version.id)
    attachment = db.exec(
        select(ToolDatabase).where(ToolDatabase.tool_id == tool.id)
    ).one()

    uninstall_database_version(database.id, version.id, session=db)

    db.refresh(attachment)
    assert attachment.default_version_id is None


def test_uninstall_deletes_a_rolling_version_that_is_not_installed(
    db: Session,
) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    version = _version(db, database)

    message = uninstall_database_version(database.id, version.id, session=db)

    assert db.get(DatabaseVersion, version.id) is None
    assert "uninstalled and deleted" in message.message


def test_uninstall_keeps_a_pinned_version_for_reinstall(
    db: Session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "DATA_ARTIFACTS_PATH", str(tmp_path / "artifacts"))
    database = _database(
        db, f"db-{random_lower_string()}", versioning=Versioning.pinned
    )
    version = _version(db, database, "20260626")
    path = database_service.version_path(version.id)
    path.mkdir(parents=True)
    version.status = DatabaseStatus.installed
    version.path = str(path)
    db.add(version)
    db.commit()

    message = uninstall_database_version(database.id, version.id, session=db)

    db.refresh(version)
    assert version.status == DatabaseStatus.uninstalled
    assert version.path is None
    assert not path.exists()
    assert "uninstalled" in message.message
    assert db.get(DatabaseVersion, version.id) is not None


def test_uninstall_rejects_a_running_install(db: Session) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    version = _version(db, database)
    version.status = DatabaseStatus.installing
    db.add(version)
    db.commit()

    with pytest.raises(HTTPException) as exc:
        uninstall_database_version(database.id, version.id, session=db)

    assert exc.value.status_code == 400


def test_delete_requires_detaching_every_tool(db: Session) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    _version(db, database)
    tool = _tool(db)
    _attach(db, tool, database)

    with pytest.raises(HTTPException) as exc:
        delete_database(database_id=database.id, session=db)
    assert exc.value.status_code == 409

    detach_tool_database(session=db, tool_id=tool.id, name="db")
    delete_database(database_id=database.id, session=db)
    assert db.get(Database, database.id) is None
    assert (
        db.exec(
            select(DatabaseVersion).where(DatabaseVersion.database_id == database.id)
        ).first()
        is None
    )


def test_delete_requires_uninstalling_first(db: Session) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    version = _version(db, database)
    version.status = DatabaseStatus.installed
    db.add(version)
    db.commit()

    with pytest.raises(HTTPException) as exc:
        delete_database(database_id=database.id, session=db)

    assert exc.value.status_code == 409


def test_delete_a_version_that_is_not_installed(db: Session) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    version = _version(db, database, "1")

    delete_database_version(database.id, version.id, session=db)
    assert db.get(DatabaseVersion, version.id) is None


def test_delete_refuses_a_pinned_version(db: Session) -> None:
    database = _database(db, f"db-{random_lower_string()}")
    version = _version(db, database, "1")
    tool = _tool(db)
    _attach(db, tool, database, default_version_id=version.id)

    with pytest.raises(HTTPException) as exc:
        delete_database_version(database.id, version.id, session=db)
    assert exc.value.status_code == 409
    assert "pins this version" in exc.value.detail


def test_attach_rejects_a_version_from_another_database(db: Session) -> None:
    first = _database(db, f"db-{random_lower_string()}")
    second = _database(db, f"db-{random_lower_string()}")
    version = _version(db, second)
    tool = _tool(db)

    with pytest.raises(HTTPException) as exc:
        _attach(db, tool, first, default_version_id=version.id)
    assert exc.value.status_code == 400


def test_staleness_uses_the_newest_installed_version(db: Session) -> None:
    database = _database(db, f"db-{random_lower_string()}", update_interval_days=7)
    version = _version(db, database)
    version.status = DatabaseStatus.installed
    version.path = str(_artifact_dir(version))
    version.installed_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=8)
    db.add(version)
    db.commit()

    assert read_database(database_id=database.id, session=db).is_stale is True

    version.installed_at = datetime.now(UTC).replace(tzinfo=None)
    db.add(version)
    db.commit()
    assert read_database(database_id=database.id, session=db).is_stale is False


def _artifact_dir(version: DatabaseVersion) -> Path:
    path = database_service.artifacts_root() / str(version.id)
    path.mkdir(parents=True, exist_ok=True)
    return path
