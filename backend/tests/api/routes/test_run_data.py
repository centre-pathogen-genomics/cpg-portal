import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app import databases as data_service
from app.api.routes.runs import create_run
from app.models import (
    Database,
    DatabaseStatus,
    DatabaseVersion,
    Tool,
    ToolDatabase,
    ToolStatus,
)
from tests.utils.user import create_random_user
from tests.utils.utils import random_lower_string


def _tool(db: Session) -> Tool:
    tool = Tool(
        name=f"tool-{random_lower_string()}",
        command="cat {{ database.path }}/hello.txt",
        enabled=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()
    db.refresh(tool)
    return tool


def _database(db: Session, *, name: str | None = None) -> Database:
    database = Database(
        name=name or f"db-{random_lower_string()}",
        install_command="true",
        install_vars=[],
    )
    db.add(database)
    db.commit()
    db.refresh(database)
    return database


def _installed_version(
    db: Session,
    database: Database,
    path,
    *,
    version: str = "20260721",
) -> DatabaseVersion:
    row = DatabaseVersion(
        database_id=database.id,
        version=version,
        install_command="true",
        install_vars=[],
        definition_hash="",
        status=DatabaseStatus.installed,
        path=str(path),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _attach(db: Session, tool: Tool, database: Database, **kwargs) -> ToolDatabase:
    attachment = ToolDatabase(
        tool_id=tool.id, name="db", database_id=database.id, **kwargs
    )
    db.add(attachment)
    db.commit()
    return attachment


def _patch_worker(monkeypatch) -> None:
    async def fake_kiq(*args, **kwargs):  # noqa: ARG001
        return SimpleNamespace(task_id="task-id")

    async def fake_broadcast(*args, **kwargs):  # noqa: ARG001
        return None

    monkeypatch.setattr("app.tasks.run_tool.kiq", fake_kiq)
    monkeypatch.setattr("app.api.routes.runs.manager.broadcast", fake_broadcast)


def test_run_mounts_the_resolved_database(db: Session, monkeypatch, tmp_path) -> None:
    artifact = tmp_path / "artifact"
    artifact.mkdir()
    (artifact / "hello.txt").write_text("hello")
    database = _database(db)
    _installed_version(db, database, artifact)
    tool = _tool(db)
    _attach(db, tool, database, required=True)
    _patch_worker(monkeypatch)

    owner = create_random_user(db)
    run = asyncio.run(
        create_run(
            session=db,
            current_user=owner,
            tool_id=tool.id,
            params={},
        )
    )

    assert run.command == "cat /data/db/hello.txt"
    assert run.data is not None
    assert run.data[0]["name"] == "db"
    assert run.data[0]["version"] == "20260721"
    assert run.data[0]["path"] == "/data/db"


def test_run_can_select_another_version(db: Session, monkeypatch, tmp_path) -> None:
    first_artifact = tmp_path / "first"
    first_artifact.mkdir()
    second_artifact = tmp_path / "second"
    second_artifact.mkdir()
    database = _database(db)
    _installed_version(db, database, first_artifact, version="1")
    second = _installed_version(db, database, second_artifact, version="2")
    tool = _tool(db)
    _attach(db, tool, database, required=True)
    _patch_worker(monkeypatch)

    owner = create_random_user(db)
    run = asyncio.run(
        create_run(
            session=db,
            current_user=owner,
            tool_id=tool.id,
            params={},
            data=[{"name": "db", "version_id": str(second.id)}],
        )
    )

    assert run.data is not None
    assert run.data[0]["version_id"] == str(second.id)
    assert run.data[0]["version"] == "2"
    assert run.command == "cat /data/db/hello.txt"


def test_run_refuses_a_missing_required_database(db: Session, tmp_path) -> None:
    artifact = tmp_path / "artifact"
    artifact.mkdir()
    database = _database(db)
    version = _installed_version(db, database, artifact)
    version.status = DatabaseStatus.uninstalled
    db.add(version)
    db.commit()

    tool = _tool(db)
    _attach(db, tool, database, required=True)

    owner = create_random_user(db)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            create_run(
                session=db,
                current_user=owner,
                tool_id=tool.id,
                params={},
            )
        )
    assert exc_info.value.status_code == 409
    assert "not installed" in exc_info.value.detail


def test_starting_a_run_names_a_missing_database_version(
    db: Session, monkeypatch, tmp_path
) -> None:
    """The container never starts, and the log says which version is missing."""
    artifact = tmp_path / "artifact"
    artifact.mkdir()
    (artifact / "hello.txt").write_text("hello")
    database = _database(db)
    version = _installed_version(db, database, artifact)
    tool = _tool(db)
    _attach(db, tool, database, required=True)
    _patch_worker(monkeypatch)

    run = asyncio.run(
        create_run(
            session=db,
            current_user=create_random_user(db),
            tool_id=tool.id,
            params={},
        )
    )

    # Uninstalled between queueing and the worker starting the container.
    version.status = DatabaseStatus.uninstalled
    version.path = None
    db.add(version)
    db.commit()

    with pytest.raises(data_service.DataNotInstalled) as exc:
        data_service.mounts_for_run(session=db, run=run)

    assert "db v20260721" in str(exc.value)
    assert "no longer installed" in str(exc.value)
