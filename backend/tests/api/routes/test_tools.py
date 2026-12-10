import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.api.routes import databases as database_routes
from app.api.routes import tools as tools_routes
from app.models import (
    Database,
    DatabaseCreate,
    DatabaseStatus,
    DatabaseVersion,
    DatabaseVersionCreate,
    Tool,
    ToolCreate,
    ToolDatabase,
    ToolDatabaseAttach,
    ToolDatabaseRef,
    ToolStatus,
    ToolUpdate,
    User,
)
from tests.utils.user import create_random_user
from tests.utils.utils import random_lower_string


def _superuser(db: Session) -> User:
    user = db.exec(select(User).where(User.is_superuser)).first()
    assert user is not None
    return user


def _create_tool(*, db: Session, status: ToolStatus) -> Tool:
    tool = Tool(
        name=f"tool-{random_lower_string()}",
        command="echo hello",
        enabled=True,
        status=status,
        conda_env={
            "channels": ["conda-forge"],
            "dependencies": ["python=3.11"],
        },
    )
    db.add(tool)
    db.commit()
    db.refresh(tool)
    return tool


def test_install_tool_sets_install_queued(monkeypatch, db: Session) -> None:
    tool = _create_tool(db=db, status=ToolStatus.uninstalled)
    task_ids: list[str] = []

    async def fake_kiq(*, tool_id):
        task_ids.append(str(tool_id))
        return SimpleNamespace(task_id="install-task")

    monkeypatch.setattr(tools_routes.install_tool_task, "kiq", fake_kiq)

    message = asyncio.run(
        tools_routes.install_tool(
            session=db,
            tool_id=tool.id,
        )
    )

    db.refresh(tool)
    assert tool.status == ToolStatus.install_queued
    assert tool.installation_log == ""
    assert task_ids == [str(tool.id)]
    assert message.message == "Tool installation task install-task started"


@pytest.mark.parametrize(
    "status",
    [ToolStatus.install_queued, ToolStatus.installing],
)
def test_install_tool_rejects_install_in_progress(
    status: ToolStatus, db: Session
) -> None:
    tool = _create_tool(db=db, status=status)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            tools_routes.install_tool(
                session=db,
                tool_id=tool.id,
            )
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Tool is already being installed"


def test_update_tool_sets_update_queued_and_queues_the_task(
    monkeypatch, db: Session
) -> None:
    tool = _create_tool(db=db, status=ToolStatus.installed)
    tool.post_install = "echo update"
    db.add(tool)
    db.commit()
    task_ids: list[str] = []

    async def fake_kiq(*, tool_id):
        task_ids.append(str(tool_id))
        return SimpleNamespace(task_id="update-task")

    monkeypatch.setattr(tools_routes.update_tool_task, "kiq", fake_kiq)

    message = asyncio.run(
        tools_routes.update_tool_post_install(
            session=db,
            tool_id=tool.id,
        )
    )

    db.refresh(tool)
    assert tool.status == ToolStatus.update_queued
    assert tool.installation_log == "Update queued."
    assert task_ids == [str(tool.id)]
    assert message.message == "Tool update task update-task started"


def test_update_tool_rejects_an_update_in_progress(db: Session) -> None:
    tool = _create_tool(db=db, status=ToolStatus.update_queued)
    tool.post_install = "echo update"
    db.add(tool)
    db.commit()

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            tools_routes.update_tool_post_install(
                session=db,
                tool_id=tool.id,
            )
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Tool is already being installed or updated"


def test_update_tool_rejects_a_tool_that_is_not_installed(db: Session) -> None:
    tool = _create_tool(db=db, status=ToolStatus.uninstalled)
    tool.post_install = "echo update"
    db.add(tool)
    db.commit()

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            tools_routes.update_tool_post_install(
                session=db,
                tool_id=tool.id,
            )
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Install the tool before updating it"


def test_update_tool_rejects_a_tool_without_a_post_install(db: Session) -> None:
    tool = _create_tool(db=db, status=ToolStatus.installed)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            tools_routes.update_tool_post_install(
                session=db,
                tool_id=tool.id,
            )
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Tool has no post-install command to run"


def test_enabled_tools_stay_visible_while_they_are_installed(db: Session) -> None:
    tool = _create_tool(db=db, status=ToolStatus.installing)
    user = create_random_user(db)

    # Searching for this tool by name keeps the test independent of how many
    # other tools the shared test database has accumulated.
    listed = tools_routes.read_tools(
        session=db, current_user=user, limit=1000, search=tool.name
    )

    assert tool.id in [candidate.id for candidate in listed.data]


def test_create_tool_keeps_the_threads_range(db: Session) -> None:
    tool = tools_routes.create_tool(
        session=db,
        tool_in=ToolCreate(
            name=f"tool-{random_lower_string()}",
            command="echo hello",
            min_cpus=3,
            max_cpus=8,
            default_cpus=4,
        ),
    )

    assert (tool.min_cpus, tool.max_cpus, tool.default_cpus) == (3, 8, 4)


def test_create_tool_rejects_an_unusable_threads_range(db: Session) -> None:
    with pytest.raises(HTTPException) as exc_info:
        tools_routes.create_tool(
            session=db,
            tool_in=ToolCreate(
                name=f"tool-{random_lower_string()}",
                command="echo hello",
                max_cpus=2,
                default_cpus=8,
            ),
        )

    assert exc_info.value.status_code == 422
    assert "default_cpus <= max_cpus" in exc_info.value.detail


def test_create_tool_rejects_a_minimum_above_the_default(db: Session) -> None:
    with pytest.raises(HTTPException) as exc_info:
        tools_routes.create_tool(
            session=db,
            tool_in=ToolCreate(
                name=f"tool-{random_lower_string()}",
                command="echo hello",
                min_cpus=5,
                max_cpus=8,
                default_cpus=2,
            ),
        )

    assert exc_info.value.status_code == 422
    assert "min_cpus <= default_cpus" in exc_info.value.detail


def test_update_tool_rejects_a_default_above_the_maximum(db: Session) -> None:
    tool = _create_tool(db=db, status=ToolStatus.installed)

    with pytest.raises(HTTPException) as exc_info:
        tools_routes.update_tool(
            session=db,
            tool_id=tool.id,
            tool_in=ToolUpdate(max_cpus=1, default_cpus=8),
        )

    assert exc_info.value.status_code == 422
    assert "default_cpus <= max_cpus" in exc_info.value.detail
    # The rejected update leaves the tool untouched.
    db.refresh(tool)
    assert (tool.min_cpus, tool.max_cpus, tool.default_cpus) == (1, None, None)


def test_read_tools_ranks_a_name_by_the_runs_of_all_its_versions(
    db: Session,
) -> None:
    prefix = f"tool-{random_lower_string()}"
    name = f"{prefix}-stacked"
    older = Tool(
        name=name,
        version="1.0",
        command="echo hello",
        enabled=True,
        status=ToolStatus.installed,
        run_count=10,
    )
    fresh = Tool(
        name=name,
        version="2.0",
        command="echo hello",
        enabled=True,
        status=ToolStatus.installed,
        run_count=0,
        is_default=True,
    )
    other = Tool(
        name=f"{prefix}-other",
        command="echo hello",
        enabled=True,
        status=ToolStatus.installed,
        run_count=5,
    )
    db.add_all([older, fresh, other])
    db.commit()

    tools = tools_routes.read_tools(
        session=db,
        current_user=None,
        order_by=tools_routes.ToolsOrderBy.run_count,
        search=prefix,
    )

    assert [tool.name for tool in tools.data] == [name, other.name]
    # The default version is the row shown, and its count is the name's total.
    assert tools.data[0].id == fresh.id
    assert tools.data[0].run_count == 10


def _database(db: Session, name: str | None = None) -> Database:
    public = database_routes.create_database(
        session=db,
        database_in=DatabaseCreate(
            name=name or f"db-{random_lower_string()}",
            install_command="true",
        ),
    )
    row = db.get(Database, public.id)
    assert row is not None
    return row


def _version(db: Session, database: Database, label: str = "1") -> DatabaseVersion:
    public = asyncio.run(
        database_routes.create_database_version(
            database.id,
            session=db,
            version_in=DatabaseVersionCreate(version=label, install=False),
        )
    )
    row = db.get(DatabaseVersion, public.id)
    assert row is not None
    return row


def test_create_tool_creates_and_attaches_a_database_definition(
    db: Session,
) -> None:
    """A tool config can carry the database it needs, created on the way in."""
    database_name = f"db-{random_lower_string()}"

    tool = tools_routes.create_tool(
        session=db,
        tool_in=ToolCreate(
            name=f"tool-{random_lower_string()}",
            command="echo hello",
            data=[
                ToolDatabaseRef(
                    name="db",
                    database=DatabaseCreate(name=database_name, install_command="true"),
                    default_version="1",
                )
            ],
        ),
    )

    database = db.exec(select(Database).where(Database.name == database_name)).one()
    attachment = db.exec(
        select(ToolDatabase).where(ToolDatabase.tool_id == tool.id)
    ).one()
    assert attachment.database_id == database.id
    assert attachment.required
    assert attachment.default_version_id is not None
    assert [row.database_name for row in tool.data] == [database_name]
    assert [row.version for row in tool.data[0].versions] == ["1"]


def test_create_tool_reuses_an_existing_database_definition(
    db: Session,
) -> None:
    """The same name attaches the database that already exists."""
    database_name = f"db-{random_lower_string()}"
    database = _database(db, database_name)

    tool = tools_routes.create_tool(
        session=db,
        tool_in=ToolCreate(
            name=f"tool-{random_lower_string()}",
            command="echo hello",
            data=[
                ToolDatabaseRef(
                    name="db",
                    database=DatabaseCreate(
                        name=database_name, install_command="download-elsewhere"
                    ),
                )
            ],
        ),
    )

    databases = db.exec(select(Database).where(Database.name == database_name)).all()
    assert [candidate.id for candidate in databases] == [database.id]
    assert [row.database_id for row in tool.data] == [database.id]
    # The existing template is not overwritten by an imported config.
    db.refresh(database)
    assert database.install_command == "true"


def test_update_tool_replaces_attachments_only_when_given(db: Session) -> None:
    database = _database(db)
    tool = tools_routes.create_tool(
        session=db,
        tool_in=ToolCreate(
            name=f"tool-{random_lower_string()}",
            command="echo hello",
            data=[ToolDatabaseRef(name="db", database_id=database.id)],
        ),
    )

    kept = tools_routes.update_tool(
        session=db, tool_id=tool.id, tool_in=ToolUpdate(command="echo hello")
    )
    assert [row.database_id for row in kept.data] == [database.id]

    cleared = tools_routes.update_tool(
        session=db, tool_id=tool.id, tool_in=ToolUpdate(command="echo hello", data=[])
    )
    assert cleared.data == []


def test_read_tool_includes_attached_databases(db: Session) -> None:
    database = _database(db)
    tool = tools_routes.create_tool(
        session=db,
        tool_in=ToolCreate(
            name=f"tool-{random_lower_string()}",
            command="echo hello",
            enabled=True,
            data=[ToolDatabaseRef(name="db", database_id=database.id)],
        ),
    )

    public = tools_routes.read_tool_by_name(
        session=db, current_user=None, tool_name=tool.name, version=None
    )
    assert [(row.name, row.database_id) for row in public.data] == [("db", database.id)]
    # A visitor sees the attachment, not the build template.
    assert public.data[0].database is None

    managed = tools_routes.read_tool_by_name(
        session=db,
        current_user=_superuser(db),
        tool_name=tool.name,
        version=None,
    )
    assert managed.data[0].database is not None
    assert managed.data[0].database.install_command == "true"


def test_tool_config_round_trips_its_databases(db: Session) -> None:
    """A tool read from one portal can be created on another as it stands."""
    database_name = f"db-{random_lower_string()}"
    tool = tools_routes.create_tool(
        session=db,
        tool_in=ToolCreate(
            name=f"tool-{random_lower_string()}",
            command="echo hello",
            enabled=True,
            data=[
                ToolDatabaseRef(
                    name="db",
                    database=DatabaseCreate(name=database_name, install_command="true"),
                    default_version="1",
                )
            ],
        ),
    )
    exported = tools_routes.read_tool_by_name(
        session=db, current_user=_superuser(db), tool_name=tool.name, version=None
    )
    spec = exported.data[0].database
    assert spec is not None

    clone = tools_routes.create_tool(
        session=db,
        tool_in=ToolCreate(
            name=f"tool-{random_lower_string()}",
            command="echo hello",
            data=[
                ToolDatabaseRef(
                    name="db",
                    database=spec,
                    default_version=exported.data[0].default_version,
                )
            ],
        ),
    )

    assert [row.database_id for row in clone.data] == [
        row.database_id for row in exported.data
    ]
    assert clone.data[0].default_version_id == exported.data[0].default_version_id
    databases = db.exec(select(Database).where(Database.name == database_name)).all()
    assert len(databases) == 1


def test_install_tool_queues_a_missing_required_database(
    monkeypatch, db: Session
) -> None:
    """One click installs the tool and the required database it cannot mount."""
    tool = _create_tool(db=db, status=ToolStatus.uninstalled)
    database = _database(db)
    version = _version(db, database)
    tools_routes.attach_tool_database(
        session=db,
        tool_id=tool.id,
        attachment=ToolDatabaseAttach(name="db", database_id=database.id),
    )
    queued: list[str] = []

    async def fake_tool_task(**_kwargs):
        return SimpleNamespace(task_id="install-task")

    async def fake_data_task(*, version_id, **_kwargs):
        queued.append(str(version_id))
        return SimpleNamespace(task_id="data-task")

    monkeypatch.setattr(tools_routes.install_tool_task, "kiq", fake_tool_task)
    monkeypatch.setattr(database_routes.install_task, "kiq", fake_data_task)

    asyncio.run(tools_routes.install_tool(session=db, tool_id=tool.id))

    db.refresh(version)
    assert version.status == DatabaseStatus.install_queued
    assert queued == [str(version.id)]


def test_install_tool_databases_queues_missing_databases(
    monkeypatch, db: Session
) -> None:
    tool = _create_tool(db=db, status=ToolStatus.installed)
    database = _database(db)
    version = _version(db, database)
    tools_routes.attach_tool_database(
        session=db,
        tool_id=tool.id,
        attachment=ToolDatabaseAttach(name="db", database_id=database.id),
    )
    queued: list[str] = []

    async def fake_data_task(*, version_id, **_kwargs):
        queued.append(str(version_id))
        return SimpleNamespace(task_id="data-task")

    monkeypatch.setattr(database_routes.install_task, "kiq", fake_data_task)

    message = asyncio.run(
        tools_routes.install_tool_databases(session=db, tool_id=tool.id)
    )

    db.refresh(version)
    assert version.status == DatabaseStatus.install_queued
    assert queued == [str(version.id)]
    assert "1 database" in message.message


def test_install_tool_databases_skips_installed_databases(db: Session) -> None:
    tool = _create_tool(db=db, status=ToolStatus.installed)
    database = _database(db)
    version = _version(db, database)
    tools_routes.attach_tool_database(
        session=db,
        tool_id=tool.id,
        attachment=ToolDatabaseAttach(name="db", database_id=database.id),
    )
    version.status = DatabaseStatus.installed
    db.add(version)
    db.commit()

    message = asyncio.run(
        tools_routes.install_tool_databases(session=db, tool_id=tool.id)
    )

    assert message.message == "No databases to install"


def test_tool_environment_from_a_disallowed_channel_cannot_be_saved(
    db: Session,
) -> None:
    env = {"channels": ["attacker"], "dependencies": ["python=3.11"]}
    with pytest.raises(HTTPException) as exc_info:
        tools_routes.create_tool(
            session=db,
            tool_in=ToolCreate(
                name=f"tool-{random_lower_string()}", command="true", conda_env=env
            ),
        )
    assert exc_info.value.status_code == 422
    assert "attacker" in exc_info.value.detail

    tool = tools_routes.create_tool(
        session=db,
        tool_in=ToolCreate(name=f"tool-{random_lower_string()}", command="true"),
    )
    try:
        with pytest.raises(HTTPException) as exc_info:
            tools_routes.update_tool(
                session=db, tool_id=tool.id, tool_in=ToolUpdate(conda_env=env)
            )
        assert exc_info.value.status_code == 422
    finally:
        db.delete(db.get(Tool, tool.id))
        db.commit()
