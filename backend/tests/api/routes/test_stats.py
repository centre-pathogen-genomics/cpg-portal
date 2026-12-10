import asyncio
from datetime import UTC, datetime, timedelta

from sqlmodel import Session

from app.api.routes.databases import create_database, create_database_version
from app.api.routes.stats import (
    get_system_stats,
    get_tool_detail_stats,
    get_user_detail_stats,
)
from app.api.routes.tools import attach_tool_database
from app.models import (
    DatabaseCreate,
    DatabaseStatus,
    DatabaseVersion,
    DatabaseVersionCreate,
    Run,
    RunRecord,
    RunStatus,
    Tool,
    ToolDatabaseAttach,
    ToolStatus,
)
from app.run_records import is_terminal, record_run
from tests.utils.user import create_random_user
from tests.utils.utils import random_lower_string


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _create_tool(db: Session, *, name: str | None = None, version: str = "") -> Tool:
    tool = Tool(
        name=name or f"tool-{random_lower_string()}",
        version=version,
        command="echo hello",
        enabled=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()
    db.refresh(tool)
    return tool


def _create_run(
    *,
    db: Session,
    owner_id,
    tool_id,
    status: RunStatus,
    created_at: datetime,
) -> Run:
    run = Run(
        status=status,
        created_at=created_at,
        started_at=created_at,
        finished_at=created_at + timedelta(minutes=5)
        if status == RunStatus.completed
        else None,
        params={},
        tool_id=tool_id,
        owner_id=owner_id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    # A finished run gets its stats record in the app; the helper mirrors that,
    # or the stats would count nothing.
    if is_terminal(status):
        record_run(db, run)
        db.commit()
    return run


def test_system_stats_date_filter_applies_to_runs(db: Session) -> None:
    user = create_random_user(db)
    tool = _create_tool(db)
    now = _utc_now() + timedelta(days=365 * 50)
    _create_run(
        db=db,
        owner_id=user.id,
        tool_id=tool.id,
        status=RunStatus.completed,
        created_at=now,
    )
    _create_run(
        db=db,
        owner_id=user.id,
        tool_id=tool.id,
        status=RunStatus.failed,
        created_at=now - timedelta(days=10),
    )

    stats = get_system_stats(
        session=db,
        start=now - timedelta(microseconds=1),
        end=now + timedelta(microseconds=1),
    )

    assert stats.runs.total == 1
    assert stats.runs.by_status["completed"] == 1
    assert "failed" not in stats.runs.by_status
    assert stats.tools.most_popular[0].name == tool.name
    assert stats.tools.most_popular[0].count == 1


def test_a_finished_run_is_recorded_for_the_stats(db: Session) -> None:
    """Finished runs are copied into run_record, which the stats do not read."""
    user = create_random_user(db)
    tool = _create_tool(db)
    created = _utc_now()
    run = _create_run(
        db=db,
        owner_id=user.id,
        tool_id=tool.id,
        status=RunStatus.completed,
        created_at=created,
    )

    record = db.get(RunRecord, run.id)
    assert record is not None
    assert record.owner_id == user.id
    assert record.tool_id == tool.id
    assert record.tool_name == tool.name
    assert record.status == RunStatus.completed
    assert record.created_at == created

    # The copy outlives the run: that is what it is for.
    db.delete(run)
    db.commit()
    assert db.get(RunRecord, run.id) is not None


def test_a_finished_run_with_databases_is_recorded(db: Session) -> None:
    """The database versions a run mounted come back from the DB as dicts, and
    the record keeps them for provenance."""
    user = create_random_user(db)
    tool = _create_tool(db)
    selection = {
        "name": "db",
        "version_id": str(user.id),
        "version": "1",
        "path": "/data/db",
        "content_sha256": None,
    }
    run = Run(
        status=RunStatus.completed,
        params={},
        tool_id=tool.id,
        owner_id=user.id,
        data=[selection],
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    record_run(db, run)
    db.commit()

    record = db.get(RunRecord, run.id)
    assert record is not None
    assert record.data == [selection]


def test_user_and_tool_drilldowns_return_filtered_stats(
    db: Session,
) -> None:
    user = create_random_user(db)
    other_user = create_random_user(db)
    tool = _create_tool(db)
    other_tool = _create_tool(db)
    now = _utc_now()
    _create_run(
        db=db,
        owner_id=user.id,
        tool_id=tool.id,
        status=RunStatus.completed,
        created_at=now - timedelta(hours=1),
    )
    _create_run(
        db=db,
        owner_id=user.id,
        tool_id=other_tool.id,
        status=RunStatus.completed,
        created_at=now - timedelta(days=5),
    )
    _create_run(
        db=db,
        owner_id=other_user.id,
        tool_id=tool.id,
        status=RunStatus.completed,
        created_at=now - timedelta(hours=2),
    )

    user_data = get_user_detail_stats(
        session=db,
        user_id=user.id,
        start=now - timedelta(days=1),
        end=now,
    )
    tool_data = get_tool_detail_stats(
        session=db,
        tool_id=tool.id,
        start=now - timedelta(days=1),
        end=now,
    )

    assert user_data.user.id == user.id
    assert user_data.runs.total == 1
    assert user_data.top_tools[0].name == tool.name

    assert tool_data.tool.id == tool.id
    assert tool_data.runs.total == 2
    assert {item.email for item in tool_data.top_users} >= {
        user.email,
        other_user.email,
    }


def test_tool_run_stats_aggregate_across_versions(db: Session) -> None:
    """Runs on any version count for the tool's name, so a new version does not
    start the popularity ranking at zero."""
    user = create_random_user(db)
    name = f"tool-{random_lower_string()}"
    old = _create_tool(db, name=name, version="1.0")
    new = _create_tool(db, name=name, version="2.0")
    now = _utc_now()
    window = {
        "start": now - timedelta(microseconds=1),
        "end": now + timedelta(microseconds=1),
    }
    for _ in range(2):
        _create_run(
            db=db,
            owner_id=user.id,
            tool_id=old.id,
            status=RunStatus.completed,
            created_at=now,
        )
    _create_run(
        db=db,
        owner_id=user.id,
        tool_id=new.id,
        status=RunStatus.completed,
        created_at=now,
    )

    stats = get_system_stats(session=db, **window)
    assert {item.name: item.count for item in stats.tools.most_popular}[name] == 3

    user_data = get_user_detail_stats(session=db, user_id=user.id, **window)
    assert user_data.top_tools[0].name == name
    assert user_data.top_tools[0].count == 3

    # The drilldown opened from the popularity list covers every version too.
    detail = get_tool_detail_stats(session=db, tool_id=new.id, **window)
    assert detail.runs.total == 3


def test_favourites_aggregate_across_versions(db: Session) -> None:
    name = f"tool-{random_lower_string()}"
    first = _create_tool(db, name=name, version="1.0")
    second = _create_tool(db, name=name, version="2.0")
    first.favourited_count = 2
    second.favourited_count = 1
    db.add(first)
    db.add(second)
    db.commit()

    stats = get_system_stats(session=db, start=None, end=None)
    assert {item.name: item.count for item in stats.tools.most_favourited}[name] == 3


def test_a_tool_with_uninstalled_required_data_is_not_available(
    db: Session,
) -> None:
    """A required database that is missing keeps the tool out of the count."""
    tool = _create_tool(db)
    before = get_system_stats(session=db, start=None, end=None).tools.enabled
    database_public = create_database(
        session=db,
        database_in=DatabaseCreate(
            name=f"db-{random_lower_string()}",
            install_command="true",
        ),
    )
    version_public = asyncio.run(
        create_database_version(
            database_public.id,
            session=db,
            version_in=DatabaseVersionCreate(version="1", install=False),
        )
    )
    attach_tool_database(
        session=db,
        tool_id=tool.id,
        attachment=ToolDatabaseAttach(name="db", database_id=database_public.id),
    )

    enabled = get_system_stats(session=db, start=None, end=None).tools.enabled
    assert enabled == before - 1

    version = db.get(DatabaseVersion, version_public.id)
    assert version is not None
    version.status = DatabaseStatus.installed
    db.add(version)
    db.commit()

    enabled = get_system_stats(session=db, start=None, end=None).tools.enabled
    assert enabled == before
